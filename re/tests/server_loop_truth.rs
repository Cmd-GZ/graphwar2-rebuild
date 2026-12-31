//! Differential test for Linux 0x4500c0. Replace only the listener and clock.
//! Samples and commands are inputs. The server chooses which read/pump runs.
#[path = "support/server_io.rs"]
mod server_io;

use gw2_rebuild::_scaffold::{id_probe::IdProbe, server_clock::ServerClock};
use gw2_rebuild::graphwar_event_handler::DISPATCH_NAME_TAGS;
use gw2_rebuild::_scaffold::server_clock::{game_server_thread_on, ServerThreadConfig};
use gw2_rebuild::graphwar_game_server::{
    GameServerData, RxTxData, ServerThreadChannels, SERVER_STOP_LOG_MSG,
};
use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use serde_json::{json, Value};
use server_io::Listener;
use std::{cell::RefCell, rc::Rc, sync::mpsc, time::Duration};

fn module<M: 'static>(data: &GameServerData) -> Rc<RefCell<M>> {
    data.modules.borrow().get_module().unwrap()
}

struct Clock {
    row: Value,
    i: usize,
    read: usize,
    ticks: u32,
    checks: u32,
    sender: mpsc::Sender<RxTxData>,
    listener: Listener,
    events: Rc<RefCell<Vec<Value>>>,
    ids: Option<IdProbe>,
    resampled: bool,
    slept: Option<u64>,
    timer: std::rc::Weak<RefCell<GraphwarTickHandler>>,
}

impl Clock {
    fn observe(&mut self, data: &mut GameServerData) {
        let tick = module::<GraphwarTickHandler>(data);
        self.timer = Rc::downgrade(&tick);
        tick.borrow_mut()
            .set_tick(self.row["counter"].as_u64().unwrap() as u32);
        // Observer IDs must not shift the connection or entity IDs.
        assert_eq!(self.ids.as_ref().unwrap().cursor(), 89);
        for &(name, _) in DISPATCH_NAME_TAGS {
            let events = self.events.clone();
            data.event_handler.subscribe_to_event(name, Box::new(move |e| {
                events.borrow_mut().push(serde_json::to_value(e).unwrap());
            }));
        }
        self.ids.take();
        self.ids = Some(IdProbe::install(89));
        if self.row["case"] == "reset" {
            let state = module::<GraphwarGameStateManager>(data);
            let mut g = state.borrow_mut();
            g.pending_fire = vec![12, 17];
            g.sync_waiting = vec![21];
            g.reset_targets_on_partial_hit = true;
            g.lock = true;
            g.return_to_setup_tick = Some(3750);
            g.turn_limit = Some(42);
        }
    }

    fn compare(&self, expected: &Value, shutdown: bool) {
        let canonical = |mut events: Vec<Value>| {
            if self.row["case"] == "join" {
                // Independent NewConnection callbacks and recursive entity
                // removals run in RandomState order. Preserve the causal prefix.
                if shutdown {
                    events[1..].sort_by_key(Value::to_string);
                } else if self.i == 0 {
                    events[3..].sort_by_key(Value::to_string);
                }
            }
            events
        };
        assert_eq!(
            canonical(std::mem::take(&mut *self.events.borrow_mut())),
            canonical(expected.as_array().unwrap().clone()),
            "{} step {} shutdown={shutdown}",
            self.row["case"],
            self.i
        );
    }

    fn step(&self) -> &Value {
        self.row["steps"]
            .get(self.i)
            .expect("unexpected extra server iteration")
    }
}

impl ServerClock for Clock {
    fn before_poll(&mut self, data: &mut GameServerData) {
        if self.i == 0 {
            self.observe(data);
        }
        if self.row["case"] == "join" && self.i < 2 {
            let mut io = self.listener.0.borrow_mut();
            let payload = if self.i == 0 {
                io.accept.push_back((8, "192.0.2.1".parse().unwrap()));
                json!({"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}})
            } else {
                json!({"NewPlayerRequest":{"connection_id":89}})
            };
            let wire = payload.to_string().into_bytes();
            let msg = (wire.len() as u16)
                .to_be_bytes()
                .into_iter()
                .chain(wire)
                .collect();
            io.input.insert(8, Some(msg));
        }
        for cmd in self.step()["send"].as_array().unwrap() {
            self.sender
                .send(cmd.as_str().unwrap().into())
                .unwrap();
        }
        *data.state.lock().unwrap() = false;
        let ns = self.step()["first"].as_u64().unwrap();
        module::<GraphwarTickHandler>(data)
            .borrow_mut()
            .set_elapsed_time(Duration::from_nanos(ns));
    }

    fn before_wait(&mut self, tick: &mut GraphwarTickHandler) {
        assert!(!self.resampled);
        self.resampled = true;
        let ns = self.step()["second"]
            .as_u64()
            .expect("unexpected second clock read");
        tick.set_elapsed_time(Duration::from_nanos(ns));
    }

    fn sleep(&mut self, delay: Duration) {
        // The second exclusive borrow lasts through sleep, even after stop.
        assert!(self.timer.upgrade().unwrap().try_borrow().is_err());
        assert!(self.slept.replace(delay.as_nanos() as u64).is_none());
    }

    fn after_poll(&mut self, data: &GameServerData, commands: &[String], ticks: u32, checks: u32) {
        assert!(self.timer.upgrade().unwrap().try_borrow_mut().is_ok());
        let s = self.step();
        assert_eq!(self.resampled, !s["second"].is_null());
        assert_eq!(json!(self.slept), s["sleep"]);
        assert_eq!(json!(&commands[self.read..]), s["read"]);
        assert_eq!(ticks - self.ticks, u32::from(s["tick"].as_bool().unwrap()));
        let periodic = if self.checks == checks {
            0
        } else {
            assert_eq!(self.checks + 1, checks);
            if module::<GraphwarPlayerManager>(data).borrow().is_empty() {
                1
            } else {
                2
            }
        };
        assert_eq!(periodic, s["periodic"]);
        let tick = module::<GraphwarTickHandler>(data);
        let t = tick.borrow();
        assert_eq!(t.current_tick(), s["counter"]);
        assert_eq!(t.elapsed.as_nanos() as u64, s["elapsed"]);
        assert_eq!(data.event_queue.borrow().len(), s["queue"]);
        assert_eq!(data.default_name, s["default"]);
        assert_eq!(data.running, s["running"]);
        assert_eq!(*data.state.lock().unwrap(), s["dirty"]);
        let state = module::<GraphwarGameStateManager>(data);
        let g = state.borrow();
        assert_eq!(g.game_name, s["name"]);
        assert_eq!(g.lock, s["locked"]);
        if let Some(extra) = s.get("extra") {
            assert_eq!(json!(g.pending_fire), extra["pending"]);
            assert_eq!(json!(g.sync_waiting), extra["sync"]);
            assert_eq!(g.reset_targets_on_partial_hit, extra["reset"]);
            assert_eq!(
                json!([1, g.return_to_setup_tick.unwrap(), 1, g.turn_limit.unwrap()]),
                extra["times"]
            );
        }
        self.compare(&s["stream"], false);
        self.read = commands.len();
        self.ticks = ticks;
        self.checks = checks;
        self.slept = None;
        self.resampled = false;
        self.i += 1;
    }
}

#[test]
fn server_from_port_to_final_pump_matches_linux() {
    for line in include_str!("../fixtures/server_loop_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let (sender, inbound) = mpsc::channel();
        let (outbound, rx) = mpsc::channel();
        let (port_tx, port_rx) = mpsc::channel();
        let mut clock = Clock {
            row,
            sender,
            i: 0,
            read: 0,
            ticks: 0,
            checks: 0,
            listener: Listener::default(),
            events: Rc::default(),
            ids: Some(IdProbe::install(1)),
            resampled: false,
            slept: None,
            timer: Default::default(),
        };
        let config = ServerThreadConfig {
            seed: Some(std::array::from_fn(|i| i as u8)),
            ..Default::default()
        };
        let channels = ServerThreadChannels {
            inbound,
            outbound,
            port_tx,
            room_info: Default::default(),
            room_state: Default::default(),
            requested_port: None,
            check_single_connection: false,
        };
        let summary =
            game_server_thread_on(config, channels, clock.listener.clone(), &mut clock);
        assert_eq!(port_rx.try_recv().unwrap(), Ok(9876));
        assert_eq!(clock.i, clock.row["steps"].as_array().unwrap().len());
        clock.compare(&clock.row["shutdown"], true);
        assert_eq!(summary.ticks_executed, clock.ticks);
        assert_eq!(summary.periodic_checks, clock.checks);
        assert_eq!(
            summary.removed_players_on_shutdown,
            usize::from(clock.row["case"] == "join")
        );
        assert_eq!(summary.stop_log, SERVER_STOP_LOG_MSG);
        assert!(rx.try_iter().next().is_none());
    }
}

//! Compare the original server's final dispatch, including all recursive removals.
#[path = "support/server_io.rs"]
mod server_io;

use gw2_rebuild::_scaffold::{id_probe::IdProbe, server_clock::ServerClock};
use gw2_rebuild::graphwar_event_handler::DISPATCH_NAME_TAGS;
use gw2_rebuild::_scaffold::server_clock::{game_server_thread_on, ServerThreadConfig};
use gw2_rebuild::graphwar_game_server::{GameServerData, RxTxData, ServerThreadChannels};
use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager as State;
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager as Players;
use gw2_rebuild::graphwar_tick_handler::{GraphwarTickHandler, NANOS_PER_TICK};
use serde::Deserialize;
use serde_json::{json, Value};
use server_io::Listener;
use std::{cell::RefCell, rc::Rc, sync::mpsc, time::Duration};

#[derive(Deserialize)]
struct Case {
    requests: Vec<usize>,
    existing: Vec<u32>,
    players: Vec<(u32, u32)>,
    pending: Vec<u32>,
    events: Vec<Value>,
}

struct Shutdown {
    case: Case,
    step: usize,
    tx: mpsc::Sender<RxTxData>,
    listener: Listener,
    order: Vec<u32>,
    modules: Option<Rc<RefCell<GraphwarModuleContainer>>>,
    events: Rc<RefCell<Vec<Value>>>,
}

impl Shutdown {
    fn write(&self, fd: u32, event: Value, n: usize) {
        let wire = serde_json::to_vec(&event).unwrap();
        let mut frame = u16::try_from(wire.len()).unwrap().to_be_bytes().to_vec();
        frame.extend(wire);
        self.listener
            .0
            .borrow_mut()
            .input
            .insert(fd, Some(frame.repeat(n).into()));
    }

    fn stop(&mut self, data: &mut GameServerData) {
        self.modules = Some(data.modules.clone());
        let players = data.modules.borrow().get_module::<Players>().unwrap();
        let players = players.borrow();
        self.order.extend(players.get_all_players().copied());
        let mut got: Vec<_> = players
            .players
            .iter()
            .map(|(&id, &cid)| (id, cid))
            .collect();
        got.sort_unstable();
        let mut expected = self.case.players.clone();
        expected.sort_unstable();
        assert_eq!(got, expected);
        let state = data.modules.borrow().get_module::<State>().unwrap();
        state
            .borrow_mut()
            .removed_entities
            .clone_from(&self.case.existing);
        let state = Rc::downgrade(&state);
        let mut pending = self.case.existing.clone();
        pending.extend_from_slice(&self.order);
        for &(name, _) in DISPATCH_NAME_TAGS {
            let events = self.events.clone();
            let state = state.clone();
            let pending = pending.clone();
            data.event_handler.subscribe_to_event(
                name,
                Box::new(move |event| {
                    let mut log = events.borrow_mut();
                    if log.is_empty() {
                        assert_eq!(state.upgrade().unwrap().borrow().removed_entities, pending);
                    }
                    log.push(serde_json::to_value(event).unwrap());
                }),
            );
        }
        for cmd in ["stop", "name_A"] {
            self.tx.send(cmd.into()).unwrap();
        }
    }

    fn compare(&self) {
        let modules = self.modules.as_ref().unwrap().borrow();
        assert!(modules.get_module::<Players>().unwrap().borrow().is_empty());
        assert_eq!(
            modules
                .get_module::<State>()
                .unwrap()
                .borrow()
                .removed_entities,
            self.case.pending
        );
        let expected = &self.case.events;
        let actual = self.events.borrow();
        let n = self.order.len();
        assert_eq!(actual[0], expected[0]);
        // Each implementation removes in its own player table traversal order.
        for (i, id) in self.order.iter().enumerate() {
            assert_eq!(actual[i + 1], json!({"EntityRemoved":{"entity_id":id}}));
            assert_eq!(
                expected[i + 1],
                json!({"EntityRemoved":{"entity_id":self.case.players[i].0}})
            );
        }
        // Independent subscribers use different RandomState seeds. Only the
        // recursive suffix is a multiset. Check its causal order separately.
        let suffix = |events: &[Value]| {
            let mut rest = events[n + 1..].to_vec();
            for e in &rest {
                if let Some(team) = e.get("RemoveTeam") {
                    let id = &team["entity_id"];
                    let pos = |name: &str| {
                        events
                            .iter()
                            .position(|item| item[name]["entity_id"] == *id)
                            .unwrap()
                    };
                    assert!(pos("EntityRemoved") < pos("RemoveTeam"));
                }
            }
            rest.sort_by_key(Value::to_string);
            rest
        };
        assert_eq!(suffix(&actual), suffix(expected));
    }
}

impl ServerClock for Shutdown {
    fn before_poll(&mut self, data: &mut GameServerData) {
        let count = self.case.requests.len();
        let due = count as u32 + 1;
        let tick = data
            .modules
            .borrow()
            .get_module::<GraphwarTickHandler>()
            .unwrap();
        if self.step == 0 {
            tick.borrow_mut().set_tick(300 - due);
            for (i, ip) in ["192.0.2.1", "2001:db8::2"]
                .into_iter()
                .take(count)
                .enumerate()
            {
                let fd = 8 + i as u32;
                self.listener
                    .0
                    .borrow_mut()
                    .accept
                    .push_back((fd, ip.parse().unwrap()));
                self.write(
                    fd,
                    json!({"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}),
                    1,
                );
            }
        } else if self.step <= count {
            self.write(
                7 + self.step as u32,
                json!({"NewPlayerRequest":{"connection_id":88+self.step}}),
                self.case.requests[self.step - 1],
            );
        } else {
            assert_eq!(self.step, count + 1);
            self.stop(data);
        }
        tick.borrow_mut()
            .set_elapsed_time(Duration::from_nanos(u64::from(NANOS_PER_TICK * due) + 1));
        self.step += 1;
    }

    fn before_wait(&mut self, tick: &mut GraphwarTickHandler) {
        tick.set_elapsed_time(tick.elapsed + Duration::from_nanos(3));
    }

    fn sleep(&mut self, delay: Duration) {
        assert_eq!(delay, Duration::from_nanos(u64::from(NANOS_PER_TICK) - 3));
    }
}

#[test]
fn shutdown_pumps_each_players_removal_and_its_children() {
    let mut counts = (0, 0, 0);
    for line in include_str!("../fixtures/server_shutdown_truth.jsonl").lines() {
        let case: Case = serde_json::from_str(line).unwrap();
        let _ids = IdProbe::install(1);
        let (tx, inbound) = mpsc::channel();
        let (outbound, _rx) = mpsc::channel();
        let (port_tx, port_rx) = mpsc::channel();
        let mut clock = Shutdown {
            case,
            tx,
            step: 0,
            listener: Listener::default(),
            order: Vec::new(),
            modules: None,
            events: Rc::default(),
        };
        let channels = ServerThreadChannels {
            port_tx,
            inbound,
            outbound,
            room_info: Default::default(),
            room_state: Default::default(),
            requested_port: None,
            check_single_connection: false,
        };
        let cfg = ServerThreadConfig {
            seed: Some([7; 32]),
            ..Default::default()
        };
        let summary = game_server_thread_on(cfg, channels, clock.listener.clone(), &mut clock);
        assert_eq!(port_rx.try_recv().unwrap(), Ok(9876));
        assert_eq!(summary.removed_players_on_shutdown, clock.order.len());
        assert_eq!(summary.periodic_checks, 1);
        clock.compare();
        counts.0 += 1;
        counts.1 += clock.order.len();
        counts.2 += clock.events.borrow().len();
    }
    assert_eq!(counts, (15, 74, 474));
}

//! Compare channel and listener lifetimes with the supplied host and worker traces.
#[path = "support/random_state.rs"]
mod random_state;

use gw2_rebuild::_scaffold::server_clock::{
    game_server_thread_with_clock, ServerClock, ServerThreadConfig,
};
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_game_server::{
    GameServerData, GraphwarGameServer, RxTxData, ServerThreadChannels,
};
use gw2_rebuild::graphwar_server_connection_handler::ServerListener;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use random_state::ThreadHashProbe;
use serde_json::{json, Value};
use std::cell::{Cell, RefCell};
use std::io;
use std::net::{SocketAddr, TcpStream};
use std::rc::Rc;
use std::sync::mpsc;
use std::time::Duration;

fn trace(case: &str) -> Value {
    include_str!("../fixtures/server_restart_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str::<Value>(line).unwrap())
        .find(|r| r["case"] == case)
        .unwrap()
}

fn restart(row: &Value) {
    let mut server = GraphwarGameServer::new(None, false);
    for tr in row["trials"].as_array().unwrap() {
        let report = tr["report"].clone();
        let fail = tr["fail_join"].as_bool().unwrap();
        let (tx, rx) = mpsc::channel();
        server.start_on(move |ch| {
            if !report.is_null() {
                let value = match report.as_str() {
                    Some(error) => Err(error.to_owned()),
                    None => Ok(report.as_u64().unwrap() as u16),
                };
                ch.port_tx.send(value).unwrap();
            }
            drop(ch.port_tx);
            let command = ch.inbound.recv_timeout(Duration::from_secs(5)).unwrap();
            tx.send(command.0).unwrap();
            if fail {
                std::panic::resume_unwind(Box::new(()));
            }
        });
        assert_eq!(json!(server.cached_port), tr["start"]);
        assert!(
            server.to_server.is_some() && server.from_server.is_some() && server.port_rx.is_some()
        );
        assert_eq!(
            json!([server.get_server_port(), server.get_server_port()]),
            tr["readings"]
        );
        assert!(server.port_rx.is_none());
        server.stop();
        assert!(server.thread.is_none());
        assert_eq!(
            rx.recv_timeout(Duration::from_secs(5)).unwrap(),
            tr["command"]
        );
        assert_eq!(json!(server.cached_port), tr["stopped"]);
    }
}

fn local_connect() {
    let mut backend = GraphwarBackend::default();
    assert!(!backend.connect_local_server());
    for report in [Some("端口冲突"), None] {
        let (tx, rx) = mpsc::channel();
        let mut server = GraphwarGameServer::new(None, false);
        server.port_rx = Some(rx);
        backend.server = Some(server);
        if let Some(error) = report {
            tx.send(Err(error.to_owned())).unwrap();
        }
        drop(tx);
        assert!(!backend.connect_local_server());
        assert!(!backend.connect_local_server());
        backend.stop_server();
        assert!(!backend.connect_local_server());
        assert!(backend.client.is_none());
    }
}

#[test]
fn repeated_start_and_stdout() {
    // Isolate stdout (including a failed worker join) from the parallel harness.
    const CHILD: &str = "GW2_TEST_RESTART_STDOUT";
    let row = trace("restart");
    if std::env::var_os(CHILD).is_some() {
        println!("\n--begin--");
        restart(&row);
        local_connect();
        run_worker("stop");
        println!("--end--");
        return;
    }
    let child = std::process::Command::new(std::env::current_exe().unwrap())
        .args(["--exact", "repeated_start_and_stdout", "--nocapture"])
        .env(CHILD, "1")
        .output()
        .unwrap();
    assert!(child.status.success(), "{child:?}");
    assert!(child.stderr.is_empty(), "{child:?}");
    let stdout = String::from_utf8(child.stdout).unwrap();
    let logs = stdout
        .split_once("--begin--\n")
        .unwrap()
        .1
        .split_once("--end--\n")
        .unwrap()
        .0;
    let connect = trace("local_connect");
    let stop = trace("stop");
    let expected = row["stdout"]
        .as_array()
        .unwrap()
        .iter()
        .chain(connect["stdout"].as_array().unwrap())
        .chain(stop["stdout"].as_array().unwrap());
    let mut lines = logs.split_inclusive('\n');
    for expected in expected {
        let (stamp, text) = lines.next().unwrap().split_once(']').unwrap();
        let time =
            chrono::NaiveDateTime::parse_from_str(stamp, "[%Y-%m-%d %H:%M:%S%.f UTC").unwrap();
        assert_eq!(stamp, format!("[{}", time.and_utc()));
        assert_eq!(text, expected.as_str().unwrap().split_once(']').unwrap().1);
    }
    assert_eq!(lines.next(), None);
}

struct Maps {
    probe: ThreadHashProbe,
    start: u64,
    draws: RefCell<Vec<(&'static str, u64)>>,
}

impl Maps {
    fn new() -> Self {
        let probe = ThreadHashProbe::calibrate();
        Self {
            start: probe.next_k0(),
            probe,
            draws: RefCell::default(),
        }
    }

    fn record(&self, name: &'static str) {
        let mut draws = self.draws.borrow_mut();
        // Subtract the draws made by the measuring probe itself.
        let n = self
            .probe
            .next_k0()
            .wrapping_sub(self.start)
            .wrapping_sub(draws.len() as u64 + 1);
        draws.push((name, n));
    }

    fn check(&self, row: &Value) {
        let draws = self.draws.borrow();
        assert_eq!(draws.len(), row["maps"].as_object().unwrap().len());
        for &(name, n) in draws.iter() {
            assert_eq!(n, row["maps"][name], "{name}");
        }
    }
}

struct Listener {
    case: &'static str,
    maps: Rc<Maps>,
    on_drop: Option<Box<dyn FnOnce()>>,
}

impl ServerListener for Listener {
    type Stream = TcpStream;
    fn local_addr(&self) -> io::Result<SocketAddr> {
        self.maps.record("local_addr");
        if self.case == "address_error" {
            return Err(io::ErrorKind::Other.into());
        }
        Ok("[::]:9876".parse().unwrap())
    }
    fn set_nonblocking(&self, flag: bool) -> io::Result<()> {
        assert!(flag);
        self.maps.record("nonblocking");
        if self.case == "nonblocking_error" {
            return Err(io::ErrorKind::Other.into());
        }
        Ok(())
    }
    fn accept(&self) -> io::Result<(TcpStream, SocketAddr)> {
        Err(io::ErrorKind::WouldBlock.into())
    }
}

impl Drop for Listener {
    fn drop(&mut self) {
        if let Some(f) = self.on_drop.take() {
            f();
        }
    }
}

struct Clock {
    maps: Rc<Maps>,
    polls: usize,
    sleeps: Vec<u64>,
}

impl ServerClock for Clock {
    fn before_poll(&mut self, data: &mut GameServerData) {
        if self.polls == 0 {
            self.maps.record("port_ok");
        }
        assert!(self.polls < 4);
        // A fourth poll only drives the test clock past its one-tick limit.
        let now = if self.polls < 3 {
            Duration::ZERO
        } else {
            Duration::from_millis(20)
        };
        data.modules
            .borrow()
            .get_module::<GraphwarTickHandler>()
            .unwrap()
            .borrow_mut()
            .set_elapsed_time(now);
        self.polls += 1;
    }

    fn sleep(&mut self, duration: Duration) {
        self.sleeps.push(duration.as_nanos() as u64);
    }
}

fn run_worker(case: &'static str) {
    let row = trace(case);
    let (tx, inbound) = mpsc::channel::<RxTxData>();
    let (outbound, rx) = mpsc::channel();
    let (port_tx, port_rx) = mpsc::channel();
    let server = GraphwarGameServer::new(Some(9876), false);
    let channels = ServerThreadChannels {
        port_tx,
        inbound,
        outbound,
        room_info: server.room_info.clone(),
        room_state: server.room_info_updated.clone(),
        requested_port: (case != "stop").then_some(9876),
        check_single_connection: false,
    };
    let config = ServerThreadConfig {
        max_ticks: Some(1),
        ..Default::default()
    };
    if matches!(case, "stop" | "queued_stop") {
        tx.send("stop".into()).unwrap();
    }
    let sender = (!matches!(case, "disconnected" | "queued_stop")).then_some(tx);
    let at_drop = Rc::new(Cell::new(None));
    let witness = at_drop.clone();
    let on_drop: Box<dyn FnOnce()> = Box::new(move || {
        let inbound_closed = sender.is_none_or(|tx| tx.send("stop".into()).is_err());
        let outbound_closed = rx.try_recv() == Err(mpsc::TryRecvError::Disconnected);
        let port = port_rx.try_recv().ok();
        let port_live = port_rx.try_recv() == Err(mpsc::TryRecvError::Empty);
        let failed = matches!(port, Some(Err(_)));
        witness.set(Some((
            inbound_closed,
            outbound_closed,
            port_live,
            failed,
            port.and_then(Result::ok),
        )));
    });
    let maps = Rc::new(Maps::new());
    let mut clock = Clock {
        maps: maps.clone(),
        polls: 0,
        sleeps: vec![],
    };
    let mut witness = Some(on_drop);
    let run = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        game_server_thread_with_clock(
            config,
            channels,
            |addr| {
                maps.record("bind");
                assert_eq!(addr, row["bind"][0]);
                if case == "occupied" {
                    return Err(io::ErrorKind::AddrInUse.into());
                }
                Ok(Listener {
                    case,
                    maps: maps.clone(),
                    on_drop: Some(witness.take().unwrap()),
                })
            },
            &mut clock,
        )
    }));
    if case == "occupied" {
        run.unwrap();
        maps.record("port_error");
        assert_eq!(std::sync::Arc::strong_count(&server.room_info), 1);
        assert_eq!(std::sync::Arc::strong_count(&server.room_info_updated), 1);
        // There was no listener. Inspect the channels after return.
        witness.unwrap()();
        assert_eq!(at_drop.get(), Some((true, true, false, true, None)));
    } else {
        if let Some(msg) = row["panic"]["message"].as_str() {
            let error = run.unwrap_err();
            let text = error.downcast_ref::<String>().unwrap();
            assert!(text.starts_with(msg), "{text}");
        } else {
            let result = run.unwrap();
            assert_eq!(json!(clock.sleeps), row["sleeps_ns"]);
            assert_eq!(result.ticks_executed, u32::from(row["exit"] == "bounded"));
            assert_eq!(
                at_drop.get(),
                Some((true, true, true, false, result.bound_port))
            );
            assert_eq!(result.bound_port.unwrap(), row["readings"][0]);
        }
    }
    maps.check(&row);
}

#[test]
fn listener_errors_and_channel_drop_order() {
    for case in ["occupied", "stop", "address_error", "nonblocking_error"] {
        run_worker(case);
    }
}

#[test]
fn disconnected_sender_keeps_polling_unless_stop_is_queued() {
    for case in ["disconnected", "empty", "queued_stop"] {
        run_worker(case);
    }
}

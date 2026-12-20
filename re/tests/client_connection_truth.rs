//! 由 tools/client_connection_oracle.py 跑原版 Linux 客户端获得的套接字和事件时间线。
use std::cell::{OnceCell, RefCell};
use std::io::{self, Write};
use std::mem::{offset_of, size_of};
use std::net::{SocketAddr, TcpStream};
use std::rc::Rc;
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};

use gw2_rebuild::_scaffold::receive_probe::ReceiveProbe;
use gw2_rebuild::game::GraphwarGameStateManager;
use gw2_rebuild::graphwar_client_connection_handler::{
    ConnectThreadEnv, GraphwarClientConnectionHandler, Transport,
};
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_stream_buffer::{GraphwarStreamBuffer, PeekRead};
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use serde_json::{json, Value};

#[test]
#[cfg(all(target_os = "linux", target_pointer_width = "64"))]
fn linux_offsets_and_connect_capture() {
    type C = GraphwarClientConnectionHandler<TcpStream>;
    assert_eq!(size_of::<C>(), 112);
    assert_eq!(offset_of!(C, connection_id), 0);
    assert_eq!(size_of::<Option<u32>>(), 8);
    assert_eq!(offset_of!(C, addr), 8);
    assert_eq!(offset_of!(C, weak_self), 40);
    assert_eq!(offset_of!(C, stream), 48);
    assert_eq!(offset_of!(C, event_queue), 56);
    assert_eq!(offset_of!(C, modules), 64);
    assert_eq!(offset_of!(C, state), 72);
    assert_eq!(offset_of!(C, join_handle), 80);
    assert_eq!(offset_of!(C, latched), 104);
    type Capture = ConnectThreadEnv<TcpStream>;
    assert_eq!(size_of::<Capture>(), 48);
    assert_eq!(offset_of!(Capture, addr), 0);
    assert_eq!(offset_of!(Capture, stream), 32);
    assert_eq!(offset_of!(Capture, state), 40);
}

#[derive(Default)]
struct Socket {
    input: Vec<u8>,
    eof: bool,
    fail: bool,
    writes: Vec<u8>,
    closed: Vec<u32>,
    ops: Vec<&'static str>,
    remote: Vec<Value>,
}

struct Stream(Arc<Mutex<Socket>>);

// Only linux_client_tcp_and_event_pump spawns the worker. Keep it parked
// in connect_timeout until the recorded success or failure step.
static NEXT: Mutex<Option<mpsc::Receiver<io::Result<Stream>>>> = Mutex::new(None);
const ADDR: &str = "127.0.0.1:47812";

impl Transport for Stream {
    fn connect_timeout(addr: &SocketAddr, timeout: Duration) -> io::Result<Self> {
        assert_eq!(addr.to_string(), ADDR);
        assert_eq!(timeout, Duration::from_secs(30));
        let receive = NEXT.lock().unwrap().take().unwrap();
        receive.recv_timeout(Duration::from_secs(5)).unwrap()
    }

    fn set_nonblocking(&mut self, enabled: bool) -> io::Result<()> {
        assert!(enabled);
        self.0.lock().unwrap().ops.push("nonblocking");
        Ok(())
    }
}

impl PeekRead for Stream {
    fn peek(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let mut io = self.0.lock().unwrap();
        if buf.len() == 2 {
            io.ops.push("peek");
        }
        if io.eof {
            return Ok(0);
        }
        if io.input.is_empty() {
            return Err(io::ErrorKind::WouldBlock.into());
        }
        let n = buf.len().min(io.input.len());
        buf[..n].copy_from_slice(&io.input[..n]);
        Ok(n)
    }

    fn read_exact(&mut self, buf: &mut [u8]) -> io::Result<()> {
        let mut io = self.0.lock().unwrap();
        buf.copy_from_slice(&io.input[..buf.len()]);
        io.input.drain(..buf.len());
        Ok(())
    }
}

impl Write for Stream {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        let mut io = self.0.lock().unwrap();
        if io.fail {
            return Err(io::ErrorKind::WouldBlock.into());
        }
        let n = buf.len().min(17);
        io.writes.extend_from_slice(&buf[..n]);
        Ok(n)
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

impl Drop for Stream {
    fn drop(&mut self) {
        if let Ok(mut io) = self.0.lock() {
            io.closed.push(42);
        }
    }
}

fn bytes(v: &Value) -> Vec<u8> {
    let s = v.as_str().unwrap();
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16).unwrap())
        .collect()
}

fn as_value(event: &GraphwarEvent) -> Value {
    serde_json::from_slice(&event.serialize().unwrap()).unwrap()
}

fn module<M: 'static>(client: &GraphwarGameClient) -> Rc<RefCell<M>> {
    client.modules.borrow().get_module().unwrap()
}

#[test]
fn linux_client_tcp_and_event_pump() {
    for line in include_str!("../fixtures/client_connection_truth.jsonl").lines() {
        run(&serde_json::from_str(line).unwrap());
    }
}

// Compare each typed return at 0x45a0e1 separately from the event pump.
// A partial frame and a consumed invalid frame both give None.
fn check_reads(input: &Socket, row: &Value, label: &str) {
    let replay = Arc::new(Mutex::new(Socket {
        input: input.input.clone(),
        eof: input.eof,
        ..Default::default()
    }));
    let mut buffer = GraphwarStreamBuffer::new(Stream(replay.clone()));
    let mut tags = Vec::new();
    loop {
        match buffer.read_event() {
            Ok(Some(event)) => tags.push(event.wire_tag()),
            Ok(None) => {
                tags.push(74);
                break;
            }
            Err(_) => {
                tags.push(75);
                break;
            }
        }
    }
    assert_eq!(json!(tags), row["results"], "{label}");
    assert_eq!(
        replay.lock().unwrap().input.len(),
        row["pending"],
        "{label}"
    );
}

fn run(case: &Value) {
    type Slot = Arc<Mutex<Option<GraphwarStreamBuffer<Stream>>>>;
    let socket = Arc::new(Mutex::new(Socket::default()));
    let slot = Rc::new(OnceCell::<Slot>::new());
    let watch = slot.clone();
    let output = socket.clone();
    let mut client =
        GraphwarGameClient::with_transport::<Stream>(Some(ADDR.parse().unwrap()), None, None);
    let probe = ReceiveProbe::new(&client.event_queue, move |event| {
        assert!(matches!(
            watch.get().unwrap().try_lock(),
            Err(std::sync::TryLockError::WouldBlock)
        ));
        let mut io = output.lock().unwrap();
        io.ops.push(
            if matches!(event, GraphwarEvent::ConnectionRemoved(e) if e.reason.is_none()) {
                "removed"
            } else {
                "event"
            },
        );
        io.remote.push(as_value(event));
    });
    let c = module::<GraphwarClientConnectionHandler<Stream>>(&client);
    let gsm = module::<GraphwarGameStateManager>(&client);
    let clock = module::<GraphwarTickHandler>(&client);
    let functions = module::<GraphwarFunctionManager>(&client);
    assert_eq!(Rc::weak_count(&c), 27);
    assert!(slot.set(c.borrow().stream.clone()).is_ok());
    let mut worker = None;
    for (i, row) in case["steps"].as_array().unwrap().iter().enumerate() {
        let label = format!("{} step {i} {}", case["case"], row["op"]);
        {
            let mut io = socket.lock().unwrap();
            io.ops.clear();
            io.closed.clear();
            io.writes.clear();
            io.remote.clear();
            io.fail = row["fail"].as_bool().unwrap();
            if row["data"].is_null() {
                io.eof = true;
                io.input.clear();
            } else if row["data"] != "" {
                io.eof = false;
                io.input.extend(bytes(&row["data"]));
            }
        }
        let mut events = Vec::new();
        let had_handle = c.borrow().join_handle.is_some();
        let action = row["op"].as_str().unwrap();
        match action {
            "start" => {
                let (tx, rx) = mpsc::channel();
                assert!(NEXT.lock().unwrap().replace(rx).is_none());
                worker = Some(tx);
                c.borrow_mut().connect();
            }
            "success" | "failure" => {
                worker
                    .take()
                    .unwrap()
                    .send(if action == "success" {
                        Ok(Stream(socket.clone()))
                    } else {
                        Err(io::ErrorKind::WouldBlock.into())
                    })
                    .unwrap();
                let deadline = Instant::now() + Duration::from_secs(5);
                while !c.borrow().join_handle.as_ref().unwrap().is_finished() {
                    assert!(Instant::now() < deadline, "{label}");
                    std::thread::yield_now();
                }
            }
            "disconnect" => c.borrow_mut().disconnect(),
            "tick" => {
                let _busy = row["busy"]
                    .as_bool()
                    .unwrap()
                    .then(|| slot.get().unwrap().lock().unwrap());
                if _busy.is_none() && slot.get().unwrap().lock().unwrap().is_some() {
                    let io = socket.lock().unwrap();
                    check_reads(&io, row, &label);
                } else {
                    assert_eq!(row["results"], json!([]), "{label}");
                }
                client.tick();
                if !row["local"].is_null() {
                    assert_eq!(row["local"], json!({"TickRequest": {}}));
                    client
                        .event_queue
                        .borrow_mut()
                        .add_event(GraphwarEvent::TickRequest(ge::TickRequestEvent {}));
                }
                while let Some((event, _)) =
                    probe.during(|| client.event_handler.process_next_event())
                {
                    events.push(as_value(&event));
                }
            }
            _ => panic!("{label}"),
        }
        let c = c.borrow();
        let gsm = gsm.borrow();
        let id = match row["connected"].as_u64() {
            Some(0) => None,
            Some(1) => Some(row["id"].as_u64().unwrap() as u32),
            _ => panic!("invalid handshake flag"),
        };
        assert_eq!(c.connection_id, id, "{label}");
        assert_eq!(c.latched, row["latch"], "{label}");
        assert_eq!(c.get_connection_state().as_u8(), row["state"], "{label}");
        assert_eq!(c.join_handle.is_some(), row["handle"], "{label}");
        assert_eq!(
            slot.get().unwrap().lock().unwrap().is_some(),
            row["socket"],
            "{label}"
        );
        assert_eq!(gsm.game_state() as u8, row["game"], "{label}");
        assert_eq!(json!(gsm.get_disconnect_reason()), row["reason"], "{label}");
        assert_eq!(clock.borrow().current_tick, row["tick"], "{label}");
        assert_eq!(
            clock.borrow().elapsed.as_nanos() as u64,
            row["elapsed"],
            "{label}"
        );
        assert_eq!(
            functions.borrow().data.lock().unwrap().functions.len(),
            row["functions"],
            "{label}"
        );
        let io = socket.lock().unwrap();
        let mut ops = Vec::new();
        if had_handle && c.join_handle.is_none() {
            ops.push("join");
        } else if !had_handle && c.join_handle.is_some() {
            ops.push("spawn");
        } else if action == "success" || action == "failure" {
            ops.push("connect");
        }
        ops.extend_from_slice(&io.ops);
        assert_eq!(json!(ops), row["ops"], "{label}");
        assert_eq!(json!(io.remote), row["remote"], "{label}");
        // Subscribers are stored in a HashMap. Match both the queue and the
        // bytes from the same observed seed, without sorting either stream.
        let reference = if row.get("alternate").is_some() && json!(events) != row["events"] {
            &row["alternate"]
        } else {
            row
        };
        assert_eq!(json!(events), reference["events"], "{label}");
        assert_eq!(io.writes, bytes(&reference["writes"]), "{label}");
        assert_eq!(json!(io.closed), row["closed"], "{label}");
        assert_eq!(io.input.len(), row["pending"], "{label}");
    }
}

/// Full receive path. The source fixture deliberately sends e.g. FunctionInfo and
/// SoldierInfo in one read cycle. Dispatching each queued event immediately after
/// its corresponding input frame gives different owner lookup results.
#[test]
fn linux_function_packets_to_history_samples_and_windows() {
    use gw2_rebuild::function_history_recorder::FunctionHistoryRecorder;
    use gw2_rebuild::graphwar_client_connection_handler::ConnectionState;

    let expected = std::env::var_os("GW2_ORACLE_PYTHON").map(|python| {
        let output = std::process::Command::new(python)
            .args(["tools/client_function_oracle.py", "--point-bytes"])
            .output()
            .expect("Linux function oracle");
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        output.stdout
    });
    let mut compared = 0;
    let socket = Arc::new(Mutex::new(Socket::default()));
    let trace = socket.clone();
    let mut client = GraphwarGameClient::with_transport::<Stream>(None, None, None);
    let probe = ReceiveProbe::new(&client.event_queue, move |ev| {
        trace.lock().unwrap().remote.push(as_value(ev));
    });
    let c = module::<GraphwarClientConnectionHandler<Stream>>(&client);
    let functions = module::<GraphwarFunctionManager>(&client);
    let history = module::<FunctionHistoryRecorder>(&client);
    // The native script runs one idle tick, then the successful worker and
    // a handshake tick. The worker itself is covered by linux_client_tcp_and_event_pump.
    client.tick();
    probe.during(|| client.event_handler.process_events());
    *c.borrow().stream.lock().unwrap() = Some(GraphwarStreamBuffer::new(Stream(socket.clone())));
    *c.borrow().state.lock().unwrap() = ConnectionState::Connected;
    client.tick();
    probe.during(|| client.event_handler.process_events());
    for line in include_str!("../fixtures/client_function_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let label = row["case"].as_str().unwrap();
        let before = history.borrow().entries().len();
        {
            let mut io = socket.lock().unwrap();
            assert!(io.input.is_empty());
            io.remote.clear();
            for pkt in row["frames"].as_array().unwrap() {
                let bytes = pkt.as_str().unwrap().as_bytes();
                io.input.extend((bytes.len() as u16).to_be_bytes());
                io.input.extend(bytes);
            }
        }
        client.tick();
        let mut events = Vec::new();
        while let Some((event, _)) = probe.during(|| client.event_handler.process_next_event()) {
            events.push(as_value(&event));
        }
        assert_eq!(
            json!(socket.lock().unwrap().remote),
            row["remote"],
            "{label}: decoded"
        );
        assert!(socket.lock().unwrap().input.is_empty(), "{label}");
        assert_eq!(json!(events), row["events"], "{label}: queued");
        let added: Vec<_> = history.borrow().entries()[before..]
            .iter()
            .map(|f| json!([f.text, f.player_id, f.soldier_id]))
            .collect();
        assert_eq!(json!(added), row["history"], "{label}: history");
        let f = functions.borrow();
        let mut ids = f.all_owner_ids();
        ids.sort_unstable();
        let records: Vec<_> = ids
            .into_iter()
            .map(|sid| {
                let points = f.get_function_points(sid).map(|pts| {
                    let bytes: Vec<_> = pts
                        .iter()
                        .flat_map(|(x, y)| x.to_le_bytes().into_iter().chain(y.to_le_bytes()))
                        .collect();
                    if let Some(ref want) = expected {
                        let end = compared + bytes.len();
                        if let Some(offset) = bytes
                            .iter()
                            .zip(&want[compared..end])
                            .position(|(a, b)| a != b)
                        {
                            panic!(
                                "{label} owner {sid} point {} byte {}",
                                offset / 16,
                                offset % 16
                            );
                        }
                        compared = end;
                    }
                    let hash = bytes.iter().fold(0xcbf29ce484222325u64, |h, &byte| {
                        (h ^ u64::from(byte)).wrapping_mul(0x100000001b3)
                    });
                    json!([pts.len(), format!("{hash:016x}")])
                });
                json!({
                    "id": sid, "text": f.get_function_text(sid),
                    "corrected": f.get_corrected_function_text(sid),
                    "points": points, "updated": f.get_function_update_tick(sid),
                    "active": f.get_function_active_tick(sid),
                })
            })
            .collect();
        assert_eq!(json!(records), row["records"], "{label}: stored");
        for sample in row["samples"].as_array().unwrap() {
            let t = sample["tick"].as_u64().unwrap() as u32;
            let mut visible = f.get_active_functions_on_tick(t);
            let mut revealing = f.get_active_functions_on_tick_no_fade(t);
            visible.sort_unstable();
            revealing.sort_unstable();
            assert_eq!(json!(visible), sample["visible"], "{label} {t}");
            assert_eq!(json!(revealing), sample["revealing"], "{label} {t}");
            assert_eq!(
                f.get_function_fade_on_tick(210, t).to_bits(),
                sample["fade_bits"],
                "{label} {t}"
            );
        }
    }
    if let Some(want) = expected {
        assert_eq!(compared, want.len());
        assert!(compared > 0);
    }
}

fn waits() -> impl Iterator<Item = Value> {
    include_str!("../fixtures/client_wait_truth.jsonl")
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
}

#[test]
fn wait_uses_the_current_connection_and_checks_its_players_before_each_frame() {
    use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
    let mut count = 0;
    for row in waits().filter(|r| r["states"].is_array()) {
        count += 1;
        let mut core = GraphwarGameClient::new(None, None);
        let handler = module::<GraphwarClientConnectionHandler<TcpStream>>(&core);
        let players = module::<GraphwarPlayerManager>(&core);
        let states = row["states"].as_array().unwrap();
        let apply = |state: &Value| {
            let (connected, id, entries): (u32, u32, Vec<(u32, u32)>) =
                serde_json::from_value(state.clone()).unwrap();
            handler.borrow_mut().connection_id = (connected == 1).then_some(id);
            players.borrow_mut().players = entries.into_iter().collect();
        };
        apply(&states[0]);
        let refs = (Rc::strong_count(&handler), Rc::strong_count(&players));
        let trace = RefCell::new(vec![]);
        let mut pos = 0;
        let check = || {
            assert!(handler.try_borrow_mut().is_ok());
            assert!(players.try_borrow_mut().is_ok());
            assert_eq!(Rc::strong_count(&handler), refs.0 + 1);
            assert_eq!(Rc::strong_count(&players), refs.1);
        };
        core.wait_for_players::<TcpStream>(
            |_| {
                check();
                trace.borrow_mut().push("process");
                pos += 1;
                apply(&states[pos]);
            },
            |duration| {
                check();
                assert_eq!(duration, Duration::from_millis(1));
                trace.borrow_mut().push("sleep");
            }
        );
        assert_eq!(pos + 1, states.len(), "{}", row["name"]);
        let expected = row["events"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .filter(|v| matches!(*v, "sleep" | "process"))
            .collect::<Vec<_>>();
        assert_eq!(trace.into_inner(), expected, "{}", row["name"]);
        assert_eq!(Rc::strong_count(&handler), refs.0);
        assert_eq!(Rc::strong_count(&players), refs.1);
    }
    assert_eq!(count, 12);
}

#[test]
fn linux_wait_runs_the_real_clock_stream_and_managers_until_level_setup() {
    use gw2_rebuild::graphwar_client_connection_handler::ConnectionState;
    use gw2_rebuild::graphwar_local_player_manager::GraphwarLocalPlayerManager;
    use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
    let mut count = 0;
    for row in waits().filter(|r| r["rounds"].is_array()) {
        count += 1;
        let socket = Arc::new(Mutex::new(Socket::default()));
        let mut core =
            GraphwarGameClient::with_transport::<Stream>(Some(ADDR.parse().unwrap()), None, None);
        let handler = module::<GraphwarClientConnectionHandler<Stream>>(&core);
        let clock = module::<GraphwarTickHandler>(&core);
        let players = module::<GraphwarPlayerManager>(&core);
        let local = module::<GraphwarLocalPlayerManager>(&core);
        // Begin at the completed worker. The thread itself is covered above.
        *handler.borrow().stream.lock().unwrap() =
            Some(GraphwarStreamBuffer::new(Stream(socket.clone())));
        *handler.borrow().state.lock().unwrap() = ConnectionState::Connected;
        let feed = |i| {
            for chunk in row["chunks"].as_array().unwrap() {
                if chunk[0] == i {
                    socket.lock().unwrap().input.extend(bytes(&chunk[1]));
                }
            }
            clock.borrow_mut().set_elapsed_time(
                Duration::from_nanos(row["start_ns"].as_u64().unwrap()) + Duration::from_millis(i),
            );
        };
        let expected = row["rounds"].as_array().unwrap();
        let mut i = 0;
        feed(i);
        core.wait_for_players::<Stream>(
            |client| {
                let frame = client.process();
                assert_eq!(frame.probes, frame.ticks + 1);
                assert_eq!(frame.pumps, frame.ticks);
            },
            |duration| {
                assert_eq!(duration, Duration::from_millis(1));
                let h = handler.borrow();
                assert_eq!(
                    json!([
                        clock.borrow().current_tick(),
                        u32::from(h.connection_id.is_some()),
                        h.connection_id.unwrap_or_default(),
                        players.borrow().players.len()
                    ]),
                    expected[i as usize],
                    "{} round {i}",
                    row["name"]
                );
                i += 1;
                feed(i);
            },
        );
        assert_eq!(i as usize, expected.len());
        assert_eq!(json!(local.borrow().player_ids), row["local"]);
        let io = socket.lock().unwrap();
        assert!(io.input.is_empty());
        let mut want: Vec<Vec<u8>> = row["writes"]
            .as_array()
            .unwrap()
            .iter()
            .map(bytes)
            .collect();
        // The handshake must be first. The two connected subscribers can swap.
        assert_eq!(want.len(), 3);
        if io.writes != want.concat() {
            want.swap(1, 2);
        }
        assert_eq!(io.writes, want.concat(), "{}", row["name"]);
    }
    assert_eq!(count, 5);
}

#[test]
fn handshake_id_survives_transport_teardown_in_the_original_slots() {
    use gw2_rebuild::graphwar_client_connection_handler::ConnectionState;
    use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
    use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
    let q = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut h = GraphwarEventHandler::new(q.clone());
    let addr = "[::1]:44982".parse().unwrap();
    let c = GraphwarClientConnectionHandler::<TcpStream>::new(
        &mut h,
        q.clone(),
        Default::default(),
        addr,
    );
    assert_eq!(c.borrow().addr, addr);
    assert_eq!(h.subscriber_count("connected_to_server_event"), 1);
    assert_eq!(Rc::weak_count(&c), 27);
    for line in include_str!("../fixtures/connection_option_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let value = row["value"].as_u64().unwrap() as u32;
        let input = match row["op"].as_str().unwrap() {
            "initial" => None,
            "state" => {
                *c.borrow().state.lock().unwrap() = ConnectionState::from_u8(value as u8).unwrap();
                None
            }
            "disconnect" => {
                c.borrow_mut().disconnect();
                None
            }
            "tick" => Some(GraphwarEvent::Tick(ge::TickEvent {
                current_tick: value,
            })),
            "ack" => Some(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent {
                connection_id: value,
            })),
            "forward" => Some(GraphwarEvent::TickRequest(ge::TickRequestEvent {})),
            op => panic!("unexpected {op}"),
        };
        if let Some(event) = input {
            q.borrow_mut().add_event(event);
            assert!(h.process_next_event().unwrap().1);
        }
        let guard = c.borrow();
        let events = q.borrow_mut().drain_entries();
        let tags: Vec<_> = events.iter().map(GraphwarEvent::wire_tag).collect();
        assert_eq!(json!(tags), row["out"], "{row}");
        assert_eq!(json!(guard.connection_id), row["connection"], "{row}");
        assert_eq!(u8::from(guard.latched), row["latch"], "{row}");
        assert_eq!(guard.get_connection_state().as_u8(), row["state"], "{row}");
        assert!(guard.stream.try_lock().unwrap().is_none());
        assert_eq!(Rc::weak_count(&c), 27);
    }
}

#[test]
fn disconnects_do_not_decide_the_local_player_wait() {
    use gw2_rebuild::graphwar_client_connection_handler::ConnectionState;
    use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;

    let rows = include_str!("../fixtures/client_wait_disconnect.jsonl").lines();
    let mut counts = [0, 0];
    for line in rows {
        let row: Value = serde_json::from_str(line).unwrap();
        let socket = Arc::new(Mutex::new(Socket::default()));
        let mut core =
            GraphwarGameClient::with_transport::<Stream>(Some(ADDR.parse().unwrap()), None, None);
        let handler = module::<GraphwarClientConnectionHandler<Stream>>(&core);
        let clock = module::<GraphwarTickHandler>(&core);
        let players = module::<GraphwarPlayerManager>(&core);
        let state = module::<GraphwarGameStateManager>(&core);
        if row["failure"] == true {
            *handler.borrow().state.lock().unwrap() = ConnectionState::Failed;
        } else {
            *handler.borrow().stream.lock().unwrap() =
                Some(GraphwarStreamBuffer::new(Stream(socket.clone())));
            *handler.borrow().state.lock().unwrap() = ConnectionState::Connected;
        }
        let feed = |i| {
            for chunk in row["chunks"].as_array().unwrap() {
                if chunk[0] == i {
                    let mut io = socket.lock().unwrap();
                    if chunk[1].is_null() {
                        assert!(io.input.is_empty());
                        io.eof = true;
                    } else {
                        io.input.extend(bytes(&chunk[1]));
                    }
                }
            }
            clock
                .borrow_mut()
                .set_elapsed_time(Duration::from_millis(i));
        };
        let submitted = row["submitted"].as_bool().unwrap();
        counts[submitted as usize] += 1;
        let bound = row["sleeps"].as_u64().unwrap();
        let mut samples = row["samples"].as_array().unwrap().iter().peekable();
        let mut expected = Value::Null;
        let mut i = 0;
        feed(i);
        core.wait_for_players::<Stream>(
            |client| {
                client.process();
            },
            |duration| {
                assert_eq!(duration, Duration::from_millis(1));
                i += 1;
                assert!(i <= bound, "wait exceeded {line}");
                if samples.peek().is_some_and(|sample| sample[0] == i) {
                    expected =
                        Value::Array(samples.next().unwrap().as_array().unwrap()[1..].to_vec());
                }
                let id = handler.borrow().connection_id;
                let actual = json!([
                    clock.borrow().current_tick(),
                    u32::from(id.is_some()),
                    id.unwrap_or_default(),
                    players.borrow().players.len(),
                    handler.borrow().get_connection_state() as u8,
                    state.borrow().game_state().as_u8(),
                    state.borrow().disconnection_reason,
                ]);
                assert_eq!(actual, expected, "{} sleep {i}", row["name"]);
                if !submitted && i == bound {
                    // Release the Rust loop only after the last observed sleep. The
                    // original was stopped at this point, with no level submission.
                    handler.borrow_mut().connection_id = Some(999);
                    players.borrow_mut().players.insert(999, 999);
                } else {
                    feed(i);
                }
            },
        );
        assert_eq!(i, bound, "{}", row["name"]);
        assert!(samples.next().is_none());
    }
    assert_eq!(counts, [5, 4]);
}

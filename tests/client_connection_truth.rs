//! 由 tools/client_connection_oracle.py 跑原版 Linux 客户端获得的套接字和事件时间线。
use std::cell::{OnceCell, RefCell};
use std::io::{self, Write};
use std::mem::{offset_of, size_of};
use std::net::{SocketAddr, TcpStream};
use std::rc::Rc;
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};

use gw2_rebuild::game::GraphwarGameStateManager;
use gw2_rebuild::graphwar_client_connection_handler::{
    ConnectThreadEnv, GraphwarClientConnectionHandler, Transport,
};
use gw2_rebuild::graphwar_event::GraphwarEvent;
use gw2_rebuild::graphwar_event_queue::QueuedEvent;
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_remote_event_handler::{
    graphwar_event_to_event, queued_event_to_graphwar_event,
};
use gw2_rebuild::graphwar_stream_buffer::{GraphwarStreamBuffer, PeekRead};
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use serde_json::{json, Value};

#[test]
#[cfg(all(target_os = "linux", target_pointer_width = "64"))]
fn linux_offsets_and_connect_capture() {
    type C = GraphwarClientConnectionHandler<TcpStream>;
    assert_eq!(size_of::<C>(), 112);
    assert_eq!(offset_of!(C, connected), 0);
    assert_eq!(offset_of!(C, connection_id), 4);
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

// Only linux_client_tcp_and_event_pump uses this type. Keep the worker parked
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
            Ok(Some(event)) => tags.push(graphwar_event_to_event(&event).wire_tag()),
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
    let mut client = GraphwarGameClient::with_transport::<Stream>(
        Some(ADDR.parse().unwrap()),
        None,
        || None,
        move |event| {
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
        },
    );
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
                        .add_event(QueuedEvent::TickRequest);
                }
                while let Some((event, _)) = client.event_handler.process_next_event() {
                    events.push(as_value(&queued_event_to_graphwar_event(&event).unwrap()));
                }
            }
            _ => panic!("{label}"),
        }
        let c = c.borrow();
        let gsm = gsm.borrow();
        assert_eq!(c.connected, row["connected"], "{label}");
        assert_eq!(c.connection_id, row["id"], "{label}");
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

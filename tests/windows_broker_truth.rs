//! windows_broker_oracle.py drives the supplied DLL at its TCP call boundaries.
#[path = "support/server_io.rs"]
mod server_io;

use gw2_rebuild::_scaffold::id_probe::IdProbe;
use gw2_rebuild::_scaffold::server_broker_request_connection::ServerBrokerRequestConnectionServer;
use gw2_rebuild::_scaffold::server_broker_room_request_handler::ServerBrokerRoomRequestHandler;
use gw2_rebuild::graphwar_event::GraphwarEvent;
use gw2_rebuild::graphwar_stream_buffer::GraphwarStreamBuffer;
use gw2_rebuild::server_broker_request_connection::ServerBrokerRequestConnectionClient;
use serde_json::{json, Value};
use server_io::Listener;
use std::collections::{BTreeMap, VecDeque};
use std::io::ErrorKind;
use std::net::Ipv6Addr;
use std::time::Instant;

fn rows(kind: &str) -> impl Iterator<Item = Value> + '_ {
    include_str!("../fixtures/windows_broker_requests.jsonl")
        .lines()
        .map(|s| serde_json::from_str::<Value>(s).unwrap())
        .filter(move |v| v["case"] == kind)
}

fn bytes(v: &Value) -> Vec<u8> {
    let text = v.as_str().unwrap();
    assert_eq!(text.len() % 2, 0);
    (0..text.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&text[i..i + 2], 16).unwrap())
        .collect()
}

fn kind(v: &Value) -> ErrorKind {
    match v.as_str().unwrap() {
        "ConnectionReset" => ErrorKind::ConnectionReset,
        "WouldBlock" => ErrorKind::WouldBlock,
        "EOF" => ErrorKind::UnexpectedEof,
        other => panic!("{other}"),
    }
}

fn schedule(v: &Value) -> VecDeque<Result<usize, ErrorKind>> {
    v.as_array()
        .unwrap()
        .iter()
        .map(|n| match n.as_u64() {
            Some(len) => Ok(len.try_into().unwrap()),
            None => Err(kind(n)),
        })
        .collect()
}

fn event(v: &Value) -> GraphwarEvent {
    GraphwarEvent::deserialize(v.as_str().unwrap().as_bytes()).unwrap()
}

fn encode(e: GraphwarEvent) -> String {
    String::from_utf8(e.serialize().unwrap()).unwrap()
}

#[test]
fn shared_send_entry_matches_original_bytes_on_short_writes_and_failures() {
    for row in rows("send") {
        let io = Listener::default();
        let addr = "[::1]:5001".parse().unwrap();
        let mut client = ServerBrokerRequestConnectionClient::new(io.stream(1), addr);
        let mut server = ServerBrokerRequestConnectionServer {
            peer_addr: addr,
            connected_at: Instant::now(),
            buffer: GraphwarStreamBuffer::new(io.stream(2)),
        };
        for fd in [1, 2] {
            io.0.borrow_mut()
                .writes
                .insert(fd, schedule(&row["writes"]));
        }
        let e = event(&row["event"]);
        for (fd, result) in [(1, client.send_event(&e)), (2, server.send_event(&e))] {
            let status = match result {
                Ok(()) => "Ok".to_owned(),
                Err(e) => format!("{:?}: {e}", e.kind()),
            };
            assert_eq!(status, row["status"]);
            let state = io.0.borrow();
            assert!(state.writes[&fd].is_empty());
            assert_eq!(
                state.output.get(&fd).cloned().unwrap_or_default(),
                bytes(&row["wire"])
            );
        }
    }
}

#[test]
fn client_drains_a_batch_but_server_returns_after_one_attempt() {
    for row in rows("read") {
        let io = Listener::default();
        let addr = "[::1]:5001".parse().unwrap();
        let mut client = ServerBrokerRequestConnectionClient::new(io.stream(1), addr);
        let mut server = ServerBrokerRequestConnectionServer {
            peer_addr: addr,
            connected_at: Instant::now(),
            buffer: GraphwarStreamBuffer::new(io.stream(2)),
        };
        for fd in [1, 2] {
            let mut s = io.0.borrow_mut();
            s.input.insert(fd, Some(bytes(&row["wire"]).into()));
            s.on_empty.insert(fd, kind(&row["end"]));
        }
        let batch = client
            .process()
            .map(|v| v.into_iter().map(encode).collect::<Vec<_>>());
        let (status, e) = match server.read_event() {
            None => ("closed", None),
            Some(None) => ("pending", None),
            Some(Some(e)) => ("event", Some(encode(e))),
        };
        assert_eq!(json!(batch), row["batch"]);
        assert_eq!(status, row["status"]);
        assert_eq!(json!(e), row["event"]);
        let s = io.0.borrow();
        assert_eq!(s.input[&1].as_ref().unwrap().len(), row["remaining"]);
        assert_eq!(s.input[&2].as_ref().unwrap().len(), row["single_remaining"]);
    }
}

#[test]
fn original_request_list_updates_system_counts_one_event_per_client_per_pass() {
    let _ids = IdProbe::install(1);
    let io = Listener::default();
    let mut handler = ServerBrokerRoomRequestHandler::from_listener(io.clone(), 42970);
    for (step, row) in rows("requests").enumerate() {
        let args = &row["args"];
        {
            let mut s = io.0.borrow_mut();
            s.output.clear();
            for (fd, v) in args["feed"].as_object().into_iter().flatten() {
                s.input
                    .get_mut(&fd.parse().unwrap())
                    .unwrap()
                    .as_mut()
                    .unwrap()
                    .extend(bytes(v));
            }
            for (fd, v) in args["writes"].as_object().into_iter().flatten() {
                s.writes.insert(fd.parse().unwrap(), schedule(v));
            }
            for (fd, v) in args["end"].as_object().into_iter().flatten() {
                s.on_empty.insert(fd.parse().unwrap(), kind(v));
            }
        }
        match row["op"].as_str().unwrap() {
            "accept" => {
                let fds: Vec<u32> = serde_json::from_value(args["handles"].clone()).unwrap();
                io.0.borrow_mut()
                    .accept
                    .extend(fds.into_iter().map(|fd| (fd, Ipv6Addr::LOCALHOST.into())));
                assert_eq!(json!(handler.accept_connections()), row["accepted"]);
            }
            "process" => {
                if let Some(secs) = args["advance"].as_u64() {
                    for c in handler.connections.values_mut() {
                        c.connected_at -= std::time::Duration::from_secs(secs);
                    }
                }
                handler.process();
            }
            "broadcast" => handler.send_event(&event(&args["event"])),
            "unicast" => handler.send_event_to_connection(
                serde_json::from_value(args["id"].clone()).unwrap(),
                &event(&args["event"]),
            ),
            other => panic!("{other}"),
        }
        let active: BTreeMap<_, _> = handler
            .connections
            .iter()
            .map(|(&id, c)| {
                let fd = c.buffer.stream.fd;
                assert_eq!(c.peer_addr.port(), 1000 + fd as u16);
                (id, fd)
            })
            .collect();
        let versions: BTreeMap<_, _> = handler
            .versions
            .iter()
            .map(|(&id, v)| (id, [&v.version, &v.system]))
            .collect();
        assert_eq!(json!(active), row["active"], "step {step}");
        assert_eq!(json!(versions), row["versions"], "step {step}");
        assert_eq!(
            json!(handler.get_clients_systems()),
            row["systems"],
            "step {step}"
        );
        let s = io.0.borrow();
        let expected: BTreeMap<u32, _> = row["writes"]
            .as_object()
            .unwrap()
            .iter()
            .map(|(fd, v)| (fd.parse().unwrap(), bytes(v)))
            .collect();
        assert_eq!(s.output, expected, "step {step}");
        assert!(s.writes.values().all(VecDeque::is_empty));
        let unread: BTreeMap<_, _> = s
            .input
            .iter()
            .filter_map(|(&fd, b)| {
                let len = b.as_ref()?.len();
                (len != 0).then_some((fd, len))
            })
            .collect();
        assert_eq!(json!(unread), row["unread"], "step {step}");
    }
    assert!(handler.connections.is_empty());
    assert!(handler.versions.is_empty());
}

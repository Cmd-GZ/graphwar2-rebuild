//! windows_broker_oracle.py drives the supplied DLL at its TCP call boundaries.
#[path = "support/server_io.rs"]
mod server_io;

use gw2_rebuild::_scaffold::id_probe::IdProbe;
use gw2_rebuild::_scaffold::server_broker_provider_connection::ServerBrokerProviderConnectionClient;
use gw2_rebuild::_scaffold::server_broker_request_connection::ServerBrokerRequestConnectionServer;
use gw2_rebuild::_scaffold::server_broker_room_provider_handler::ServerBrokerRoomProviderHandler;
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
        let mut provider = ServerBrokerProviderConnectionClient::new(io.stream(3), addr);
        for fd in [1, 2, 3] {
            io.0.borrow_mut()
                .writes
                .insert(fd, schedule(&row["writes"]));
        }
        let e = event(&row["event"]);
        for (fd, result) in [
            (1, client.send_event(&e)),
            (2, server.send_event(&e)),
            (3, provider.send_event(&e)),
        ] {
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

fn provider_rows() -> impl Iterator<Item = Value> {
    include_str!("../fixtures/windows_broker_providers.jsonl")
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
}

#[test]
fn providers_expire_after_sixty_seconds_and_drop_only_their_own_rooms() {
    use std::time::Duration;
    let io = Listener::default();
    let mut directory = ServerBrokerRoomProviderHandler::from_listener(io.clone(), 42971);
    let ids = IdProbe::install(1);
    let origin = Instant::now();
    for (step, row) in provider_rows().enumerate() {
        let now = origin + Duration::from_nanos(row["ns"].as_u64().unwrap());
        let mut delta = Vec::new();
        if let Some(peers) = row["accept"].as_object() {
            for (fd, ip) in peers {
                io.0.borrow_mut()
                    .accept
                    .push_back((fd.parse().unwrap(), ip.as_str().unwrap().parse().unwrap()));
            }
            let next = ids.cursor();
            directory.accept_connections();
            // The fixture owns the monotonic origin. Change only newly accepted timestamps.
            for key in next..ids.cursor() {
                directory.connections.get_mut(&key).unwrap().last_heartbeat = now;
            }
        } else {
            {
                let mut s = io.0.borrow_mut();
                for (fd, v) in row["feed"].as_object().unwrap() {
                    s.input
                        .get_mut(&fd.parse().unwrap())
                        .unwrap()
                        .as_mut()
                        .unwrap()
                        .extend(bytes(v));
                }
                for (fd, v) in row["end"].as_object().unwrap() {
                    s.on_empty.insert(fd.parse().unwrap(), kind(v));
                }
            }
            delta = directory
                .process_with_clock(|| now)
                .into_iter()
                .map(encode)
                .collect();
        }
        // Hash seeds vary. Compare multiplicities without imposing the PE's bucket order.
        let mut expected: Vec<String> = serde_json::from_value(row["delta"].clone()).unwrap();
        delta.sort_unstable();
        expected.sort_unstable();
        assert_eq!(delta, expected, "step {step}");
        let mut links = BTreeMap::new();
        let mut stored = Vec::new();
        let full = directory.get_full_info_events();
        for (&id, c) in &directory.connections {
            let ns = c.last_heartbeat.duration_since(origin).as_nanos() as u64;
            links.insert(id, (c.buffer.stream.fd, c.peer_addr.to_string(), ns));
            for (addr, e) in &c.rooms {
                assert_eq!(full.iter().filter(|&&x| std::ptr::eq(x, e)).count(), 1);
                stored.push((id, addr.to_string(), encode(e.clone())));
            }
        }
        assert_eq!(stored.len(), full.len());
        assert_eq!(json!(links), row["connections"], "step {step}");
        let mut expected: Vec<(u32, String, String)> =
            serde_json::from_value(row["full"].clone()).unwrap();
        expected.sort_unstable();
        stored.sort_unstable();
        assert_eq!(stored, expected, "step {step}");
        let s = io.0.borrow();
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
    assert_eq!(ids.cursor(), 9);
    assert!(directory.connections.is_empty());
}

#[test]
fn updates_from_one_provider_keep_wire_order_through_the_directory() {
    use gw2_rebuild::graphwar_server_broker_handler::GraphwarServerBrokerHandler;
    let _ids = IdProbe::install(1);
    let io = Listener::default();
    let mut providers = ServerBrokerRoomProviderHandler::from_listener(io.clone(), 42971);
    let mut requests = ServerBrokerRoomRequestHandler::from_listener(io.clone(), 42970);
    let addr = "[::1]:42971".parse().unwrap();
    let mut provider = ServerBrokerProviderConnectionClient::new(io.stream(80), addr);
    io.0.borrow_mut()
        .accept
        .push_back((81, "::ffff:192.0.2.1".parse().unwrap()));
    providers.accept_connections();
    io.0.borrow_mut()
        .accept
        .push_back((82, Ipv6Addr::LOCALHOST.into()));
    assert_eq!(requests.accept_connections(), [2]);
    let mut viewer =
        ServerBrokerRequestConnectionClient::new(io.stream(83), "[::1]:42970".parse().unwrap());
    let mut lobby = GraphwarServerBrokerHandler::new();

    // The first three events come from one provider in the Windows trace.
    let row = provider_rows()
        .find(|r| r["ns"] == 1_000_000_000_u64)
        .unwrap();
    let raw = bytes(&row["feed"]["70"]);
    let mut stream = GraphwarStreamBuffer::new(raw.as_slice());
    while !stream.stream.is_empty() {
        provider
            .send_event(&stream.read_event().unwrap().unwrap())
            .unwrap();
    }
    fn transfer(io: &Listener, from: u32, to: u32) {
        let mut s = io.0.borrow_mut();
        let output = s.output.remove(&from).unwrap();
        s.input.insert(to, Some(output.into()));
    }
    transfer(&io, 80, 81);
    let batch = providers.process();
    assert_eq!(batch.len(), 3);
    assert_eq!(providers.get_full_info_events().len(), 2);
    for e in &batch {
        requests.send_event(e);
    }
    transfer(&io, 82, 83);
    let visible: Vec<_> = viewer
        .process()
        .unwrap()
        .into_iter()
        .map(|e| {
            lobby.apply_event(&encode(e)).unwrap();
            lobby.len()
        })
        .collect();
    assert_eq!(visible, [1, 2, 1]);
    assert_eq!(
        lobby
            .get_game_info(&"192.0.2.1:2222".parse().unwrap())
            .unwrap()
            .room_name,
        "B"
    );
    io.0.borrow_mut().input.insert(81, None);
    for e in providers.process() {
        requests.send_event(&e);
    }
    transfer(&io, 82, 83);
    for e in viewer.process().unwrap() {
        lobby.apply_event(&encode(e)).unwrap();
    }
    assert!(lobby.is_empty());
}

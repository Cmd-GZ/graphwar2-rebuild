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
            stream: io.stream(2),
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
            stream: io.stream(2),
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
                let fd = c.stream.fd;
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
            links.insert(id, (c.stream.fd, c.peer_addr.to_string(), ns));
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
    let mut stream = raw.as_slice();
    while !stream.is_empty() {
        provider
            .send_event(&GraphwarStreamBuffer::read_event(&mut stream).unwrap().unwrap())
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

#[test]
fn live_publications_reach_the_expected_room_and_leave_heartbeats_local() {
    use gw2_rebuild::graphwar_server_broker_handler::GraphwarServerBrokerHandler;
    use std::time::Duration;

    fn framed(body: &str) -> impl Iterator<Item = u8> + '_ {
        u16::try_from(body.len()).unwrap().to_be_bytes().into_iter().chain(body.bytes())
    }

    let mut count = 0;
    for line in include_str!("../fixtures/server_live_publication.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let _ids = IdProbe::install(1);
        let io = Listener::default();
        let mut providers = ServerBrokerRoomProviderHandler::from_listener(io.clone(), 42971);
        let mut requests = ServerBrokerRoomRequestHandler::from_listener(io.clone(), 42970);
        io.0.borrow_mut().accept.push_back((81, "::ffff:192.0.2.1".parse().unwrap()));
        providers.accept_connections();
        io.0.borrow_mut().accept.push_back((82, Ipv6Addr::LOCALHOST.into()));
        assert_eq!(requests.accept_connections(), [2]);
        let mut viewer =
            ServerBrokerRequestConnectionClient::new(io.stream(83), "[::1]:42970".parse().unwrap());
        let mut lobby = GraphwarServerBrokerHandler::new();
        let epoch = Instant::now();
        for frame in row["frames"].as_array().unwrap() {
            let now = epoch + Duration::from_nanos(16_666_666 * frame["tick"].as_u64().unwrap());
            let mut original = VecDeque::new();
            let mut broadcast = Vec::new();
            for body in frame["wire"].as_array().unwrap() {
                let msg = body.as_str().unwrap();
                original.extend(framed(msg));
                if !msg.starts_with("{\"GameHeartbeat\"") {
                    broadcast.extend(framed(&msg.replace("[::1]:", "192.0.2.1:")));
                }
            }
            let pending = io.0.borrow_mut().input.insert(81, Some(original));
            assert!(pending.flatten().is_none_or(|bytes| bytes.is_empty()));
            for event in providers.process_with_clock(|| now) {
                requests.send_event(&event);
            }
            let sent = io.0.borrow_mut().output.remove(&82).unwrap_or_default();
            assert_eq!(sent, broadcast);
            let pending = io.0.borrow_mut().input.insert(83, Some(sent.into()));
            assert!(pending.flatten().is_none_or(|bytes| bytes.is_empty()));
            for event in viewer.process().unwrap() {
                lobby.apply_event(&encode(event)).unwrap();
            }
            let mut labels = serde_json::Map::new();
            for (address, info) in lobby.get_all_games() {
                assert_eq!(address, &info.address);
                let label = json!(format!("  {}  ", info.current_player_count));
                assert!(labels.insert(info.room_name.clone(), label).is_none());
            }
            assert_eq!(Value::Object(labels), frame["labels"]);
            count += 1;
        }
    }
    assert_eq!(count, 16 * 9 + 4 * 9);
}

#[test]
fn room_provider_matches_original_commands_writes_and_failure_state() {
    use gw2_rebuild::_scaffold::room_server_room_provider::RoomServerRoomProvider;
    use gw2_rebuild::graphwar_game_server::{
        RxTxData, SERVER_NAME_PREFIX, SERVER_RESET_MODES_CMD, SERVER_STOP_CMD,
    };
    use std::{cell::Cell, sync::mpsc, time::Duration};

    let io = Listener::default();
    let broker = "[::1]:42971".parse().unwrap();
    let mut provider = None;
    let mut epoch = Instant::now();
    let mut receivers: Vec<(String, mpsc::Receiver<RxTxData>)> = Vec::new();
    for (index, line) in include_str!("../fixtures/room_provider_truth.jsonl")
        .lines()
        .enumerate()
    {
        let row: Value = serde_json::from_str(line).unwrap();
        if let Some(make) = row.get("make") {
            receivers.clear();
            let fail = make["fail"].as_bool().unwrap();
            let result = RoomServerRoomProvider::connect_with(
                serde_json::from_value(make["limit"].clone()).unwrap(),
                serde_json::from_value(make["empty"].clone()).unwrap(),
                broker,
                |addr| {
                    assert_eq!(*addr, broker);
                    if fail {
                        Err(ErrorKind::ConnectionReset.into())
                    } else {
                        Ok(io.stream(75))
                    }
                },
                serde_json::from_value(make["ip"].clone()).unwrap(),
                make["base"].as_str().unwrap().to_owned(),
                serde_json::from_value(make["first"].clone()).unwrap(),
            );
            if fail {
                assert_eq!(result.err().unwrap().kind(), ErrorKind::ConnectionReset);
                provider = None;
            } else {
                let p = result.unwrap();
                assert!(p.rooms.is_empty());
                assert_eq!(p.connection.peer_addr, broker);
                epoch = p.last_heartbeat;
                provider = Some(p);
            }
            continue;
        }

        let p = provider.as_mut().unwrap();
        for update in row["updates"].as_array().unwrap() {
            let room = &p.rooms[update[0].as_u64().unwrap() as usize];
            *room.room_info.lock().unwrap() = serde_json::from_value(update[2].clone()).unwrap();
            *room.room_info_updated.lock().unwrap() = update[1].as_bool().unwrap();
        }
        let before: Vec<_> = p.rooms.iter().map(|r| r.get_game_info(true)).collect();
        let start = epoch + Duration::from_nanos(row["ns"].as_u64().unwrap());
        let step = Duration::from_nanos(row["clock_step"].as_u64().unwrap_or_default());
        let reads = Cell::new(0);
        let previous_heartbeat = p.last_heartbeat;
        io.0.borrow_mut()
            .writes
            .insert(75, schedule(&row["writes"]));
        let mut started = VecDeque::new();
        let result = p.process_with(
            || {
                let n = reads.get();
                reads.set(n + 1);
                start + step * n
            },
            |room| {
                assert!(room.name.is_empty());
                // Use the real start, name, reset and stop channels, with no listening socket.
                let (tx, rx) = mpsc::channel();
                room.start_on(move |ch| tx.send(ch).unwrap());
                let ch = rx.recv().unwrap();
                assert!(ch.check_single_connection);
                started.push_back((ch.requested_port, ch.inbound));
            },
        );
        let status = match result {
            Ok(()) => "Ok".to_owned(),
            Err(e) => format!("{:?}: {e}", e.kind()),
        };
        assert_eq!(status, row["status"], "step {index}");
        let sent = io.0.borrow_mut().output.remove(&75).unwrap_or_default();
        assert_eq!(sent, bytes(&row["wire"]), "step {index}");
        assert!(io.0.borrow().writes[&75].is_empty());
        let heartbeat = (p.last_heartbeat - epoch).as_nanos();
        assert_eq!(json!(heartbeat), row["heartbeat"], "step {index}");
        let elapsed = row["elapsed_calls"].as_u64().unwrap() as u32;
        assert_eq!(
            reads.get(),
            elapsed + u32::from(previous_heartbeat != p.last_heartbeat)
        );

        for action in row["actions"].as_array().unwrap() {
            let arg = &action[1];
            match action[0].as_str().unwrap() {
                "start" => {
                    let (port, rx) = started.pop_front().unwrap();
                    assert_eq!(json!(port), *arg);
                    receivers.push((String::new(), rx));
                }
                "set_name" => {
                    let (name, rx) = receivers.last_mut().unwrap();
                    *name = arg.as_str().unwrap().to_owned();
                    assert_eq!(
                        rx.try_recv().unwrap().0,
                        format!("{SERVER_NAME_PREFIX}{name}")
                    );
                }
                "reset_modes" => {
                    let (_, rx) = receivers.iter().find(|(n, _)| n == arg).unwrap();
                    assert_eq!(rx.try_recv().unwrap().0, SERVER_RESET_MODES_CMD);
                }
                "stop" => {
                    let (name, rx) = receivers.pop().unwrap();
                    assert_eq!(name, *arg);
                    assert_eq!(rx.try_recv().unwrap().0, SERVER_STOP_CMD);
                    assert!(matches!(
                        rx.try_recv(),
                        Err(mpsc::TryRecvError::Disconnected)
                    ));
                }
                other => panic!("unexpected command {other}"),
            }
        }
        assert!(started.is_empty());
        assert_eq!(receivers.len(), p.rooms.len());
        let rooms: Vec<_> = p
            .rooms
            .iter()
            .zip(&receivers)
            .map(|(r, (name, rx))| {
                assert_eq!(r.name, *name);
                assert!(matches!(rx.try_recv(), Err(mpsc::TryRecvError::Empty)));
                json!([r.name, r.requested_port, r.is_game_info_updated()])
            })
            .collect();
        assert_eq!(json!(rooms), row["rooms"], "step {index}");
        for (room, info) in p.rooms.iter().zip(before) {
            assert_eq!(
                room.get_game_info(true),
                info,
                "advertisement changed shared snapshot"
            );
        }
    }
}

#[test]
fn provider_drop_stops_rooms_in_vector_order_before_closing_the_directory() {
    use gw2_rebuild::_scaffold::room_server_room_provider::RoomServerRoomProvider;
    use gw2_rebuild::graphwar_game_server::{GraphwarGameServer, SERVER_STOP_CMD};
    use std::{sync::mpsc, time::Duration};

    #[derive(Debug, PartialEq)]
    enum Step {
        Stopped(usize, String),
        Closed,
    }

    struct Directory(mpsc::Sender<Step>);
    impl Drop for Directory {
        fn drop(&mut self) {
            self.0.send(Step::Closed).unwrap();
        }
    }

    for count in [0, 1, 3] {
        let (tx, rx) = mpsc::channel();
        let mut rooms = Vec::new();
        for i in 0..count {
            let mut room = GraphwarGameServer::new(None, true);
            let report = tx.clone();
            room.start_on(move |channels| {
                if let Ok(command) = channels.inbound.recv_timeout(Duration::from_secs(5)) {
                    report.send(Step::Stopped(i, command.0)).unwrap();
                }
            });
            rooms.push(room);
        }
        // A room with no worker must not interrupt teardown of its neighbors.
        if count == 3 {
            rooms.insert(1, GraphwarGameServer::new(None, true));
        }
        let provider = RoomServerRoomProvider {
            rooms,
            base_name: String::new(),
            last_heartbeat: Instant::now(),
            connection: ServerBrokerProviderConnectionClient {
                peer_addr: "[::1]:42971".parse().unwrap(),
                stream: Directory(tx),
            },
            first_port: None,
            max_rooms: 4,
            target_empty: 1,
            advertised_ip: None,
        };
        drop(provider);
        let mut expected: Vec<_> = (0..count)
            .map(|i| Step::Stopped(i, SERVER_STOP_CMD.to_owned()))
            .collect();
        expected.push(Step::Closed);
        assert_eq!(rx.try_iter().collect::<Vec<_>>(), expected);
    }
}

#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
#[test]
fn room_provider_has_the_pinned_pe_field_offsets() {
    use gw2_rebuild::_scaffold::room_server_room_provider::RoomServerRoomProvider as P;
    use std::mem::{offset_of, size_of};
    assert_eq!(size_of::<P>(), 136);
    assert_eq!(offset_of!(P, rooms), 0);
    assert_eq!(offset_of!(P, base_name), 24);
    assert_eq!(offset_of!(P, last_heartbeat), 48);
    assert_eq!(offset_of!(P, connection), 64);
    assert_eq!(offset_of!(P, first_port), 104);
    assert_eq!(offset_of!(P, max_rooms), 108);
    assert_eq!(offset_of!(P, target_empty), 112);
    assert_eq!(offset_of!(P, advertised_ip), 116);
}

#[path = "support/loopback_http.rs"]
mod loopback_http;

fn status_rows(kind: &str) -> impl Iterator<Item = Value> + '_ {
    include_str!("../fixtures/windows_broker_status.jsonl")
        .lines()
        .map(|line| serde_json::from_str::<Value>(line).unwrap())
        .filter(move |row| row["kind"] == kind)
}

#[test]
fn status_listener_does_not_fall_back_when_binding_fails() {
    use gw2_rebuild::_scaffold::server_broker_http_handler::ServerBrokerHttpHandler;
    use std::net::{Ipv4Addr, TcpListener};

    #[cfg(all(target_os = "windows", target_arch = "x86_64"))]
    assert_eq!(std::mem::size_of::<ServerBrokerHttpHandler>(), 48);
    for row in status_rows("new") {
        assert_eq!(
            row["addresses"],
            json!([format!("0.0.0.0:{}", row["port"])])
        );
        if row["unwrap"] == true {
            // Occupy the same wildcard address as the handler. Windows can
            // accept a wildcard bind after a loopback-only bind to this port.
            let taken = TcpListener::bind((Ipv4Addr::UNSPECIFIED, 0)).unwrap();
            let port = taken.local_addr().unwrap().port();
            assert!(std::panic::catch_unwind(|| ServerBrokerHttpHandler::new(port)).is_err());
        }
    }
}

// The two summary lines and every terminator are significant. The original
// map and std's map in this process use independent hash seeds.
fn status_text(text: &str) -> String {
    let mut lines: Vec<_> = text.split_inclusive('\n').collect();
    if lines.len() > 2 {
        lines[2..].sort_unstable();
    }
    lines.concat()
}

#[test]
fn status_reports_connections_before_versions_and_drains_requests_until_read_error() {
    use gw2_rebuild::_scaffold::server_broker_http_handler::ServerBrokerHttpHandler;
    use gw2_rebuild::graphwar_event::VersionInfoEvent;
    use tiny_http::{Server, TestRequest};

    let _ids = IdProbe::install(1);
    let io = Listener::default();
    let mut providers = ServerBrokerRoomProviderHandler::from_listener(io.clone(), 42971);
    let mut requests = ServerBrokerRoomRequestHandler::from_listener(io.clone(), 42970);
    let status = ServerBrokerHttpHandler {
        server: Server::http("127.0.0.1:0").unwrap(),
    };
    let port = status.server.server_addr().to_ip().unwrap().port();
    let mut fd = 80;
    let mut clients = Vec::new();
    let mut pending = VecDeque::new();
    for row in status_rows("process") {
        for role in ["providers", "clients"] {
            for _ in 0..row[role].as_u64().unwrap() {
                io.0.borrow_mut()
                    .accept
                    .push_back((fd, Ipv6Addr::LOCALHOST.into()));
                fd += 1;
            }
            if role == "providers" {
                providers.accept_connections();
            } else {
                clients.extend(requests.accept_connections());
            }
        }
        for (index, system) in row["reports"].as_object().unwrap() {
            let id = clients[index.parse::<usize>().unwrap()];
            let fd = requests.connections[&id].stream.fd;
            let bytes = GraphwarEvent::VersionInfo(VersionInfoEvent {
                version: "2.0.60".into(),
                system: system.as_str().unwrap().to_owned(),
            })
            .serialize()
            .unwrap();
            let mut input = io.0.borrow_mut();
            let queue = input.input.get_mut(&fd).unwrap().as_mut().unwrap();
            queue.extend((bytes.len() as u16).to_be_bytes());
            queue.extend(bytes);
        }
        requests.process();
        pending.extend(row["paths"].as_array().unwrap().iter().cloned());
        let mut polls = 0;
        let mut answers = Vec::new();
        ServerBrokerHttpHandler::process_with(
            &providers,
            &requests,
            || {
                polls += 1;
                match pending.pop_front() {
                    None => Ok(None),
                    Some(Value::Null) => Err(ErrorKind::ConnectionReset.into()),
                    Some(path) => Ok(Some(
                        TestRequest::new().with_path(path.as_str().unwrap()).into(),
                    )),
                }
            },
            |req, body| {
                answers.push((req.url().to_owned(), body));
                if row["send_error"] == answers.len() {
                    Err(ErrorKind::ConnectionReset.into())
                } else {
                    Ok(())
                }
            },
        );
        assert_eq!(row["polls"], polls);
        assert_eq!(row["queued"], pending.len());
        assert_eq!(
            row["groups"],
            answers.iter().filter(|(_, b)| b.is_some()).count()
        );
        let expected = row["responses"].as_array().unwrap();
        assert_eq!(answers.len(), expected.len());
        for ((path, body), reference) in answers.iter().zip(expected) {
            assert_eq!(*path, reference[0]);
            let text = status_text(reference[3].as_str().unwrap());
            assert_eq!(body.is_some(), reference[1] == 200);
            assert_eq!(status_text(body.as_deref().unwrap_or("")), text);
            // Run the production HTTP layer too, without simulated socket failures.
            let real =
                loopback_http::exchange(port, path, || status.process(&providers, &requests));
            assert_eq!(real[0], reference[1]);
            assert_eq!(real[1], reference[2]);
            assert_eq!(status_text(real[2].as_str().unwrap()), text);
        }
    }
}

//! Native channel halves and captured Linux/Android lifecycle results.
//! The worker comparison only substitutes the OS bind and clock boundaries.
#[path = "support/server_io.rs"]
mod server_io;

use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_client_connection_handler::GraphwarClientConnectionHandler;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::_scaffold::server_clock::{game_server_thread_with, ServerThreadConfig};
use gw2_rebuild::graphwar_game_server::{
    GraphwarGameServer as Server, RxTxData, ServerThreadChannels,
};
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use serde_json::{json, Value};
use std::{
    io,
    mem::{offset_of, size_of},
    net::{TcpListener, TcpStream},
    sync::{mpsc, Arc},
    time::Duration,
};

fn rows(case: &str) -> impl Iterator<Item = Value> + '_ {
    include_str!("../fixtures/server_lifetime_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str::<Value>(line).unwrap())
        .filter(move |row| row["case"] == case)
}

fn compare(server: &Server, expected: &Value) {
    let tags = [
        server.to_server.is_some(),
        server.from_server.is_some(),
        server.port_rx.is_some(),
    ]
    .map(|present| if present { 1 } else { 3 });
    assert_eq!(json!(tags), expected["channels"]);
    assert_eq!(
        json!([
            Arc::strong_count(&server.room_info),
            Arc::strong_count(&server.room_info_updated)
        ]),
        expected["refs"]
    );
    assert_eq!(*server.room_info_updated.lock().unwrap(), expected["dirty"]);
    assert_eq!(json!(*server.room_info.lock().unwrap()), expected["info"]);
    assert_eq!(server.thread.is_some(), expected["thread"]);
    assert_eq!(json!(server.requested_port), expected["requested"]);
    assert_eq!(json!(server.cached_port), expected["cached"]);
    assert_eq!(server.check_single_connection, expected["flag"]);
}

#[test]
#[cfg(target_pointer_width = "64")]
fn server_and_capture_offsets() {
    assert_eq!(size_of::<Server>(), 128);
    assert_eq!(size_of::<Option<Server>>(), 128);
    assert_eq!(offset_of!(Server, to_server), 0);
    assert_eq!(offset_of!(Server, from_server), 0x10);
    assert_eq!(offset_of!(Server, port_rx), 0x20);
    assert_eq!(offset_of!(Server, name), 0x30);
    assert_eq!(offset_of!(Server, room_info), 0x48);
    assert_eq!(offset_of!(Server, room_info_updated), 0x50);
    assert_eq!(offset_of!(Server, thread), 0x58);
    assert_eq!(offset_of!(Server, requested_port), 0x70);
    assert_eq!(offset_of!(Server, cached_port), 0x74);
    assert_eq!(offset_of!(Server, check_single_connection), 0x78);
    assert_eq!(size_of::<RxTxData>(), 24);
    assert_eq!(size_of::<ServerThreadChannels>(), 72);
    assert_eq!(offset_of!(ServerThreadChannels, port_tx), 0);
    assert_eq!(offset_of!(ServerThreadChannels, inbound), 16);
    assert_eq!(offset_of!(ServerThreadChannels, outbound), 32);
    assert_eq!(offset_of!(ServerThreadChannels, room_info), 48);
    assert_eq!(offset_of!(ServerThreadChannels, room_state), 56);
    assert_eq!(offset_of!(ServerThreadChannels, requested_port), 64);
    assert_eq!(
        offset_of!(ServerThreadChannels, check_single_connection),
        68
    );
}

fn enter_room(client: &mut GraphwarGameClient) {
    let handler = client.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
    let players = client.get_module::<GraphwarPlayerManager>();
    handler.borrow_mut().connection_id = Some(17);
    assert_eq!(players.borrow_mut().players.insert(21, 17), None);
}

#[test]
fn room_summaries_before_start() {
    use gw2_rebuild::graphwar_game_state_manager::GraphwarGameState;
    use gw2_rebuild::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6;
    use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use gw2_rebuild::graphwar_turn_manager::TurnMode;

    let mut initial = rows("constructor").next().unwrap()["initial"].take();
    for (port, single) in [
        (Some(4242), true),
        (Some(0), false),
        (None, false),
        (Some(u16::MAX), true),
    ] {
        let server = Server::new(port, single);
        initial["requested"] = json!(port);
        initial["flag"] = json!(single);
        compare(&server, &initial);
    }

    let mut lan = GraphwarLanBroadcasterV6::new(5337);
    assert!(lan.room_info().is_none());
    lan.set_room_info(
        "room".into(),
        GraphwarGameState::Setup,
        2,
        35245,
        AxisMode::OnlyMain,
        FunctionMode::NormalFunction,
        TurnMode::SimultaneousTurns,
        TimeMode::Timer2m,
        true,
    );
    assert!(!lan.is_live());
    assert_eq!(
        json!(lan.room_info().unwrap()),
        json!({
            "room_name": "room", "game_state": "Setup", "current_player_count": 2,
            "address": "[::1]:35245", "axis_mode": "OnlyMain",
            "function_mode": "NormalFunction", "turn_mode": "SimultaneousTurns",
            "time_mode": "Timer2m", "locked": true
        })
    );
}

#[test]
fn backend_guards_and_unstarted_server() {
    let row = rows("constructor").next().unwrap();
    let mut backend = GraphwarBackend::default();
    backend.client = Some(GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None));
    backend.setup_level("no server", |_| unreachable!());
    backend.stop_server();
    let server = Server::new(Some(4242), true);
    compare(&server, &row["initial"]);
    backend.server = Some(server);
    let mut calls = 0;
    backend.setup_level("no sender", |core| {
        calls += 1;
        enter_room(core);
    });
    assert_eq!(calls, row["steps"].as_array().unwrap().len());
    backend.stop_server();
    assert!(backend.server.is_none());
}

#[test]
fn actual_threads_match_port_cache_commands_and_stop() {
    for row in rows("run") {
        let mut backend = GraphwarBackend::default();
        let mut server = Server::new(
            serde_json::from_value(row["before"]["requested"].clone()).unwrap(),
            false,
        );
        let (tx, rx) = mpsc::channel();
        // Ensure the two reports have been buffered before the receiver is taken.
        let (ready, wait) = mpsc::channel();
        let report = row["report"].clone();
        server.start_on(move |channels| {
            let ServerThreadChannels {
                port_tx, inbound, ..
            } = channels;
            if !report.is_null() {
                let result = if let Some(n) = report.as_u64() {
                    Ok(n as u16)
                } else {
                    Err(report.as_str().unwrap().to_owned())
                };
                port_tx.send(result).unwrap();
                port_tx.send(Ok(1337)).unwrap();
            }
            drop(port_tx);
            ready.send(()).unwrap();
            for RxTxData(command) in inbound {
                let done = command == "stop";
                tx.send(command).unwrap();
                if done {
                    break;
                }
            }
        });
        wait.recv_timeout(Duration::from_secs(3)).unwrap();
        compare(&server, &row["before"]);
        assert_eq!(
            server.thread.as_ref().unwrap().thread().name().unwrap(),
            row["steps"][0][1]
        );
        backend.server = Some(server);
        backend.setup_level("no client", |_| unreachable!());
        backend.client = Some(GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None));
        let mut calls = 0;
        for cmd in ["level_1", "raw_中文", ""] {
            backend
                .client
                .as_ref()
                .unwrap()
                .get_module::<GraphwarPlayerManager>()
                .borrow_mut()
                .players
                .clear();
            backend.setup_level(cmd, |core| {
                calls += 1;
                enter_room(core);
            });
        }
        assert_eq!(
            calls,
            row["steps"]
                .as_array()
                .unwrap()
                .iter()
                .filter(|s| **s == "wait")
                .count()
        );
        let b = &mut backend;
        let s = b.server.as_mut().unwrap();
        assert_eq!(
            json!([s.get_server_port(), s.get_server_port()]),
            row["readings"]
        );
        compare(s, &row["after"]);
        b.stop_server();
        b.stop_server();
        assert!(b.server.is_none());
        assert_eq!(json!(rx.try_iter().collect::<Vec<_>>()), row["commands"]);
    }
}

#[test]
fn linux_worker_binding_log_and_final_room_snapshot() {
    for row in rows("linux_worker") {
        let occupied = row["occupied"].as_bool().unwrap();
        let port = serde_json::from_value(row["after"]["requested"].clone()).unwrap();
        let mut server = Server::new(port, false);
        let (ready, wait) = mpsc::channel();
        let (tx, rx) = mpsc::channel();
        server.start_on(move |channels| {
            wait.recv().unwrap();
            let config = ServerThreadConfig {
                virtual_clock: true,
                max_ticks: Some(4),
                ..Default::default()
            };
            let mut binds = Vec::new();
            let result = game_server_thread_with(config, channels, |addr| {
                binds.push(addr.to_owned());
                if occupied {
                    Err(io::Error::new(
                        io::ErrorKind::AddrInUse,
                        "Address already in use (os error 98)",
                    ))
                } else {
                    Ok(server_io::Listener::default())
                }
            });
            tx.send((binds, result)).unwrap();
        });
        assert_eq!(
            server.thread.as_ref().unwrap().thread().name().unwrap(),
            row["steps"][0][1]
        );
        server.set_name("局域网");
        assert_eq!(server.name, "局域网");
        server.setup_level("stop");
        ready.send(()).unwrap();
        let (binds, result) = rx.recv_timeout(Duration::from_secs(5)).unwrap();
        assert_eq!(json!(binds), row["binds"]);
        let logs: Vec<_> = (!result.stop_log.is_empty())
            .then_some(result.stop_log)
            .into_iter()
            .collect();
        assert_eq!(json!(logs), row["logs"]);
        if occupied {
            // Observe the raw worker message before handing the same value to the receiver.
            let report = server.port_rx.take().unwrap().recv().unwrap();
            assert_eq!(report.as_ref().unwrap_err(), &row["errors"][0]);
            let (tx, rx) = mpsc::channel();
            tx.send(report).unwrap();
            server.port_rx = Some(rx);
        }
        assert_eq!(
            json!([server.get_server_port(), server.get_server_port()]),
            row["readings"]
        );
        compare(&server, &row["after"]);
        assert_eq!(server.is_game_info_updated(), row["after"]["dirty"]);
        assert_eq!(json!(server.get_game_info(false)), row["after"]["info"]);
        assert!(!server.is_game_info_updated());
        let outbound = server
            .from_server
            .as_ref()
            .unwrap()
            .try_iter()
            .map(|RxTxData(message)| message)
            .collect::<Vec<_>>();
        assert_eq!(json!(outbound), row["outbound"]);
        server.stop();
    }
}

#[test]
fn replaced_server_and_missing_sender_detach_without_stop() {
    let row = rows("replace_then_detach").next().unwrap();
    let mut backend = GraphwarBackend::default();
    let mut old = Server::new(None, false);
    let (tx, rx) = mpsc::channel();
    old.start_on(move |channels| {
        let command = channels.inbound.recv_timeout(Duration::from_secs(5));
        tx.send(command).unwrap();
    });
    assert_eq!(
        old.thread.as_ref().unwrap().thread().name().unwrap(),
        row["steps"][0][1]
    );
    backend.server = Some(old);
    // Replace an active slot. Use an ephemeral port here to avoid binding a privileged port.
    backend.start_server(Some(0));
    assert_eq!(
        rx.recv_timeout(Duration::from_secs(3)).unwrap(),
        Err(mpsc::RecvTimeoutError::Disconnected)
    );
    backend.stop_server();

    let mut new = Server::new(Some(11), false);
    let (tx, rx) = mpsc::channel();
    new.start_on(move |channels| {
        let command = channels.inbound.recv_timeout(Duration::from_secs(5));
        tx.send(command).unwrap();
    });
    assert_eq!(
        new.thread.as_ref().unwrap().thread().name().unwrap(),
        row["steps"][1][1]
    );
    let sender = new.to_server.take().unwrap();
    new.stop();
    assert!(new.thread.is_none());
    drop(sender);
    assert_eq!(
        rx.recv_timeout(Duration::from_secs(3)).unwrap(),
        Err(mpsc::RecvTimeoutError::Disconnected)
    );
}

#[test]
fn occupied_ipv6_port_then_retry_through_backend() {
    let block = TcpListener::bind("[::]:0").unwrap();
    let port = block.local_addr().unwrap().port();
    let mut backend = GraphwarBackend::default();
    backend.start_server(Some(port));
    assert!(!backend.connect_local_server());
    assert!(!backend.connect_local_server());
    assert!(backend.client.is_none());
    assert_eq!(backend.local_server_port(), None);
    backend.stop_server();
    drop(block);
    backend.start_server(Some(port));
    assert!(backend.connect_local_server());
    assert_eq!(backend.local_server_port(), Some(port));
    let client = backend.client.as_ref().expect("local client installed");
    let conn = client.get_module::<gw2_rebuild::graphwar_client_connection_handler::GraphwarClientConnectionHandler<std::net::TcpStream>>();
    assert_eq!(
        conn.borrow().addr,
        std::net::SocketAddr::from((std::net::Ipv6Addr::LOCALHOST, port))
    );
    backend.stop_client();
    backend.stop_server();
    assert_eq!(backend.local_server_port(), None);
    assert!(TcpListener::bind(("::", port)).is_ok());
}

// The reader is a separate PE entry. Its flag argument has the opposite
// polarity to "consume". Check the serialized payload and retained ownership.
fn room_cases(case: &str) -> impl Iterator<Item = Value> + '_ {
    include_str!("../fixtures/server_room_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str::<Value>(line).unwrap())
        .filter(move |row| row["case"] == case)
}

#[test]
fn poisoned_room_locks_preserve_the_snapshot_read_order() {
    use std::panic::{catch_unwind, AssertUnwindSafe};
    use std::sync::Mutex;

    fn poison<T>(lock: &Mutex<T>) {
        let cause = catch_unwind(AssertUnwindSafe(|| {
            let _guard = lock.lock().unwrap();
            panic!("poison room mutex");
        }));
        assert!(cause.is_err() && lock.is_poisoned());
    }

    fn fails_on_lock(action: impl FnOnce()) {
        let error = catch_unwind(AssertUnwindSafe(action)).unwrap_err();
        let message = error.downcast_ref::<String>().unwrap();
        assert!(
            message.starts_with("called `Result::unwrap()` on an `Err` value: PoisonError"),
            "{message}"
        );
    }

    for keep in [false, true] {
        let server = Server::new(Some(8341), false);
        *server.room_info_updated.lock().unwrap() = true;
        poison(&server.room_info_updated);
        fails_on_lock(|| {
            server.is_game_info_updated();
        });
        fails_on_lock(|| drop(server.get_game_info(keep)));
        assert!(*server.room_info_updated.lock().unwrap_err().into_inner());
        assert!(!server.room_info.is_poisoned());

        let server = Server::new(Some(8341), false);
        *server.room_info_updated.lock().unwrap() = true;
        poison(&server.room_info);
        assert!(server.is_game_info_updated());
        fails_on_lock(|| drop(server.get_game_info(keep)));
        // Inspect the flag even if unwinding poisoned the first lock.
        let flag = server.room_info_updated.lock().unwrap_or_else(|e| e.into_inner());
        assert_eq!(*flag, keep);
    }
}

#[test]
fn room_snapshot_preserves_or_consumes_an_update() {
    let server = Server::new(Some(8341), false);
    let mut count = 0;
    for row in room_cases("snapshot") {
        let data = row["json"].as_str().unwrap();
        *server.room_info.lock().unwrap() = serde_json::from_str(data).unwrap();
        let before = row["before"].as_bool().unwrap();
        *server.room_info_updated.lock().unwrap() = before;
        for _ in 0..2 {
            assert_eq!(server.is_game_info_updated(), before);
        }
        let mut copy = server.get_game_info(row["keep"].as_bool().unwrap());
        assert_eq!(serde_json::to_string(&copy).unwrap(), data);
        assert_eq!(server.is_game_info_updated(), row["after"]);
        copy.room_name.push('!');
        assert_eq!(serde_json::to_string(&server.get_game_info(true)).unwrap(), data);
        assert_eq!(server.is_game_info_updated(), row["after"]);
        count += 1;
    }
    assert_eq!(count, 12);
}

#[test]
fn room_name_copies_match_the_windows_control_channel() {
    let history = include_str!("../fixtures/room_commands.tsv");
    let mut lines = history.lines();
    let column = lines.next().unwrap().split('\t').position(|s| s == "length_caps").unwrap();
    let row = lines.find(|line| line.starts_with("w60\t")).unwrap();
    let sizes = row.split('\t').nth(column).unwrap().split(',').map(|pair| {
        let (len, cap) = pair.split_once('/').unwrap();
        (len.parse::<usize>().unwrap(), cap.parse::<usize>().unwrap())
    });
    let mut server = Server::new(None, false);
    server.name = String::with_capacity(47);
    server.name.push_str("abc");
    let (tx, rx) = mpsc::channel();
    server.to_server = Some(tx);
    let mut expected = Vec::new();
    for (i, (len, cap)) in sizes.enumerate() {
        let name = match i {
            0 => "abc".to_owned(),
            15 => "房间名".to_owned(),
            16 => "a\0b".to_owned(),
            18 => "name_u".to_owned(),
            _ => "x".repeat(len),
        };
        assert_eq!(name.len(), len);
        server.set_name(&name);
        assert_eq!(server.name, name);
        assert_eq!(server.name.capacity(), len);
        if len != 0 {
            assert_ne!(server.name.as_ptr(), name.as_ptr());
        }
        expected.push((format!("name_{name}"), cap));
    }
    assert_eq!(expected.len(), 19);
    server.reset_modes();
    expected.push(("reset_modes".to_owned(), 11));
    for i in 0..19 {
        let name = expected[i].0.strip_prefix("name_").unwrap();
        server.setup_level(name);
        expected.push((name.to_owned(), name.len()));
    }
    assert_eq!(server.name, "name_u");
    let sent: Vec<_> = rx.try_iter().map(|RxTxData(s)| s).collect();
    assert_eq!(sent.len(), expected.len());
    for (payload, (text, cap)) in sent.iter().zip(expected) {
        assert_eq!(payload, &text);
        assert_eq!(payload.capacity(), cap);
    }
    drop(rx);
    server.set_name("after");
    assert_eq!(server.name, "after");
    assert_eq!(sent[0], "name_abc");
}

#[test]
fn room_commands_and_stored_name_follow_the_original_channel_lifetime() {
    let mut server = Server::new(Some(8341), false);
    let info = server.get_game_info(true);
    *server.room_info_updated.lock().unwrap() = true;
    assert!(server.name.is_empty());
    let mut receiver = None;
    let mut stages = Vec::new();
    for row in room_cases("commands") {
        let stage = row["stage"].as_str().unwrap();
        stages.push(stage.to_owned());
        match stage {
            "before" => assert!(server.to_server.is_none()),
            "live" => {
                let (tx, rx) = mpsc::channel();
                server.to_server = Some(tx);
                receiver = Some(rx);
            }
            "disconnected" => drop(receiver.take().unwrap()),
            _ => panic!("unknown command stage"),
        }
        let inputs = row["inputs"].as_array().unwrap();
        let repeats = row["repeats"].as_u64().unwrap() as usize;
        for _ in 0..repeats {
            for cmd in inputs {
                let arg = cmd[1].as_str().unwrap();
                match cmd[0].as_str().unwrap() {
                    "set_name" => {
                        server.set_name(arg);
                        assert_eq!(server.name, arg);
                    }
                    "reset_modes" => server.reset_modes(),
                    "setup_level" => server.setup_level(arg),
                    _ => panic!("unexpected command"),
                }
            }
        }
        if let Some(rx) = &receiver {
            let sent: Vec<_> = rx.try_iter().map(|msg| msg.0).collect();
            let expected: Vec<_> = row["sent"].as_array().unwrap().iter()
                .map(|cmd| cmd.as_str().unwrap()).collect();
            assert_eq!(sent, expected.repeat(repeats));
        }
        assert_eq!(server.name, row["stored"]);
        assert_eq!(server.get_game_info(true), info);
        assert!(server.is_game_info_updated());
    }
    assert_eq!(stages, ["before", "live", "disconnected"]);
}

#[test]
fn backend_queues_the_level_once_the_player_arrives_after_removal() {
    use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
    use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
    let (tx, rx) = mpsc::channel();
    let mut server = Server::new(None, false);
    server.to_server = Some(tx);
    let mut backend = GraphwarBackend::default();
    backend.server = Some(server);
    backend.client = Some(GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None));
    let mut round = 0;
    backend.setup_level("level_1", |core| {
        assert!(rx.try_recv().is_err());
        round += 1;
        match round {
            1 => {
                core.get_module::<GraphwarClientConnectionHandler<TcpStream>>()
                    .borrow_mut()
                    .connection_id = Some(92);
            }
            2 => core.inject_event(GraphwarEvent::ConnectionRemoved(
                ge::ConnectionRemovedEvent {
                    connection_id: 92,
                    reason: Some("leave".into()),
                },
            )),
            3 => {
                let state = core.get_module::<GraphwarGameStateManager>();
                assert_eq!(
                    state.borrow().disconnection_reason.as_deref(),
                    Some("leave")
                );
                core.inject_event(GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
                    player_id: 100,
                    connection_id: 92,
                }));
            }
            _ => panic!("owner not recognized"),
        }
        core.process_events();
    });
    assert_eq!(round, 3);
    assert_eq!(rx.try_recv().unwrap().0, "level_1");
    assert!(rx.try_recv().is_err());
}

fn drop_cases(case: &str) -> impl Iterator<Item = Value> + '_ {
    include_str!("../fixtures/backend_drop_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str::<Value>(line).unwrap())
        .filter(move |row| row["case"] == case)
}

#[test]
fn backend_final_owner_disconnects_before_join_without_early_field_release() {
    use gw2_rebuild::graphwar_client_connection_handler::ConnectionState;
    use std::{cell::RefCell, io::Read, rc::Rc};

    for manual in [false, true] {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let stream = TcpStream::connect(listener.local_addr().unwrap()).unwrap();
        let (mut peer, _) = listener.accept().unwrap();
        peer.set_read_timeout(Some(Duration::from_secs(5))).unwrap();

        let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let state = {
            let handler = client.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
            let mut h = handler.borrow_mut();
            h.connection_id = Some(92);
            *h.tcp_stream.lock().unwrap() = Some(stream);
            *h.connection_state.lock().unwrap() = ConnectionState::Connected;
            Arc::clone(&h.connection_state)
        };

        let (tx, rx) = mpsc::channel();
        let mut server = Server::new(None, false);
        server.start_on(move |channels| {
            let RxTxData(command) = channels
                .inbound
                .recv_timeout(Duration::from_secs(5))
                .unwrap();
            // Joining before disconnecting leaves the state connected here.
            // Clearing the client too early drops the handler's Arc.
            let connection = *state.lock().unwrap();
            tx.send((command, connection, Arc::strong_count(&state)))
                .unwrap();
        });

        let backend = Rc::new(RefCell::new(GraphwarBackend::default()));
        backend.borrow_mut().server = Some(server);
        backend.borrow_mut().client = Some(client);
        let last = backend.clone();
        drop(backend);
        assert_eq!(rx.try_recv(), Err(mpsc::TryRecvError::Empty));
        if manual {
            let mut host = last.borrow_mut();
            host.stop_client();
            host.stop_server();
        }
        drop(last);

        let (command, state, refs) = rx.try_recv().unwrap();
        assert_eq!(state, ConnectionState::Disconnected);
        assert_eq!(refs, if manual { 1 } else { 2 });
        let mut wire = Vec::new();
        peer.read_to_end(&mut wire).unwrap();
        let wire = wire.iter().map(|b| format!("{b:02x}")).collect::<String>();
        let cases: Vec<_> = drop_cases(if manual { "manual" } else { "both" }).collect();
        assert_eq!(cases.len(), 2);
        for row in cases {
            assert_eq!(row["received"], json!([command]));
            assert_eq!(row["wire"], wire);
        }
    }
}

#[test]
fn backend_drop_handles_either_slot_alone() {
    use gw2_rebuild::graphwar_client_connection_handler::ConnectionState;

    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let handler = client.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
    *handler.borrow().connection_state.lock().unwrap() = ConnectionState::Failed;
    let mut backend = GraphwarBackend::default();
    backend.client = Some(client);
    drop(backend);
    assert_eq!(
        handler.borrow().get_connection_state(),
        ConnectionState::Disconnected
    );

    let (tx, rx) = mpsc::channel();
    let mut server = Server::new(None, false);
    server.start_on(move |channels| {
        tx.send(channels.inbound.recv_timeout(Duration::from_secs(5)))
            .unwrap();
    });
    let mut backend = GraphwarBackend::default();
    backend.server = Some(server);
    drop(backend);
    assert_eq!(rx.try_recv().unwrap().unwrap().0, "stop");
}

#[test]
fn backend_drop_unwinds_without_sending_stop_on_client_borrow_failure() {
    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let handler = client.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
    let (tx, rx) = mpsc::channel();
    let mut server = Server::new(None, false);
    server.start_on(move |channels| {
        let result = channels.inbound.recv_timeout(Duration::from_secs(5));
        tx.send(result).unwrap();
    });
    let mut backend = GraphwarBackend::default();
    backend.client = Some(client);
    backend.server = Some(server);
    let _guard = handler.borrow();
    let panic = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| drop(backend)))
        .expect_err("the failed disconnect must propagate");
    let message = panic.downcast_ref::<String>().expect("borrow panic message");
    assert_eq!(message, "RefCell already borrowed");
    // The landing pad drops both fields. Only normal shutdown sends "stop".
    assert!(matches!(
        rx.recv_timeout(Duration::from_secs(5)).unwrap(),
        Err(mpsc::RecvTimeoutError::Disconnected)
    ));
}

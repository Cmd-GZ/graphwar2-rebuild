//! Compare remote diagnostics and clock replies at their output boundaries.
#[path = "support/event_sample.rs"]
mod event_sample;
use event_sample::event_sample;

use gw2_rebuild::graphwar_event::{self as ge, Event, GraphwarEvent};
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_server::GameServerData;
use gw2_rebuild::graphwar_game_state_manager::{GraphwarGameState, GraphwarGameStateManager};
use gw2_rebuild::graphwar_remote_event_handler::GraphwarRemoteEventHandler;
use serde::Deserialize;
use std::rc::Rc;

const TRACE: &str = include_str!("../fixtures/remote_output_truth.jsonl");

#[derive(Deserialize)]
struct Row {
    upstream: bool,
    tag: usize,
    reason: Option<String>,
    line: String,
}

#[cfg(not(feature = "player-build"))]
fn check_probe() {
    use gw2_rebuild::_scaffold::events::ALL_VARIANTS;
    use gw2_rebuild::_scaffold::remote::{
        ClientRemoteLog, ModuleContainerClientRemoteHost, ModuleContainerRemoteHost,
        ServerRemoteLog,
    };
    use std::cell::RefCell;

    const UTC: &str = "2026-01-01 00:00:00.123 UTC";
    thread_local! {
        static LAST: RefCell<Option<String>> = const { RefCell::new(None) };
    }
    let (_modules, host) = ModuleContainerRemoteHost::with_default_modules();
    let mut host = host.with_diagnostic_output(|line| {
        LAST.with(|last| assert!(last.replace(Some(line.to_owned())).is_none()));
    });
    let (_server, mut requests) = ModuleContainerClientRemoteHost::with_default_modules();
    let mut counts = [0; 3];
    for row in TRACE.lines() {
        let Row {
            upstream,
            tag,
            reason,
            line,
        } = serde_json::from_str(row).unwrap();
        let event = ALL_VARIANTS[tag];
        assert_eq!(usize::from(event.wire_tag()), tag);
        if upstream {
            let log = ClientRemoteLog::UnhandledEvent { event };
            assert_eq!(format!("{}\n", log.format_line(UTC)), line);
            requests.dispatch_graphwar_event(10, event_sample(event.wire_tag()));
            assert_eq!(requests.diagnostics.pop(), Some(log));
            counts[0] += 1;
            continue;
        }
        let (expected, input) = if event == Event::ConnectionRemoved {
            counts[1] += 1;
            let log = ServerRemoteLog::ConnectionRemoved(reason.as_deref());
            (
                log.format_line(UTC),
                GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
                    connection_id: 10,
                    reason,
                }),
            )
        } else {
            counts[2] += 1;
            let log = ServerRemoteLog::UnhandledEvent(event);
            (log.format_line(UTC), event_sample(event.wire_tag()))
        };
        assert_eq!(format!("{expected}\n"), line);
        host.dispatch_graphwar_event(input);
        let actual = LAST.with(|last| last.take().expect("downstream diagnostic"));
        assert_eq!(
            actual.split_once("] ").unwrap().1,
            expected.split_once("] ").unwrap().1
        );
    }
    assert!(requests.diagnostics.is_empty());
    assert!(requests.reply_bytes.is_empty());
    assert!(requests.event_queue().borrow().is_empty());
    assert_eq!(counts, [52, 7, 36]);
    assert!(host.connection_removed_logs.is_empty() && host.unhandled_events.is_empty());
}

fn default_game_info() -> gw2_rebuild::graphwar_game_info::GameInfo {
    use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use gw2_rebuild::graphwar_turn_manager::TurnMode;
    gw2_rebuild::graphwar_game_info::GameInfo {
        room_name: String::new(),
        game_state: GraphwarGameState::Disconnected,
        current_player_count: 0,
        address: (std::net::Ipv6Addr::UNSPECIFIED, 0).into(),
        axis_mode: AxisMode::EveryUnit,
        function_mode: FunctionMode::NormalFunction,
        turn_mode: TurnMode::SequentialTurns,
        time_mode: TimeMode::Timer1m,
        locked: false,
    }
}

#[cfg(feature = "player-build")]
fn loopback_tcp_pair() -> (std::net::TcpStream, std::net::TcpStream) {
    let listener = std::net::TcpListener::bind((std::net::Ipv4Addr::LOCALHOST, 0)).unwrap();
    let addr = listener.local_addr().unwrap();
    let tx = std::net::TcpStream::connect(addr).unwrap();
    let (rx, _) = listener.accept().unwrap();
    (tx, rx)
}

// Only default upstream arms are used. No remote host socket is opened.
fn dispatch(rows: &[Row]) {
    let server = GameServerData::new(
        Default::default(),
        std::sync::Arc::new(std::sync::Mutex::new(default_game_info())),
    );
    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    client.event_handler.process_events();
    assert!(client.event_queue.borrow().is_empty());
    let state = client.get_module::<GraphwarGameStateManager>();
    #[cfg(not(feature = "player-build"))]
    let mut reply = Vec::new();
    #[cfg(feature = "player-build")]
    let (mut reply, mut reply_rx) = {
        let (tx, rx) = loopback_tcp_pair();
        rx.set_nonblocking(true).unwrap();
        (tx, rx)
    };
    let mut counts = [0; 3];
    println!("\n--remote-begin--");
    for row in rows {
        // Distinct raw niches of GameInfo have one valid typed representative.
        let mut event = event_sample(u16::try_from(row.tag).unwrap());
        if row.upstream {
            GraphwarRemoteEventHandler::handle_client_remote_event(
                10,
                event,
                &mut reply,
                &server.event_queue,
                &Rc::downgrade(&server.modules),
            );
            #[cfg(not(feature = "player-build"))]
            assert!(server.event_queue.borrow().is_empty() && reply.is_empty());
            #[cfg(feature = "player-build")]
            {
                use std::io::Read;
                assert!(server.event_queue.borrow().is_empty());
                let mut byte = [0u8; 1];
                let err = reply_rx.read(&mut byte).unwrap_err();
                assert_eq!(err.kind(), std::io::ErrorKind::WouldBlock);
            }
            counts[0] += 1;
            continue;
        }
        let removed = event.event() == Event::ConnectionRemoved;
        if removed {
            event = GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
                connection_id: 10,
                reason: row.reason.clone(),
            });
        }
        GraphwarRemoteEventHandler::handle_server_remote_event(
            event,
            &client.event_queue,
            &Rc::downgrade(&client.modules),
        );
        let mut queue = client.event_queue.borrow_mut();
        if removed {
            let state = state.borrow();
            assert_eq!(state.game_state(), GraphwarGameState::Disconnected);
            assert_eq!(state.get_disconnect_reason(), row.reason.as_deref());
            assert_eq!(
                queue.get_event(),
                Some(GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent {
                    game_state: GraphwarGameState::Disconnected,
                }))
            );
            counts[1] += 1;
        } else {
            counts[2] += 1;
        }
        assert!(queue.is_empty());
    }
    println!("--remote-end--");
    assert_eq!(counts, [52, 7, 36]);
}

#[test]
fn remote_prints_preserve_tag_niches_and_optional_reason() {
    const CHILD: &str = "GW2_TEST_REMOTE_STDOUT";
    let rows: Vec<Row> = TRACE
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
        .collect();
    let args = [
        "--exact",
        "remote_prints_preserve_tag_niches_and_optional_reason",
        "--nocapture",
    ];
    if std::env::var_os(CHILD).is_some() {
        assert!(std::env::args_os()
            .skip(1)
            .eq(args.map(std::ffi::OsStr::new)));
        dispatch(&rows);
        return;
    }
    #[cfg(not(feature = "player-build"))]
    check_probe();

    let child = std::process::Command::new(std::env::current_exe().unwrap())
        .args(args)
        .env(CHILD, "1")
        .output()
        .unwrap();
    assert!(
        child.status.success() && child.stderr.is_empty(),
        "{child:?}"
    );
    let stdout = String::from_utf8(child.stdout).unwrap();
    let (_, body) = stdout.split_once("--remote-begin--\n").unwrap();
    let (logs, _) = body.split_once("--remote-end--\n").unwrap();
    let mut lines = logs.split_inclusive('\n');
    for row in rows {
        let (stamp, text) = lines.next().unwrap().split_once(']').unwrap();
        let time =
            chrono::NaiveDateTime::parse_from_str(stamp, "[%Y-%m-%d %H:%M:%S%.f UTC").unwrap();
        assert_eq!(stamp, format!("[{}", time.and_utc()));
        assert_eq!(text, row.line.split_once(']').unwrap().1);
    }
    assert_eq!(lines.next(), None);
}

// Timings and write boundaries come from empty_request_platforms.py.
#[cfg(not(feature = "player-build"))]
#[test]
fn tick_reply_writes_keep_the_clock_and_release_its_borrow() {
    use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
    use std::cell::RefCell;
    use std::io::{self, Write};
    use std::rc::Weak;

    struct Stream {
        clock: Weak<RefCell<GraphwarTickHandler>>,
        limits: &'static [usize],
        attempts: Vec<Vec<u8>>,
    }

    impl Write for Stream {
        fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
            assert_eq!(self.clock.strong_count(), 2);
            assert!(self.clock.upgrade().unwrap().try_borrow_mut().is_ok());
            let limit = self.limits.get(self.attempts.len()).copied();
            self.attempts.push(bytes.to_vec());
            Ok(bytes.len().min(limit.unwrap_or(usize::MAX)))
        }

        fn flush(&mut self) -> io::Result<()> {
            panic!("unexpected flush")
        }
    }

    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    client.event_handler.process_events();
    let modules = Rc::downgrade(&client.modules);
    let mut stream = Stream {
        clock: Rc::downgrade(&client.get_module::<GraphwarTickHandler>()),
        limits: &[],
        attempts: vec![],
    };

    // Each offset is relative to the beginning of the framed reply.
    let cases: &[(u32, &'static [usize], &[usize])] = &[
        (0, &[], &[0, 2]),
        (12345, &[1, 1, 3, 2], &[0, 1, 2, 5, 7]),
        (7, &[0], &[0]),
        (42, &[1, 0], &[0, 1]),
        (100, &[2, 0], &[0, 2]),
        (999, &[2, 3, 0], &[0, 2, 5]),
        (u32::MAX, &[], &[0, 2]),
    ];
    for &(current_tick, limits, offsets) in cases {
        GraphwarRemoteEventHandler::handle_server_remote_event(
            GraphwarEvent::TickReply(ge::TickReplyEvent { current_tick }),
            &client.event_queue,
            &modules,
        );
        stream.limits = limits;
        stream.attempts.clear();
        GraphwarRemoteEventHandler::handle_client_remote_event(
            10,
            GraphwarEvent::TickRequest(ge::TickRequestEvent {}),
            &mut stream,
            &client.event_queue,
            &modules,
        );
        assert_eq!(stream.clock.strong_count(), 1);
        assert!(client.event_queue.borrow().is_empty());
        let body = format!(r#"{{"TickReply":{{"current_tick":{current_tick}}}}}"#);
        let prefix = u16::try_from(body.len()).unwrap().to_be_bytes();
        assert_eq!(stream.attempts.len(), offsets.len());
        for (bytes, &offset) in stream.attempts.iter().zip(offsets) {
            let expected = if offset < 2 {
                &prefix[offset..]
            } else {
                &body.as_bytes()[offset - 2..]
            };
            assert_eq!(bytes, expected, "tick {current_tick}, offset {offset}");
        }
    }
}

// Under `player-build`, `handle_client_remote_event` binds directly to `TcpStream`.
// Verify exact framed replies and released clock borrows over a live loopback socket.
#[cfg(feature = "player-build")]
#[test]
fn tick_reply_writes_keep_the_clock_and_release_its_borrow() {
    use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
    use std::io::Read;
    use std::time::Duration;

    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    client.event_handler.process_events();
    let modules = Rc::downgrade(&client.modules);
    let clock = Rc::downgrade(&client.get_module::<GraphwarTickHandler>());
    let (mut writer, mut reader) = loopback_tcp_pair();
    reader
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();

    for current_tick in [0u32, 12345, 7, 42, 100, 999, u32::MAX] {
        GraphwarRemoteEventHandler::handle_server_remote_event(
            GraphwarEvent::TickReply(ge::TickReplyEvent { current_tick }),
            &client.event_queue,
            &modules,
        );
        GraphwarRemoteEventHandler::handle_client_remote_event(
            10,
            GraphwarEvent::TickRequest(ge::TickRequestEvent {}),
            &mut writer,
            &client.event_queue,
            &modules,
        );
        assert_eq!(clock.strong_count(), 1);
        assert!(clock.upgrade().unwrap().try_borrow_mut().is_ok());
        assert!(client.event_queue.borrow().is_empty());

        let body = format!(r#"{{"TickReply":{{"current_tick":{current_tick}}}}}"#);
        let prefix = u16::try_from(body.len()).unwrap().to_be_bytes();
        let mut expected = Vec::with_capacity(2 + body.len());
        expected.extend_from_slice(&prefix);
        expected.extend_from_slice(body.as_bytes());
        let mut actual = vec![0u8; expected.len()];
        reader.read_exact(&mut actual).unwrap();
        assert_eq!(actual, expected, "tick {current_tick}");
    }
    drop(reader);
    GraphwarRemoteEventHandler::handle_client_remote_event(
        10,
        GraphwarEvent::TickRequest(ge::TickRequestEvent {}),
        &mut writer,
        &client.event_queue,
        &modules,
    );
    assert_eq!(clock.strong_count(), 1);
    assert!(clock.upgrade().unwrap().try_borrow_mut().is_ok());
}

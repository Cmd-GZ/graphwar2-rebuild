//! Follow the offline backend fragment, real subscriptions and two save
//! sites in tools/game_recorder_oracle.py. Intercept offline file operations
//! and the save clock after normal event delivery and state transitions.
use gw2_rebuild::_scaffold::replay_store::{with_storage, ReplayStorage};
use gw2_rebuild::_scaffold::replaydiff::gz::crc32;
use gw2_rebuild::_scaffold::events::Event;
use gw2_rebuild::graphwar_event::GraphwarEvent;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_recorder::{GraphwarGameRecorder, SUBSCRIPTIONS};
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use serde_json::json;
use std::cell::RefCell;
use std::io::Read;
use std::rc::Rc;

#[derive(Default)]
struct Io {
    second: u64,
    fail: bool,
    path: Option<String>,
    bytes: Option<Vec<u8>>,
    ops: Vec<&'static str>,
}

#[derive(Clone, Default)]
struct Capture(Rc<RefCell<Io>>);

impl ReplayStorage for Capture {
    type File = ();

    fn make_directory(&self, path: &str) {
        assert_eq!(path, "user://replays/");
        self.0.borrow_mut().ops.push("mkdir");
    }

    fn unix_seconds(&self) -> u64 {
        let mut io = self.0.borrow_mut();
        io.ops.push("clock");
        io.second
    }

    fn open_write(&self, path: &str) -> Option<()> {
        let mut io = self.0.borrow_mut();
        io.ops.push("open");
        io.path = Some(path.to_owned());
        (!io.fail).then_some(())
    }

    fn store(&self, _: &mut (), data: Vec<u8>) {
        let mut io = self.0.borrow_mut();
        io.ops.push("store");
        io.bytes = Some(data);
    }

    fn close(&self, _: &mut ()) {
        self.0.borrow_mut().ops.push("close");
    }
}

#[derive(serde::Deserialize)]
struct Layout {
    subscriptions: Vec<(u16, String, u64)>,
}

#[derive(serde::Deserialize)]
struct Step {
    op: String,
    tick: u32,
    length: usize,
    state: u8,
    input: Option<String>,
    tail: Option<(String, u32)>,
    second: Option<u64>,
    path: Option<String>,
    open_failed: Option<bool>,
    plain: Option<String>,
    compressed: Option<usize>,
    crc: Option<u32>,
}

// The oracle injects the decoded value straight into the queue. Avoid
// remote-handler policy here, which can discard, combine or modify events.
fn entry(input: &str) -> GraphwarEvent {
    GraphwarEvent::deserialize(input.as_bytes()).unwrap()
}

#[test]
fn registered_recorder_tracks_the_original_buffer_and_file_operations() {
    let mut lines = include_str!("../fixtures/game_recorder_truth.jsonl").lines();
    let layout: Layout = serde_json::from_str(lines.next().unwrap()).unwrap();
    let subscriber_count = |c: &GraphwarGameClient| {
        c.event_handler
            .subscribers()
            .iter()
            .map(|x| x.1)
            .sum::<usize>()
    };
    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    assert_eq!(
        (client.modules.borrow().len(), subscriber_count(&client)),
        (22, 69)
    );
    let fs = Capture::default();
    client.start_game_recorder();
    assert_eq!(
        (client.modules.borrow().len(), subscriber_count(&client)),
        (23, 101)
    );
    let rec = client
        .modules
        .borrow()
        .get_module::<GraphwarGameRecorder>()
        .unwrap();
    let clock = client
        .modules
        .borrow()
        .get_module::<GraphwarTickHandler>()
        .unwrap();
    assert_eq!(Rc::weak_count(&rec), 33);
    assert_eq!(rec.borrow().last_state(), 8);
    assert_eq!(layout.subscriptions.len(), SUBSCRIPTIONS.len());
    for ((tag, name, callback), key) in layout.subscriptions.iter().zip(SUBSCRIPTIONS) {
        assert_eq!(name, key);
        assert_eq!(Event::from_dispatch_name(key).unwrap().wire_tag(), *tag);
        assert_eq!(*callback, 0x3d4fa0);
    }
    let mut output = Vec::new();
    let mut steps = std::collections::BTreeMap::new();
    let (mut writes, mut failed_opens) = (0, 0);
    for (index, line) in lines.enumerate() {
        let row: Step = serde_json::from_str(line).unwrap();
        fs.0.replace(Io {
            second: row.second.unwrap_or_default(),
            fail: row.open_failed.unwrap_or_default(),
            ..Io::default()
        });
        with_storage(&rec, fs.clone(), || match row.op.as_str() {
            "tick" => {
                client.tick();
                client.event_handler.process_events();
            }
            "event" => {
                clock.borrow_mut().current_tick = row.tick;
                client
                    .event_queue
                    .borrow_mut()
                    .add_event(entry(row.input.as_deref().unwrap()));
                client.event_handler.process_events();
            }
            "root_a" | "root_b" => rec.borrow_mut().save_game(),
            other => panic!("{other}"),
        });
        assert_eq!(clock.borrow().current_tick, row.tick);
        let r = rec.borrow();
        assert_eq!(
            (r.len(), r.last_state()),
            (row.length, row.state),
            "step {index}"
        );
        let tail = r.events().last().map(|e| {
            (
                String::from_utf8(e.event.serialize().unwrap()).unwrap(),
                e.tick,
            )
        });
        assert_eq!(tail, row.tail, "step {index}");
        let io = fs.0.borrow();
        assert_eq!(io.path, row.path, "step {index}");
        let ops: &[&str] = match row.open_failed {
            None => &[],
            Some(true) => &["mkdir", "clock", "open"],
            Some(false) => &["mkdir", "clock", "open", "store", "close"],
        };
        assert_eq!(io.ops, ops);
        assert_eq!(io.bytes.as_ref().map(Vec::len), row.compressed);
        assert_eq!(io.bytes.as_deref().map(crc32), row.crc);
        if let Some(data) = &io.bytes {
            let mut text = String::new();
            flate2::read::GzDecoder::new(&data[..])
                .read_to_string(&mut text)
                .unwrap();
            assert_eq!(text, row.plain.unwrap());
            output.extend_from_slice(data);
            writes += 1;
        } else if io.path.is_some() {
            failed_opens += 1;
        }
        *steps.entry(row.op).or_insert(0) += 1;
    }
    assert_eq!(
        json!(steps),
        json!({"event": 49, "tick": 1, "root_a": 2, "root_b": 2})
    );
    assert_eq!((writes, failed_opens, output.len()), (5, 2, 1_141));
    if let Some(python) = std::env::var_os("GW2_ORACLE_PYTHON") {
        let run = std::process::Command::new(python)
            .args(["tools/game_recorder_oracle.py", "--gzip-bytes"])
            .output()
            .unwrap();
        assert!(
            run.status.success(),
            "{}",
            String::from_utf8_lossy(&run.stderr)
        );
        assert_eq!(output, run.stdout);
    }
}

#[test]
fn storage_scope_tracks_one_recorder_and_unwinds() {
    use std::panic::{catch_unwind, AssertUnwindSafe};

    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    client.start_game_recorder();
    let first = client.get_module::<GraphwarGameRecorder>();
    client.start_game_recorder();
    let second = client.get_module::<GraphwarGameRecorder>();
    assert!(!Rc::ptr_eq(&first, &second));
    let fs = Capture::default();
    let refs = (Rc::strong_count(&first), Rc::weak_count(&first));
    with_storage(&first, fs.clone(), || {
        assert_eq!(refs, (Rc::strong_count(&first), Rc::weak_count(&first)));
        second.borrow_mut().save_game();
        assert!(fs.0.borrow().ops.is_empty());
        first.borrow_mut().save_game();
        assert_eq!(fs.0.borrow().bytes.as_ref().unwrap().len(), 20);
    });

    let ops = fs.0.borrow().ops.clone();
    let result = catch_unwind(AssertUnwindSafe(|| {
        with_storage(&second, fs.clone(), || {
            with_storage(&first, fs.clone(), || panic!("should reject nesting"));
        });
    }));
    assert_eq!(
        result.unwrap_err().downcast_ref::<&str>(),
        Some(&"nested replay storage")
    );
    first.borrow_mut().save_game();
    second.borrow_mut().save_game();
    assert_eq!(fs.0.borrow().ops, ops);
    with_storage(&second, fs.clone(), || second.borrow_mut().save_game());
    assert_eq!(fs.0.borrow().ops, ops.repeat(2));
}

// The complete wire stream and each partial receive are checked against
// both native clients by re/tools/replay_tick_stream.py.
#[test]
fn queued_functions_use_the_tick_at_dispatch() {
    use gw2_rebuild::graphwar_event::{FunctionInfoEvent, GameStateInfoEvent, TickReplyEvent};
    use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
    use gw2_rebuild::graphwar_game_state_manager::GraphwarGameState as State;

    let reply = |current_tick| GraphwarEvent::TickReply(TickReplyEvent { current_tick });
    let update = |text: &str| {
        GraphwarEvent::FunctionInfo(FunctionInfoEvent {
            owner_id: 92,
            function: text.into(),
            corrected_function: None,
        })
    };
    for (cut, ticks) in [(0, [61, 61]), (1, [80, 61]), (2, [61, 62]), (3, [61, 61])] {
        let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        client.inject_event(GraphwarEvent::GameStateInfo(GameStateInfoEvent {
            game_state: State::WaitingForFunctions,
        }));
        client.inject_event(reply(79));
        client.process_events();
        client.start_game_recorder();
        let recorder = client.get_module::<GraphwarGameRecorder>();
        let manager = client.get_module::<GraphwarFunctionManager>();
        let data = manager.borrow().get_data();
        let stream = [update("x"), reply(61), update("2*x")];
        for batch in [&stream[..cut], &stream[cut..]] {
            client.tick();
            let n = recorder.borrow().events().len();
            for event in batch {
                client.inject_event(event.clone());
                if event == &stream[0] {
                    // The manager has already handled the first function.
                    let tick = data.lock().unwrap().functions[&92].update_tick;
                    assert_eq!(tick, Some(if cut == 0 { 81 } else { 80 }));
                }
            }
            assert_eq!(recorder.borrow().events().len(), n);
            client.process_events();
        }
        let recorder = recorder.borrow();
        let rows = recorder.events();
        assert_eq!(rows.len(), 2);
        assert_eq!([rows[0].tick, rows[1].tick], ticks, "cut {cut}");
        assert_eq!(rows[0].event, stream[0]);
        assert_eq!(rows[1].event, stream[2]);
    }
}

#[test]
fn tick_reply_sees_state_changes_before_the_queue_drains() {
    use gw2_rebuild::graphwar_event::{GameStateInfoEvent, TickReplyEvent};
    use gw2_rebuild::graphwar_game_state_manager::GraphwarGameState as State;

    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    client.start_game_recorder();
    let recorder = client.get_module::<GraphwarGameRecorder>();
    let clock = client.get_module::<GraphwarTickHandler>();
    for (game_state, sent, expected) in [
        (State::WaitingForFunctions, 80, 80),
        (State::SynchronizingResults, 70, 80),
        (State::ExecutingResults, 65, 80),
        (State::WaitingForFunctions, 61, 61),
    ] {
        client.inject_event(GraphwarEvent::GameStateInfo(GameStateInfoEvent {
            game_state,
        }));
        client.inject_event(GraphwarEvent::TickReply(TickReplyEvent {
            current_tick: sent,
        }));
        assert_eq!(clock.borrow().current_tick, expected);
    }
    assert!(recorder.borrow().events().is_empty());
    client.process_events();
    let recorder = recorder.borrow();
    // Construction queued Connecting before the recorder subscribed.
    let states = [
        State::Connecting,
        State::WaitingForFunctions,
        State::SynchronizingResults,
        State::ExecutingResults,
        State::WaitingForFunctions,
    ];
    assert_eq!(recorder.events().len(), states.len());
    for (row, game_state) in recorder.events().iter().zip(states) {
        assert_eq!(
            row.event,
            GraphwarEvent::GameStateInfo(GameStateInfoEvent { game_state })
        );
        assert_eq!(row.tick, 61);
    }
}

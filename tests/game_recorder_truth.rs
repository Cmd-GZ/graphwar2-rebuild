//! Follow the offline backend fragment, real subscriptions and two save
//! sites in tools/game_recorder_oracle.py. Only Godot file operations are
//! replaced on the Rust side. The ordinary game queue delivers the events.
use gw2_rebuild::_scaffold::{replay_store::ReplayStorage, replaydiff::gz::crc32};
use gw2_rebuild::events::Event;
use gw2_rebuild::graphwar_event::GraphwarEvent as G;
use gw2_rebuild::graphwar_event_queue::QueuedEvent as Q;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_recorder::{GraphwarGameRecorder, SUBSCRIPTIONS};
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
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

    fn store_and_close(&self, _: (), data: &[u8]) {
        let mut io = self.0.borrow_mut();
        io.ops.push("store_and_close");
        io.bytes = Some(data.to_owned());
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
fn entry(input: &str) -> Q {
    let event = G::deserialize(input.as_bytes()).unwrap();
    macro_rules! convert {
        ($($kind:ident { $($key:ident),+ }),+ $(,)?) => {
            match event {
                $(G::$kind(e) => Q::$kind { $($key: e.$key),+ },)+
                G::ClearObstacles(_) => Q::ClearObstacles,
                G::FunctionsCalculated(_) => Q::FunctionsCalculated,
                G::ColorInfo(e) => Q::ColorInfo {
                    entity_id: e.entity_id, r: e.color.r, g: e.color.g, b: e.color.b,
                },
                other => panic!("unhandled fixture {other:?}"),
            }
        };
    }
    convert! {
        PlayerInfo { player_id, connection_id }, EntityRemoved { entity_id },
        SoldierInfo { soldier_id, player_id }, TargetInfo { target_id },
        TeamInfo { entity_id, team }, RemoveTeam { entity_id },
        PosInfo { entity_id, pos_x, pos_y, radius }, LifeInfo { entity_id, alive },
        GameStateInfo { game_state }, FunctionFire { soldier_id },
        FunctionInfo { owner_id, function, corrected_function },
        FunctionActive { owner_id, active_tick },
        FunctionPoints { owner_id, start_x, start_y, end_x },
        AddObstacle { pos_x, pos_y, radius }, DestroyObstacle { pos_x, pos_y, radius },
        TurnInfo { player_id, soldier_id },
        EffectInfo { effect_id, pos_x, pos_y, effect_type, start_tick },
        AxisModeInfo { axis_mode }, FunctionModeInfo { function_mode },
        TurnModeInfo { turn_mode }, TimeModeInfo { time_mode },
        EndOfTurnInfo { end_of_turn_tick, time_mode }, GameNameInfo { game_name },
        SkinGraphicsInfo { entity_id, graphics_str }, FaceGraphicsInfo { entity_id, graphics_str },
        HatGraphicsInfo { entity_id, graphics_str }, EntityEffectInfo { entity_id, effect_type },
        TurnLimitInfo { turn_limit }, TurnCountInfo { turn_count }, NameInfo { entity_id, name },
        RankInfo { entity_id, rank }, ChatMessage { entity_id, message },
    }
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
    let mut client = GraphwarGameClient::new(None, None, || None);
    assert_eq!(
        (client.modules.borrow().len(), subscriber_count(&client)),
        (22, 69)
    );
    let fs = Capture::default();
    let recorder = GraphwarGameRecorder::new_with_storage(
        &mut client.event_handler,
        client.event_queue.clone(),
        Rc::downgrade(&client.modules),
        fs.clone(),
    );
    client.modules.borrow_mut().add_module(recorder);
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
    for (index, line) in lines.enumerate() {
        let row: Step = serde_json::from_str(line).unwrap();
        fs.0.replace(Io {
            second: row.second.unwrap_or_default(),
            fail: row.open_failed.unwrap_or_default(),
            ..Io::default()
        });
        match row.op.as_str() {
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
            "root_a" | "root_b" => rec.borrow_mut().save_game(&fs),
            other => panic!("{other}"),
        }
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
            Some(false) => &["mkdir", "clock", "open", "store_and_close"],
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
        }
    }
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

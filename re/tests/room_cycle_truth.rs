//! Native 0x3dee00 → 0x470eb0 → 0x3c2bc0 → 0x472470, followed through
//! the real 0x3d3630 subscriber queue. See tools/room_cycle_oracle.py.
use gw2_rebuild::_scaffold::id_probe::IdProbe;
use gw2_rebuild::graphwar_event_handler::DISPATCH_NAME_TAGS;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::_scaffold::replay_store::compress_replay;
use gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder;
use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
use gw2_rebuild::graphwar_life_manager::LifeState;
use gw2_rebuild::graphwar_mode_manager::{FunctionMode, GraphwarModeManager};
use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use gw2_rebuild::_scaffold::remote::{ModuleContainerClientRemoteHost, ModuleContainerRemoteHost};
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::{TurnManager, TurnMode};
use gw2_rebuild::_scaffold::turnstate::GameState;
use serde_json::{json, Value};
use std::cell::RefCell;
use std::rc::Rc;

#[path = "support/room_snapshot.rs"]
mod room_snapshot;
use room_snapshot::snapshot;

fn wire(v: &Value) -> GraphwarEvent {
    GraphwarEvent::deserialize(v.to_string().as_bytes()).unwrap()
}

struct Room {
    client: GraphwarGameClient,
    host: ModuleContainerClientRemoteHost,
    ids: IdProbe,
    seen: Rc<RefCell<Vec<Vec<u8>>>>,
}

fn prepare(case: &Value) -> Room {
    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    client.event_handler.process_events();
    let mut host = ModuleContainerClientRemoteHost::new(
        client.event_queue.clone(),
        Rc::downgrade(&client.modules),
    )
    .with_live_lifecycle(true);
    let modules = client.modules.borrow();
    let gsm = modules.get_module::<GraphwarGameStateManager>().unwrap();
    let clock = modules.get_module::<GraphwarTickHandler>().unwrap();
    let grid = modules.get_module::<GraphwarObstacleManager>().unwrap();
    let pos = modules.get_module::<GraphwarPlanePosManager>().unwrap();
    let life = modules.get_module::<LifeState>().unwrap();
    let turns = modules.get_module::<TurnManager>().unwrap();
    let modes = modules.get_module::<GraphwarModeManager>().unwrap();
    drop(modules);
    let seen = Rc::new(RefCell::new(Vec::new()));
    for &(name, _) in DISPATCH_NAME_TAGS {
        let seen = seen.clone();
        client.event_handler.subscribe_to_event(name, Box::new(move |ev| {
            seen.borrow_mut().push(ev.serialize().unwrap());
        }));
    }

    let ids = IdProbe::install(70);
    gsm.borrow_mut().is_server = true;
    gsm.borrow_mut().set_state(GameState::Setup);
    client.event_handler.process_events();
    for connection_id in [11, 12] {
        client
            .event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id }));
        client.event_handler.process_events();
        let request = wire(&json!({"NewPlayerRequest": {"connection_id":connection_id}}));
        host.dispatch_graphwar_event(connection_id, request);
        client.event_handler.process_events();
    }
    if case["ode"] == true {
        modes
            .borrow_mut()
            .set_function_mode(FunctionMode::DiffEqFunction);
    }
    let radius = case["wall"].as_f64().unwrap();
    if radius > 0. {
        let x = case["wall_x"].as_f64().unwrap_or(0.);
        grid.borrow_mut().add_obstacle([x, 0.], radius);
    }
    if case["both"] == true {
        turns
            .borrow_mut()
            .set_turn_mode(TurnMode::SimultaneousTurns);
    }
    for sid in if case["right"] == true {
        [71, 74]
    } else {
        [74, 71]
    } {
        if case["omit_pos"] != true || sid == 74 {
            let input = if sid == 71 {
                &case["shooter"]
            } else {
                &case["target"]
            };
            let point: [f64; 3] = if !input.is_null() {
                serde_json::from_value(input.clone()).unwrap()
            } else if sid == 71 {
                [-4., 0., 0.4]
            } else {
                [4., case["height"].as_f64().unwrap(), 0.4]
            };
            pos.borrow().set_position(sid, point.into());
        }
        life.borrow_mut().set_alive(sid, true, None);
        turns.borrow_mut().set_turn(sid - 1, sid);
    }
    clock
        .borrow_mut()
        .set_tick(case["start"].as_u64().unwrap() as u32);
    gsm.borrow_mut().set_state(GameState::WaitingForFunctions);
    client.event_handler.process_events();
    seen.take();
    Room {
        client,
        host,
        ids,
        seen,
    }
}

fn run(case: &Value, variants: &[Value]) {
    let name = &case["name"];
    let Room {
        mut client,
        mut host,
        ids,
        seen,
    } = prepare(case);
    let modules = client.modules.borrow();
    let gsm = modules.get_module::<GraphwarGameStateManager>().unwrap();
    let clock = modules.get_module::<GraphwarTickHandler>().unwrap();
    let grid = modules.get_module::<GraphwarObstacleManager>().unwrap();
    let turns = modules.get_module::<TurnManager>().unwrap();
    drop(modules);
    // RandomState can choose either turn order. Select the matching Linux
    // observation before firing, and require that order throughout settlement.
    let order = json!(turns.borrow().get_current_turn_soldiers());
    let case = variants
        .iter()
        .find(|v| v["name"] == *name && v["initial"]["pending"] == order)
        .unwrap_or_else(|| panic!("{name} missing order {order}"));
    let state = || snapshot(&gsm.borrow(), &grid.borrow(), &ids);
    assert_eq!(state(), case["initial"], "{name}");
    if let Some(timeout) = case["timeout"].as_u64() {
        turns.borrow_mut().set_end_of_turn_tick(Some(timeout as u32).into());
        client.event_handler.process_events();
        seen.take();
    }
    for (i, step) in case["steps"].as_array().unwrap().iter().enumerate() {
        let context = format!("{name} step {i} {}", step["event"]);
        let input = wire(&step["event"]);
        if let Some(conn) = step["conn"].as_u64() {
            host.dispatch_graphwar_event(conn as u32, input);
        } else if let GraphwarEvent::Tick(t) = input {
            let current_tick = t.current_tick as u32;
            clock.borrow_mut().set_tick(current_tick);
            client
                .event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick }));
        } else {
            panic!("unexpected local event {context}");
        }
        client.event_handler.process_events();
        let mut actual: Vec<Value> = seen
            .take()
            .iter()
            .map(|bytes| serde_json::from_slice(bytes).unwrap())
            .collect();
        let mut expected = step["stream"].as_array().unwrap().clone();
        // The life table has its own hash seed unrelated to the turn table.
        if expected.len() == 3
            && expected[0].get("Tick").is_some()
            && expected[1..].iter().all(|ev| ev.get("LifeInfo").is_some())
        {
            expected[1..].sort_by_key(Value::to_string);
            assert_eq!(actual.len(), expected.len(), "{context}");
            actual[1..].sort_by_key(Value::to_string);
        }
        // The same notification pair was emitted in reverse order with
        // a second original seed. Keep both traces and the exact post-state.
        if let Some(other) = step["alternate"].as_array() {
            assert_eq!(name, "wall_inside");
            assert_eq!(expected.len(), 3);
            assert_eq!(expected[0]["Tick"]["current_tick"], 60);
            assert!(expected[1].get("DestroyObstacle").is_some());
            assert!(expected[2].get("LifeInfo").is_some());
            let mut flipped = expected.clone();
            flipped.swap(1, 2);
            assert_eq!(&flipped, other, "{context}");
            if actual == flipped {
                expected = flipped;
            }
        }
        assert_eq!(actual, expected, "{context}");
        assert_eq!(state(), step["after"], "{context}");
        assert!(client.event_queue.borrow().is_empty());
    }
}

// Only the original probe can change the clock between two lookups in a
// synchronous call. All other rows run with the given RefCell guards held.
#[test]
fn fire_uses_only_the_required_managers() {
    check_result_scopes(true);
}

#[test]
fn execution_uses_only_the_required_managers() {
    check_result_scopes(false);
}

fn check_result_scopes(enter_fire: bool) {
    use gw2_rebuild::graphwar_effect_manager::GraphwarEffectManager;
    use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
    use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
    use gw2_rebuild::graphwar_game_state_manager::ShotResult::*;
    use gw2_rebuild::graphwar_team_manager::TeamTable;
    let cases: Vec<Value> = include_str!("../fixtures/result_scope.jsonl")
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    assert_eq!(cases.len(), 14);
    // result_scope_trace.py drives the tick reads in a separate test process.
    let variable_clock = !enter_fire && std::env::var_os("GW2_RESULT_SCOPE_CLOCK").is_some();
    let mut checked = 0;
    for sample in &cases {
        let name = sample["name"].as_str().unwrap();
        if (name == "varying") != variable_clock || (sample["visits"][0][0] == "fire") != enter_fire {
            continue;
        }
        let both = name == "paired";
        let setup = json!({"wall":0., "start":120, "right":false, "height":0.,
            "both":both, "omit_pos":name.starts_with("missing_"),
            "ode":both || name == "missing_ode"});
        let Room {
            mut client,
            mut host,
            ids,
            seen,
        } = prepare(&setup);
        let modules = client.modules.borrow();
        let gsm = modules.get_module::<GraphwarGameStateManager>().unwrap();
        let grid = modules.get_module::<GraphwarObstacleManager>().unwrap();
        let pos = modules.get_module::<GraphwarPlanePosManager>().unwrap();
        let life = modules.get_module::<LifeState>().unwrap();
        let fx = modules.get_module::<GraphwarEffectManager>().unwrap();
        let registered = modules.get_module::<GraphwarEntityEffectManager>().unwrap();
        let functions = modules.get_module::<GraphwarFunctionManager>().unwrap();
        let teams = modules.get_module::<TeamTable>().unwrap();
        drop(modules);
        let order = json!(&gsm.borrow().pending_fire);
        let case = cases
            .iter()
            .find(|row| row["name"] == name && row["order"] == order)
            .unwrap_or_else(|| panic!("{name}: unobserved initial order {order}"));
        let fire = case["visits"][0][0] == "fire";
        if name == "no_team" {
            teams.borrow_mut().remove_from_team(71);
        }
        if name != "no_text" {
            host.dispatch_graphwar_event(
                11,
                wire(&json!({"FunctionUpdateRequest":{"player_id":70,"function":"0"}})),
            );
        }
        if both {
            host.dispatch_graphwar_event(
                12,
                wire(&json!({"FunctionUpdateRequest":{"player_id":73,"function":"1"}})),
            );
        }
        if !fire {
            pos.borrow().set_position(501, [3., -4., 0.5].into());
            let empty = Path {
                flip: false,
                owner: 71,
                points: vec![],
            };
            let crater = Obstacle {
                owner: 71,
                x: 3.,
                y: 4.,
                index: 62,
            };
            let absent = Hit {
                target: 999,
                index: 91,
            };
            let silent = Hit {
                target: 501,
                index: 58,
            };
            let miss = Miss {
                distance: 0.75,
                owner: 71,
                target: 74,
            };
            let count = Count {
                owner: 71,
                count: 1,
            };
            gsm.borrow_mut().shot_results = match name {
                "empty_path" => vec![empty],
                "wall" => vec![crater],
                "no_position" => vec![absent],
                "no_effect" => vec![silent],
                "ignored" => vec![miss, count],
                "all" | "varying" => vec![
                    miss,
                    empty,
                    Path {
                        flip: false,
                        owner: 99,
                        points: vec![],
                    },
                    absent,
                    silent,
                    Hit {
                        target: 74,
                        index: 150,
                    },
                    crater,
                    count,
                    Path {
                        flip: false,
                        owner: 71,
                        points: vec![(1.25, -2.75).into(); 30],
                    },
                ],
                _ => panic!("{name}"),
            };
        }
        client.event_handler.process_events();
        seen.take();

        {
            let held = |slot| case["held"].as_array().unwrap().contains(&json!(slot));
            let _pos = held(6).then(|| pos.borrow_mut());
            let _functions = held(8).then(|| functions.borrow_mut());
            let _life = held(11).then(|| life.borrow_mut());
            let _grid = held(12).then(|| grid.borrow_mut());
            let _fx = held(14).then(|| fx.borrow_mut());
            let _registered = held(17).then(|| registered.borrow_mut());
            if fire {
                gsm.borrow_mut().fire_functions();
            } else {
                gsm.borrow_mut().execute_results();
            }
        }

        let actual = snapshot(&gsm.borrow(), &grid.borrow(), &ids);
        for key in ["phase", "sync", "triggers"] {
            assert_eq!(actual[key], case[key], "{name} {key}");
        }
        assert_eq!(actual["pending"], case["waiting"], "{name}");
        assert_eq!(actual["shots"], case["results"], "{name}");
        client.event_handler.process_events();
        let events: Vec<Value> = seen
            .take()
            .iter()
            .map(|bytes| serde_json::from_slice(bytes).unwrap())
            .collect();
        assert_eq!(json!(events), case["stream"], "{name}");
        checked += 1;
    }
    let expected = match (enter_fire, variable_clock) {
        (true, _) => 7,
        (false, false) => 6,
        (false, true) => 1,
    };
    assert_eq!(checked, expected);
}

#[test]
fn two_connections_through_shot_ack_execution_and_turn_or_lobby() {
    let cases = include_str!("../fixtures/room_cycle_truth.jsonl")
        .lines()
        .map(|row| serde_json::from_str::<Value>(row).unwrap())
        .collect::<Vec<_>>();
    assert_eq!(cases.len(), 18);
    for case in &cases {
        run(case, &cases);
    }
}

#[test]
fn shooter_immunity_through_room_settlement() {
    let rows = include_str!("../fixtures/shooter_immunity_truth.jsonl")
        .lines()
        .map(|row| serde_json::from_str::<Value>(row).unwrap())
        .collect::<Vec<_>>();
    // The final zero-length input is a separate direct call in the oracle.
    assert_eq!(rows.last().unwrap()["mode"], "synthetic");
    let rooms = &rows[..rows.len() - 1];
    assert_eq!(rooms.len(), 12);
    for row in rooms {
        assert_eq!(row["mode"], "room");
        run(row, rooms);
    }
}

#[test]
fn same_turn_with_early_submission_timeout_and_delayed_ack() {
    let cases = include_str!("../fixtures/early_submit_truth.jsonl")
        .lines()
        .map(|row| serde_json::from_str::<Value>(row).unwrap())
        .collect::<Vec<_>>();
    assert_eq!(cases.len(), 3);
    for case in &cases {
        run(case, &cases);
    }
}

/// JSON from the reference LineEdit, with both orders and the remote
/// submission inserted before, between or after the captured edits.
#[test]
fn original_key_events_back_through_the_room_until_the_next_turn() {
    let cases = include_str!("../fixtures/input_room_truth.jsonl")
        .lines()
        .map(|row| serde_json::from_str::<Value>(row).unwrap())
        .collect::<Vec<_>>();
    assert_eq!(cases.len(), 11);
    for case in &cases {
        run(case, &cases);
    }
}

/// The second player's submission precedes or follows the edit between the two fire requests.
#[test]
fn the_last_submission_before_or_after_an_edit_between_button_callbacks() {
    let cases = include_str!("../fixtures/input_pointer_room.jsonl")
        .lines()
        .map(|row| serde_json::from_str::<Value>(row).unwrap())
        .collect::<Vec<_>>();
    assert_eq!(cases.len(), 4);
    for (pair, name) in cases.chunks_exact(2).zip(["pointer_2", "pointer_3"]) {
        assert_eq!(pair[0]["name"], name);
        assert_eq!(pair[1]["name"], name);
        assert_ne!(pair[0]["initial"]["pending"], pair[1]["initial"]["pending"]);
        run(&pair[0], pair);
    }
}

/// Relay the rebuilt room's own three payloads. Only identity/team/mode setup
/// and the player's requests are supplied by the fixture.
#[test]
fn calculated_points_through_receive_and_recording() {
    use gw2_rebuild::_scaffold::recording::{placement_candidates, recording_views};
    use gw2_rebuild::_scaffold::replaydiff::{Msg, ShotInput};
    use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
    use gw2_rebuild::_scaffold::level_catalog::{place_entity_x_abs, place_entity_y};

    let lines = include_str!("../fixtures/recording_endpoints.jsonl");
    assert_eq!(lines.lines().count(), 16);
    let mut gzip = Vec::new();
    for line in lines.lines() {
        let case: Value = serde_json::from_str(line).unwrap();
        let name = &case["name"];
        let Room {
            mut client,
            mut host,
            ids: _ids,
            seen,
        } = prepare(&case);
        let xy = &case["position"];
        let owner = xy[0].as_u64().unwrap() as u32;
        let x0 = xy[1].as_f64().unwrap();
        let y0 = xy[2].as_f64().unwrap();
        if let Some(draws) = case["draws"].as_array() {
            assert_eq!(
                -place_entity_x_abs(&mut || draws[0].as_u64().unwrap() << 11),
                x0
            );
            assert_eq!(place_entity_y(&mut || draws[1].as_u64().unwrap() << 11), y0);
            let received = &case["decoded"][5]["FunctionPoints"];
            let xs = placement_candidates(received["start_x"].as_f64().unwrap(), false);
            let ys = placement_candidates(received["start_y"].as_f64().unwrap(), true);
            assert_eq!(ys, [y0]);
            assert!(xs.contains(&x0));
            if name.as_str().unwrap().starts_with("ambiguous-") {
                assert_eq!(xs, [-23.72311439353351, -23.723114393533514]);
            } else {
                assert_eq!(xs, [x0]);
            }
        }
        let positions = client
            .modules
            .borrow()
            .get_module::<GraphwarPlanePosManager>()
            .unwrap();
        positions.borrow().set_position(
            owner,
            [xy[1].as_f64().unwrap(), xy[2].as_f64().unwrap(), 0.5].into(),
        );
        client.event_handler.process_events();
        for request in case["requests"].as_array().unwrap() {
            host.dispatch_graphwar_event(request[0].as_u64().unwrap() as u32, wire(&request[1]));
            client.event_handler.process_events();
        }
        let functions = client
            .modules
            .borrow()
            .get_module::<GraphwarFunctionManager>()
            .unwrap();
        let points = functions.borrow().get_function_points(owner).unwrap();
        let digest = room_snapshot::digest(
            points
                .iter()
                .flat_map(|(x, y)| x.to_le_bytes().into_iter().chain(y.to_le_bytes())),
        );
        assert_eq!(
            json!([points.len(), digest]),
            case["path"],
            "{name}: server points"
        );

        let expected = case["packets"].as_array().unwrap();
        let mut packets: Vec<Vec<u8>> = expected[..4]
            .iter()
            .map(|p| p.as_str().unwrap().as_bytes().to_vec())
            .collect();
        for packet in seen.take() {
            let body: Value = serde_json::from_slice(&packet).unwrap();
            if body["FunctionInfo"]["corrected_function"].is_string()
                || body.get("FunctionPoints").is_some()
                || body["EffectInfo"]["effect_type"] == "ExplosionEffect"
            {
                packets.push(packet);
            }
        }
        assert_eq!(packets.len(), expected.len(), "{name}: packet count");
        let mut receiver = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        receiver.start_game_recorder();
        let mut remote = ModuleContainerRemoteHost::new(
            receiver.event_queue.clone(),
            Rc::downgrade(&receiver.modules),
        );
        for _ in 0..3 {
            receiver.tick();
            receiver.event_handler.process_events();
        }
        for (i, packet) in packets.iter().enumerate() {
            assert_eq!(
                std::str::from_utf8(packet).unwrap(),
                expected[i],
                "{name}: wire {i}"
            );
            let event = GraphwarEvent::deserialize(packet).unwrap();
            let decoded: Value = serde_json::from_slice(&event.serialize().unwrap()).unwrap();
            assert_eq!(decoded, case["decoded"][i], "{name}: decoded {i}");
            remote.dispatch_graphwar_event(event);
        }
        receiver.event_handler.process_events();
        let rec = receiver
            .modules
            .borrow()
            .get_module::<GraphwarGameRecorder>()
            .unwrap();
        let plain = rec.borrow().save_game_text();
        assert_eq!(plain, case["plain"], "{name}: JSONL");
        let bytes = compress_replay(plain.as_bytes());
        assert_eq!(
            room_snapshot::digest(bytes.iter().copied()),
            case["compressed"],
            "{name}: gzip"
        );
        gzip.extend(bytes);

        // Compare the isolated projection used by --recording to the actual
        // registered receiver above, including the two ambiguous positions.
        let shot = ShotInput {
            owner: i64::from(owner),
            x0,
            y0,
            flip: case["right"] == true,
            text: case["requests"][0][1]["FunctionUpdateRequest"]["function"]
                .as_str()
                .unwrap()
                .to_owned(),
        };
        let mode = if case["ode"] == true {
            FunctionMode::DiffEqFunction
        } else {
            FunctionMode::NormalFunction
        };
        let msgs: Vec<_> = packets[4..]
            .iter()
            .map(|bytes| Msg::parse_wire(std::str::from_utf8(bytes).unwrap()).unwrap())
            .collect();
        let views = recording_views(&[shot], mode, &msgs).unwrap();
        let recorded: Vec<_> = plain
            .lines()
            .skip(5)
            .map(|s| Msg::parse_line(s).unwrap())
            .collect();
        assert_eq!(views.recorded.len(), recorded.len(), "{name}");
        for (actual, expected) in views.recorded.iter().zip(recorded) {
            assert_eq!(
                (&actual.kind, &actual.body_raw),
                (&expected.kind, &expected.body_raw),
                "{name}"
            );
        }
    }
    if let Some(python) = std::env::var_os("GW2_ORACLE_PYTHON") {
        let output = std::process::Command::new(python)
            .args(["tools/recording_endpoint_oracle.py", "--gzip"])
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        assert_eq!(output.stdout.len(), gzip.len());
        assert_eq!(
            output.stdout.iter().zip(&gzip).position(|(a, b)| a != b),
            None
        );
        eprintln!("{} gzip bytes matched", gzip.len());
    }
}

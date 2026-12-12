//! Native 0x3dee00 → 0x470eb0 → 0x3c2bc0 → 0x472470, followed through
//! the real 0x3d3630 subscriber queue. See tools/room_cycle_oracle.py.
use gw2_rebuild::_scaffold::id_probe::IdProbe;
use gw2_rebuild::graphwar_event::GraphwarEvent;
use gw2_rebuild::graphwar_event_handler::DISPATCH_NAME_TAGS;
use gw2_rebuild::graphwar_event_queue::QueuedEvent;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_state_manager::{GraphwarGameStateManager, ShotResult};
use gw2_rebuild::graphwar_life_manager::LifeState;
use gw2_rebuild::graphwar_mode_manager::{FunctionMode, GraphwarModeManager};
use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use gw2_rebuild::graphwar_remote_event_handler::{
    ModuleContainerClientRemoteHost, queued_event_to_graphwar_event,
};
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::{TurnManager, TurnMode};
use gw2_rebuild::turnstate::GameState;
use serde_json::{Value, json};
use std::cell::RefCell;
use std::rc::Rc;

fn digest(bytes: impl IntoIterator<Item = u8>) -> String {
    let h = bytes.into_iter().fold(0xcbf29ce484222325u64, |h, byte| {
        (h ^ u64::from(byte)).wrapping_mul(0x100000001b3)
    });
    format!("{h:016x}")
}

fn shot(result: &ShotResult) -> Value {
    match result {
        ShotResult::Path { points, owner } => {
            let hash = digest(
                points
                    .iter()
                    .flat_map(|&(x, y)| x.to_le_bytes().into_iter().chain(y.to_le_bytes())),
            );
            json!(["path", owner, points.len(), hash])
        }
        ShotResult::Hit { target, index } => json!(["hit", target, index]),
        ShotResult::Miss {
            owner,
            target,
            distance,
        } => json!(["miss", owner, target, distance.to_bits()]),
        ShotResult::Obstacle { x, y, owner, index } => {
            json!(["obstacle", owner, index, x.to_bits(), y.to_bits()])
        }
        ShotResult::Count { .. } => panic!("count_obstacles is false for 0x470eb0"),
    }
}

fn snapshot(g: &GraphwarGameStateManager, grid: &GraphwarObstacleManager, ids: &IdProbe) -> Value {
    let mut triggers: Vec<_> = g
        .pending_tick_triggers
        .iter()
        .map(|(&tick, group)| (tick, group.len()))
        .collect();
    triggers.sort_unstable();
    let hash = digest(grid.data.lock().unwrap().cells.iter().copied());
    json!({
        "ids":ids.cursor(), "phase":g.state.index(), "turn":g.turn_count,
        "winner":g.winner, "back":g.return_to_setup_tick, "pending":g.pending_fire,
        "sync":g.sync_waiting, "triggers":triggers, "grid":hash,
        "shots":g.shot_results.iter().map(shot).collect::<Vec<_>>()
    })
}

fn wire(v: &Value) -> GraphwarEvent {
    GraphwarEvent::deserialize(v.to_string().as_bytes()).unwrap()
}

fn run(case: &Value, variants: &[Value]) {
    let name = &case["name"];
    let mut client = GraphwarGameClient::new(None, None, || None);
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
        assert!(client.event_handler.subscribe_to_payload(name, move |ev| {
            let event = queued_event_to_graphwar_event(ev).unwrap();
            let value: Value = serde_json::from_slice(&event.serialize().unwrap()).unwrap();
            seen.borrow_mut().push(value);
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
            .add_event(QueuedEvent::NewConnection { connection_id });
        client.event_handler.process_events();
        let request = wire(&json!({"NewPlayerRequest": {"connection_id":connection_id}}));
        host.dispatch_graphwar_event(connection_id, request)
            .unwrap();
        client.event_handler.process_events();
    }
    if case["ode"] == true {
        modes
            .borrow_mut()
            .set_function_mode(FunctionMode::DiffEqFunction);
    }
    let radius = case["wall"].as_f64().unwrap();
    if radius > 0. {
        grid.borrow_mut().add_obstacle([0., 0.], radius);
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
        let (x, y) = if sid == 71 {
            (-4., 0.)
        } else {
            (4., case["height"].as_f64().unwrap())
        };
        if case["omit_pos"] != true || sid == 74 {
            pos.borrow().set_position(sid, [x, y, 0.4]);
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
        turns.borrow_mut().set_end_of_turn_tick(1, timeout as u32);
        client.event_handler.process_events();
        seen.take();
    }
    for (i, step) in case["steps"].as_array().unwrap().iter().enumerate() {
        let context = format!("{name} step {i} {}", step["event"]);
        let input = wire(&step["event"]);
        if let Some(conn) = step["conn"].as_u64() {
            host.dispatch_graphwar_event(conn as u32, input).unwrap();
        } else if let GraphwarEvent::Tick(t) = input {
            let current_tick = t.current_tick as u32;
            clock.borrow_mut().set_tick(current_tick);
            client
                .event_queue
                .borrow_mut()
                .add_event(QueuedEvent::TickEvent { current_tick });
        } else {
            panic!("unexpected local event {context}");
        }
        client.event_handler.process_events();
        let mut actual = seen.take();
        let mut expected = step["stream"].as_array().unwrap().clone();
        // The life table has its own hash seed unrelated to the turn table.
        if expected.len() == 3
            && expected[0].get("Tick").is_some()
            && expected[1..].iter().all(|ev| ev.get("LifeInfo").is_some())
        {
            expected[1..].sort_by_key(Value::to_string);
            actual[1..].sort_by_key(Value::to_string);
        }
        assert_eq!(actual, expected, "{context}");
        assert_eq!(state(), step["after"], "{context}");
        assert!(client.event_queue.borrow().is_empty());
    }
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

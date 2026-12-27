//! Full server broadcasts and independently held dependencies.
use super::{
    axis_mode_from_u8, axis_mode_u8, build_server_event, function_mode_from_u8, function_mode_u8,
    game_state_from_u8, ge, team_from_u8, team_u8, time_mode_from_u8, time_mode_u8, turn_mode_u8,
    GraphwarEvent, GraphwarRemoteEventHandler, OracleCase, OracleQueuedEvent, FUNCTION_POINTS_STEP,
};
use gw2_rebuild::graphwar_color_manager::GraphwarColorManager;
use gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager;
use gw2_rebuild::graphwar_effect_manager::GraphwarEffectManager;
use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
use gw2_rebuild::graphwar_life_manager::GraphwarLifeManager;
use gw2_rebuild::graphwar_mode_manager::GraphwarModeManager;
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_name_manager::GraphwarNameManager;
use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_rank_manager::GraphwarRankManager;
use gw2_rebuild::graphwar_remote_event_handler::ModuleContainerRemoteHost;
use gw2_rebuild::graphwar_remote_event_handler::ServerRemoteLog;
use gw2_rebuild::graphwar_soldier_manager::GraphwarSoldierManager;
use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
use gw2_rebuild::graphwar_team_manager::GraphwarTeamManager;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager;
use serde_json::{json, Value};
use std::cell::RefCell;
use std::collections::BTreeMap;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::rc::Rc;

fn cases() -> Vec<(OracleCase, Value)> {
    let inputs: BTreeMap<_, _> = include_str!("../../fixtures/remote_dispatch_truth.jsonl")
        .lines()
        .map(|s| {
            let c: OracleCase = serde_json::from_str(s).unwrap();
            (c.label, s)
        })
        .collect();
    let rows: Vec<_> = include_str!("../../fixtures/server_delivery.jsonl")
        .lines()
        .map(|line| {
            let row: Value = serde_json::from_str(line).unwrap();
            let case = serde_json::from_str(inputs[row["label"].as_str().unwrap()]).unwrap();
            (case, row)
        })
        .collect();
    assert_eq!(rows.len(), 98);
    rows
}

fn prepare(case: &OracleCase, formula: Option<&str>) -> GraphwarGameClient {
    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    client.event_handler.process_events();
    let setup = &case.setup;
    let get = |key: &str, d: u64| setup[key].as_u64().unwrap_or(d) as u8;
    let gsm = client.get_module::<GraphwarGameStateManager>();
    gsm.borrow_mut().state = game_state_from_u8(get("game_state", 1));
    if let Some(ids) = setup["pending_fire"].as_array() {
        gsm.borrow_mut().pending_fire = ids.iter().map(|v| v.as_u64().unwrap() as u32).collect();
    }
    client
        .get_module::<GraphwarTickHandler>()
        .borrow_mut()
        .set_tick(setup["current_tick"].as_u64().unwrap_or(100) as u32);
    let modes = client.get_module::<GraphwarModeManager>();
    modes.borrow_mut().function_mode = function_mode_from_u8(get("function_mode", 0));
    modes.borrow_mut().axis_mode = axis_mode_from_u8(get("axis_mode", 3));
    modes.borrow_mut().time_mode = time_mode_from_u8(get("time_mode", 1));
    if case.tag == 37 && get("get_team_return", 2) < 2 {
        let owner = case.payload["owner_id"].as_u64().unwrap() as u32;
        client
            .get_module::<GraphwarTeamManager>()
            .borrow_mut()
            .add_to_team(owner, team_from_u8(get("get_team_return", 2)));
    }
    if let Some(text) = formula {
        let owner = case.payload["owner_id"].as_u64().unwrap() as u32;
        client
            .get_module::<GraphwarFunctionManager>()
            .borrow_mut()
            .set_function(owner, "x/16", Some(text));
    }
    for id in setup["pending_deaths"].as_array().into_iter().flatten() {
        client
            .get_module::<GraphwarLifeManager>()
            .borrow_mut()
            .set_queued_death(id.as_u64().unwrap() as u32, 800);
    }
    for hole in setup["queued_destructions"]
        .as_array()
        .into_iter()
        .flatten()
    {
        let [x, y, r]: [f64; 3] = serde_json::from_value(hole.clone()).unwrap();
        client
            .get_module::<GraphwarObstacleManager>()
            .borrow_mut()
            .queue_destroy_obstacle([x, y], r, 800);
    }
    client.event_handler.process_events();
    client
        .event_queue
        .borrow_mut()
        .set_buffering(get("queue_buffering", 0) != 0);
    client
}

fn drain(client: &GraphwarGameClient) -> Value {
    Value::Array(
        client
            .event_queue
            .borrow_mut()
            .drain_entries()
            .iter()
            .map(|e| serde_json::from_slice(&e.serialize().unwrap()).unwrap())
            .collect(),
    )
}

fn digest(points: &[(f64, f64)]) -> Value {
    let mut h = 0xcbf29ce484222325u64;
    for &(x, y) in points {
        for b in x.to_le_bytes().into_iter().chain(y.to_le_bytes()) {
            h = (h ^ b as u64).wrapping_mul(0x100000001b3);
        }
    }
    json!([points.len(), format!("{h:016x}")])
}

#[test]
fn complete_client_receives_each_explicit_server_broadcast() {
    let mut tags = std::collections::BTreeSet::new();
    for (case, row) in cases() {
        let label = &case.label;
        assert_eq!(row["slot"], row["formula"].is_string(), "{label} slot");
        let client = prepare(&case, row["formula"].as_str());
        let mut host = ModuleContainerRemoteHost::new(
            client.event_queue.clone(),
            Rc::downgrade(&client.modules),
        );
        if let Some(word) = row["word"].as_u64() {
            host.set_bot_name_index(word);
        }
        let event = build_server_event(&case);
        assert_eq!(event.wire_tag(), case.tag);
        tags.insert(case.tag);
        host.dispatch_graphwar_event(event);
        assert_eq!(host.lookups, case.modules_queried, "{label} registry order");
        assert_eq!(drain(&client), row["events"], "{label} queue");
        client.event_queue.borrow_mut().send_buffer();
        assert_eq!(drain(&client), row["buffer"], "{label} staged");
        assert_eq!(
            client
                .get_module::<GraphwarTickHandler>()
                .borrow()
                .current_tick,
            row["tick"].as_u64().unwrap() as u32,
            "{label} clock"
        );
        let gsm = client.get_module::<GraphwarGameStateManager>();
        let gsm = gsm.borrow();
        assert_eq!(
            gsm.state,
            game_state_from_u8(row["state"].as_u64().unwrap() as u8),
            "{label} state"
        );
        assert_eq!(json!(gsm.pending_fire), row["pending"], "{label} pending");
        assert_eq!(
            host.connection_removed_logs.len(),
            row["log"].as_array().unwrap().len(),
            "{label} logs"
        );
        if case.tag == 49 {
            let turns = client
                .get_module::<GraphwarTurnManager>()
                .borrow()
                .get_data();
            let turns = turns.lock().unwrap();
            assert_eq!(
                json!([turns.timer_on, turns.end_of_turn_tick]),
                row["timer"],
                "{label} stored timer"
            );
        }
        if case.tag == 37 {
            let owner = case.payload["owner_id"].as_u64().unwrap() as u32;
            let points = client
                .get_module::<GraphwarFunctionManager>()
                .borrow()
                .get_function_points(owner);
            assert_eq!(
                points.as_deref().map(digest).unwrap_or(Value::Null),
                row["points"],
                "{label} trajectory"
            );
        }
    }
    assert_eq!(
        tags.into_iter().collect::<Vec<_>>(),
        super::EXPLICIT_SERVER_TAGS
    );
}

// Use an independent table only for the dispatcher's direct lookups. Nested
// manager calls retain the original client table, as in the Linux guard probe.
fn drive(case: &OracleCase, client: &GraphwarGameClient, name: &str, held: usize) {
    let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    let event = build_server_event(case);
    let receive = || {
        GraphwarRemoteEventHandler::handle_server_remote_event(
            event,
            &client.event_queue,
            &Rc::downgrade(&modules),
        )
    };
    macro_rules! bind {
        ($($kind:ident),+ $(,)?) => {{
            $(
                if name != stringify!($kind) || held != 0 {
                    modules.borrow_mut().add_module(client.get_module::<$kind>());
                }
            )+
            match name {
                $(stringify!($kind) => {
                    let manager = client.get_module::<$kind>();
                    let _shared = (held == 1).then(|| manager.borrow());
                    let _exclusive = (held == 2).then(|| manager.borrow_mut());
                    receive();
                })+
                _ => panic!("unknown manager {name}"),
            }
        }};
    }
    bind!(
        GraphwarColorManager,
        GraphwarComputerPlayerManager,
        GraphwarEffectManager,
        GraphwarEntityEffectManager,
        GraphwarFunctionManager,
        GraphwarGameStateManager,
        GraphwarGraphicsManager,
        GraphwarLifeManager,
        GraphwarModeManager,
        GraphwarNameManager,
        GraphwarObstacleManager,
        GraphwarPlanePosManager,
        GraphwarPlayerManager,
        GraphwarRankManager,
        GraphwarSoldierManager,
        GraphwarTargetManager,
        GraphwarTeamManager,
        GraphwarTickHandler,
        GraphwarTurnManager
    );
}

#[test]
fn incoming_broadcast_observes_the_original_manager_borrows() {
    let mut failures = Vec::new();
    let mut trials = 0;
    for (case, row) in cases() {
        for (name, expected) in row["guards"].as_object().unwrap() {
            for (held, want) in expected.as_array().unwrap().iter().enumerate() {
                let client = prepare(&case, row["formula"].as_str());
                let outcome = catch_unwind(AssertUnwindSafe(|| drive(&case, &client, name, held)));
                let actual = match outcome {
                    Ok(()) => "ok",
                    Err(payload) => {
                        let msg = payload
                            .downcast_ref::<String>()
                            .map(String::as_str)
                            .or_else(|| payload.downcast_ref::<&str>().copied())
                            .unwrap_or("non-string panic");
                        if msg.contains("already mutably borrowed") {
                            "read"
                        } else if msg.contains("already borrowed") {
                            "write"
                        } else if msg.contains("Option::unwrap()") {
                            "missing"
                        } else {
                            panic!("{} {name} {held}: {msg}", case.label);
                        }
                    }
                };
                if actual != want.as_str().unwrap() {
                    failures.push(format!(
                        "{} {name} {held} got {actual}, want {want}",
                        case.label
                    ));
                }
                trials += 1;
            }
        }
    }
    assert_eq!(trials, 336);
    assert!(failures.is_empty(), "{failures:?}");
}

// Compare the old call-level trace with observable arguments and mutations of
// real managers. An absent RemoveTeam entry emits nothing, so install it here.
fn wire_args(e: &GraphwarEvent) -> (String, Value) {
    let data: Value = serde_json::from_slice(&e.serialize().unwrap()).unwrap();
    let (name, value) = data.as_object().unwrap().iter().next().unwrap();
    let mut v = value.clone();
    match e {
        GraphwarEvent::TeamInfo(e) => v["team"] = json!(team_u8(e.team)),
        GraphwarEvent::GameStateInfo(e) => v["game_state"] = json!(e.game_state.as_u8()),
        GraphwarEvent::EffectInfo(e) => v["effect_type"] = json!(e.effect_type.code()),
        GraphwarEvent::EntityEffectInfo(e) => v["effect_type"] = json!(e.effect_type.code()),
        GraphwarEvent::TurnModeInfo(e) => v["turn_mode"] = json!(turn_mode_u8(e.turn_mode)),
        GraphwarEvent::ColorInfo(_) => {
            let color = v.as_object_mut().unwrap().remove("color").unwrap();
            v.as_object_mut()
                .unwrap()
                .extend(color.as_object().unwrap().clone());
        }
        _ => {}
    }
    (name.to_owned(), v)
}

fn inlined(e: &GraphwarEvent) -> (u16, String, Value) {
    let (name, args) = wire_args(e);
    let fields = match e {
        GraphwarEvent::ConnectedToServer(e) => json!({"u32_0":e.connection_id}),
        GraphwarEvent::PlayerInfo(e) => json!({"u32_0":e.player_id,"u32_1":e.connection_id}),
        GraphwarEvent::EntityRemoved(e) => json!({"u32_0":e.entity_id}),
        GraphwarEvent::SoldierInfo(e) => json!({"u32_0":e.soldier_id,"u32_1":e.player_id}),
        GraphwarEvent::TargetInfo(e) => json!({"u32_0":e.target_id}),
        GraphwarEvent::FunctionFire(e) => json!({"u32_0":e.soldier_id}),
        GraphwarEvent::AxisModeInfo(e) => json!({"u8_0":axis_mode_u8(e.axis_mode)}),
        GraphwarEvent::FunctionModeInfo(e) => json!({"u8_0":function_mode_u8(e.function_mode)}),
        GraphwarEvent::TimeModeInfo(e) => json!({"u8_0":time_mode_u8(e.time_mode)}),
        GraphwarEvent::TurnCountInfo(e) => json!({"u32_0":e.turn_count}),
        GraphwarEvent::LockInfo(e) => json!({"u8_0":u8::from(e.lock)}),
        _ => args,
    };
    (e.wire_tag(), name, fields)
}

// Project observable effects back to the old manager-stub fixture. The native
// delivery trace independently checks calls, guards and the pre-clip samples.
fn projected_calls(
    case: &OracleCase,
    client: &GraphwarGameClient,
    events: &[GraphwarEvent],
) -> Vec<(&'static str, Value)> {
    let get_id = |key: &str| case.payload[key].as_u64().unwrap() as u32;
    if case.tag == 10 {
        let bots = client.get_module::<GraphwarComputerPlayerManager>();
        let p = bots.borrow().get(get_id("player_id")).unwrap().params;
        return vec![(
            "GraphwarComputerPlayerManager::add_computer_player",
            json!({
                "player_id": get_id("player_id"), "level": p.level,
                "elite_count": p.elite_count,
                "per_slot_individuals": p.per_slot_individuals,
                "limit": p.limit
            }),
        )];
    }
    if case.tag == 37 {
        let owner = get_id("owner_id");
        let functions = client.get_module::<GraphwarFunctionManager>();
        let f = functions.borrow();
        let team = client
            .get_module::<GraphwarTeamManager>()
            .borrow()
            .get_team(owner);
        let mut result = vec![
            (
                "GraphwarFunctionManager::get_function",
                json!({"owner_id":owner,"returned_some":f.get_function(owner).is_some()}),
            ),
            (
                "GraphwarTeamManager::get_team",
                json!({"entity_id":owner,"returned":team.map(team_u8).unwrap_or(2)}),
            ),
        ];
        if let Some(points) = f.get_function_points(owner) {
            let mode = client
                .get_module::<GraphwarModeManager>()
                .borrow()
                .get_function_mode();
            result.push((
                "GraphwarShotCalculator::calculate_function",
                json!({
                    "team": team_u8(team.unwrap()), "function_mode": function_mode_u8(mode),
                    "start_x": case.payload["start_x"], "start_y": case.payload["start_y"],
                    "step": FUNCTION_POINTS_STEP
                }),
            ));
            result.push((
                "GraphwarFunctionManager::set_function_points",
                json!({"owner_id":owner,"points":points}),
            ));
        }
        return result;
    }
    events
        .iter()
        .filter_map(|e| {
            let (_, mut args) = wire_args(e);
            let method = match e {
                GraphwarEvent::GameStateInfo(_) => "GraphwarGameStateManager::set_state",
                GraphwarEvent::PlayerInfo(_) => "GraphwarPlayerManager::add_player[inlined]",
                GraphwarEvent::SoldierInfo(_) => "GraphwarSoldierManager::add_soldier[inlined]",
                GraphwarEvent::TargetInfo(_) => "GraphwarTargetManager::add_target[inlined]",
                GraphwarEvent::TeamInfo(_) => "GraphwarTeamManager::add_to_team",
                GraphwarEvent::RemoveTeam(_) => "GraphwarTeamManager::remove_from_team",
                GraphwarEvent::PosInfo(_) => "GraphwarPlanePosManager::set_position",
                GraphwarEvent::LifeInfo(life) => {
                    args["death_tick"] = json!(client
                        .get_module::<GraphwarLifeManager>()
                        .borrow()
                        .get_death_tick(life.entity_id));
                    "GraphwarLifeManager::set_alive"
                }
                GraphwarEvent::LifeQueuedDeath(_) => "GraphwarLifeManager::set_queued_death",
                GraphwarEvent::FunctionInfo(_) => "GraphwarFunctionManager::set_function",
                GraphwarEvent::FunctionActive(_) => {
                    "GraphwarFunctionManager::set_function_active_tick"
                }
                GraphwarEvent::ClearObstacles(_) => "GraphwarObstacleManager::clear_obstacles",
                GraphwarEvent::AddObstacle(_) => "GraphwarObstacleManager::add_obstacle",
                GraphwarEvent::DestroyObstacle(_) => "GraphwarObstacleManager::destroy_obstacle",
                GraphwarEvent::QueueDestroyObstacle(_) => {
                    "GraphwarObstacleManager::queue_destroy_obstacle"
                }
                GraphwarEvent::TurnInfo(_) => "GraphwarTurnManager::set_turn",
                GraphwarEvent::EffectInfo(_) => "GraphwarEffectManager::add_effect[inlined]",
                GraphwarEvent::TurnModeInfo(_) => "GraphwarTurnManager::set_turn_mode",
                GraphwarEvent::EndOfTurnInfo(_) => {
                    let data = client
                        .get_module::<GraphwarTurnManager>()
                        .borrow()
                        .get_data();
                    let data = data.lock().unwrap();
                    args = json!({"timer_on":data.timer_on,"tick":data.end_of_turn_tick});
                    "GraphwarTurnManager::set_end_of_turn_tick"
                }
                GraphwarEvent::SkinGraphicsInfo(_) => "GraphwarGraphicsManager::set_skin_graphics",
                GraphwarEvent::FaceGraphicsInfo(_) => "GraphwarGraphicsManager::set_face_graphics",
                GraphwarEvent::HatGraphicsInfo(_) => "GraphwarGraphicsManager::set_hat_graphics",
                GraphwarEvent::EntityEffectInfo(_) => {
                    "GraphwarEntityEffectManager::set_entity_effect[inlined]"
                }
                GraphwarEvent::NameInfo(_) => "GraphwarNameManager::set_name",
                GraphwarEvent::ColorInfo(_) => "GraphwarColorManager::set_color[inlined]",
                GraphwarEvent::RankInfo(_) => "GraphwarRankManager::set_rank",
                _ => return None,
            };
            Some((method, args))
        })
        .collect()
}

fn inline_writes(case: &OracleCase, client: &GraphwarGameClient) -> BTreeMap<String, Value> {
    let gsm = client.get_module::<GraphwarGameStateManager>();
    let gsm = gsm.borrow();
    let modes = client.get_module::<GraphwarModeManager>();
    let modes = modes.borrow();
    let tick = client
        .get_module::<GraphwarTickHandler>()
        .borrow()
        .current_tick;
    let entry = match case.tag {
        2 if Some(tick as u64) != case.setup["current_tick"].as_u64() => {
            ("tick_handler.current_tick", json!(tick))
        }
        6 => (
            "gsm.disconnection_reason",
            json!(gsm.get_disconnect_reason()),
        ),
        29 => ("gsm.game_name", json!(gsm.game_name)),
        33 => ("gsm.pending_fire", json!(gsm.pending_fire)),
        45 => (
            "mode_manager.axis_mode",
            json!(axis_mode_u8(modes.axis_mode)),
        ),
        46 => (
            "mode_manager.function_mode",
            json!(function_mode_u8(modes.function_mode)),
        ),
        48 => (
            "mode_manager.time_mode",
            json!(time_mode_u8(modes.time_mode)),
        ),
        57 => ("gsm.turn_limit", json!(gsm.turn_limit)),
        58 => ("gsm.turn_count", json!(gsm.turn_count)),
        69 => ("gsm.lock", json!(gsm.lock)),
        _ => return BTreeMap::new(),
    };
    BTreeMap::from([(entry.0.into(), entry.1)])
}

#[test]
fn all_133_machine_code_oracle_cases_match_handle_server_remote_event() {
    let inputs = include_str!("../../fixtures/remote_dispatch_truth.jsonl");
    assert_eq!(inputs.lines().count(), 133);
    for line in inputs.lines() {
        let case: OracleCase = serde_json::from_str(line).unwrap();
        let label = format!("{} ({})", case.label, case.event);
        let slot = case.tag == 36 || case.setup["has_function"] == true;
        let client = prepare(&case, slot.then_some("0"));
        if case.tag == 25 {
            let id = case.payload["entity_id"].as_u64().unwrap() as u32;
            client
                .get_module::<GraphwarTeamManager>()
                .borrow_mut()
                .add_to_team(id, team_from_u8(0));
            client.event_queue.borrow_mut().clear();
        }
        let mut host = ModuleContainerRemoteHost::new(
            client.event_queue.clone(),
            Rc::downgrade(&client.modules),
        );
        if let Some(pts) = case.setup["calc_points"].as_array() {
            host.supply_samples(serde_json::from_value(json!(pts)).unwrap());
        }
        let event = build_server_event(&case);
        assert_eq!(event.wire_tag(), case.tag, "{label}");
        host.dispatch_graphwar_event(event);
        assert_eq!(host.lookups, case.modules_queried, "{label} manager order");
        let events = {
            let mut q = client.event_queue.borrow_mut();
            q.send_buffer();
            q.drain_entries()
        };
        let want: Vec<_> = case
            .calls
            .iter()
            .map(|c| (c.method.as_str(), c.args.clone()))
            .collect();
        assert_eq!(
            projected_calls(&case, &client, &events),
            want,
            "{label} manager arguments"
        );
        assert_eq!(
            inline_writes(&case, &client),
            case.inline_writes,
            "{label} writes"
        );

        let queue = |a: &[OracleQueuedEvent]| {
            a.iter()
                .map(|e| (e.tag, e.event.clone(), e.payload.clone()))
                .collect::<Vec<_>>()
        };
        let mut direct = Vec::new();
        let mut emitted = Vec::new();
        for event in &events {
            match event.wire_tag() {
                7 | 14 | 71 => direct.push(inlined(event)),
                13 | 15 | 23 | 29 | 33 | 44 | 45 | 46 | 48 | 56 | 57 | 58 | 61 | 69 => {
                    emitted.push(inlined(event))
                }
                _ => {}
            }
        }
        assert_eq!(direct, queue(&case.direct_queue), "{label} direct");
        assert_eq!(emitted, queue(&case.emitted_events), "{label} inline");

        let mut logs = Vec::new();
        for reason in &host.connection_removed_logs {
            let line = ServerRemoteLog::ConnectionRemoved(reason.as_deref()).format_line("UTC");
            assert!(line.contains(".rs:465 - "));
            logs.push(("connection_removed_log", "line_465"));
        }
        for event in &host.unhandled_events {
            assert_eq!(event.wire_tag(), case.tag);
            let line = ServerRemoteLog::UnhandledEvent(*event).format_line("UTC");
            assert!(line.contains(".rs:129 - "));
            logs.push(("default_unhandled", "line_129"));
        }
        assert_eq!(
            logs,
            case.logs
                .iter()
                .map(|l| (l.kind.as_str(), l.loc.as_str()))
                .collect::<Vec<_>>(),
            "{label} diagnostics"
        );
    }
}

fn clip(
    team: u8,
    owner: u32,
    start_x: f64,
    end_x: f64,
    samples: Option<Vec<(f64, f64)>>,
) -> Vec<(f64, f64)> {
    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let functions = client.get_module::<GraphwarFunctionManager>();
    functions.borrow_mut().set_function(owner, "0", Some("0"));
    client
        .get_module::<GraphwarModeManager>()
        .borrow_mut()
        .function_mode = function_mode_from_u8(0);
    client
        .get_module::<GraphwarTeamManager>()
        .borrow_mut()
        .add_to_team(owner, team_from_u8(team));
    let mut host =
        ModuleContainerRemoteHost::new(client.event_queue.clone(), Rc::downgrade(&client.modules));
    if let Some(input) = samples {
        host.supply_samples(input);
    }
    host.dispatch_graphwar_event(GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
        owner_id: owner,
        start_x,
        start_y: 0.0,
        end_x,
    }));
    let saved = functions
        .borrow()
        .get_function_points(owner)
        .expect("points not stored");
    saved
}

#[test]
fn function_points_uses_real_shot_calculator_and_directional_clip() {
    for (team, owner, start, end) in [(0, 230, -2.0f64, 1.0f64), (1, 231, 2.0, -1.0)] {
        let saved = clip(team, owner, start, end, None);
        assert!(saved.len() > 250 && saved.len() < 350);
        assert_eq!(saved[0], (start, 0.));
        assert!(saved
            .iter()
            .all(|&(x, _)| (start.min(end)..=start.max(end)).contains(&x)));
    }
}

#[test]
fn function_points_preserve_original_clip_bits_in_both_directions() {
    #[derive(serde::Deserialize)]
    struct Clip {
        lo: u64,
        hi: u64,
        points: Vec<[u64; 2]>,
        saved: Vec<[u64; 2]>,
    }
    let cases = include_str!("../../fixtures/function_sync_truth.jsonl");
    assert_eq!(cases.lines().count(), 10);
    for (i, line) in cases.lines().enumerate() {
        let case: Clip = serde_json::from_str(line).unwrap();
        for (team, start, end) in [(0, case.lo, case.hi), (1, case.hi, case.lo)] {
            let raw = case
                .points
                .iter()
                .map(|&[x, y]| (f64::from_bits(x), f64::from_bits(y)))
                .collect();
            let saved = clip(
                team,
                107,
                f64::from_bits(start),
                f64::from_bits(end),
                Some(raw),
            );
            let bits: Vec<_> = saved
                .into_iter()
                .map(|(x, y)| [x.to_bits(), y.to_bits()])
                .collect();
            assert_eq!(bits, case.saved, "case {i}, team {team}");
        }
    }
}

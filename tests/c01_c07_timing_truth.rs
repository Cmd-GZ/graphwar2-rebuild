//! C-01 / C-07 / C-11 execution timing, raw stop coordinates, deferred exact-tick commit,
//! GSM result ordering, and FunctionHistoryRecorder tag-35 truth verification.
//!
//! External truth fixtures:
//! - `fixtures/windows_execution_timing_truth.json` (verified identical on Linux, Android arm64,
//!   and Windows 2.0.60 binaries).

use std::cell::RefCell;
use std::rc::Rc;

use gw2_rebuild::function_history_recorder::{
    FunctionData, History, EVENT_FUNCTION_INFO_TAG, SUBSCRIPTION_NAME,
};
use gw2_rebuild::game::{self, GraphwarGameStateManager, Match, Submission};
use gw2_rebuild::graphwar_effect_manager::GraphwarEffectManager;
use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_game_state_manager::ShotResult;
use gw2_rebuild::graphwar_life_manager::LifeState;
use gw2_rebuild::graphwar_mode_manager::{FunctionMode, GraphwarModeManager};
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_obstacle_manager::ObstacleTable;
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use gw2_rebuild::graphwar_shot_calculator::settle::{self, Hit, Target};
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use gw2_rebuild::graphwar_turn_manager::{TurnManager, TurnMode};
use gw2_rebuild::server::RoomState;
use gw2_rebuild::turnstate::GameState;
use serde_json::Value;

fn truth() -> Value {
    serde_json::from_str(include_str!("../fixtures/windows_execution_timing_truth.json")).unwrap()
}

fn f64_hex(value: &Value) -> f64 {
    f64::from_bits(u64::from_str_radix(value.as_str().unwrap(), 16).unwrap())
}

fn room(ode: bool) -> RoomState {
    RoomState {
        room_name: "C-01 Timing Truth".into(),
        game_state: "ExecutingResults".into(),
        axis_mode: "EveryUnit".into(),
        function_mode: if ode { "DiffEqFunction" } else { "NormalFunction" }.into(),
        turn_mode: "SequentialTurns".into(),
        time_mode: "TimerInf".into(),
    }
}

fn messages(text: &[String], name: &str) -> Vec<Value> {
    text.iter()
        .map(|line| serde_json::from_str::<Value>(line).unwrap())
        .filter_map(|value| value.get(name).cloned())
        .collect()
}

/// 1. Real captured inputs reproduce exact A/D/H/E ticks and commit deaths/holes ONLY on exact tick.
#[test]
fn real_captured_inputs_reproduce_future_ticks_and_exact_bucket_commit() {
    let data = truth();
    for case in data["cases"].as_array().unwrap() {
        let id = case["owner_id"].as_i64().unwrap();
        let x = f64_hex(&case["start_bits"][0]);
        let y = f64_hex(&case["start_bits"][1]);
        let mut soldiers = vec![Target { id, x, y, radius: 0.5 }];
        if let Some(target) = case["target_id"].as_i64() {
            soldiers.push(Target {
                id: target,
                x: f64_hex(&case["target_bits"][0]),
                y: f64_hex(&case["target_bits"][1]),
                radius: f64_hex(&case["target_radius_bits"]),
            });
        }
        let circles = data["sources"][case["source"].as_str().unwrap()]["obstacle_snapshot"]
            ["circles"]
            .as_array()
            .unwrap()
            .iter()
            .map(|c| {
                (
                    c[0].as_f64().unwrap(),
                    c[1].as_f64().unwrap(),
                    c[2].as_f64().unwrap(),
                )
            })
            .collect();
        let mut game = Match::new(room(case["ode"] == 1), circles, soldiers, (0, 0));
        let shot = Submission {
            owner_id: id,
            function_text: case["raw_function"].as_str().unwrap(),
            x0: x,
            y0: y,
            flip: case["flip"] == 1,
        };
        let outcomes = game.fire_functions(&[shot]);
        let outcome = &outcomes[0];
        let expected = &case["expected_sampler"];
        assert_eq!(
            outcome.points.len(),
            expected["full_length"].as_u64().unwrap() as usize,
            "{} full sample len",
            case["id"]
        );
        assert_eq!(
            outcome.retained_len,
            expected["retained_length"].as_u64().unwrap() as usize,
            "{} retained len",
            case["id"]
        );
        assert_eq!(
            outcome.stop.0.to_bits(),
            f64_hex(&expected["retained_end_bits"][0]).to_bits()
        );
        assert_eq!(
            outcome.stop.1.to_bits(),
            f64_hex(&expected["retained_end_bits"][1]).to_bits()
        );
        if let Some(index) = expected["first_hit_index"].as_u64() {
            assert_eq!(outcome.hits[0].index, index as usize);
        }

        let tick = case["derived"]["execution_tick"].as_u64().unwrap() as u32;
        let before_mask = game.obstacle_mask().to_vec();
        let wire = game.execute_results(&[shot], &outcomes, i64::from(tick));

        let active = messages(&wire, "FunctionActive");
        assert_eq!(active[0]["active_tick"], case["observed_wire"]["activation_tick"]);
        let explosion = messages(&wire, "EffectInfo")
            .into_iter()
            .find(|event| event["effect_type"] == "ExplosionEffect")
            .unwrap();
        assert_eq!(
            explosion["start_tick"],
            case["observed_wire"]["explosion_tick"]
        );

        if let Some(target) = case["target_id"].as_i64() {
            let expected_death = case["observed_wire"]["death_tick"].as_u64().unwrap() as u32;
            assert_eq!(messages(&wire, "LifeQueuedDeath")[0]["tick"], expected_death);
            assert_eq!(game.life().get_alive(target as u32), Some(true));
            assert_eq!(game.life().get_death_tick(target as u32), None);
            for current in tick + 1..expected_death {
                assert!(messages(&game.handle_tick(i64::from(current)), "LifeInfo").is_empty());
            }
            assert_eq!(game.life().get_alive(target as u32), Some(true));
            let due = game.handle_tick(i64::from(expected_death));
            assert_eq!(
                messages(&due, "LifeInfo"),
                vec![serde_json::json!({"entity_id": target, "alive": false})]
            );
            assert_eq!(game.life().get_alive(target as u32), Some(false));
            assert_eq!(game.life().get_death_tick(target as u32), Some(expected_death));
            assert!(messages(&game.handle_tick(i64::from(expected_death)), "LifeInfo").is_empty());
        } else {
            let hole_tick = case["observed_wire"]["hole_tick"].as_u64().unwrap() as u32;
            assert_eq!(
                messages(&wire, "QueueDestroyObstacle")[0]["tick"],
                hole_tick
            );
            assert_eq!(
                game.obstacle_mask(),
                before_mask,
                "queueing must not carve live terrain early"
            );
            for current in tick + 1..hole_tick {
                assert!(game.handle_tick(i64::from(current)).is_empty());
            }
            assert_eq!(game.obstacle_mask(), before_mask);
            assert_eq!(
                messages(&game.handle_tick(i64::from(hole_tick)), "DestroyObstacle").len(),
                1
            );
            assert_ne!(game.obstacle_mask(), before_mask);
        }
    }
}

/// 2. Wrapping u32 arithmetic controls for A, H, E, and F (including u32::MAX wrap and Istop mod 30 == 29).
#[test]
fn wrapping_u32_timing_formulas_match_all_boundary_controls() {
    let data = truth();
    let mask = gw2_rebuild::plane::empty_mask();
    for case in data["arithmetic_controls"].as_array().unwrap() {
        let tick = case["T"].as_u64().unwrap() as u32;
        let outcomes: Vec<_> = case["present_lengths"]
            .as_array()
            .unwrap()
            .iter()
            .map(|length| {
                let points = vec![(0.0, 0.0); length.as_u64().unwrap() as usize];
                settle::resolve_points(&mask, &[], &points)
            })
            .collect();
        assert_eq!(
            game::function_activation_tick(tick),
            case["activation"].as_u64().unwrap() as u32
        );
        assert_eq!(
            game::execution_end_tick(tick, &outcomes),
            case["finish"].as_u64().unwrap() as u32
        );
    }
    for case in data["hole_explosion_boundary_controls"].as_array().unwrap() {
        let tick = case["T"].as_u64().unwrap() as u32;
        assert_eq!(
            game::indexed_result_tick(tick, case["stop_index"].as_u64().unwrap() as usize),
            case["hole"].as_u64().unwrap() as u32
        );
        assert_eq!(
            game::indexed_result_tick(tick, case["retained_L"].as_u64().unwrap() as usize),
            case["explosion"].as_u64().unwrap() as u32
        );
    }
}

/// 3. SampleInterleaved loop nesting: outer I, inner shot order; same-I scratch hole visibility.
#[test]
fn sample_interleaved_same_index_visibility_and_loop_order_counterexample() {
    let mut mask = gw2_rebuild::plane::empty_mask();
    gw2_rebuild::plane::rasterize(&mut mask, 0.0, 0.0, 0.1, 0);
    let before = mask.clone();

    // Same-index: first shot hits (0,0) at I=0 and digs scratch hole; second passes through at I=0.
    let first = [(0.0, 0.0), (2.0, 0.0)];
    let second = [(0.0, 0.0), (1.0, 0.0)];
    let outcomes = settle::resolve_points_interleaved(
        &mask,
        &[],
        &[(first.as_slice(), Some(99)), (second.as_slice(), Some(1))],
        true,
    );
    assert!(outcomes[0].blocked);
    assert_eq!(outcomes[0].stop_index, Some(0));
    assert!(!outcomes[1].blocked);
    assert_eq!(outcomes[1].stop, (1.0, 0.0));
    assert_eq!(mask, before, "scratch carving must not mutate live mask");

    // Loop-order counterexample: I=1 second-shot hole is carved before I=2 first-shot lookup.
    let shot_a = [(-2.0, 1.0), (-2.0, 1.0), (0.0, 0.0)];
    let shot_b = [(-2.0, 0.0), (0.0, 0.0), (2.0, 0.0)];
    let victim = Target { id: 70001, x: 2.0, y: 0.0, radius: 0.25 };
    let out2 = settle::resolve_points_interleaved(
        &mask,
        &[victim],
        &[(shot_a.as_slice(), Some(1)), (shot_b.as_slice(), Some(2))],
        true,
    );
    assert!(!out2[0].blocked);
    assert_eq!(out2[0].retained_len, 3);
    assert!(out2[1].blocked);
    assert_eq!(out2[1].stop_index, Some(1));
    assert_eq!(out2[1].retained_len, 2);
    assert!(out2[1].killed.is_empty(), "entity hit scan uses retained prefix only");
}

/// 4. Raw out.stop coordinates on huge-slope and malformed shots (no printed-text re-evaluation).
#[test]
fn raw_stop_coordinates_used_for_huge_slope_and_malformed_shots() {
    // (a) Direct emitter test: raw stop y disagrees with re-evaluating "0".
    let mut mask = gw2_rebuild::plane::empty_mask();
    gw2_rebuild::plane::rasterize(&mut mask, 1.0, 3.125, 0.1, 0);
    let outcome = settle::resolve_points(&mask, &[], &[(0.0, 0.0), (1.0, 3.125)]);
    assert!(outcome.blocked);
    let shot = Submission {
        owner_id: 1,
        function_text: "0",
        x0: 0.0,
        y0: 0.0,
        flip: false,
    };
    let mut game = Match::new(room(false), vec![], vec![], (0, 0));
    let wire = game.execute_results(&[shot], &[outcome], 100);
    assert_eq!(messages(&wire, "QueueDestroyObstacle")[0]["pos_y"], 3.125);
    let explosion = messages(&wire, "EffectInfo")
        .into_iter()
        .find(|e| e["effect_type"] == "ExplosionEffect")
        .unwrap();
    assert_eq!(explosion["pos_y"], 3.125);

    // (b) Huge-slope 1-point shot (the exact failure mode that broke legacy hole_point on 6 replays):
    // ConvPredictor under SampleInterleaved must emit raw (x0, y0) for ExplosionEffect without
    // catastrophic IEEE-754 cancellation from re-evaluating the printed function.
    let mut pred = gw2_rebuild::_scaffold::diffconv::ConvPredictor::new(
        &[],
        vec![Target { id: 1, x: -7.123456, y: 2.345678, radius: 0.5 }],
        gw2_rebuild::graphwar_path_calculator::Mode::Normal,
    );
    let (wire_huge, out_huge) = pred.fire(
        1,
        "-9999999999999999999999999x",
        -7.123456,
        2.345678,
        false,
        1000,
    );
    let exp_huge = messages(&wire_huge, "EffectInfo")
        .into_iter()
        .find(|e| e["effect_type"] == "ExplosionEffect")
        .unwrap();
    assert_eq!(
        exp_huge["pos_x"].as_f64().unwrap().to_bits(),
        out_huge.stop.0.to_bits()
    );
    assert_eq!(
        exp_huge["pos_y"].as_f64().unwrap().to_bits(),
        out_huge.stop.1.to_bits()
    );

    // (c) Malformed extra-`)` shot (the other 4 replay gains in batch_conv 637 -> 647):
    let (wire_mal, out_mal) = pred.fire(
        1,
        "sin(x)))+3",
        -7.123456,
        2.345678,
        false,
        1000,
    );
    let exp_mal = messages(&wire_mal, "EffectInfo")
        .into_iter()
        .find(|e| e["effect_type"] == "ExplosionEffect")
        .unwrap();
    assert_eq!(
        exp_mal["pos_x"].as_f64().unwrap().to_bits(),
        out_mal.stop.0.to_bits()
    );
    assert_eq!(
        exp_mal["pos_y"].as_f64().unwrap().to_bits(),
        out_mal.stop.1.to_bits()
    );
}

/// 5. C-11 tie-break truth: stable sort strictly on unsigned u32 sample index I with zero secondary key.
#[test]
fn c11_death_sort_is_stable_strictly_on_u32_sample_index_with_first_occurrence_dedup() {
    let input = [
        (10, 200),
        (11, 20),
        (10, 30),
        (12, 20),
        (13, 31),
        (14, 0),
        (15, u32::MAX),
    ];
    let mask = gw2_rebuild::plane::empty_mask();
    let mut outcome = settle::resolve_points(&mask, &[], &[]);
    outcome.hits = input
        .iter()
        .enumerate()
        .map(|(order, &(id, index))| Hit {
            id,
            index: index as usize,
            arc: (input.len() - order) as f64, // intentionally inverted vs index
        })
        .collect();
    let mut game = Match::new(room(false), vec![], vec![], (0, 0));
    let wire = game.execute_results(&[], &[outcome], 100);
    let records = messages(&wire, "LifeQueuedDeath");
    let ids: Vec<i64> = records
        .iter()
        .map(|r| r["entity_id"].as_i64().unwrap())
        .collect();
    assert_eq!(ids, vec![14, 11, 12, 10, 13, 15]);
    assert_eq!(
        records[3]["tick"], 161,
        "id 10 must retain lowest index 30 (tick 161) rather than earlier-input index 200"
    );

    // Simultaneous two-shot tie on the same victim at the exact same sample index I:
    // outer shot order is preserved by stable sort, so the earlier shot's record wins dedup.
    let mut out_a = settle::resolve_points(&mask, &[], &[]);
    out_a.hits = vec![Hit { id: 42, index: 50, arc: 99.0 }, Hit { id: 99, index: 50, arc: 99.0 }];
    let mut out_b = settle::resolve_points(&mask, &[], &[]);
    out_b.hits = vec![Hit { id: 42, index: 50, arc: 1.0 }, Hit { id: 77, index: 50, arc: 1.0 }];
    let wire_tie = game.execute_results(&[], &[out_a, out_b], 200);
    let tie_ids: Vec<i64> = messages(&wire_tie, "LifeQueuedDeath")
        .iter()
        .map(|r| r["entity_id"].as_i64().unwrap())
        .collect();
    assert_eq!(
        tie_ids,
        vec![42, 99, 77],
        "equal u32 index must preserve shot order (42, 99 before 77) and dedup 42 once"
    );
}

/// 6. GSM `fire_functions_on_container` retains `Obstacle`, `Hit`, `Miss` and `Path` matching binary.
#[test]
fn gsm_fire_functions_on_container_appends_hole_then_death_then_function_result() {
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let container = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    let mut handler = gw2_rebuild::graphwar_event_handler::GraphwarEventHandler::new(queue.clone());
    let manager = GraphwarGameStateManager::new(
        &mut handler, queue.clone(), Rc::downgrade(&container), true,
    );
    let mut gsm = manager.borrow_mut();
    gsm.players = vec![1, 2];

    let mut turns = TurnManager::default();
    turns.set_turn_mode(TurnMode::SimultaneousTurns);
    turns.set_turn(1, 10);
    turns.set_turn(2, 20);

    let mut teams = GraphwarTeamManager::default();
    teams.add_to_team(10, GraphwarTeam::Team1);
    teams.add_to_team(20, GraphwarTeam::Team2);
    teams.add_to_team(30, GraphwarTeam::Team2);

    let positions = GraphwarPlanePosManager::with_queue(Rc::clone(&queue));
    // Shot 10 goes +x from (-10, 0), hits victim 30 at (-5, 0) (I~500), then obstacle at (0, 0) (I~900).
    // Shot 20 goes -x from (10, 4), hits obstacle at (5, 4) (I~400) earlier than shot 10's hole!
    positions.borrow().set_position(10, [-10.0, 0.0, 0.5].into());
    positions.borrow().set_position(20, [10.0, 4.0, 0.5].into());
    positions.borrow().set_position(30, [-5.0, 0.0, 0.5].into());

    let mut life = LifeState::default();
    life.set(10, true, None);
    life.set(20, true, None);
    life.set(30, true, None);

    container.borrow_mut().add_module(Rc::new(RefCell::new(GraphwarTickHandler::default())));
    let functions = GraphwarFunctionManager::new(Rc::clone(&queue), Rc::downgrade(&container));
    functions.borrow_mut().set_function(10, "0.00", Some("0.00 + 0.000"));
    functions.borrow_mut().set_function(20, "0.00", Some("0.00 + 4.000"));

    let probe = ObstacleTable::with_queue(queue.clone());
    let mut obstacles = probe.manager.borrow_mut();
    obstacles.add_obstacle([0.0, 0.0], 1.0);
    obstacles.add_obstacle([5.0, 4.0], 1.0);

    let modes = GraphwarModeManager {
        function_mode: FunctionMode::NormalFunction,
        ..GraphwarModeManager::default()
    };
    let mut entity_effects = GraphwarEntityEffectManager::default();
    entity_effects.register_soldier(10, None);
    entity_effects.register_soldier(20, None);
    entity_effects.register_soldier(30, None);
    let mut effects = GraphwarEffectManager::default();

    let turns = Rc::new(RefCell::new(turns));
    container.borrow_mut().add_module(turns.clone());
    let plan = gsm.fire_functions_on_container(
        500,
        &turns.borrow(),
        &teams,
        &positions.borrow(),
        &mut obstacles,
        &mut life,
        &mut functions.borrow_mut(),
        &modes,
        &entity_effects,
        &mut effects,
    );
    assert_eq!(plan.shot_count, 2);
    assert_eq!(plan.next_state, GameState::SynchronizingResults);

    // Two owners each probe the other two alive entities, including every miss.
    assert_eq!(gsm.shot_results.len(), 8, "got {:?}", gsm.shot_results);
    let tags: Vec<&str> = gsm
        .shot_results
        .iter()
        .map(|r| match r {
            ShotResult::Obstacle { .. } => "Hole",
            ShotResult::Hit { .. } => "Death",
            ShotResult::Miss { .. } => "Miss",
            ShotResult::Count { .. } => panic!("server shot unexpectedly requested AI counts"),
            ShotResult::Path { .. } => "Path",
        })
        .collect();
    assert_eq!(
        tags,
        vec![
            "Hole", "Hole", "Death", "Miss", "Miss", "Miss", "Path", "Path"
        ]
    );

    // Holes must follow SampleInterleaved order (smaller step_index first: shot 20's hole before shot 10's).
    let (h0, h1) = match (&gsm.shot_results[0], &gsm.shot_results[1]) {
        (
            ShotResult::Obstacle { index: s0, .. },
            ShotResult::Obstacle { index: s1, .. },
        ) => (*s0, *s1),
        other => panic!("expected two holes first, got {other:?}"),
    };
    assert!(h0 < h1, "earlier sample-index hole ({h0}) must precede later hole ({h1})");

    // Death must be victim 30.
    assert!(matches!(
        gsm.shot_results[2],
        ShotResult::Hit { target: 30, .. }
    ));

    let mut misses: Vec<_> = gsm.shot_results[3..6]
        .iter()
        .map(|r| match r {
            ShotResult::Miss { owner, target, .. } => (*owner, *target),
            _ => unreachable!(),
        })
        .collect();
    misses.sort_unstable();
    assert_eq!(misses, [(10, 20), (20, 10), (20, 30)]);

    // Paths follow the turn table's bucket order, independently of hole/death order.
    let shooters = turns.borrow().get_current_turn_soldiers();
    assert_eq!(shooters.len(), 2);
    for (result, sid) in gsm.shot_results[6..].iter().zip(shooters) {
        assert!(matches!(result, ShotResult::Path { owner, .. } if *owner == sid));
    }
}

/// 7. C-07 FunctionHistoryRecorder subscribes strictly to tag 35 (`function_info_event`).
#[test]
fn c07_function_history_recorder_accepts_tag_35_and_rejects_tag_33() {
    let mut h = History::new();
    assert_eq!(h.subscribed, vec![SUBSCRIPTION_NAME]);
    assert_eq!(SUBSCRIPTION_NAME, "function_info_event");
    assert_eq!(EVENT_FUNCTION_INFO_TAG, 0x8000_0000_0000_0023);

    // Tag 33 (function_fire_event) must NOT be accepted by FunctionHistoryRecorder.
    let tag_33 = 0x8000_0000_0000_0021;
    assert!(!h.handle_function_info_event(10, Some("x".into()), |_| Some(1), tag_33));
    assert!(h.is_empty());

    // Tag 35 with None corrected_function is ignored.
    assert!(!h.handle_function_info_event(10, None, |_| Some(1), EVENT_FUNCTION_INFO_TAG));
    assert!(h.is_empty());

    // Tag 35 with Some("") and valid owner IS recorded (and duplicates are preserved).
    assert!(h.handle_function_info_event(10, Some(String::new()), |_| Some(1), EVENT_FUNCTION_INFO_TAG));
    assert!(h.handle_function_info_event(10, Some(String::new()), |_| Some(1), EVENT_FUNCTION_INFO_TAG));
    assert_eq!(h.len(), 2);
    assert_eq!(h.entries()[0], FunctionData::new("", 1, 10));
    assert_eq!(h.outbox_len(), 0);
}

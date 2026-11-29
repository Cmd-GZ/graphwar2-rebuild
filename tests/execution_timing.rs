//! Windows execution schedule: external original sampler/capture evidence plus
//! explicitly synthetic boundary records. No old Linux truth fixtures are changed.
use gw2_rebuild::game::{self, Match, Submission};
use gw2_rebuild::graphwar_shot_calculator::settle::{self, Hit, Target};
use gw2_rebuild::server::RoomState;
use serde_json::Value;

fn truth() -> Value {
    serde_json::from_str(include_str!("../fixtures/windows_execution_timing_truth.json")).unwrap()
}
fn number(value: &Value) -> f64 {
    f64::from_bits(u64::from_str_radix(value.as_str().unwrap(), 16).unwrap())
}
fn room(ode: bool) -> RoomState {
    RoomState { room_name: "Execution timing regression".into(), game_state: "ExecutingResults".into(),
        axis_mode: "EveryUnit".into(), function_mode: if ode { "DiffEqFunction" } else { "NormalFunction" }.into(),
        turn_mode: "SequentialTurns".into(), time_mode: "TimerInf".into() }
}
fn messages(text: &[String], name: &str) -> Vec<Value> {
    text.iter().map(|line| serde_json::from_str::<Value>(line).unwrap())
        .filter_map(|value| value.get(name).cloned()).collect()
}

#[test]
fn real_captured_inputs_reproduce_future_ticks_and_commit_life_only_on_exact_tick() {
    let data = truth();
    for case in data["cases"].as_array().unwrap() {
        let id = case["owner_id"].as_i64().unwrap();
        let x = number(&case["start_bits"][0]);
        let y = number(&case["start_bits"][1]);
        let mut soldiers = vec![Target { id, x, y, radius: 0.5 }];
        if let Some(target) = case["target_id"].as_i64() {
            soldiers.push(Target { id: target, x: number(&case["target_bits"][0]),
                y: number(&case["target_bits"][1]), radius: number(&case["target_radius_bits"]) });
        }
        let circles = data["sources"][case["source"].as_str().unwrap()]["obstacle_snapshot"]["circles"]
            .as_array().unwrap().iter().map(|circle| (
                circle[0].as_f64().unwrap(), circle[1].as_f64().unwrap(), circle[2].as_f64().unwrap())).collect();
        let mut game = Match::new(room(case["ode"] == 1), circles, soldiers, (0, 0));
        let shot = Submission { owner_id: id, function_text: case["raw_function"].as_str().unwrap(),
            x0: x, y0: y, flip: case["flip"] == 1 };
        let outcomes = game.fire_functions(&[shot]);
        let outcome = &outcomes[0];
        let expected = &case["expected_sampler"];
        assert_eq!(outcome.points.len(), expected["full_length"].as_u64().unwrap() as usize, "{} full sample", case["id"]);
        assert_eq!(outcome.retained_len, expected["retained_length"].as_u64().unwrap() as usize, "{} retained sample", case["id"]);
        assert_eq!(outcome.stop.0.to_bits(), number(&expected["retained_end_bits"][0]).to_bits());
        assert_eq!(outcome.stop.1.to_bits(), number(&expected["retained_end_bits"][1]).to_bits());
        if let Some(index) = expected["first_hit_index"].as_u64() {
            assert_eq!(outcome.hits[0].index, index as usize);
        }
        let tick = case["derived"]["execution_tick"].as_u64().unwrap() as u32;
        let before_mask = game.obstacle_mask().to_vec();
        let wire = game.execute_results(&[shot], &outcomes, i64::from(tick));
        let active = messages(&wire, "FunctionActive");
        assert_eq!(active[0]["active_tick"], case["observed_wire"]["activation_tick"]);
        let explosion = messages(&wire, "EffectInfo").into_iter()
            .find(|event| event["effect_type"] == "ExplosionEffect").unwrap();
        assert_eq!(explosion["start_tick"], case["observed_wire"]["explosion_tick"]);
        if let Some(target) = case["target_id"].as_i64() {
            let expected_death = case["observed_wire"]["death_tick"].as_u64().unwrap() as u32;
            assert_eq!(messages(&wire, "LifeQueuedDeath")[0]["tick"], expected_death);
            assert_eq!(game.life().get_alive(target as u32), 1);
            assert_eq!(game.life().get_death_tick(target as u32), None);
            for current in tick + 1..expected_death {
                assert!(messages(&game.handle_tick(i64::from(current)), "LifeInfo").is_empty());
            }
            assert_eq!(game.life().get_alive(target as u32), 1);
            let due = game.handle_tick(i64::from(expected_death));
            assert_eq!(messages(&due, "LifeInfo"), vec![serde_json::json!({"entity_id":target,"alive":false})]);
            assert_eq!(game.life().get_alive(target as u32), 0);
            assert_eq!(game.life().get_death_tick(target as u32), Some(expected_death));
            assert!(messages(&game.handle_tick(i64::from(expected_death)), "LifeInfo").is_empty());
        } else {
            let hole_tick = case["observed_wire"]["hole_tick"].as_u64().unwrap() as u32;
            assert_eq!(messages(&wire, "QueueDestroyObstacle")[0]["tick"], hole_tick);
            assert_eq!(game.obstacle_mask(), before_mask, "queueing cannot carve the live terrain early");
            for current in tick + 1..hole_tick { game.handle_tick(i64::from(current)); }
            assert_eq!(game.obstacle_mask(), before_mask);
            assert_eq!(messages(&game.handle_tick(i64::from(hole_tick)), "DestroyObstacle").len(), 1);
            assert_ne!(game.obstacle_mask(), before_mask);
        }
    }
}

#[test]
fn finish_and_hole_explosion_boundaries_use_wrapping_unsigned_original_arithmetic() {
    let data = truth();
    let mask = gw2_rebuild::plane::empty_mask();
    for case in data["arithmetic_controls"].as_array().unwrap() {
        let tick = case["T"].as_u64().unwrap() as u32;
        let outcomes: Vec<_> = case["present_lengths"].as_array().unwrap().iter().map(|length| {
            let points = vec![(0.0, 0.0); length.as_u64().unwrap() as usize];
            settle::resolve_points(&mask, &[], &points)
        }).collect();
        assert_eq!(game::function_activation_tick(tick), case["activation"].as_u64().unwrap() as u32);
        assert_eq!(game::execution_end_tick(tick, &outcomes), case["finish"].as_u64().unwrap() as u32);
    }
    for case in data["hole_explosion_boundary_controls"].as_array().unwrap() {
        let tick = case["T"].as_u64().unwrap() as u32;
        assert_eq!(game::indexed_result_tick(tick, case["stop_index"].as_u64().unwrap() as usize),
            case["hole"].as_u64().unwrap() as u32);
        assert_eq!(game::indexed_result_tick(tick, case["retained_L"].as_u64().unwrap() as usize),
            case["explosion"].as_u64().unwrap() as u32);
    }
}

#[test]
fn retained_sample_metadata_survives_repeated_coordinates_without_guessing_the_first_stop_match() {
    let mut mask = gw2_rebuild::plane::empty_mask();
    gw2_rebuild::plane::rasterize(&mut mask, 1.0, 0.0, 0.1, 0);
    let mut points = vec![(0.0, 0.0); 29];
    points.extend([(1.0, 0.0), (1.0, 0.0), (2.0, 0.0)]);
    let outcome = settle::resolve_points(&mask, &[], &points);
    assert_eq!(outcome.points, points, "retain the full original sampler array for geometry consumers");
    assert_eq!(outcome.stop_index, Some(29));
    assert_eq!(outcome.retained_len, 30);
    assert_eq!(game::indexed_result_tick(100, outcome.stop_index.unwrap()), 160);
    assert_eq!(game::indexed_result_tick(100, outcome.retained_len), 161);
}

#[test]
fn original_interleaving_makes_same_index_holes_visible_in_input_order() {
    let mut mask = gw2_rebuild::plane::empty_mask();
    gw2_rebuild::plane::rasterize(&mut mask, 0.0, 0.0, 0.1, 0);
    let before = mask.clone();
    let first = [(0.0, 0.0), (2.0, 0.0)];
    let second = [(0.0, 0.0), (1.0, 0.0)];
    let paths = [(first.as_slice(), Some(99)), (second.as_slice(), Some(1))];
    let outcomes = settle::resolve_points_interleaved(&mask, &[], &paths, true);
    assert!(outcomes[0].blocked);
    assert_eq!(outcomes[0].stop_index, Some(0));
    assert!(!outcomes[1].blocked, "same-index earlier hole is already in the scratch mask");
    assert_eq!(outcomes[1].stop, (1.0, 0.0));
    assert_eq!(mask, before, "scratch calculation never modifies actual terrain");
    let isolated = settle::resolve_points_interleaved(&mask, &[], &paths, false);
    assert!(isolated.iter().all(|outcome| outcome.blocked));
    assert_eq!(game::DEFAULT_SETTLE_ORDER, game::SettleOrder::SampleInterleaved);
    assert_eq!(game::SettleOrder::parse("sample"), Some(game::DEFAULT_SETTLE_ORDER));
}

#[test]
fn later_index_hole_cannot_retroactively_unblock_an_earlier_index_shot() {
    // Explicit loop-order counterexample derived from the original I/function
    // nesting, not captured gameplay. Whole-shot arc ordering would process the
    // first path fully, carve at I2, then incorrectly unblock the second at I1.
    let mut mask = gw2_rebuild::plane::empty_mask();
    gw2_rebuild::plane::rasterize(&mut mask, 0.0, 0.0, 0.1, 0);
    let first = [(-2.0, 1.0), (-2.0, 1.0), (0.0, 0.0)];
    let second = [(-2.0, 0.0), (0.0, 0.0), (2.0, 0.0)];
    let target = Target { id: 70001, x: 2.0, y: 0.0, radius: 0.25 };
    let outcomes = settle::resolve_points_interleaved(&mask, &[target],
        &[(first.as_slice(), Some(1)), (second.as_slice(), Some(2))], true);
    assert!(!outcomes[0].blocked, "I1 second-function hole exists before I2 first-function lookup");
    assert_eq!(outcomes[0].retained_len, 3);
    assert!(outcomes[1].blocked);
    assert_eq!(outcomes[1].retained_len, 2);
    assert_eq!(outcomes[1].stop_index, Some(1));
    assert!(outcomes[1].killed.is_empty(), "entity scans use only the retained prefix");
}

#[test]
fn original_radius_comparison_is_strict_and_still_excludes_only_owner_id() {
    let targets = [Target { id: 1, x: 0.5, y: 0.0, radius: 0.5 },
        Target { id: 2, x: 0.25, y: 0.0, radius: 0.5 },
        Target { id: 3, x: 0.0, y: 0.0, radius: 0.5 }];
    let outcome = settle::resolve_points_owned(&gw2_rebuild::plane::empty_mask(),
        &targets, &[(0.0, 0.0)], Some(3));
    assert_eq!(outcome.killed, [2], "radius == distance misses; colocated owner is skipped by ID");
}

#[test]
fn raw_result_record_coordinates_drive_hole_and_explosion_without_re_evaluation() {
    // Explicit emitter-unit record, not a sampled game or replay. Normal text
    // deliberately disagrees with raw y, to detect the old printed-text shortcut.
    let mut mask = gw2_rebuild::plane::empty_mask();
    gw2_rebuild::plane::rasterize(&mut mask, 1.0, 3.125, 0.1, 0);
    let outcome = settle::resolve_points(&mask, &[], &[(0.0, 0.0), (1.0, 3.125)]);
    assert!(outcome.blocked);
    let shot = Submission { owner_id: 1, function_text: "0", x0: 0.0, y0: 0.0, flip: false };
    let mut game = Match::new(room(false), vec![], vec![], (0, 0));
    let wire = game.execute_results(&[shot], &[outcome], 100);
    assert_eq!(messages(&wire, "QueueDestroyObstacle")[0]["pos_y"], 3.125);
    let explosion = messages(&wire, "EffectInfo").into_iter()
        .find(|event| event["effect_type"] == "ExplosionEffect").unwrap();
    assert_eq!(explosion["pos_y"], 3.125);
}

#[test]
fn death_records_sort_by_full_unsigned_index_stably_then_keep_first_entity_occurrence() {
    // Explicit result-record unit inputs from the original native insertion-sort
    // probe; arcs intentionally contradict indices to detect the old wrong key.
    let input = [(10, 200), (11, 20), (10, 30), (12, 20), (13, 31), (14, 0), (15, u32::MAX)];
    let mask = gw2_rebuild::plane::empty_mask();
    let mut outcome = settle::resolve_points(&mask, &[], &[]);
    outcome.hits = input.iter().enumerate().map(|(order, &(id, index))|
        Hit { id, index: index as usize, arc: (input.len() - order) as f64 }).collect();
    let mut game = Match::new(room(false), vec![], vec![], (0, 0));
    let wire = game.execute_results(&[], &[outcome], 100);
    let records = messages(&wire, "LifeQueuedDeath");
    let ids: Vec<_> = records.iter().map(|record| record["entity_id"].as_i64().unwrap()).collect();
    assert_eq!(ids, [14, 11, 12, 10, 13, 15]);
    assert_eq!(records[3]["tick"], 161, "id10 must keep I30 rather than earlier-input I200");
}

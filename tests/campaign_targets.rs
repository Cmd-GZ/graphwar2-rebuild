//! Regression protection for the real campaign target geometry/life bridge.
//! Original rule evidence is in windows_campaign_target_reset.json; these tests
//! exercise production sampling/settlement, not injected hit or alive snapshots.
use gw2_rebuild::game::{EndingReason, Match};
use gw2_rebuild::graphwar_shot_calculator::settle::Target;
use gw2_rebuild::server::RoomState;

fn entity(id: i64, x: f64, y: f64) -> Target {
    Target { id, x, y, radius: 0.5 }
}
fn campaign(level: usize, obstacles: Vec<(f64, f64, f64)>, second_y: f64) -> Match {
    let room = RoomState {
        room_name: "Campaign target geometry regression".into(),
        game_state: "WaitingForFunctions".into(),
        axis_mode: "EveryUnit".into(),
        function_mode: "NormalFunction".into(),
        turn_mode: "SequentialTurns".into(),
        time_mode: "TimerInf".into(),
    };
    let mut game = Match::new(room, obstacles, vec![entity(10, -5.0, 0.0)], (0, 0));
    game.set_team(10, 1);
    game.register_target_position(entity(20, 5.0, 0.0), 2);
    game.register_target_position(entity(21, 8.0, second_y), 2);
    game.configure_campaign(level);
    game
}
fn fire_horizontal(game: &mut Match) -> Vec<String> {
    game.fire(10, "0", -5.0, 0.0, false, 0)
}
fn finish_execution(game: &mut Match) {
    let end = game.execution_deadline().expect("an actual shot scheduled execution");
    for tick in 1..=end {
        game.handle_tick(i64::from(tick));
    }
}

#[test]
fn targets_take_real_hits_and_spark_without_joining_soldier_rotation() {
    let mut game = campaign(3, vec![], 4.0);
    assert_eq!(game.soldiers.iter().map(|s| s.id).collect::<Vec<_>>(), vec![10]);
    let messages = fire_horizontal(&mut game);
    assert!(messages.iter().any(|s| s.contains("LifeQueuedDeath") && s.contains("20")));
    assert!(messages.iter().any(|s| s.contains("SparkEffect")));
    assert_eq!(game.life().get_alive(20), 1, "queued future death leaves target alive until its actual tick");
    finish_execution(&mut game);
    assert_eq!(game.life().get_alive(20), 0);
    assert_eq!(game.life().get_alive(21), 1);
    assert_eq!(game.targets_alive(), 1);
    assert_eq!(game.collision_targets().iter().map(|s| s.id).collect::<Vec<_>>(), vec![10, 21]);
    assert!(game.ending().is_none());
    let next = game.end_turn();
    assert!(!next.iter().any(|s| s.contains("LifeInfo")));
    assert_eq!(game.life().get_alive(20), 0, "ordinary target levels retain partial progress");
}

#[test]
fn partial_hit_restores_every_target_without_restoring_the_hole() {
    let mut game = campaign(6, vec![(8.0, 0.0, 0.8)], 4.0);
    game.set_turn_limit(6); // The real preset's positive limit has not expired.
    let before = game.obstacle_mask().to_vec();
    let messages = fire_horizontal(&mut game);
    assert!(messages.iter().any(|s| s.contains("QueueDestroyObstacle")));
    assert_eq!(game.obstacle_mask(), before, "queueing must not carve the live mask early");
    assert_eq!(game.targets_alive(), 2, "no target dies at the announcement tick");
    finish_execution(&mut game);
    assert_eq!(game.targets_alive(), 1);
    let after_shot = game.obstacle_mask().to_vec();
    assert_ne!(after_shot, before, "the production shot must actually carve a hole");
    let next = game.end_turn();
    assert_eq!(next, vec![
        r#"{"TurnCountInfo":{"turn_count":1}}"#,
        r#"{"LifeInfo":{"entity_id":20,"alive":true}}"#,
        r#"{"LifeInfo":{"entity_id":21,"alive":true}}"#,
    ]);
    assert_eq!(game.obstacle_mask(), after_shot);
    assert_eq!(game.targets_total(), 2);
    assert_eq!(game.targets_alive(), 2);
    assert_eq!(game.life().get_alive(20), 1);
    assert_eq!(game.life().get_alive(21), 1);
    assert_eq!(game.collision_targets(), vec![entity(10, -5.0, 0.0), entity(20, 5.0, 0.0), entity(21, 8.0, 4.0)]);
}

#[test]
fn all_clear_ends_instead_of_reviving_targets() {
    let mut game = campaign(6, vec![], 0.0);
    fire_horizontal(&mut game);
    finish_execution(&mut game);
    assert_eq!(game.targets_alive(), 0);
    assert_eq!(game.life().get_alive(20), 0);
    assert_eq!(game.life().get_alive(21), 0);
    assert_eq!(game.ending().unwrap().winner, Some(1));
    let next = game.end_turn();
    assert_eq!(next.len(), 2);
    assert!(next[1].contains("EndingGame"));
    assert!(!next.iter().any(|s| s.contains("LifeInfo")));
}

#[test]
fn exhausted_limit_blocks_reset_and_reports_the_live_team2_entity_id() {
    let mut game = campaign(6, vec![], 4.0);
    game.set_turn_limit(1);
    fire_horizontal(&mut game);
    finish_execution(&mut game);
    let next = game.end_turn();
    assert!(!next.iter().any(|s| s.contains("LifeInfo")));
    let ending = game.ending().unwrap();
    assert_eq!(ending.reason, EndingReason::TurnLimit);
    assert_eq!(ending.winner, Some(2), "live team IDs are 1/2, winner bytes are 0/1");
    assert_eq!(game.life().get_alive(20), 0);
    assert_eq!(game.targets_alive(), 1);
}

#[test]
fn all_twenty_one_presets_follow_the_original_reset_flag_writes() {
    // Original instructions, not descriptions or the mere presence of a limit.
    const FLAGS: [bool; 21] = [false, false, false, false, false, false, true,
        false, true, false, true, false, false, true, false, false, false,
        true, false, false, false];
    for (level, reset) in FLAGS.into_iter().enumerate() {
        let mut game = campaign(level, vec![], 4.0);
        fire_horizontal(&mut game);
        finish_execution(&mut game);
        let next = game.end_turn();
        assert_eq!(game.life().get_alive(20), u8::from(reset), "level_{level}");
        assert_eq!(next.iter().filter(|s| s.contains("LifeInfo")).count(), if reset { 2 } else { 0 }, "level_{level}");
    }
}

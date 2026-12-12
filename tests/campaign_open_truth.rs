//! Native 0x499740 using a full room, through the last queued GameStateInfo.
//! Compare the already dispatched messages separately from events that are
//! still pending when the original call returns.

#[path = "support/server_io.rs"]
mod server_io;

#[path = "support/campaign.rs"]
mod campaign;
use campaign::{number, rows, Room};
use gw2_rebuild::graphwar_effect_manager::EffectType;
use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use gw2_rebuild::graphwar_event_queue::QueuedEvent;
use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
use gw2_rebuild::graphwar_level_manager::{SETUPS, LEVELS};
use gw2_rebuild::graphwar_life_manager::{LifeState, Status};
use gw2_rebuild::graphwar_mode_manager::{GraphwarModeManager, TimeMode};
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_remote_event_handler::queued_event_to_graphwar_event;
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, TeamTable};
use gw2_rebuild::graphwar_turn_manager::TurnManager;
use gw2_rebuild::turnstate::GameState;
use serde_json::{Value, json};
use std::collections::HashMap;

fn check_room(room: &Room, row: &Value, index: usize) -> HashMap<u32, u32> {
    let cfg = SETUPS[index];
    let gsm = room.module::<GraphwarGameStateManager>();
    let gsm = gsm.borrow();
    assert_eq!(gsm.game_name, format!("Level {index}"));
    assert_eq!(gsm.game_state(), GameState::WaitingForFunctions);
    assert_eq!(gsm.reset_targets_on_partial_hit, row["reset"]);
    assert_eq!(gsm.turn_limit_opt(), cfg.turn_limit);
    let modes = room.module::<GraphwarModeManager>();
    let modes = modes.borrow();
    assert_eq!(modes.time_mode, TimeMode::TimerInf);
    assert_eq!(modes.axis_mode, LEVELS[index].modes.axis);
    assert_eq!(modes.function_mode, LEVELS[index].modes.function);
    assert_eq!(
        room.module::<TurnManager>().borrow().get_turn_mode(),
        LEVELS[index].modes.turns
    );

    let soldiers = room.module::<SoldierTable>();
    let soldiers = soldiers.borrow();
    let teams = room.module::<TeamTable>();
    let teams = teams.borrow();
    let life = room.module::<LifeState>();
    let life = life.borrow();
    let effects = room.module::<GraphwarEntityEffectManager>();
    let effects = effects.borrow();
    let players = room.module::<GraphwarPlayerManager>();
    let players = players.borrow();
    let mut map = HashMap::new();
    let bot = 91 + cfg.soldiers;
    assert_eq!(players.len(), 1 + usize::from(cfg.bot.is_some()));
    for (id, side) in [(90, GraphwarTeam::Team1), (bot, GraphwarTeam::Team2)] {
        if id == bot && cfg.bot.is_none() {
            continue;
        }
        assert_eq!(players.connection_of(id), Some(89));
        let ids = soldiers.get_soldiers_from_owner(id);
        assert_eq!(ids.len(), cfg.soldiers as usize);
        let expected = row["roster"][0]
            .as_array()
            .unwrap()
            .iter()
            .map(number)
            .filter(|&sid| (sid > bot) == (id == bot))
            .collect::<Vec<_>>();
        assert_eq!(ids.len(), expected.len());
        for (sid, expected) in ids.into_iter().zip(expected) {
            assert_eq!(teams.get_team(sid), Some(side));
            assert_eq!(life.status(sid), Some(Status::Alive));
            assert_eq!(effects.get_entity_effect(sid), Some(EffectType::Death));
            map.insert(sid, expected);
        }
    }
    let targets = room.module::<GraphwarTargetManager>();
    let targets = targets.borrow();
    assert_eq!(targets.len(), cfg.targets as usize);
    let expected = row["roster"][1].as_array().unwrap();
    assert_eq!(expected.len(), targets.len());
    for (tid, want) in targets.targets().zip(expected) {
        assert_eq!(teams.get_team(tid), Some(GraphwarTeam::Team2));
        assert_eq!(life.status(tid), Some(Status::Alive));
        assert_eq!(effects.get_entity_effect(tid), Some(EffectType::Spark));
        map.insert(tid, number(want));
    }
    map
}

fn payload(entry: &QueuedEvent, map: &HashMap<u32, u32>) -> Value {
    let bytes = queued_event_to_graphwar_event(entry)
        .unwrap()
        .serialize()
        .unwrap();
    let mut v: Value = serde_json::from_slice(&bytes).unwrap();
    for (tag, key) in [
        ("PosInfo", "entity_id"),
        ("LifeInfo", "entity_id"),
        ("FunctionInfo", "owner_id"),
        ("TurnInfo", "soldier_id"),
    ] {
        if let Some(body) = v.get_mut(tag) {
            body[key] = json!(map[&number(&body[key])]);
        }
    }
    v
}

#[test]
fn original_openings_preserve_all_batches_and_pending_state() {
    let mut count = 0;
    for row in rows().filter(|r| r.get("level").is_some()) {
        let level = number(&row["level"]) as usize;
        let key = format!("level_{level}");
        let mut room = Room::for_roster(&row);
        room.connect(true);
        for _ in 0..number(&row["skip"]) {
            room.rng.borrow_mut().next_u64();
        }
        assert!(room.setup(&key, 89));
        assert_eq!(
            room.rng.borrow_mut().next_u64(),
            row["next_word"].as_u64().unwrap(),
            "{key} RNG"
        );
        assert_eq!(room.ids.cursor(), row["next_id"], "{key} ids");
        assert_eq!(json!(room.written()), row["prepared"], "{key} flushed");
        let map = check_room(&room, &row, level);
        let queue = room.data.event_queue.borrow_mut().drain_entries();
        let mut expected = row["pending"].as_array().unwrap().clone();
        let mut actual = queue.iter().map(|e| payload(e, &map)).collect::<Vec<_>>();
        let starts = ["ClearObstacles", "NewConnection"]
            .map(|tag| actual.iter().position(|e| e.get(tag).is_some()).unwrap());
        assert_eq!(json!(starts), row["starts"], "{key} generator/start_game");
        if matches!(level, 11 | 14) {
            // 0x463fd0 两条同时回合消息按各自玩家表桶序发布。
            let published = actual
                .iter()
                .filter_map(|e| e.get("TurnInfo"))
                .map(|t| number(&t["player_id"]))
                .collect::<Vec<_>>();
            assert_eq!(
                published,
                room.module::<TurnManager>()
                    .borrow()
                    .get_current_turn_players()
            );
            for events in [&mut expected, &mut actual] {
                let i = events
                    .iter()
                    .position(|e| e.get("TurnInfo").is_some())
                    .unwrap();
                events[i..i + 2].sort_by_key(|e| number(&e["TurnInfo"]["player_id"]));
            }
        }
        for (i, (a, b)) in actual.iter().zip(&expected).enumerate() {
            assert_eq!(a, b, "{key} pending {i}");
        }
        assert_eq!(queue.len(), expected.len(), "{key} pending");
        count += 1;
    }
    assert_eq!(count, 22);
}

#[test]
fn absent_player_and_unknown_keys_do_nothing() {
    let mut count = 0;
    for row in rows().filter(|r| r.get("key").is_some()) {
        let mut room = Room::empty();
        room.connect(row["player"].as_bool().unwrap());
        assert!(!room.setup(row["key"].as_str().unwrap(), number(&row["owner"])));
        assert_eq!(room.ids.cursor(), row["next_id"]);
        assert!(room.written().is_empty());
        assert_eq!(room.data.event_queue.borrow().len(), 0);
        assert_eq!(
            room.module::<GraphwarGameStateManager>()
                .borrow()
                .game_state(),
            GameState::Setup
        );
        count += 1;
    }
    assert_eq!(count, 6);
}

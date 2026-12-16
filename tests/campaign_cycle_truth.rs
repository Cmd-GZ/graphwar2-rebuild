//! Actual framed requests through the server tick. See tools/campaign_cycle_oracle.py.
#[path = "support/campaign.rs"]
mod campaign;
#[path = "support/room_snapshot.rs"]
mod room_snapshot;
#[path = "support/server_io.rs"]
mod server_io;

use campaign::{Room, number, rows};
use gw2_rebuild::_scaffold::id_probe::IdProbe;
use gw2_rebuild::graphwar_event_handler::DISPATCH_NAME_TAGS;
use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
use gw2_rebuild::graphwar_life_manager::LifeState;
use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
use serde_json::{Value, json};
use std::{cell::RefCell, collections::BTreeMap, rc::Rc};

type Ids = BTreeMap<u32, u32>;

// Ordinal in the actual target table fixes random placement and revival order.
// The player, soldiers and all fresh effect IDs retain their original numbers.
fn entities(room: &Room, opening: &Value) -> Ids {
    let soldiers = room
        .module::<SoldierTable>()
        .borrow()
        .get_soldiers_from_owner(90);
    assert_eq!(json!(soldiers), opening["roster"][0]);
    let mut ids: Ids = soldiers.into_iter().map(|i| (i, i)).collect();
    let targets = room.module::<GraphwarTargetManager>();
    let targets = targets.borrow();
    let order = opening["roster"][1].as_array().unwrap();
    assert_eq!(targets.len(), order.len());
    ids.extend(targets.get_all_targets().copied().zip(order.iter().map(number)));
    ids
}

fn renumber(mut event: Value, ids: &Ids) -> Value {
    for name in ["LifeInfo", "LifeQueuedDeath"] {
        if let Some(info) = event.get_mut(name) {
            info["entity_id"] = json!(ids[&number(&info["entity_id"])]);
        }
    }
    event
}

fn observe(room: &mut Room) -> Rc<RefCell<Vec<Value>>> {
    let seen = Rc::new(RefCell::new(Vec::new()));
    for &(name, _) in DISPATCH_NAME_TAGS {
        let seen = seen.clone();
        room.data.event_handler.subscribe_to_event(name, Box::new(move |event| {
            let msg = event.serialize().unwrap();
            seen.borrow_mut()
                .push(serde_json::from_slice(&msg).unwrap());
        }));
    }
    seen
}

fn check_state(room: &Room, ids: &Ids, expected: &Value, label: &str) {
    let gsm = room.module::<GraphwarGameStateManager>();
    let grid = room.module::<GraphwarObstacleManager>();
    let mut actual = room_snapshot::snapshot(&gsm.borrow(), &grid.borrow(), &room.ids);
    let life = room.module::<LifeState>();
    let life = life.borrow();
    let mut states = ids
        .iter()
        .map(|(&id, &original)| (original, life.get_alive(id).map_or(2, u8::from), life.get_death_tick(id)))
        .collect::<Vec<_>>();
    states.sort_unstable();
    actual["life"] = json!(states);
    let mut expected = expected.clone();
    for result in actual["shots"].as_array_mut().unwrap() {
        let index = match result[0].as_str().unwrap() {
            "hit" => 1,
            "miss" => 2,
            _ => continue,
        };
        result[index] = json!(ids[&number(&result[index])]);
    }
    // Only the consecutive miss records depend on the distance table's buckets.
    for state in [&mut actual, &mut expected] {
        for group in state["shots"]
            .as_array_mut()
            .unwrap()
            .chunk_by_mut(|a, b| a[0] == "miss" && b[0] == "miss")
        {
            if group.len() > 1 {
                group.sort_by_key(|item| number(&item[2]));
            }
        }
    }
    assert_eq!(actual, expected, "{label} state");
}

fn input(requests: &Value) -> Vec<u8> {
    let mut data = Vec::new();
    for request in requests.as_array().unwrap() {
        let mut body = request.clone();
        let name = body.as_object_mut().unwrap().remove("name").unwrap();
        let msg = serde_json::to_vec(&json!({(name.as_str().unwrap()):body})).unwrap();
        data.extend_from_slice(&(msg.len() as u16).to_be_bytes());
        data.extend_from_slice(&msg);
    }
    data
}

#[test]
fn original_target_levels_through_ending_and_return() {
    let mut count = 0;
    // Only the path hash varies in the archived PE sampler run. Validate its
    // association with the Linux server trace on every host, including CI.
    let mut paths = include_str!("../fixtures/windows_campaign_paths.jsonl")
        .lines()
        .map(|line| serde_json::from_str::<Value>(line).unwrap());
    for (index, line) in include_str!("../fixtures/campaign_cycle_truth.jsonl").lines().enumerate() {
        let case: Value = serde_json::from_str(line).unwrap();
        let level = number(&case["level"]);
        let key = format!("level_{level}");
        let opening = rows()
            .find(|r| r["level"] == level && r["skip"] == 0)
            .unwrap();
        let mut room = Room::for_roster(&opening);
        room.connect(true);
        assert!(room.setup(&key, 89));
        room.data.event_handler.process_events();
        let ids = entities(&room, &opening);
        // Test observers must not consume the numbers used for real effects.
        let first = room.ids.cursor();
        let seen = observe(&mut room);
        drop(room.ids);
        room.ids = IdProbe::install(first);
        check_state(&room, &ids, &case["initial"], &key);
        let gsm = room.module::<GraphwarGameStateManager>();
        let mut checks = case["checks"].as_array().unwrap().iter();
        for step in case["steps"].as_array().unwrap() {
            let tick = number(&step["tick"]);
            let label = format!("{key} tick {tick}");
            // 0x475a77 precedes revival. No death is due at the trigger tick
            // in these samples, so compare before dispatching it.
            let check = if gsm.borrow().pending_tick_triggers.contains_key(&tick) {
                let expected = checks.next().unwrap();
                let (first, second) = gsm.borrow().get_alive_teams();
                assert_eq!(
                    json!([first as u8, second as u8]),
                    expected["teams"],
                    "{label} teams"
                );
                Some(expected)
            } else {
                None
            };
            room.step(tick, input(&step["requests"]));
            let stream = seen
                .take()
                .into_iter()
                .map(|e| renumber(e, &ids))
                .collect::<Vec<_>>();
            assert_eq!(json!(stream), step["stream"], "{label} local");
            if let Some(check) = check {
                let gsm = gsm.borrow();
                assert_eq!(gsm.turn_count, check["count"], "{label} count");
                assert_eq!(
                    gsm.turn_limit_opt()
                        .is_some_and(|limit| gsm.turn_count >= limit),
                    check["at_limit"],
                    "{label} limit"
                );
                let restored = stream
                    .iter()
                    .filter_map(|e| e.get("LifeInfo"))
                    .filter(|body| body["alive"] == true)
                    .map(|body| number(&body["entity_id"]))
                    .collect::<Vec<_>>();
                assert_eq!(
                    json!(restored),
                    check["revived"],
                    "{label} restored targets"
                );
                assert_eq!(
                    stream.iter().any(|e| e.get("TurnInfo").is_some()),
                    check.get("next").is_some()
                );
                if let Some(winner) = check.get("winner") {
                    assert_eq!(gsm.winner.map_or(3, |value| value as u8), *winner, "{label} winner");
                }
            }
            let expected = stream
                .into_iter()
                .filter(|e| e.get("Tick").is_none() && e.get("FunctionsCalculated").is_none())
                .collect::<Vec<_>>();
            let written = room
                .written()
                .into_iter()
                .map(|e| renumber(e, &ids))
                .collect::<Vec<_>>();
            assert_eq!(written, expected, "{label} socket");
            let mut after = step["after"].clone();
            for shot in after["shots"].as_array_mut().unwrap() {
                if shot[0] == "path" {
                    let path = paths.next().unwrap();
                    assert_eq!(path["case"], index);
                    assert_eq!(path["level"], level);
                    assert_eq!(path["tick"], tick);
                    assert_eq!(path["owner"], shot[1]);
                    assert_eq!(path["count"], shot[2]);
                    assert_eq!(path["linux"], shot[3]);
                    if cfg!(all(target_os = "windows", target_arch = "x86_64")) {
                        shot[3] = path["windows"].clone();
                    }
                }
            }
            check_state(&room, &ids, &after, &label);
            count += 1;
        }
        assert!(checks.next().is_none());
    }
    assert!(paths.next().is_none());
    assert_eq!(count, 409);
}

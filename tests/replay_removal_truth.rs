//! Original Linux room, through the same input paths as the three replay drivers.
//! Only the roster, geometry and external inputs enter the prediction.

use gw2_rebuild::_scaffold::diffconv::ConvPredictor;
use gw2_rebuild::_scaffold::replaydiff::{
    Batch, Inputs, Msg, Policy, Predictor, Replay, ReplayInput, ShotInput,
};
use gw2_rebuild::graphwar_effect_manager::EffectType;
use gw2_rebuild::graphwar_life_manager::Status;
use serde_json::{json, Value};

fn replay(events: &[Value]) -> Replay {
    let msgs = events
        .iter()
        .map(|event| {
            let mut msg = Msg::parse_wire(&event.to_string()).unwrap();
            msg.tick = 100;
            msg
        })
        .collect();
    Replay {
        msgs,
        gzipped: false,
        plain_bytes: 0,
    }
}

fn values(wires: Vec<String>) -> Vec<Value> {
    wires
        .iter()
        .map(|wire| serde_json::from_str(wire).unwrap())
        .collect()
}

// The two independent predictors start their own effect ID sequences.
// Compare positions as f64 and retain the original order and absolute ticks.
fn published(events: &[Value]) -> Vec<Value> {
    events
        .iter()
        .filter_map(|event| {
            if let Some(e) = event.get("EffectInfo") {
                return Some(json!([
                    e["effect_type"],
                    e["start_tick"],
                    e["pos_x"].as_f64().unwrap().to_bits(),
                    e["pos_y"].as_f64().unwrap().to_bits()
                ]));
            }
            if event.get("LifeQueuedDeath").is_some() || event.get("FunctionActive").is_some() {
                return Some(event.clone());
            }
            None
        })
        .collect()
}

fn life_events(mut tick: impl FnMut(i64) -> Vec<String>) -> Value {
    let mut events = Vec::new();
    for t in 101..=173 {
        for m in values(tick(t)) {
            if let Some(body) = m.get("LifeInfo") {
                events.push(json!([t, body]));
            }
        }
    }
    Value::Array(events)
}

#[test]
fn original_room_removal_before_and_after_publication() {
    let rows = include_str!("../fixtures/removal_truth.jsonl");
    assert_eq!(rows.lines().count(), 12);
    for (i, line) in rows.lines().enumerate() {
        let row: Value = serde_json::from_str(line).unwrap();
        let mut events: Vec<_> = row["roster"]
            .as_array()
            .unwrap()
            .iter()
            .map(|pair| json!({"SoldierInfo":{"soldier_id":pair[0],"player_id":pair[1]}}))
            .collect();
        events.extend_from_slice(row["positions"].as_array().unwrap());
        let setup = events.len();
        events.extend_from_slice(row["inputs"].as_array().unwrap());
        let fire = if row["when"] == "after" {
            events
                .iter()
                .position(|e| e.get("EntityRemoved").is_some())
                .unwrap()
        } else {
            events.len()
        };
        let r = replay(&events);
        // The same external change may arrive in setup or between calculation windows.
        for prefix in [setup, fire] {
            let inputs = Inputs::scan(&r, prefix);
            let mut model = inputs.offline_match(100);
            let mut conv = ConvPredictor::from_inputs(&inputs);
            let mut updates = inputs.into_updates(&r);
            for change in updates.before(fire) {
                change.apply(&mut model, true);
                conv.apply_input(&change);
            }
            for id in [71, 74, 75] {
                let removed = row["when"] == "before"
                    && row["removed"].as_array().unwrap().contains(&json!(id));
                let ash = row["registered"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .any(|e| e["entity_id"] == id && e["effect_type"] == "AshEffect");
                let expected = if ash {
                    EffectType::Ash
                } else {
                    EffectType::Death
                };
                assert_eq!(
                    model.entity_effects.get(id),
                    (!removed).then_some(expected),
                    "row {i}"
                );
                assert_eq!(
                    model.soldiers.iter().any(|s| s.id == i64::from(id)),
                    !removed
                );
                assert_eq!(
                    conv.soldiers.iter().any(|s| s.id == i64::from(id)),
                    !removed
                );
            }
            let kernel = model.fire(71, "0", -4., 0., false, 0);
            let (parallel, shot) = conv.fire(71, "0", -4., 0., false, 100);
            let hits: Vec<_> = shot.hits.iter().map(|hit| (hit.id, hit.index)).collect();
            assert_eq!(json!(hits), row["hits"], "row {i}");
            let expected = published(row["events"].as_array().unwrap());
            assert_eq!(published(&values(kernel)), expected, "kernel row {i}");
            assert_eq!(published(&values(parallel)), expected, "conv row {i}");
            for change in updates.before(events.len()) {
                change.apply(&mut model, true);
                conv.apply_input(&change);
            }
            assert_eq!(
                life_events(|t| model.handle_tick(t)),
                row["deaths"],
                "kernel row {i}"
            );
            assert_eq!(
                model.take_outbox(),
                vec![gw2_rebuild::events::Event::LifeInfo; row["deaths"].as_array().unwrap().len()],
                "outbox row {i}"
            );
            assert_eq!(life_events(|t| conv.tick(t)), row["deaths"], "conv row {i}");
            if row["removed"].as_array().unwrap().contains(&json!(75)) {
                assert_eq!(model.life().status(75), None);
                assert_eq!(model.entity_effects.get(75), None);
                assert!(!conv.skin.contains_key(&75));
            }
        }
    }
}

#[test]
fn same_tick_external_inputs_do_not_import_observed_results() {
    let events = [
        json!({"PosInfo":{"entity_id":71,"pos_x":-4,"pos_y":0}}),
        json!({"PosInfo":{"entity_id":75,"pos_x":0,"pos_y":0}}),
        json!({"SoldierInfo":{"soldier_id":75,"player_id":73}}),
        json!({"LifeInfo":{"entity_id":75,"alive":false}}),
        json!({"DestroyObstacle":{"pos_x":0,"pos_y":0,"radius":10}}),
        json!({"EntityEffectInfo":{"entity_id":75,"effect_type":"SparkEffect"}}),
        json!({"EntityRemoved":{"entity_id":-1}}),
        json!({"EntityRemoved":{"entity_id":4294967296_i64}}),
        json!({"SkinGraphicsInfo":{"entity_id":73,"graphics_str":"bot_2"}}),
        json!({"FunctionModeInfo":{"function_mode":"DiffEqFunction"}}),
        json!({"EntityRemoved":{"entity_id":75}}),
    ];
    let r = replay(&events);
    let setup = Inputs::scan(&r, 3);
    let mut fixed = setup.offline_match(100);
    let mut follow = setup.offline_match(100);
    let mut updates = setup.into_updates(&r);
    assert_eq!(updates.before(8).count(), 0);
    let changes: Vec<_> = updates.before(10).collect();
    assert_eq!(
        changes,
        [
            ReplayInput::Skin(75, "bot_2".into()),
            ReplayInput::Mode("DiffEqFunction".into()),
        ]
    );
    for change in changes {
        change.apply(&mut fixed, false);
        change.apply(&mut follow, true);
    }
    assert_eq!(fixed.room.function_mode, "NormalFunction");
    assert_eq!(follow.room.function_mode, "DiffEqFunction");
    assert_eq!(fixed.life().status(75), Some(Status::Alive));
    assert_eq!(fixed.entity_effects.get(75), Some(EffectType::Ash));
    assert_eq!(
        updates.before(11).collect::<Vec<_>>(),
        [ReplayInput::Removed(75)]
    );
    assert_eq!(updates.before(11).count(), 0);

    // At index 10 the removal hasn't reached the predictor yet. At 11 it has.
    for (start, expected) in [(10, vec![75]), (11, vec![])] {
        let mut pred = Predictor::new(&r, 3, Policy::default()).unwrap();
        let batch = Batch {
            start,
            end: start,
            tail_end: start,
            shots: vec![ShotInput {
                owner: 71,
                x0: -4.,
                y0: 0.,
                flip: false,
                text: "0".into(),
            }],
        };
        let result = pred.predict(&batch, 100);
        assert_eq!(result.killed, expected);
    }
}

#[test]
fn setup_clears_old_identity_and_inherits_only_current_owner_skin() {
    let r = replay(&[
        json!({"SkinGraphicsInfo":{"entity_id":73,"graphics_str":"bot_1"}}),
        json!({"SoldierInfo":{"soldier_id":75,"player_id":73}}),
        json!({"PosInfo":{"entity_id":75,"pos_x":0,"pos_y":0,"radius":1}}),
        json!({"TeamInfo":{"entity_id":75,"team":"Team2"}}),
        json!({"LifeInfo":{"entity_id":75,"alive":false}}),
        json!({"EntityRemoved":{"entity_id":75}}),
        json!({"EntityRemoved":{"entity_id":75}}),
        json!({"EntityRemoved":{"entity_id":73}}),
        json!({"SoldierInfo":{"soldier_id":75,"player_id":73}}),
        json!({"PosInfo":{"entity_id":75,"pos_x":1,"pos_y":2,"radius":0.25}}),
        json!({"PosInfo":{"entity_id":76,"pos_x":5,"pos_y":6}}),
        json!({"TargetInfo":{"target_id":76}}),
    ]);
    assert_eq!(Inputs::scan(&r, 3).skins, [(75, "bot_1".to_owned())]);
    let setup = Inputs::scan(&r, r.msgs.len());
    assert!(setup.team.is_empty() && setup.alive.is_empty() && setup.skins.is_empty());
    let mut model = setup.offline_match(100);
    let mut conv = ConvPredictor::from_inputs(&setup);
    let soldier = model.soldiers.iter().find(|s| s.id == 75).unwrap();
    assert_eq!((soldier.x, soldier.y, soldier.radius), (1., 2., 0.25));
    assert_eq!(model.life().status(75), Some(Status::Alive));
    assert_eq!(model.entity_effects.get(75), Some(EffectType::Death));
    assert_eq!(model.entity_effects.get(76), Some(EffectType::Spark));
    assert_eq!(conv.skin[&76], "target");
    model.handle_entity_removed(76);
    conv.apply_input(&ReplayInput::Removed(76));
    assert!(!model.teams.contains_key(&76) && !model.is_target(76));
    assert_eq!(model.life().status(76), None);
    assert!(!conv.skin.contains_key(&76));
    assert_eq!(model.soldiers.len(), 1);
    assert_eq!(conv.soldiers.len(), 1);
}

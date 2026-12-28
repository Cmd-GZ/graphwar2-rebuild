//! Preserve the defined bytes of the five original map values across replacement.
//! The original memory reads and the raw call_0 inputs are checked in value_tables_oracle.py.
use gw2_rebuild::graphwar_effect_manager::{EffectState, EffectType, GraphwarEffectManager};
use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_life_manager::GraphwarLifeManager;
use gw2_rebuild::graphwar_plane_pos_manager::{GraphwarPlanePosManager, PosDef};
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use serde_json::Value;
use std::collections::BTreeSet;

fn bytes(text: &str) -> Vec<u8> {
    (0..text.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&text[i..i + 2], 16).unwrap())
        .collect()
}

fn position(p: PosDef) -> Vec<u8> {
    [p.pos_x, p.pos_y, p.radius]
        .into_iter()
        .flat_map(f64::to_le_bytes)
        .collect()
}

fn effect(e: &EffectState) -> Vec<u8> {
    let mut fields = e.pos_x.to_le_bytes().to_vec();
    fields.extend(e.pos_y.to_le_bytes());
    fields.extend(e.start_tick.to_le_bytes());
    fields.push(e.effect_type.code());
    fields
}

#[test]
fn table_values_and_expiry_match_original_calls() {
    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let clock = client.get_module::<GraphwarTickHandler>();
    let life = client.get_module::<GraphwarLifeManager>();
    let teams = client.get_module::<GraphwarTeamManager>();
    let positions = client.get_module::<GraphwarPlanePosManager>();
    let effects = client.get_module::<GraphwarEffectManager>();
    let attached = client.get_module::<GraphwarEntityEffectManager>();
    let mut ids = BTreeSet::new();

    for line in include_str!("../fixtures/value_tables.jsonl").lines() {
        let r: Value = serde_json::from_str(line).unwrap();
        let kind = r["kind"].as_str().unwrap();
        if kind == "tick" {
            clock.borrow_mut().current_tick = r["clock"].as_u64().unwrap() as u32;
            let mut m = effects.borrow_mut();
            let before = client.event_queue.borrow().len();
            #[cfg(not(feature = "player-build"))]
            assert_eq!(m.outbox_len(), before);
            m.tick();
            let live: Vec<_> = ids
                .iter()
                .copied()
                .filter(|id| m.get_effect(*id).is_some())
                .collect();
            assert_eq!(m.len(), live.len());
            assert_eq!(serde_json::json!(live), r["live"], "{line}");
            assert_eq!(client.event_queue.borrow().len(), before);
            #[cfg(not(feature = "player-build"))]
            assert_eq!(m.outbox_len(), before);
            continue;
        }

        let id = r["key"].as_u64().unwrap() as u32;
        let old = r["old"].as_str().map(bytes);
        let data = bytes(r["value"].as_str().unwrap());
        let float = |i: usize| f64::from_le_bytes(data[i..i + 8].try_into().unwrap());
        let read = || match kind {
            "PosDef" => positions.borrow().get_position(id).map(position),
            "EffectState" => effects.borrow().get_effect(id).map(effect),
            "EffectType" => attached
                .borrow()
                .get_entity_effect(id)
                .map(|t| vec![t.code()]),
            "bool" => life.borrow().get_alive(id).map(|a| vec![u8::from(a)]),
            "GraphwarTeam" => teams.borrow().get_team(id).map(|t| vec![t.as_byte()]),
            _ => panic!("{kind}"),
        };
        assert_eq!(read(), old, "before {line}");
        match kind {
            "PosDef" => positions.borrow().set_position(
                id,
                PosDef {
                    pos_x: float(0),
                    pos_y: float(8),
                    radius: float(16),
                },
            ),
            "EffectState" => {
                ids.insert(id);
                effects.borrow_mut().add_effect(
                    id,
                    [float(0), float(8)],
                    EffectType::from_code(data[20]).unwrap(),
                    u32::from_le_bytes(data[16..20].try_into().unwrap()),
                );
            }
            "EffectType" => attached
                .borrow_mut()
                .set_entity_effect(id, EffectType::from_code(data[0]).unwrap()),
            "bool" => life.borrow_mut().set_alive(id, data[0] != 0, None),
            "GraphwarTeam" => teams
                .borrow_mut()
                .add_to_team(id, GraphwarTeam::from_byte(data[0]).unwrap()),
            _ => unreachable!(),
        }
        assert_eq!(read().unwrap(), data, "after {line}");
    }
    let pos = positions.borrow();
    let data = pos.data.lock().unwrap();
    assert_eq!(
        pos_order(&data),
        data.positions.iter().map(|(id, _)| *id).collect::<Vec<_>>()
    );
    let keys = pos_order(&data);
    drop(data);
    assert_eq!(pos.get_all_positions(), keys);
    let life = life.borrow();
    let keys = life
        .data
        .lock()
        .unwrap()
        .alive
        .keys()
        .copied()
        .collect::<Vec<_>>();
    assert_eq!(life.get_all_entities(), keys);
}

fn pos_order(data: &gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosData) -> Vec<u32> {
    data.get_all_positions().map(|(&id, _)| id).collect()
}

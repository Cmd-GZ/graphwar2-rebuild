//! Run the creation and replacement sequence from tools/manager_identity.py.
use gw2_rebuild::_scaffold::id_probe::IdProbe;
use gw2_rebuild::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
use gw2_rebuild::graphwar_event::{EntityRemovedEvent, GraphwarEvent};
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_soldier_manager::GraphwarSoldierManager;
use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
use serde_json::{json, Value};
use std::cell::RefCell;
use std::rc::Rc;

fn fields(event: GraphwarEvent) -> Value {
    match event {
        GraphwarEvent::ConnectionRemoved(e) => {
            assert_eq!(e.reason, None);
            json!([6, e.connection_id])
        }
        GraphwarEvent::PlayerInfo(e) => json!([13, e.player_id, e.connection_id]),
        GraphwarEvent::SoldierInfo(e) => json!([15, e.soldier_id, e.player_id]),
        GraphwarEvent::TargetInfo(e) => json!([23, e.target_id]),
        GraphwarEvent::EffectInfo(e) => json!([
            44,
            e.pos_x.to_bits(),
            e.pos_y.to_bits(),
            e.effect_id,
            e.start_tick,
            e.effect_type.code()
        ]),
        other => panic!("unexpected event {other:?}"),
    }
}

#[test]
fn four_managers_share_ids_but_explicit_ids_do_not_advance_them() {
    for line in include_str!("../fixtures/manager_identity_truth.jsonl").lines() {
        let trace: Value = serde_json::from_str(line).unwrap();
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let pm = GraphwarPlayerManager::new(&mut handler, queue.clone(), Default::default());
        let sm = GraphwarSoldierManager::new(&mut handler, queue.clone(), Default::default());
        let tm = GraphwarTargetManager::new(&mut handler, queue.clone(), Default::default());
        let em = GraphwarEffectManager::new(&mut handler, queue.clone(), Default::default());
        let seed = trace["seed"].as_u64().unwrap() as u32;
        let ids = IdProbe::install(seed);
        let mut states = trace["states"].as_array().unwrap().iter();
        let mut check = || {
            let players = pm.borrow();
            let state = json!([
                ids.cursor(),
                players.get_num_players(),
                players.get_leader_connection_id(),
                queue.borrow().len()
            ]);
            assert_eq!(&state, states.next().unwrap(), "seed {seed}");
            let keys: Vec<_> = players.get_all_players().copied().collect();
            assert_eq!(keys.len(), players.get_num_players() as usize);
            assert_eq!(keys, players.players.keys().copied().collect::<Vec<_>>());
            for key in [seed, 35, 63, 101, 102, u32::MAX] {
                assert_eq!(players.is_player(key), keys.contains(&key));
                assert_eq!(
                    players.get_player_connection_id(key),
                    players.players.get(&key).copied()
                );
            }
        };
        check();
        let first = pm.borrow_mut().add_new_player(u32::MAX);
        assert_eq!(first, seed);
        check();
        let soldier = sm.borrow_mut().add_new_soldier(first);
        assert_eq!(soldier, first.wrapping_add(1));
        assert_eq!(sm.borrow().get_soldier_owner(soldier), Some(first));
        check();
        let target = tm.borrow_mut().add_new_target();
        assert_eq!(target, soldier.wrapping_add(1));
        check();
        let effect = em
            .borrow_mut()
            .add_new_effect((1.375, -99.5), EffectType::Death, u32::MAX);
        assert_eq!(effect, target.wrapping_add(1));
        assert_eq!(em.borrow().get_effect(effect).unwrap().start_tick, u32::MAX);
        check();

        sm.borrow_mut().add_soldier(35, 63);
        check();
        assert_eq!(sm.borrow().get_all_soldiers().count(), 2);
        assert_eq!(sm.borrow().get_soldier_owner(35), Some(63));
        for _ in 0..2 {
            tm.borrow_mut().add_target(35);
            check();
            assert_eq!(tm.borrow().get_all_targets().count(), 2);
        }
        em.borrow_mut()
            .add_effect(63, (-0.0, 0.125), EffectType::Explosion, 0);
        check();
        em.borrow_mut()
            .add_effect(63, (0.0, -2.5), EffectType::Spark, 73);
        check();
        assert_eq!(
            em.borrow().get_effect(63).unwrap().effect_type,
            EffectType::Spark
        );
        assert!(em.borrow().get_effect(35).is_none());

        for (id, conn) in [(35, 7), (63, 7), (101, 1 << 31), (102, 0)] {
            pm.borrow_mut().add_player(id, conn);
            check();
        }
        let remove = |entity_id| {
            pm.borrow_mut()
                .handle_entity_removed_event(&GraphwarEvent::EntityRemoved(EntityRemovedEvent {
                    entity_id,
                }));
        };
        for id in [102, 35, 35, 63, 101, first] {
            remove(id);
            check();
        }
        for connection in [5, 6] {
            pm.borrow_mut().add_player(35, connection);
            check();
        }
        remove(35);
        check();
        assert!(states.next().is_none());
        let events = queue.borrow_mut().drain_entries();
        assert_eq!(
            Value::Array(events.into_iter().map(fields).collect()),
            trace["events"]
        );
    }
}

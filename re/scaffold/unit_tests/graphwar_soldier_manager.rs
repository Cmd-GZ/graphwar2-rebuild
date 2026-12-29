    use super::*;
    use crate::_scaffold::re_meta::graphwar_soldier_manager::{
        SoldierEvent, EVENT_ENTITY_REMOVED, EVENT_SOLDIER_INFO, TAG_ENTITY_REMOVED,
        TAG_SOLDIER_INFO,
    };

    /// 两列表：写进去能按主人取回来。
    #[test]
    fn owner_lookup_round_trip() {
        let mut table = SoldierTable::default();
        table.set_silent(100, 1);
        table.set_silent(101, 1);
        table.set_silent(200, 2);
        let mut owned = table.get_soldiers_from_owner(1);
        owned.sort_unstable();
        assert_eq!(owned, vec![100, 101]);
        assert_eq!(table.get_soldiers_from_owner(2), vec![200]);
        assert!(table.get_soldiers_from_owner(3).is_empty());
        assert_eq!(table.get_soldier_owner(101), Some(1));
        assert_eq!(table.get_soldier_owner(999), None);
        assert_eq!(table.len(), 3);
    }

    /// 级联：玩家没了 ⇒ 他的每个士兵各发一条 `EntityRemoved`，**玩家自己不发**。
    #[test]
    fn removing_an_owner_cascades_to_his_soldiers() {
        let mut table = SoldierTable::default();
        table.set_silent(100, 1);
        table.set_silent(101, 1);
        table.set_silent(200, 2);
        let expected: Vec<_> = table
            .get_soldiers_from_owner(1)
            .into_iter()
            .map(|entity_id| SoldierEvent::EntityRemoved { entity_id })
            .collect();
        table.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 1,
        }));
        assert_eq!(table.take_outbox(), expected);
        // 拿一个士兵号当输入：没有谁的主人是它 ⇒ 不发（⇒ 不会自激）
        table.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 100,
        }));
        assert!(table.take_outbox().is_empty());
        assert_eq!(table.len(), 1);
        assert_eq!(table.get_soldier_owner(200), Some(2));
    }

    /// 整表重发 = 每个桶一行；tag 与载荷长度钉死。
    #[test]
    fn send_all_info_emits_one_pair_per_row() {
        let mut table = SoldierTable::default();
        table.set_silent(5, 1);
        table.set_silent(6, 1);
        table.send_all_info_events();
        let events = table.take_outbox();
        assert_eq!(events.len(), 2);
        assert!(events.iter().all(|e| e.tag() == TAG_SOLDIER_INFO));
        assert_eq!(TAG_SOLDIER_INFO & 0xff, EVENT_SOLDIER_INFO as u64);
        assert_eq!(TAG_ENTITY_REMOVED & 0xff, EVENT_ENTITY_REMOVED as u64);
        assert_eq!(
            SoldierEvent::SoldierInfo {
                first: 0,
                second: 0
            }
            .payload_len(),
            8
        );
        assert_eq!(
            SoldierEvent::EntityRemoved { entity_id: 0 }.payload_len(),
            4
        );
    }

    /// `new` 订阅的两条事件，名字与长度对得上。
    #[test]
    fn subscription_names_and_lengths() {
        for (name, len) in SUBSCRIBED_EVENTS {
            assert_eq!(name.len(), len, "{name}");
        }
    }

    #[test]
    fn new_subscribes_the_two_events() {
        let q = Rc::new(RefCell::new(GraphwarEventQueue::default()));
        let mut h = GraphwarEventHandler::new(q.clone());
        let table = GraphwarSoldierManager::new(&mut h, q.clone(), Weak::new());
        for (name, _) in SUBSCRIBED_EVENTS {
            assert_eq!(h.subscriber_count(name), 1);
        }
        table.borrow_mut().set_silent(2001, 350);
        q.borrow_mut()
            .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 17 }));
        h.process_next_event().unwrap();
        assert_eq!(
            q.borrow_mut().get_event(),
            Some(GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
                soldier_id: 2001,
                player_id: 350
            }))
        );
        q.borrow_mut()
            .add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 350 }));
        h.process_next_event().unwrap();
        assert_eq!(
            q.borrow_mut().get_event(),
            Some(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 2001 }))
        );
        assert!(table.borrow().is_empty());
    }

    #[test]
    fn outbox_tracks_the_three_emitters() {
        let mut table = SoldierTable::default();
        table.add_soldier(100, 1);
        assert_eq!(
            table.take_outbox(),
            vec![SoldierEvent::SoldierInfo {
                first: 100,
                second: 1
            }]
        );
        table.set_silent(101, 1);
        table.set_silent(200, 2);
        assert!(table.outbox_len() == 0, "set_silent 不发事件");
        // 整表重播：三行 ⇒ 三条 (15)
        table.send_all_info_events();
        assert_eq!(table.outbox_len(), 3);
        let _ = table.take_outbox();
        // 级联：玩家 1 名下有 100/101 ⇒ 两条 (14)
        table.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 1,
        }));
        let cascaded = table.take_outbox();
        assert_eq!(cascaded.len(), 2);
        assert!(cascaded.iter().all(|e| e.tag() == TAG_ENTITY_REMOVED));
        assert_eq!(table.len(), 1);
        // 拿士兵号当输入 ⇒ 没有谁的主人是它 ⇒ 一条都不发
        let _ = table.take_outbox();
        table.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 100,
        }));
        assert!(table.take_outbox().is_empty());
        assert_eq!(table.outbox_len(), 0);
    }

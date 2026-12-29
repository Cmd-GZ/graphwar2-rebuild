    use super::*;
    use crate::_scaffold::re_meta::graphwar_player_manager::{
        ConnectionRemoved, PlayerInfo, CONNECTION_REMOVED_ID_OFFSET, EVENT_CONNECTION_REMOVED,
        EVENT_PLAYER_INFO, PLAYER_INFO_CONNECTION_OFFSET, PLAYER_INFO_PLAYER_OFFSET, SUBSCRIPTIONS,
    };

    #[test]
    fn player_info_is_two_u32() {
        assert_eq!(PlayerInfo::PAYLOAD_SIZE, 8);
        assert_eq!(
            (PLAYER_INFO_PLAYER_OFFSET, PLAYER_INFO_CONNECTION_OFFSET),
            (0x08, 0x0c)
        );
        assert_eq!(PlayerInfo::tag_word(), 0x8000_0000_0000_000d);
        assert_eq!(ConnectionRemoved::tag_word(), 0x8000_0000_0000_0006);
        assert_eq!(CONNECTION_REMOVED_ID_OFFSET, 0x20);
    }

    #[test]
    fn cascade_only_on_last_player_of_connection() {
        let mut m = GraphwarPlayerManager::default();
        m.add_player(1, 100);
        m.add_player(2, 100);
        m.add_player(3, 200);
        let mut players = m.get_players_from_connection(100);
        players.sort_unstable();
        assert_eq!(players, [1, 2]);
        m.take_outbox();
        // 同连接还有一个人 ⇒ 不级联。
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 1,
        }));
        assert_eq!(m.outbox_len(), 0);
        // 最后一个 ⇒ 级联一条 (6)。
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 2,
        }));
        assert_eq!(m.outbox_len(), 1);
        assert_eq!(
            m.event_queue.borrow_mut().get_event(),
            Some(GraphwarEvent::ConnectionRemoved(
                ge::ConnectionRemovedEvent {
                    connection_id: 100,
                    reason: None,
                }
            ))
        );
        // 不存在的 id ⇒ 什么也不发。
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 9,
        }));
        assert_eq!(m.outbox_len(), 0);
    }

    // ---- 任务 40：事件流（订阅方向 + 发方向）----

    #[test]
    fn new_registers_the_two_observed_subscriptions() {
        let q = Rc::new(RefCell::new(GraphwarEventQueue::default()));
        let mut h = GraphwarEventHandler::new(q.clone());
        let m = GraphwarPlayerManager::new(&mut h, q.clone(), Weak::new());
        for sub in SUBSCRIPTIONS {
            assert_eq!(h.subscriber_count(sub.name), 1);
        }
        assert_eq!(m.borrow().outbox_len(), 0);
        m.borrow_mut().add_player(91, 400);
        q.borrow_mut()
            .add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 91 }));
        assert_eq!(
            q.borrow_mut().get_event(),
            Some(GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
                player_id: 91,
                connection_id: 400
            }))
        );
        h.process_next_event().unwrap();
        assert_eq!(
            q.borrow_mut().get_event(),
            Some(GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
                connection_id: 400,
                reason: None
            }))
        );
        drop(m);
        q.borrow_mut()
            .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 15 }));
        h.process_events();
        assert!(q.borrow().is_empty());
    }

    /// 发方向：写表 → `PlayerInfo`(13)；级联 → `ConnectionRemoved`(6)。
    #[test]
    fn outbox_tracks_the_two_emitters() {
        let mut m = GraphwarPlayerManager::default();
        m.add_player(1, 100);
        let events = m.take_outbox();
        assert_eq!(events, vec![Event::PlayerInfo]);
        assert_eq!(events[0].wire_tag(), EVENT_PLAYER_INFO);
        // 同连接还有一个人 ⇒ 删掉一个**不**级联 ⇒ 不发件箱
        m.add_player(2, 100);
        let _ = m.take_outbox();
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 1,
        }));
        assert_eq!(m.outbox_len(), 0, "不级联就一条都不发");
        // 最后一个 ⇒ 发一条 (6)
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 2,
        }));
        assert_eq!(m.outbox_len(), 1);
        let events = m.take_outbox();
        assert_eq!(events, vec![Event::ConnectionRemoved]);
        assert_eq!(events[0].wire_tag(), EVENT_CONNECTION_REMOVED);
        // 不存在的 id ⇒ 不发
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 9,
        }));
        assert_eq!(m.outbox_len(), 0);
    }

    /// `new_connection_event` 的处理 = 整表重播（跳板 `0x4553d0` → `0x455160`）。
    #[test]
    fn new_connection_replays_the_whole_table() {
        let mut m = GraphwarPlayerManager::default();
        m.add_player(1, 100);
        m.add_player(2, 100);
        let _ = m.take_outbox();
        m.send_all_info_events();
        assert_eq!(m.outbox_len(), 2);
        let events = m.event_queue.borrow_mut().drain_entries();
        for player_id in 1..=2 {
            assert!(
                events.contains(&GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
                    player_id,
                    connection_id: 100
                }))
            );
        }
        assert_eq!(m.get_player_connection_id(1), Some(100), "重播不改表");
    }

    use super::*;
    use crate::_scaffold::re_meta::graphwar_rank_manager::{
        RankInfo, EVENT_RANK_INFO, EVENT_RANK_REQUEST, RANK_INFO_FLAG_OFFSET,
        RANK_INFO_PLAYER_OFFSET, RANK_INFO_VALUE_OFFSET, RANK_MAP_HASHER_OFFSET,
        RANK_MAP_OFFSET, SUBSCRIPTIONS,
    };
    use crate::graphwar_event::Event;

    #[test]
    fn rank_info_is_three_dwords() {
        assert_eq!(RankInfo::PAYLOAD_SIZE, 12);
        assert_eq!(
            (RANK_INFO_FLAG_OFFSET, RANK_INFO_VALUE_OFFSET, RANK_INFO_PLAYER_OFFSET),
            (8, 0xc, 0x10)
        );
        assert_eq!(RankInfo::tag_word(), 0x8000_0000_0000_0043);
    }

    #[test]
    fn reference_descriptors() {
        assert_eq!(SUBSCRIPTIONS.len(), 2);
        assert_eq!(SUBSCRIPTIONS[0].name, "new_connection_event");
        assert_eq!(SUBSCRIPTIONS[0].handler, "send_all_info_events");
        assert_eq!(SUBSCRIPTIONS[1].name, "entity_removed_event");
        assert_eq!(SUBSCRIPTIONS[1].handler, "handle_entity_removed_event");
        // 两条名字都是 20 字节（`mov w2, #0x14`）。
        assert_eq!(SUBSCRIPTIONS[0].name.len(), 0x14);
        assert_eq!(SUBSCRIPTIONS[1].name.len(), 0x14);
        assert_eq!(EVENT_RANK_INFO, Event::RankInfo as u16);
        assert_eq!(EVENT_RANK_REQUEST, Event::RankRequest as u16);
        assert_eq!(SUBSCRIPTIONS[0].tag, Event::NewConnection as u16);
        assert_eq!(SUBSCRIPTIONS[1].tag, Event::EntityRemoved as u16);
        assert_eq!(RankInfo::TAG, 67);
        let e = RankInfo {
            flag: 1,
            rank: 17,
            player_id: 42,
        };
        assert_eq!(e.triple(), (1, 17, 42));
        assert_eq!(RANK_MAP_OFFSET, 0x18);
        assert_eq!(RANK_MAP_HASHER_OFFSET, 0x20);
        assert_eq!(RANK_MAP_OFFSET + RANK_MAP_HASHER_OFFSET, 0x38);
    }

    #[test]
    fn set_then_remove() {
        let mut m = GraphwarRankManager::default();
        m.set_rank(7, Some(3));
        assert_eq!(
            m.event_queue.borrow_mut().get_event(),
            Some(GraphwarEvent::RankInfo(ge::RankInfoEvent {
                entity_id: 7,
                rank: Some(3)
            }))
        );
        assert_eq!(m.get_rank(7), Some(3));
        m.set_rank(7, None);
        assert_eq!(
            m.event_queue.borrow_mut().get_event(),
            Some(GraphwarEvent::RankInfo(ge::RankInfoEvent {
                entity_id: 7,
                rank: None
            }))
        );
        assert_eq!(m.get_rank(7), None);
    }

    /// `new` 的两条订阅在代码侧落地（顺序 = `0x454fb5` 后 `0x455006`）。
    #[test]
    fn new_registers_the_two_subscriptions() {
        let m = GraphwarRankManager::default();
        let mut handler = GraphwarEventHandler::default();
        let bound = GraphwarRankManager::new(&mut handler, Default::default(), Default::default());
        assert_eq!(std::rc::Rc::weak_count(&bound), 3);
        assert_eq!(handler.subscriber_count("new_connection_event"), 1);
        assert_eq!(handler.subscriber_count("entity_removed_event"), 1);
        assert_eq!(handler.subscribers().len(), 2);
        assert!(m.outbox_len() == 0);
    }

    /// 发方向两处：`set_rank` 两条路各一条 (67)，`send_all_info_events` 按表长重播，
    /// `handle_entity_removed_event` **一条都不发**（`0x454e80` 体内零 `add_event`）。
    #[test]
    fn outbox_tracks_the_two_emitters() {
        let mut m = GraphwarRankManager::default();
        m.set_rank(7, Some(3));
        assert_eq!(m.take_outbox(), vec![Event::RankInfo]);

        m.send_all_info_events();
        assert_eq!(
            m.event_queue.borrow_mut().drain_entries(),
            vec![GraphwarEvent::RankInfo(ge::RankInfoEvent { entity_id: 7, rank: Some(3) })]
        );
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 7,
        }));
        assert!(
            m.outbox_len() == 0,
            "删一条不发事件（0x454e80 无 add_event）"
        );

        // 撤销支同样发一条（`0x45511f` 在 `cmp edx,1` 的分叉**之后**，两条路共用）。
        m.set_rank(8, None);
        assert_eq!(m.take_outbox(), vec![Event::RankInfo]);
    }

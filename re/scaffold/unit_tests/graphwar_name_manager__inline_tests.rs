    use super::*;
    use crate::_scaffold::re_meta::graphwar_name_manager::{
        NameInfo, EVENT_NAME_INFO, EVENT_NAME_REQUEST, HASHER_SIZE, NAME_INFO_PLAYER_OFFSET,
        NAME_INFO_STRING_OFFSET, NAME_MAP_HASHER_OFFSET, NAME_MAP_OFFSET, RC_BOX_SIZE,
        SELF_WEAK_OFFSET, SUBSCRIPTIONS,
    };
    use crate::graphwar_event::Event;

    #[test]
    fn name_info_is_string_then_u32() {
        assert_eq!(NameInfo::PAYLOAD_SIZE, 0x20);
        assert_eq!(NameInfo::STRING_SIZE, 24);
        assert_eq!((NAME_INFO_STRING_OFFSET, NAME_INFO_PLAYER_OFFSET), (0, 0x18));
        assert_eq!(NameInfo::tag_word(), 0x8000_0000_0000_003c);
    }

    #[test]
    fn reference_descriptors() {
        assert_eq!(SUBSCRIPTIONS.len(), 2);
        assert_eq!(SUBSCRIPTIONS[0].name, "new_connection_event");
        assert_eq!(SUBSCRIPTIONS[0].handler, "send_all_info_events");
        assert_eq!(SUBSCRIPTIONS[1].name, "entity_removed_event");
        assert_eq!(SUBSCRIPTIONS[1].handler, "handle_entity_removed_event");
        // 两个名字都是 20 字节（`mov w2, #0x14`，arm64 0x40b03c / 0x40b088）。
        assert_eq!(SUBSCRIPTIONS[0].name.len(), 0x14);
        assert_eq!(SUBSCRIPTIONS[1].name.len(), 0x14);
        assert_eq!(EVENT_NAME_INFO, Event::NameInfo as u16);
        assert_eq!(EVENT_NAME_REQUEST, Event::NameRequest as u16);
        assert_eq!(SUBSCRIPTIONS[0].tag, Event::NewConnection as u16);
        assert_eq!(SUBSCRIPTIONS[1].tag, Event::EntityRemoved as u16);
        assert_eq!(NameInfo::TAG, 60);
        let e = NameInfo {
            name: "abc".to_string(),
            player_id: 9,
        };
        assert_eq!((e.name.as_str(), e.player_id), ("abc", 9));
    }

    #[test]
    fn set_then_remove() {
        let mut m = GraphwarNameManager::default();
        m.set_name(7, "Ann".into());
        assert_eq!(m.get_name(7).as_deref(), Some("Ann"));
        let removed = GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 7 });
        m.handle_entity_removed_event(&removed);
        m.handle_entity_removed_event(&removed);
        assert_eq!(m.get_name(7), None);
        assert_eq!(m.take_outbox(), vec![Event::NameInfo]);
    }

    /// 72 B 布局的三个结论（模块文档 §7，G1 结案）：盒 0x60、自句柄 `+0x00`、
    /// hasher **16** 字节 ⇒ `+0x18` 表 + 32 B + `+0x38` hasher 16 B = 72，没有空洞。
    #[test]
    fn layout_covers_all_seventy_two_bytes() {
        assert_eq!(RC_BOX_SIZE, 0x60);
        assert_eq!(RC_BOX_SIZE, 16 + 8 + 72, "RcInner(16) + borrow 标志(8) + M(72)");
        assert_eq!(SELF_WEAK_OFFSET, 0);
        assert_eq!(NAME_MAP_OFFSET, 0x18);
        assert_eq!(NAME_MAP_HASHER_OFFSET, 0x20);
        assert_eq!(NAME_MAP_OFFSET + 0x20, 0x38, "hasher 在 self+0x38");
        assert_eq!(HASHER_SIZE, 0x10);
        assert_eq!(0x38 + HASHER_SIZE, 72, "hasher 结束 = 结构体尾（没有别的字段）");
    }

    /// `new` 的两条订阅在代码侧落地（顺序 = `0x519209` 后 `0x519255`）。
    #[test]
    fn new_registers_the_two_subscriptions() {
        let m = GraphwarNameManager::default();
        let mut handler = GraphwarEventHandler::default();
        let bound = GraphwarNameManager::new(&mut handler, Default::default(), Default::default());
        assert_eq!(std::rc::Rc::weak_count(&bound), 3);
        assert_eq!(handler.subscriber_count("new_connection_event"), 1);
        assert_eq!(handler.subscriber_count("entity_removed_event"), 1);
        assert_eq!(handler.subscribers().len(), 2);
        assert!(m.outbox_len() == 0);
    }

    #[test]
    fn outbox_tracks_the_two_emitters() {
        let mut m = GraphwarNameManager::default();
        m.set_name(7, "Ann".into());
        assert_eq!(m.take_outbox(), vec![Event::NameInfo]);
        m.send_all_info_events();
        assert!(matches!(
            m.event_queue.borrow_mut().get_event(),
            Some(GraphwarEvent::NameInfo(ge::NameInfoEvent { entity_id: 7, name })) if name == "Ann"
        ));
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 7,
        }));
        assert_eq!(m.outbox_len(), 0);
    }

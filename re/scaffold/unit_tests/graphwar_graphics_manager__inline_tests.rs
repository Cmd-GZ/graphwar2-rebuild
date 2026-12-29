    use super::*;
    use crate::_scaffold::re_meta::graphwar_graphics_manager::{
        GraphicsKind, CONTAINER_WEAK_OFFSET, EVENT_FACE_GRAPHICS_INFO, EVENT_HAT_GRAPHICS_INFO,
        EVENT_QUEUE_OFFSET, EVENT_SKIN_GRAPHICS_INFO, HEADER_SIZE, MAP_STRIDE,
        SELF_WEAK_OFFSET, SUBSCRIPTIONS,
    };

    #[test]
    fn maps_are_thirty_bytes_apart() {
        let offs: Vec<usize> = GraphicsKind::ALL.iter().map(|k| k.map_offset()).collect();
        assert_eq!(offs, vec![0x18, 0x48, 0x78]);
        for w in offs.windows(2) {
            assert_eq!(w[1] - w[0], MAP_STRIDE);
        }
    }

    #[test]
    fn tags_are_0x33_or_two_bits() {
        assert_eq!(GraphicsKind::Skin.tag(), 0x33);
        assert_eq!(GraphicsKind::Face.tag(), 0x35);
        assert_eq!(GraphicsKind::Hat.tag(), 0x37);
        assert_eq!(GraphicsKind::Hat.tag_bits(), 0x8000_0000_0000_0037);
        // 三个 setter 各发一条事件（x86 `0x468cde` 那句 `add_event`；tag = 51/53/55）
        assert_eq!(
            GraphicsKind::ALL.map(|k| k.event().wire_tag()),
            [EVENT_SKIN_GRAPHICS_INFO, EVENT_FACE_GRAPHICS_INFO, EVENT_HAT_GRAPHICS_INFO]
        );
        assert_eq!([51u16, 53, 55], GraphicsKind::ALL.map(|k| k.event().wire_tag()));
    }

    /// 三个 setter 写入对应的表与队列。
    #[test]
    fn setters_leave_one_event_in_the_outbox() {
        let mut g = GraphwarGraphicsManager::default();
        assert_eq!(g.outbox_len(), 0);
        g.set_skin_graphics(229, "target".to_owned());
        assert_eq!(g.skins.get(&229).map(String::as_str), Some("target"));
        g.set_face_graphics(229, "no_face".to_owned());
        g.set_hat_graphics(229, "no_hat".to_owned());
        assert_eq!(g.outbox_len(), 3);
        assert_eq!(
            g.take_outbox(),
            vec![
                crate::_scaffold::events::Event::SkinGraphicsInfo,
                crate::_scaffold::events::Event::FaceGraphicsInfo,
                crate::_scaffold::events::Event::HatGraphicsInfo
            ]
        );
        assert_eq!(g.outbox_len(), 0, "取走之后清空");
        assert_eq!(g.get_skin_graphics(229).map(String::as_str), Some("target"));
    }

    /// 两个订阅在 `new` 里落码；头部三个字的偏移与 168 B 的切法（模块文档 §2.2）。
    #[test]
    fn new_subscribes_and_168_splits_into_header_plus_three_tables() {
        let mut handler = GraphwarEventHandler::default();
        let bound =
            GraphwarGraphicsManager::new(&mut handler, Default::default(), Default::default());
        assert_eq!(std::rc::Rc::weak_count(&bound), 3);
        assert_eq!(handler.subscriber_count("new_connection_event"), 1);
        assert_eq!(handler.subscriber_count("entity_removed_event"), 1);
        assert_eq!(handler.subscribers().len(), 2);
        assert_eq!(SUBSCRIPTIONS[0].handler, "send_all_info_events");
        assert_eq!(SUBSCRIPTIONS[1].handler, "handle_entity_removed_event");
        // 168 = 0x18 头 + 3 × 0x30 表，**表后面没有字节**（任务 77 改正）
        assert_eq!(HEADER_SIZE + 3 * MAP_STRIDE, 168);
        assert_eq!(MAP_STRIDE, 0x30);
        assert_eq!(
            (SELF_WEAK_OFFSET, EVENT_QUEUE_OFFSET, CONTAINER_WEAK_OFFSET),
            (0x00, 0x08, 0x10)
        );
    }

    /// 整表重播：三张表逐条发，tag 分别是 51/53/55（第三处 = 55，`0x46903f or rdx,4`）。
    #[test]
    fn replay_emits_51_53_55_in_table_order() {
        let mut g = GraphwarGraphicsManager::default();
        g.set_skin_graphics(1, "yellow".to_owned());
        g.set_face_graphics(1, "smile".to_owned());
        g.set_hat_graphics(1, "cap".to_owned());
        let _ = g.take_outbox();
        g.send_all_info_events();
        assert_eq!(g.outbox_len(), 3);
        assert_eq!(
            g.take_outbox(),
            vec![
                crate::_scaffold::events::Event::SkinGraphicsInfo,
                crate::_scaffold::events::Event::FaceGraphicsInfo,
                crate::_scaffold::events::Event::HatGraphicsInfo
            ]
        );
        // 删一条：三张表各删一次，**一条事件都不发**（0x469220 体内零 add_event）
        let _ = g.take_outbox();
        g.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 1,
        }));
        assert_eq!(g.outbox_len(), 0);
        assert_eq!(g.get_skin_graphics(1), None);
        assert_eq!(g.get_face_graphics(1), None);
        assert_eq!(g.get_hat_graphics(1), None);
    }

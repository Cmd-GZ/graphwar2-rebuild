    use super::*;
    use crate::_scaffold::re_meta::graphwar_color_manager::{
        ColorInfo, SeqRng, COLOR_INFO_B_OFFSET, COLOR_INFO_ENTITY_OFFSET, COLOR_INFO_G_OFFSET,
        COLOR_INFO_R_OFFSET, CONTAINER_WEAK_OFFSET, EVENT_QUEUE_OFFSET, HEADER_SIZE,
        POOL_MAP_OFFSET, SELF_WEAK_OFFSET, SUBSCRIPTIONS, USED_MAP_OFFSET,
    };

    #[test]
    fn color_is_three_bytes_rgb() {
        assert_eq!(GraphwarColor::SIZE, 3);
        assert_eq!(GraphwarColor::FIELD_NAMES, ["r", "g", "b"]);
        let c = GraphwarColor::new(1, 2, 3);
        assert_eq!(c.to_u32(), 0x0003_0201);
        assert_eq!(GraphwarColor::from_u32(0x0003_0201), c);
        assert_eq!(c.triple(), (1, 2, 3));
    }

    #[test]
    fn color_info_offsets() {
        assert_eq!(ColorInfo::PAYLOAD_SIZE, 8);
        assert_eq!(
            (
                COLOR_INFO_ENTITY_OFFSET,
                COLOR_INFO_R_OFFSET,
                COLOR_INFO_G_OFFSET,
                COLOR_INFO_B_OFFSET
            ),
            (0x00, 0x04, 0x05, 0x06)
        );
        assert_eq!(ColorInfo::tag_word(), 0x8000_0000_0000_003d);
    }

    #[test]
    fn two_tables_are_disjoint_and_six_each() {
        assert_eq!(TEAM1_COLORS.len(), TEAM_POOL_LEN);
        assert_eq!(TEAM2_COLORS.len(), TEAM_POOL_LEN);
        for a in TEAM1_COLORS.iter() {
            assert!(!TEAM2_COLORS.contains(a), "两表必须不相交");
        }
    }

    /// 头部三个字：弱自句柄 / 事件通道 / 容器弱引用（模块文档 §6）。
    #[test]
    fn header_is_three_words_before_the_two_tables() {
        assert_eq!(
            (SELF_WEAK_OFFSET, EVENT_QUEUE_OFFSET, CONTAINER_WEAK_OFFSET, HEADER_SIZE),
            (0x00, 0x08, 0x10, 0x18)
        );
        // 120 = 0x18 头 + 0x30 占用表 + 0x30 队池表 —— 逐位（建盒 `0x524140` 的 alloc 是 0x90）
        assert_eq!(HEADER_SIZE + 0x30 + 0x30, 120);
        assert_eq!(USED_MAP_OFFSET, HEADER_SIZE);
        assert_eq!(POOL_MAP_OFFSET, USED_MAP_OFFSET + 0x30);
    }

    /// 订阅：两条，名字/长度/处理器与 `0x4656a5` / `0x4656f6` 那两条一致。
    #[test]
    fn new_subscribes_the_two_events() {
        let m = GraphwarColorManager::default();
        let mut handler = GraphwarEventHandler::default();
        let bound = GraphwarColorManager::new(&mut handler, Default::default(), Default::default());
        assert_eq!(std::rc::Rc::weak_count(&bound), 3);
        assert_eq!(handler.subscriber_count("new_connection_event"), 1);
        assert_eq!(handler.subscriber_count("entity_removed_event"), 1);
        assert_eq!(handler.subscribers().len(), 2);
        assert_eq!(SUBSCRIPTIONS[0].tag, 5);
        assert_eq!(SUBSCRIPTIONS[1].tag, 14);
        assert_eq!(SUBSCRIPTIONS[0].handler, "send_all_info_events");
        assert_eq!(SUBSCRIPTIONS[1].handler, "handle_entity_removed_event");
        assert!(m.outbox_len() == 0);
        assert_eq!(m.used.len(), 0);
    }

    /// 发方向两处：`set_color`/`add_team_color` 各一条 (61)，整表重播 N 条，
    /// `handle_entity_removed_event` **一条都不发**（`0x465570` 体内零 `add_event`）。
    #[test]
    fn outbox_tracks_the_two_emitters() {
        let mut rng = SeqRng::new(vec![0], vec![]);
        let mut m = GraphwarColorManager::default();
        m.set_color(1, GraphwarColor::new(1, 2, 3));
        assert_eq!(m.outbox_len(), 1);
        assert_eq!(m.take_outbox(), vec![crate::_scaffold::events::Event::ColorInfo]);
        // `add_team_color` 走同一条 `set_color` ⇒ 同样一条
        m.add_team_color_with_rng(2, TEAM1_KEY, &mut rng);
        assert_eq!(m.get_color(2), Some(&TEAM1_COLORS[0]));
        assert_eq!(m.outbox_len(), 1);
        // 整表重播：两行 ⇒ 两条
        m.send_all_info_events();
        assert_eq!(m.outbox_len(), 3);
        // 删一条不发事件
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 2,
        }));
        assert_eq!(m.outbox_len(), 3, "0x465570 体内零 add_event");
        assert!(m.get_color(2).is_none(), "删掉之后颜色回到池子");
    }

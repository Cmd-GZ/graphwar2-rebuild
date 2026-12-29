    use super::*;
    use crate::_scaffold::offline_match::Match;
    use crate::graphwar_event::Event;
    use crate::_scaffold::re_meta::graphwar_game_state_manager::SUBSCRIBED_EVENTS;
    use crate::_scaffold::offline_events::GsmEvents;
    use crate::_scaffold::server::RoomState;

    fn room() -> RoomState {
        RoomState {
            room_name: "gw2".into(),
            game_state: "Setup".into(),
            axis_mode: "XY".into(),
            function_mode: "NormalFunction".into(),
            turn_mode: "SequentialTurns".into(),
            time_mode: "Timer1m".into(),
        }
    }

    /// 7 条订阅逐条钉死：名字、长度（`docs/07` §7.2 的 10/20/20/24/21/24/18）、判别值、
    /// 处理器入口、体内 `add_event` 处数。
    #[test]
    fn the_seven_subscriptions_are_the_ones_in_the_binary() {
        assert_eq!(SUBSCRIBED_EVENTS.len(), 7);
        let names: Vec<&str> = SUBSCRIBED_EVENTS.iter().map(|s| s.name).collect();
        assert_eq!(
            names,
            vec![
                "tick_event",
                "new_connection_event",
                "entity_removed_event",
                "connection_removed_event",
                "function_points_event",
                "skin_graphics_info_event",
                "chat_message_event",
            ]
        );
        // 订阅点处 `mov edx, 长度` 的立即数（`0x477c87` … `0x477e8b`）
        let lens: Vec<usize> = names.iter().map(|n| n.len()).collect();
        assert_eq!(lens, vec![10, 20, 20, 24, 21, 24, 18]);

        let tags: Vec<u16> = SUBSCRIBED_EVENTS.iter().map(|s| s.tag).collect();
        assert_eq!(tags, vec![0, 5, 14, 6, 37, 51, 71]);

        let entries: Vec<u64> = SUBSCRIBED_EVENTS.iter().map(|s| s.entry).collect();
        assert_eq!(
            entries,
            vec![0x470840, 0x477140, 0x476a20, 0x477540, 0x4758b0, 0x4741a0, 0x473d00]
        );

        // 体内 add_event 合计 10 处（`dispatch/86` 与本轮复跑同为 10）
        let adds: usize = SUBSCRIBED_EVENTS.iter().map(|s| s.add_event).sum();
        assert_eq!(adds, 10);
        let per: Vec<usize> = SUBSCRIBED_EVENTS.iter().map(|s| s.add_event).collect();
        assert_eq!(per, vec![1, 4, 1, 2, 1, 1, 0]);

        // 处理器名（arm64 `.symtab` → x86 vaddr，`fixtures/sym_match.tsv`；等级 观测）
        let handlers: Vec<&str> = SUBSCRIBED_EVENTS.iter().map(|s| s.handler).collect();
        assert_eq!(
            handlers,
            vec![
                "GraphwarGameStateManager::handle_tick",
                "GraphwarGameStateManager::handle_new_connection_event",
                "GraphwarGameStateManager::handle_entity_removed_event",
                "GraphwarGameStateManager::handle_connection_removed_event",
                "GraphwarGameStateManager::handle_function_points",
                "GraphwarGameStateManager::handle_graphics_info",
                "GraphwarGameStateManager::handle_chat_message",
            ]
        );

        // 判别值必须与 `events.rs` 的枚举同名同值
        assert_eq!(SUBSCRIBED_EVENTS[0].tag, Event::TickEvent.wire_tag() as u16);
        assert_eq!(SUBSCRIBED_EVENTS[1].tag, Event::NewConnection.wire_tag() as u16);
        assert_eq!(SUBSCRIBED_EVENTS[2].tag, Event::EntityRemoved.wire_tag() as u16);
        assert_eq!(SUBSCRIBED_EVENTS[3].tag, Event::ConnectionRemoved.wire_tag() as u16);
        assert_eq!(SUBSCRIBED_EVENTS[4].tag, Event::FunctionPoints.wire_tag() as u16);
        assert_eq!(SUBSCRIBED_EVENTS[5].tag, Event::SkinGraphicsInfo.wire_tag() as u16);
        assert_eq!(SUBSCRIBED_EVENTS[6].tag, Event::ChatMessage.wire_tag() as u16);
    }

    /// 7 条订阅的处理器我方都有函数体（模块文档 §4）；**入方向**每个处理器被调到时都记一条
    /// `delivered`，所以"订阅了 7 条"与"7 条都能收到"在这里一一对应。
    #[test]
    fn all_seven_handlers_register_and_drop_with_the_manager() {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::default()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let manager = GraphwarGameStateManager::new(&mut handler, queue.clone(), Weak::new(), true);
        for sub in SUBSCRIBED_EVENTS {
            assert!(sub.landed);
            assert_eq!(handler.subscriber_count(sub.name), 1);
        }
        assert_eq!(queue.borrow_mut().drain_tags(), vec![Event::GameStateInfo]);
        let weak = Rc::downgrade(&manager);
        drop(manager);
        assert!(weak.upgrade().is_none());
    }

    #[test]
    fn the_event_layer_starts_with_seven_subscriptions_and_empty_boxes() {
        let events = GsmEvents::new();
        assert_eq!(events.subscribed.len(), 7);
        assert_eq!(events.subscribed[0], "tick_event");
        assert_eq!(events.subscribed[6], "chat_message_event");
        assert!(events.outbox.is_empty());
        assert!(events.delivered.is_empty());
        assert_eq!(events, GsmEvents::default());
    }

    /// `tick` 处理器：**入方向**记一条 `TickEvent`；没有到期对象时**发件箱为空**
    /// （原版体内那 1 处 `add_event` 属未落地的第 ③ 段）。
    #[test]
    fn handle_tick_records_delivery_and_publishes_nothing_when_nothing_is_due() {
        let mut m = Match::new(room(), vec![], vec![], (0, 0));
        assert_eq!(m.subscribed_events().len(), 7);
        assert_eq!(m.outbox_len(), 0);
        let out = m.handle_tick(0);
        assert!(out.is_empty(), "没有排队销毁 ⇒ 没有报文");
        assert_eq!(m.delivered_events(), &[Event::TickEvent]);
        assert_eq!(m.outbox_len(), 0);
        assert!(m.take_outbox().is_empty());
    }

    /// 两个登记表处理器：**只写登记表、不发报文**（发方向缺口照实记成 0）。
    #[test]
    fn the_two_registration_handlers_publish_nothing() {
        let mut m = Match::new(room(), vec![], vec![], (0, 0));
        assert!(m.note_skin_graphics(701, "bot_x"));
        assert_eq!(m.entity_effect_of(701), Some(crate::graphwar_effect_manager::EffectType::Ash));
        m.handle_entity_removed(701);
        assert_eq!(m.entity_effect_of(701), None);
        // 原版这两处体内各有 1 处 add_event（56 / 44），我方一条都不发
        assert_eq!(m.outbox_len(), 0);
        assert_eq!(
            m.delivered_events(),
            &[Event::SkinGraphicsInfo, Event::EntityRemoved]
        );
    }

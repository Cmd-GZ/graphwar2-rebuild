    use super::*;
    use crate::_scaffold::history_probe::History;
    use crate::_scaffold::re_meta::function_history_recorder::{
        is_fire_event, is_function_info_event, EVENT_FIRE_TAG, EVENT_FUNCTION_INFO_TAG,
        PLAYER_ID_OFFSET, RECORD_SIZE, SOLDIER_ID_OFFSET, SUBSCRIPTION_NAME_LEN, TEXT_OFFSET,
    };

    #[test]
    fn recorder_and_record_offsets_match_the_elf() {
        use std::mem::{offset_of, size_of};
        assert_eq!(size_of::<FunctionHistoryRecorder>(), 48);
        assert_eq!(offset_of!(FunctionHistoryRecorder, entries), 0);
        assert_eq!(offset_of!(FunctionHistoryRecorder, self_weak), 0x18);
        assert_eq!(offset_of!(FunctionHistoryRecorder, event_queue), 0x20);
        assert_eq!(offset_of!(FunctionHistoryRecorder, container), 0x28);
        assert_eq!(size_of::<FunctionData>(), RECORD_SIZE);
        assert_eq!(offset_of!(FunctionData, text), TEXT_OFFSET);
        assert_eq!(offset_of!(FunctionData, player_id), PLAYER_ID_OFFSET);
        assert_eq!(offset_of!(FunctionData, soldier_id), SOLDIER_ID_OFFSET);
    }

    #[test]
    fn none_does_not_need_a_container_and_a_dropped_subscriber_is_skipped() {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(Rc::clone(&queue));
        let recorder = FunctionHistoryRecorder::new(&mut handler, Rc::clone(&queue), Weak::new());
        let weak = Rc::downgrade(&recorder);
        let event = |corrected_function| GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 5, function: "x".to_owned(), corrected_function,
        });
        queue.borrow_mut().add_event(event(None));
        handler.process_events();
        assert!(recorder.borrow().entries().is_empty());
        drop(recorder);
        assert!(weak.upgrade().is_none());
        queue.borrow_mut().add_event(event(Some("x".to_owned())));
        handler.process_events();
        assert!(queue.borrow().is_empty());
    }

    #[test]
    #[should_panic(expected = "called `Option::unwrap()` on a `None` value")]
    fn corrected_text_requires_the_soldier_table() {
        let mut handler = GraphwarEventHandler::default();
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let recorder = FunctionHistoryRecorder::new(&mut handler, queue, Weak::new());
        recorder.borrow_mut().handle_function_fire_event(&GraphwarEvent::FunctionInfo(
            ge::FunctionInfoEvent {
                owner_id: 5,
                function: "x".into(),
                corrected_function: Some("x".into()),
            },
        ));
    }

    #[test]
    #[should_panic(expected = "explicit panic")]
    fn direct_call_with_fire_instead_of_info_panics() {
        let mut handler = GraphwarEventHandler::default();
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let recorder = FunctionHistoryRecorder::new(&mut handler, queue, Weak::new());
        recorder
            .borrow_mut()
            .handle_function_fire_event(&GraphwarEvent::FunctionFire(ge::FunctionFireEvent {
                soldier_id: 5,
            }));
    }

    /// `new` 里那一条订阅在（`wired` 第一件）；发件箱恒空是**正面证据**（0x3f0e40 无 add_event）。
    #[test]
    fn new_subscribes_function_info_event_only() {
        let h = History::new();
        assert_eq!(h.subscribed, vec!["function_info_event"]);
        assert_eq!(h.subscribed.len(), 1);
        assert_eq!(SUBSCRIPTION_NAME.len(), SUBSCRIPTION_NAME_LEN);
        assert_eq!(EVENT_FUNCTION_INFO_TAG, 0x8000_0000_0000_0023);
        assert_eq!(
            EVENT_FUNCTION_INFO_TAG,
            crate::_scaffold::re_meta::graphwar_event::TAG_BASE
                | u64::from(ge::Event::FunctionInfo.wire_tag()),
        );
        assert!(h.outbox.is_empty());
        assert!(h.is_empty());
    }

    /// 三个闸：tag 35 才收、`None` 文本直接丢、其余全进（不去重、无上限）。
    #[test]
    fn handler_gates_match_the_three_x86_checks() {
        let mut h = History::new();
        // 闸①：tag 不是 35 ⇒ 原版 panic（0x3f0e60 → 0x3f0fee），本模型返回 false
        assert!(!h.handle_function_info_event(1, Some("x".into()), |_| Some(229), 33 | 0x8000_0000_0000_0000));
        assert!(h.is_empty());
        // 闸②：Option<String> 是 None ⇒ 原版直接 return（0x3f0e6e / 0x3f0e72）
        assert!(!h.handle_function_info_event(1, None, |_| Some(229), EVENT_FUNCTION_INFO_TAG));
        assert!(h.is_empty());
        // 闸③：士兵查得玩家；Windows +0x18 是玩家 ID，不是旧推断的 RGB。
        assert!(h.handle_function_info_event(7, Some("sin(x)".into()), |_| Some(229), EVENT_FUNCTION_INFO_TAG));
        assert_eq!(h.len(), 1);
        assert_eq!(h.entries()[0], FunctionData::new("sin(x)", 229, 7));
        // 不去重：同一条再来一次就是两条
        assert!(h.handle_function_info_event(7, Some("sin(x)".into()), |_| Some(229), EVENT_FUNCTION_INFO_TAG));
        assert_eq!(h.count_of("sin(x)"), 2);
        // 发方向：一条也不发
        assert_eq!(h.outbox_len(), 0);
        assert!(h.take_outbox().is_empty());
    }

    /// 旧名别名与新名指向同一个值（35），裁决只改名字不改字节。
    #[test]
    fn legacy_names_still_point_at_tag_35() {
        assert_eq!(EVENT_FIRE_TAG, EVENT_FUNCTION_INFO_TAG);
        assert!(is_fire_event(EVENT_FUNCTION_INFO_TAG));
        assert!(is_function_info_event(0x8000_0000_0000_0023));
        assert!(!is_function_info_event(0x8000_0000_0000_0021));
    }

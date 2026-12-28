    use super::*;
    use crate::_scaffold::re_meta::graphwar_game_recorder::*;
    use core::mem::{align_of, offset_of, size_of};

    /// 结构体 5 个字段的偏移与总尺寸（模块文档 §2 那张表的机检版）。
    #[test]
    fn recorder_layout_matches_the_binary_window() {
        assert_eq!(size_of::<GraphwarGameRecorder>(), RECORDER_SIZE);
        assert_eq!(
            size_of::<GraphwarGameRecorder>(),
            56,
            "add_module 的 size 实参"
        );
        assert_eq!(align_of::<GraphwarGameRecorder>(), 8);
        assert_eq!(offset_of!(GraphwarGameRecorder, events), 0x00);
        assert_eq!(offset_of!(GraphwarGameRecorder, self_weak), 0x18);
        assert_eq!(offset_of!(GraphwarGameRecorder, event_queue), 0x20);
        assert_eq!(offset_of!(GraphwarGameRecorder, module_container), 0x28);
        assert_eq!(
            offset_of!(GraphwarGameRecorder, last_state),
            OFFSET_LAST_STATE
        );
        assert_eq!(offset_of!(GraphwarGameRecorder, last_state), 0x30);
        // `Vec<EventInfo>` 自己占 24 字节 ⇒ 下一个字段必须正好接在 +0x18。
        assert_eq!(size_of::<Vec<EventInfo>>(), 24);
        assert_eq!(size_of::<Weak<RefCell<GraphwarGameRecorder>>>(), 8);
        assert_eq!(size_of::<Rc<RefCell<GraphwarEventQueue>>>(), 8);
        assert_eq!(size_of::<Weak<RefCell<GraphwarModuleContainer>>>(), 8);
    }

    /// `__rust_alloc(0x50, 8)` 的 **0x50 是 RcInner，不是结构体**（本轮最关键的更正）。
    #[test]
    fn rust_alloc_0x50_is_the_rc_inner_not_the_struct() {
        assert_eq!(
            size_of::<RefCell<GraphwarGameRecorder>>(),
            REFCELL_RECORDER_SIZE
        );
        // RcInner = { strong, weak, value }
        assert_eq!(
            size_of::<RefCell<GraphwarGameRecorder>>() + 2 * size_of::<usize>(),
            RC_INNER_SIZE
        );
        assert_eq!(RC_INNER_SIZE, 0x50);
        // 从 RcInner 基址算 last_state 才落在 `+0x48`（旧文档的口径）：
        // value(RefCell) 在 +0x10，结构体在 +0x18，结构体内的 +0x30。
        assert_eq!(2 * size_of::<usize>() + 8 + OFFSET_LAST_STATE, 0x48);
    }

    #[test]
    fn event_info_stride_and_tick_offset() {
        assert_eq!(size_of::<GraphwarEvent>(), GRAPHWAR_EVENT_SIZE);
        assert_eq!(size_of::<EventInfo>(), EVENT_INFO_STRIDE);
        assert_eq!(offset_of!(EventInfo, event), 0);
        assert_eq!(offset_of!(EventInfo, tick), 0x48);
        assert_eq!(size_of::<Option<GameState>>(), 1);
    }

    /// `new` 的三条接线（自指 Weak / 队列 Rc / 容器 Weak）+ 32 条订阅真的落到 handler 上。
    #[test]
    fn new_wires_self_weak_queue_container_and_32_subscriptions() {
        let mut handler = GraphwarEventHandler::default();
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let container = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let rec = GraphwarGameRecorder::new(&mut handler, queue.clone(), Rc::downgrade(&container));

        // `Rc::weak_count` = 原始 weak 计数 - 1（强引用自带的那个"隐式 weak"）。
        assert_eq!(Rc::weak_count(&rec), 33);
        assert_eq!(Rc::strong_count(&rec), 1);

        // 自指 Weak：upgrade 出来的就是同一个 Rc（原版 `[rax+0x30] = rax`）。
        let upgraded = rec
            .borrow()
            .self_weak()
            .upgrade()
            .expect("自指 Weak 必须能 upgrade");
        assert!(Rc::ptr_eq(&upgraded, &rec));
        // 队列是**同一个** Rc（原版直接存实参，不拆不 clone 内容）。
        assert!(Rc::ptr_eq(rec.borrow().event_queue(), &queue));
        // 容器 Weak 能 upgrade 回同一个。
        let back = rec
            .borrow()
            .module_container()
            .upgrade()
            .expect("容器 Weak 必须能 upgrade");
        assert!(Rc::ptr_eq(&back, &container));

        // 32 条订阅各一次（原版 0x3d80c4 调 32 次 subscribe_to_event）。
        for name in SUBSCRIPTIONS {
            assert_eq!(handler.subscriber_count(name), 1, "{name} 没订上");
        }
        assert_eq!(handler.subscribers().len(), SUBSCRIPTIONS.len());
    }

    fn turn() -> GraphwarEvent {
        GraphwarEvent::TurnInfo(crate::graphwar_event::TurnInfoEvent {
            player_id: 3,
            soldier_id: 7,
        })
    }

    #[test]
    fn dead_recorder_skips_the_callback() {
        let mut handler = GraphwarEventHandler::default();
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let recorder = GraphwarGameRecorder::new(&mut handler, queue, Weak::new());
        let weak = Rc::downgrade(&recorder);
        drop(recorder);
        assert!(weak.upgrade().is_none());
        assert!(handler.dispatch(&turn()));
    }

    #[test]
    #[should_panic(expected = "called `Option::unwrap()` on a `None` value")]
    fn live_recorder_requires_the_clock() {
        let mut handler = GraphwarEventHandler::default();
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let _recorder = GraphwarGameRecorder::new(&mut handler, queue, Weak::new());
        handler.dispatch(&turn());
    }

    #[test]
    fn callback_reads_module_tick_at_dispatch_and_does_not_keep_a_clock() {
        let container = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let mut handler = GraphwarEventHandler::default();
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let recorder = GraphwarGameRecorder::new(&mut handler, queue, Rc::downgrade(&container));
        assert_eq!(recorder.borrow().last_state(), INITIAL_LAST_STATE);
        for current_tick in [42, u32::MAX] {
            let mut clock = GraphwarTickHandler::default();
            clock.current_tick = current_tick;
            container
                .borrow_mut()
                .add_module(Rc::new(RefCell::new(clock)));
            assert!(handler.dispatch(&turn()));
        }
        assert_eq!(
            recorder
                .borrow()
                .events()
                .iter()
                .map(|e| e.tick)
                .collect::<Vec<_>>(),
            [42, u32::MAX]
        );
    }

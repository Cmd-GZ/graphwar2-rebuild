    use super::*;
    use crate::events::Event;

    /// 订阅方向：`new`（`0x5186c0`）只订一条 `new_connection_event`。
    #[test]
    fn new_registers_the_single_observed_subscription() {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let m = GraphwarModeManager::new(&mut handler, queue.clone(), Weak::new());
        assert_eq!(handler.subscriber_count("new_connection_event"), 1);
        assert!(queue.borrow().is_empty());
        assert_eq!(m.borrow().time_mode, TimeMode::Timer1m);
        assert_eq!(m.borrow().axis_mode, AxisMode::EveryUnit);
        assert_eq!(m.borrow().function_mode, FunctionMode::NormalFunction);
        for name in [
            "axis_mode_info_event",
            "function_mode_info_event",
            "time_mode_info_event",
        ] {
            handler.subscribe_to_event(name, Box::new(|_| {}));
        }

        queue
            .borrow_mut()
            .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 8 }));
        assert_eq!(
            handler.process_observed(),
            [
                Event::NewConnection,
                Event::AxisModeInfo,
                Event::FunctionModeInfo,
                Event::TimeModeInfo
            ]
        );
        drop(m);
        queue
            .borrow_mut()
            .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 9 }));
        assert_eq!(handler.process_observed(), [Event::NewConnection]);
    }

    #[test]
    fn setters_write_back_and_emit() {
        let mut m = GraphwarModeManager::default();
        m.set_axis_mode(AxisMode::EveryFive);
        assert_eq!(m.axis_mode, AxisMode::EveryFive);
        assert_eq!(m.event_queue.borrow().len(), 1);
        m.set_function_mode(FunctionMode::DiffEqFunction);
        assert_eq!(m.function_mode, FunctionMode::DiffEqFunction);
        assert_eq!(m.event_queue.borrow().len(), 2);
        m.set_time_mode(TimeMode::Timer3m);
        assert_eq!(m.time_mode, TimeMode::Timer3m);
        assert_eq!(m.event_queue.borrow().len(), 3);
        // 判别值与 `docs/07` §3.3 全表的 45 / 46 / 48 一致
        assert_eq!(
            (
                Event::AxisModeInfo.wire_tag(),
                Event::FunctionModeInfo.wire_tag(),
                Event::TimeModeInfo.wire_tag()
            ),
            (45, 46, 48)
        );
        assert_eq!(
            m.event_queue.borrow_mut().drain_tags(),
            [
                Event::AxisModeInfo,
                Event::FunctionModeInfo,
                Event::TimeModeInfo
            ]
        );
        assert_eq!(m.event_queue.borrow().len(), 0);
    }

    /// `new_connection_event` 的处理 = 三个模式全量重播（跳板 `0x5186a0` → `0x5185a0`）。
    #[test]
    fn new_connection_replays_three_modes() {
        let mut m = GraphwarModeManager::with_modes(
            AxisMode::OnlyMain,
            FunctionMode::NormalFunction,
            TimeMode::TimerInf,
        );
        m.send_all_info_events();
        assert_eq!(
            m.event_queue.borrow_mut().drain_entries(),
            [
                GraphwarEvent::AxisModeInfo(ge::AxisModeInfoEvent {
                    axis_mode: AxisMode::OnlyMain
                }),
                GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent {
                    function_mode: FunctionMode::NormalFunction
                }),
                GraphwarEvent::TimeModeInfo(ge::TimeModeInfoEvent {
                    time_mode: TimeMode::TimerInf
                }),
            ]
        );
        assert_eq!(m.axis_mode, AxisMode::OnlyMain, "重播不改表");
    }

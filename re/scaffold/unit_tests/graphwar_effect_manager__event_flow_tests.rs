    use super::*;
    use crate::graphwar_event::Event;

    /// 订阅方向：`new`（`0x519ba0`）只有一条 `subscribe`（`0x519ca5`，名字 `tick_event`，len `0xa`）。
    #[test]
    fn new_registers_the_single_observed_subscription() {
        let m = GraphwarEffectManager::default();
        let mut handler = GraphwarEventHandler::default();
        let bound =
            GraphwarEffectManager::new(&mut handler, Default::default(), Default::default());
        assert_eq!(std::rc::Rc::weak_count(&bound), 2);
        assert_eq!(handler.subscriber_count("tick_event"), 1);
        assert_eq!(handler.subscribers().len(), 1);
        assert_eq!(m.outbox_len(), 0);
    }

    /// `add_effect` 发 `EffectInfo`(44)，订阅回调依赖时钟，不另发事件。
    #[test]
    fn add_effect_emits_but_tick_does_not() {
        let queue = Rc::default();
        let mut handler = GraphwarEventHandler::new(Rc::clone(&queue));
        let c = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let clock = Rc::new(RefCell::new(crate::graphwar_tick_handler::GraphwarTickHandler::default()));
        c.borrow_mut().add_module(clock.clone());
        let manager = GraphwarEffectManager::new(&mut handler, queue.clone(), Rc::downgrade(&c));
        let mut m = manager.borrow_mut();
        m.add_effect(9006, (1.5, -2.5), EffectType::Death, 100);
        assert_eq!(queue.borrow_mut().drain_tags(), vec![Event::EffectInfo]);
        assert_eq!(Event::EffectInfo.wire_tag(), 44);
        // 读回写进去的值
        let info = m.last_effect_info(9006).expect("刚写进去的特效");
        assert_eq!((info.effect_id, info.pos_x, info.pos_y, info.start_tick), (9006, 1.5, -2.5, 100));
        drop(m);
        for (now, payload, remains) in [(3699, u32::MAX, true), (3700, 0, false)] {
            clock.borrow_mut().current_tick = now;
            queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: payload }));
            assert_eq!(handler.process_observed(), vec![Event::TickEvent]);
            assert_eq!(manager.borrow().get_effect(9006).is_some(), remains);
            assert!(queue.borrow().is_empty());
        }
    }

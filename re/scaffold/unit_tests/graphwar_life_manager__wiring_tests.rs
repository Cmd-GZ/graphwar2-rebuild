    use super::*;

    /// 订阅名与判别值的自校：名字表就是 `new` 里那三条 `subscribe` 的原文，
    /// 判别值必须与 `events.rs` 的 `wire_tag()` 同一个数（27 / 28 / 14 / 0 / 5）。
    #[test]
    fn subscriptions_and_tags_are_the_binary_ones() {
        assert_eq!(
            SUBSCRIPTIONS,
            ["new_connection_event", "entity_removed_event", "tick_event"]
        );
        assert_eq!(LIFE_INFO_TAG, 27);
        assert_eq!(LIFE_QUEUED_DEATH_TAG, 28);
        assert_eq!(ENTITY_REMOVED_EVENT_TAG, 14);
        assert_eq!(TICK_EVENT_TAG, 0);
        assert_eq!(NEW_CONNECTION_EVENT_TAG, 5);
        let queue = Rc::default();
        let mut handler = GraphwarEventHandler::new(Rc::clone(&queue));
        let life = GraphwarLifeManager::new(&mut handler, queue);
        assert!(SUBSCRIPTIONS
            .iter()
            .all(|name| handler.subscriber_count(name) == 1));
        assert_eq!(life.borrow().lens(), (0, 0));
    }

    /// 一次最小交互：`set_alive` → `get_alive` 读回来；事件同时进发件箱。
    #[test]
    fn set_alive_then_get_alive_round_trips() {
        let mut life = LifeState::default();
        assert_eq!(
            life.get_alive(7),
            None,
            "没记录 ⇒ 2（原版 0x454950 的返回值）"
        );
        life.set_alive(7, true, None);
        assert_eq!(life.get_alive(7), Some(true), "活了就是第一张表里的 1");
        assert_eq!(life.get_all_entities(), vec![7]);
        assert_eq!(
            life.take_outbox(),
            vec![Event::LifeInfo],
            "set_alive 发一条 LifeInfo(27)"
        );
        // 死：0 而不是"查不到"
        life.set_alive(7, false, None);
        assert_eq!(life.get_alive(7), Some(false));
        assert!(
            life.get_alive(7) != Some(true),
            "0 不能开火（test $0x1 为假）"
        );
        assert_eq!(life.event_queue.borrow().len(), 1);
    }

    /// ID/tick 保留旧真实 wire 样本；排队前后生死和实际记录以 Windows
    /// RVA 0x11b447/0x11b575/0x11b5ad 的 queue-only / exact commit 语义重排。
    /// ## 真值来源（观测，真实抓包与独立静态指令）
    ///
    /// 实体与 tick 都换成 `fixtures/protocol_death.jsonl`（sha256 `dad9fabb…`）的原文：
    /// 231 排在 **tick 238**、230 排在 **tick 953**；同一 tick 上真机还发了
    /// `DeathEffect{start_tick:238}` / `DeathEffect{start_tick:953}`。
    /// 改前这里是自造的实体 3 / tick 165。
    #[test]
    fn queued_death_is_committed_only_at_its_exact_tick() {
        let mut life = LifeState::default();
        life.set_alive(231, true, None);
        let _ = life.take_outbox();
        life.set_queued_death(231, 238);
        assert_eq!(life.get_alive(231), Some(true), "排队尚未提交，不改变活体");
        assert_eq!(life.get_death_tick(231), None);
        assert_eq!(life.take_outbox(), vec![Event::LifeQueuedDeath]);
        assert_eq!(life.handle_tick(237), Vec::<u32>::new());
        assert_eq!(life.get_alive(231), Some(true));
        assert_eq!(life.get_death_tick(231), None);
        assert_eq!(life.pending_count(), 1);
        // exact tick 提交之后才有原数值 Dead=0 和实际记录 238。
        assert_eq!(life.handle_tick(238), vec![231]);
        assert_eq!(life.get_alive(231), Some(false));
        assert_eq!(life.get_death_tick(231), Some(238));
        assert_eq!(life.get_death_tick(231), Some(238), "查询实际记录不消费它");
        assert_eq!(life.pending_count(), 0);
        assert_eq!(life.take_outbox(), vec![Event::LifeInfo]);
        assert_eq!(
            life.handle_tick(238),
            Vec::<u32>::new(),
            "同一 bucket 只提交一次"
        );
        // mode0 恢复清除历史；不是 tick 提交后擅自删实际死亡记录。
        life.set_alive(231, true, None);
        assert_eq!(life.get_death_tick(231), None);
        let _ = life.take_outbox();
        // 第二条原样本 230@953，实体与 tick 完全不变。
        life.set_alive(230, true, None);
        let _ = life.take_outbox();
        life.set_queued_death(230, 953);
        assert_eq!(life.take_outbox(), vec![Event::LifeQueuedDeath]);
        assert_eq!(life.handle_tick(952), Vec::<u32>::new());
        assert_eq!(life.get_alive(230), Some(true));
        assert_eq!(life.handle_tick(953), vec![230]);
        assert_eq!(life.get_alive(230), Some(false));
        assert_eq!(life.get_death_tick(230), Some(953));
        assert_eq!(life.take_outbox(), vec![Event::LifeInfo]);
    }

    /// 带参回调断言事件类型。新连接走 call_0，不读取载荷。
    #[test]
    fn wrong_tags_are_rejected() {
        let mut life = LifeState::default();
        life.set_alive(9, true, None);
        let removed = GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9 });
        let tick = GraphwarEvent::Tick(ge::TickEvent { current_tick: 9 });
        use std::panic::{catch_unwind, AssertUnwindSafe};
        assert!(catch_unwind(AssertUnwindSafe(|| life.handle_tick_event(&removed))).is_err());
        assert!(
            catch_unwind(AssertUnwindSafe(|| life.handle_entity_removed_event(&tick))).is_err()
        );
        assert_eq!(life.get_alive(9), Some(true), "判别值不对时不能动表");
        life.handle_entity_removed_event(&removed);
        assert_eq!(life.get_alive(9), None);
    }

    /// 重连时每个实体一条 `LifeInfo`。
    #[test]
    fn send_all_info_events_broadcasts_one_per_entity() {
        let mut life = LifeState::default();
        life.set_alive(2, true, None);
        life.set_alive(1, false, None);
        let _ = life.take_outbox();
        life.send_all_info_events();
        assert_eq!(life.event_queue.borrow().len(), 2);
        assert_eq!(life.take_outbox(), vec![Event::LifeInfo, Event::LifeInfo]);
    }

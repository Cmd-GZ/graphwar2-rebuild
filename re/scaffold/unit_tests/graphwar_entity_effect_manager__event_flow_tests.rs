    use super::*;
    use crate::graphwar_event::Event;

    /// 订阅方向：`new`（`0x478490`）的两条 `subscribe`（`0x478515` / `0x478566`）。
    #[test]
    fn new_registers_the_two_observed_subscriptions() {
        let m = GraphwarEntityEffectManager::default();
        let mut handler = GraphwarEventHandler::default();
        let bound =
            GraphwarEntityEffectManager::new(&mut handler, Default::default(), Default::default());
        assert_eq!(std::rc::Rc::weak_count(&bound), 3);
        assert_eq!(handler.subscriber_count("new_connection_event"), 1);
        assert_eq!(handler.subscriber_count("entity_removed_event"), 1);
        assert_eq!(handler.subscribers().len(), 2);
        assert_eq!(m.outbox_len(), 0);
    }

    /// 发方向：出生登记发 `EntityEffectInfo`(56)；`entity_removed` 删表**不发**。
    ///
    /// 死亡特效照抄出生登记（`docs/16` §46 那条 `f2f9b437`）：登记什么，死亡结算就
    /// `death_effect_of` 读回什么。
    #[test]
    fn registration_is_read_back_by_death_settlement() {
        let mut m = GraphwarEntityEffectManager::default();
        m.register_soldier(9007, None); // 空皮肤 ⇒ DeathEffect
        assert_eq!(m.get(9007), Some(EffectType::Death));
        assert_eq!(m.death_effect_of(9007), Some(EffectType::Death));
        assert_eq!(m.take_outbox(), vec![Event::EntityEffectInfo]);
        assert_eq!(Event::EntityEffectInfo.wire_tag(), 56);
        // 后到的 bot_ 皮肤会把登记改写成 AshEffect
        assert!(m.apply_skin_graphics(9007, "bot_2"));
        assert_eq!(m.death_effect_of(9007), Some(EffectType::Ash));
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 9007,
        }));
        assert_eq!(m.death_effect_of(9007), None);
        // 删表不发事件，只有第二次皮肤改写的消息
        assert_eq!(m.take_outbox(), vec![Event::EntityEffectInfo]);
        assert_eq!(m.outbox_len(), 0);
    }

    /// `new_connection_event` = 整表重播（方法 `0x4782f0`）。
    #[test]
    fn new_connection_replays_the_whole_table() {
        let mut m = GraphwarEntityEffectManager::default();
        m.register_target(9008);
        let _ = m.take_outbox();
        m.send_all_info_events();
        assert!(matches!(
            m.event_queue.borrow_mut().get_event(),
            Some(GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent {
                entity_id: 9008,
                effect_type: EffectType::Spark
            }))
        ));
        assert_eq!(m.outbox_len(), 0, "只重发一次");
        assert_eq!(m.get(9008), Some(EffectType::Spark), "重播不改表");
    }

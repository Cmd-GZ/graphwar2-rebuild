    use super::*;
    use crate::_scaffold::re_meta::graphwar_life_manager::{
        is_alive_byte, is_drawable_alive_byte, MISSING_STATE,
    };

    /// 两张表的往返 —— 期望值换成**真实抓包**里的实体与 tick。
    ///
    /// ## 真值来源（观测，真实抓包）
    ///
    /// `fixtures/protocol_death.jsonl`（sha256
    /// **`dad9fabb35f34d8fb41e8639c2fd7f77c8a1fcb9b044a7afba337bcd8981152a`**）原文：
    /// ```text
    /// {"LifeQueuedDeath":{"entity_id":231,"tick":238}}
    /// {"LifeQueuedDeath":{"entity_id":230,"tick":953}}
    /// {"EffectInfo":{"effect_id":236,…,"effect_type":"DeathEffect","start_tick":238}}
    /// {"LifeInfo":{"entity_id":231,"alive":false}}
    /// ```
    /// 这些 wire 原文钉住实体 ID、tick 和死亡特效的对应；它们没有提交前时钟，
    /// 不证明排队即死亡或 pending 的表结构。以下 raw set 测的是实际提交后的 Data 两表；
    /// 三表布局与精确提交来自 Windows appendix 的独立静态证据。
    #[test]
    fn life_table_round_trip() {
        let mut life = LifeState::default();
        assert_eq!(life.get_alive(231), None, "没记录就是未知，不默认成任何一边");
        // raw mode0 活体写入，不涉及未来队列。
        life.set(231, true, None);
        assert_eq!(life.get_alive(231), Some(true));
        assert_eq!(life.lens(), (1, 0));
        // 按真实 wire 的 ID/tick 写入实际死亡记录，raw set 不负责发送事件。
        life.set(231, false, Some(238));
        life.set(230, false, Some(953));
        assert_eq!(
            life.take_queued_death(231),
            Some(238),
            "真抓包里 231 的 tick 是 238"
        );
        assert_eq!(
            life.take_queued_death(230),
            Some(953),
            "真抓包里 230 的 tick 是 953"
        );
        assert_eq!(life.take_queued_death(231), None, "取过一次就没了");
        assert_eq!(life.get_alive(230), Some(false));
    }

    /// `docs/98` §1.3：`& 1` 为真才算活，查不到（2）与死（0）同属"不可开火"。
    #[test]
    fn only_the_low_bit_means_alive() {
        assert_eq!(MISSING_STATE, 2, "反编译里查不到时返回的字面量就是 2");
        assert!(!is_alive_byte(0));
        assert!(is_alive_byte(1));
        assert!(!is_alive_byte(2));
        assert!(is_alive_byte(3));
        assert!(!is_alive_byte(0xFE));
        assert!(is_alive_byte(0xFF));
    }

    /// `EntityDrawer::draw` 的门**不是** `& 1`：`0x4b32e2 test r14b,r14b` 只排除 0。
    ///
    /// 两条判据在"查不到（2）"这一格上分道扬镳：轮转不认它，draw 的门认它。
    #[test]
    fn draw_gate_only_excludes_zero() {
        assert!(!is_drawable_alive_byte(0), "死（0）⇒ 不画");
        assert!(is_drawable_alive_byte(1), "活（1）⇒ 画");
        assert!(
            is_drawable_alive_byte(MISSING_STATE),
            "查不到（2）在 draw 的门里算可画"
        );
        assert!(is_drawable_alive_byte(3));
        assert!(
            !is_alive_byte(MISSING_STATE),
            "但轮转那条门（test $0x1）不认 2 —— 别混用"
        );
    }

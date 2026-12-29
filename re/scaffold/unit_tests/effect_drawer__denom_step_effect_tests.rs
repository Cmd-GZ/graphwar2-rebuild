    //! T108：`EffectDrawer::step_effect`（linux `0x4eb450` / arm64 `0x444d2c`）的边界与分支。
    //!
    //! 期望值来源 = **反汇编读出的立即数/分支**（不是"我方输出"）：
    //!  * `0x4eb4c2 add edx,0x258` ⇒ 相位推进 **600** tick
    //!  * `0x4eb4bb mov ecx,0x5b` + `bt ecx,edx` ⇒ 终态相位 = 位图 `0x5b` = `{0,1,3,4,6}`
    //!  * `0x4eb4e7 cmp edx,2` + `0x4eb4f6 mov byte [..],3` ⇒ 相位 **2 → 3**
    //!  * `0x4eb507 mov byte [..],6` ⇒ 其余可推进相位 **→ 6**
    //!  * `0x19f918` = `60.0`（`mulsd` @ `0x4eb481`）、`0x19ed20`/`0x19f9f0` = `1/600`（`mulpd` @ `0x4eb56f`）
    use super::*;
    use crate::_scaffold::effect_drawer_model::{EffectDrawerCore, EffectGroup, Particle, STATE_TERMINAL_MASK};

    fn group_with(phase: Phase, start_tick: u32, source_start_tick: u32) -> EffectGroup {
        let mut p = Particle::new(Vec2D::new(1.0, 2.0), start_tick, 600, phase);
        p.vel = Vec2D::new(60.0, 0.0);
        EffectGroup::single_particle(Vec2D::new(1.0, 2.0), p, source_start_tick, 0, 600)
    }

    #[test]
    fn phase_advance_is_600_ticks_and_only_for_non_terminal_phases() {
        // 常量本身就是证据：0x258 / 0x5b / 60.0 / 1/600
        assert_eq!(PHASE_TICKS, 0x258, "相位推进量应为 0x258");
        assert_eq!(STATE_TERMINAL_MASK, 0x5b, "终态位图应为 0x5b");
        assert_eq!(TICKS_PER_SECOND, 60.0);
        // 位图 0x5b = 0b1011011 ⇒ 终态 {0,1,3,4,6}、可推进 {2,5}
        for p in [Phase::CircleSmall, Phase::Polygon, Phase::CircleLargeB, Phase::LineA, Phase::CircleDark] {
            assert!(p.is_terminal(), "{p:?} 应被 `bt 0x5b` 判成终态");
        }
        for p in [Phase::CircleLargeA, Phase::LineB] {
            assert!(!p.is_terminal(), "{p:?} 应可推进");
        }

        // 相位 2 → 3（`cmp edx,2` / `mov byte ..,3`），start_tick += 600
        let mut fx = EffectDrawerCore::new();
        fx.effects.insert(1, group_with(Phase::CircleLargeA, 0, 0));
        fx.step_groups(600, 0.0, |_| false); // delta=0 ⇒ 快路径：只推进相位
        assert_eq!(fx.effects[&1].particles[0].phase, Phase::CircleLargeB);
        assert_eq!(fx.effects[&1].particles[0].start_tick, 600, "`add eax,0x258` 的 600");

        // 相位 5 → 6（`_ => 6` 那一臂）
        let mut fx2 = EffectDrawerCore::new();
        fx2.effects.insert(1, group_with(Phase::LineB, 0, 0));
        fx2.step_groups(600, 0.0, |_| false);
        assert_eq!(fx2.effects[&1].particles[0].phase, Phase::CircleDark);
        assert_eq!(fx2.effects[&1].particles[0].start_tick, 600);

        // 终态相位一律不动（`bt` + `jb` 跳过）
        let mut fx3 = EffectDrawerCore::new();
        fx3.effects.insert(1, group_with(Phase::CircleSmall, 0, 0));
        fx3.step_groups(600, 0.0, |_| false);
        assert_eq!(fx3.effects[&1].particles[0].phase, Phase::CircleSmall);
        assert_eq!(fx3.effects[&1].particles[0].start_tick, 0);

        // `start_tick > elapsed` 不推进（`0x4eb4f0 cmp edx,[rsp+4]` + `ja`）
        let mut fx4 = EffectDrawerCore::new();
        fx4.effects.insert(1, group_with(Phase::CircleLargeA, 1000, 0));
        fx4.step_groups(600, 0.0, |_| false);
        assert_eq!(fx4.effects[&1].particles[0].phase, Phase::CircleLargeA);
    }

    #[test]
    fn integration_is_ten_fixed_substeps_per_sixtieth() {
        // `delta = 1/60 s`、子步 `1/600 s` ⇒ **10 步**；每步 `pos += vel × (1/600)`
        // ⇒ `vel.x = 60` 时一步 0.1、十步 1.0（浮点累加，允许 1 ulp 量级误差）
        let mut fx = EffectDrawerCore::new();
        fx.effects.insert(1, group_with(Phase::CircleSmall, 0, 0));
        fx.step_groups(1, TICK_DELTA_SECONDS, |_| false);
        // 初值 pos.x = 1.0 ⇒ 十步之后应是 2.0（位移 1.0）
        assert!(
            (fx.effects[&1].particles[0].pos.x - 2.0).abs() < 1e-15,
            "十步 60×(1/600) 应位移 1.0（1.0 → 2.0），实际 {}",
            fx.effects[&1].particles[0].pos.x
        );
        assert_eq!(fx.effects[&1].particles[0].pos.y, 2.0, "vel.y = 0 ⇒ y 不动");

        // `delta = 0` ⇒ 快路径，**不积分**（`0x4eb4b3 ucomisd/ja`：只有 >0 才进慢路径）
        let mut fx2 = EffectDrawerCore::new();
        fx2.effects.insert(1, group_with(Phase::CircleSmall, 0, 0));
        fx2.step_groups(1, 0.0, |_| false);
        assert_eq!(fx2.effects[&1].particles[0].pos, Vec2D::new(1.0, 2.0), "delta=0 不应移动");

        // 撞障碍 ⇒ 速度清零（仅在 source_start_tick < now_tick 时启用碰撞分支）
        let mut fx3 = EffectDrawerCore::new();
        fx3.effects.insert(1, group_with(Phase::CircleSmall, 0, 0));
        fx3.step_groups(1, TICK_DELTA_SECONDS, |p| p.x >= 1.05);
        assert_eq!(fx3.effects[&1].particles[0].vel, Vec2D::new(0.0, 0.0), "撞障碍后速度必须清零");
        assert!(fx3.effects[&1].particles[0].pos.x > 1.0 && fx3.effects[&1].particles[0].pos.x <= 1.1 + 1e-15);
    }

    /// 空元素表：`0x4eb462 test rax,rax; je 0x4eb81c`（len==0 直接返回）。
    #[test]
    fn empty_effect_table_returns_early() {
        let mut fx = EffectDrawerCore::new();
        fx.step_groups(12345, TICK_DELTA_SECONDS, |_| {
            panic!("len=0 时不该调障碍判定（`0x4eb462 je 0x4eb81c`）")
        });
        assert!(fx.effects.is_empty());
    }

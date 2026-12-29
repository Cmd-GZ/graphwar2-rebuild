    use super::*;
    use crate::_scaffold::effect_drawer_model;
    use crate::effect_drawer;
    use crate::_scaffold::effect_drawer_model::Particle;

    #[test]
    fn empty_effect_schedule_does_not_borrow_the_cached_clock() {
        let marker = 0u8;
        let key = &marker as *const u8 as usize;
        let idle = || EffectDrawer::advance_scheduled_for(key, || panic!("idle clock read"));
        assert!(idle().is_empty());
        EFFECT_DIAG.with(|map| {
            assert!(map.borrow_mut().insert(key, EffectDiagnostics::default()).is_none());
        });
        assert!(idle().is_empty());
        EFFECT_DIAG.with(|map| {
            map.borrow_mut().get_mut(&key).unwrap().scheduled.push(ScheduledEffect {
                id: 707,
                data: Particle::new(Vec2D::new(1.0, 2.0), 160, 33, Phase::CircleLargeA),
                announced: false,
            });
        });
        let at = |tick| {
            EffectDrawer::advance_scheduled_for(key, || {
                EFFECT_DIAG.with(|map| assert!(map.try_borrow_mut().is_ok()));
                tick
            })
        };
        assert!(at(159).is_empty());
        assert_eq!(at(160), [707]);
        assert!(at(193).is_empty());
        assert!(at(194).is_empty());
        assert!(idle().is_empty());
        EFFECT_DIAG.with(|map| {
            assert!(map.borrow_mut().remove(&key).unwrap().scheduled.is_empty());
        });
    }

    #[test]
    fn authoritative_effect_gate_preserves_future_birth_and_inclusive_expiry() {
        let effect = ScheduledEffect {
            id: 70001,
            data: Particle::new(Vec2D::new(1.0, 2.0), 160, 33, Phase::CircleLargeA),
            announced: false,
        };
        assert!(!effect.visible_at(100));
        assert!(!effect.visible_at(159));
        assert!(effect.visible_at(160));
        assert!(effect.visible_at(193));
        assert!(!effect.visible_at(194));
        // The bridge preserves wire age; it does not feed this record through
        // the legacy phase stepper that changes start_tick by 600.
        assert_eq!(effect.data.start_tick, 160);
        assert_eq!(effect.data.phase, Phase::CircleLargeA);
        assert!((effect_drawer_model::alpha_at(171, effect.data.start_tick, 33) - 0.6).abs() < 1e-6);
    }

    /// 相位表就是 `effect_drawer::Phase` 的 7 个值，`MAX_PHASE_BYTE` 与它同步。
    #[test]
    fn phase_range_matches_the_pure_module() {
        assert_eq!(Phase::COUNT, 7);
        assert_eq!(MAX_PHASE_BYTE, 6);
        for b in 0..=MAX_PHASE_BYTE as u8 {
            assert!(Phase::from_byte(b).is_some(), "相位 {b} 应该有效");
        }
        assert!(Phase::from_byte(7).is_none(), "相位 7 在跳表外");
        assert!(Phase::from_byte(255).is_none());
    }

    /// 半径只有 0.05 / 0.06 两个值，且**圆相位**才有半径（多边形 / 线段没有）。
    #[test]
    fn circle_radii_come_from_the_two_constants() {
        assert_eq!(
            Phase::CircleSmall.circle_radius(),
            Some(effect_drawer::RADIUS_SMALL)
        );
        for p in [Phase::CircleLargeA, Phase::CircleLargeB, Phase::CircleDark] {
            assert_eq!(p.circle_radius(), Some(effect_drawer::RADIUS_LARGE));
        }
        for p in [Phase::Polygon, Phase::LineA, Phase::LineB] {
            assert_eq!(p.circle_radius(), None);
        }
        assert!((effect_drawer::RADIUS_SMALL - 0.05).abs() < 1e-9);
        assert!((effect_drawer::RADIUS_LARGE - 0.06).abs() < 1e-9);
    }

    /// `_draw` 真的是「1 条变换 + 每个存活元素 1 条图元」，而且相位 0 给的是圆。
    ///
    /// 这是验收脚本里「circle_total == 1」那条断言在 Rust 侧的对应物。
    #[test]
    fn frame_primitives_is_one_transform_plus_one_per_effect() {
        let e = Particle::new(Vec2D::new(5.0, 5.0), 0, 60, Phase::CircleSmall);
        let prims = effect_drawer_model::frame_primitives(&[e], 0, false, (500.0, 300.0));
        assert_eq!(prims.len(), 2, "1 条 SetTransform + 1 条图元");
        assert!(matches!(prims[0], Primitive::SetTransform(_)));
        let Primitive::Circle { center, radius, color, .. } = prims[1] else {
            panic!("相位 0 应该是圆，实际 {:?}", prims[1]);
        };
        assert_eq!(center, (5.0, 5.0));
        assert_eq!(radius, effect_drawer::RADIUS_SMALL);
        // `alpha_at(0, 0, 60)` = 0.9（`now <= start` 那条快路）
        assert!((color.a - 0.9).abs() < 1e-6, "a={}", color.a);
    }

    /// 过期元素不再进图元清单（`is_alive_at` = `now <= start + duration`）。
    #[test]
    fn expired_effects_do_not_emit_primitives() {
        let e = Particle::new(Vec2D::new(0.0, 0.0), 0, 10, Phase::CircleSmall);
        assert!(!effect_drawer_model::frame_primitives(&[e], 11, false, (500.0, 300.0))
            .iter()
            .any(|p| matches!(p, Primitive::Circle { .. })));
        assert!(effect_drawer_model::frame_primitives(&[e], 10, false, (500.0, 300.0))
            .iter()
            .any(|p| matches!(p, Primitive::Circle { .. })));
    }

    #[test]
    fn polygon_has_a_tip_and_two_base_colors() {
        let e = Particle::new(Vec2D::new(5.0, 0.0), 0, 60, Phase::Polygon);
        let prims = effect_drawer_model::frame_primitives(&[e], 30, false, (500.0, 300.0));
        let Primitive::Polygon { points, colors } = &prims[1] else { panic!() };
        assert_eq!(*points, [(5.0, 0.0), (0.0, 0.2), (0.0, -0.2)]);
        assert_eq!(colors[0], effect_drawer::COLOR_POLYGON_TIP.with_alpha(0.45));
        assert_eq!(colors[1], effect_drawer::COLOR_POLYGON_BASE.with_alpha(0.45));
        assert_eq!(colors[1], colors[2]);
    }

    #[test]
    fn line_uses_velocity_direction_and_squared_distance() {
        let mut e = Particle::new(Vec2D::new(1.0, 0.5), 0, 60, Phase::LineA);
        e.vel = Vec2D::new(0.0, -3.0);
        let prims = effect_drawer_model::frame_primitives(&[e], 10, false, (500.0, 300.0));
        let Primitive::Line { from, to, color, .. } = &prims[1] else { panic!() };
        assert_eq!(*from, (1.0, 0.5));
        assert_eq!(*to, (1.0, 0.3));
        assert_eq!(color.a, 0.75);
    }

    /// `ticks_for_delta`：60 tick = 1 秒，1/60 s 一帧 = 1 tick（`60 × 0.016666…` 截断后是 0 还是 1，
    /// 由纯逻辑决定，别在这里"修"它）。
    #[test]
    fn step_advances_ticks_by_the_pure_rule() {
        assert_eq!(effect_drawer_model::ticks_for_delta(1.0), 60);
        assert_eq!(effect_drawer_model::ticks_for_delta(0.5), 30);
        assert_eq!(effect_drawer_model::ticks_for_delta(-1.0), 0, "负数夹到 0");
        // ⚠️ `60.0 × (1.0/60.0)` 在 f64 里**不是**精确的 1（实测截断后得 **1**），所以
        // "一帧 = 几 tick"由浮点舍入决定，靠整除猜会错。这里只钉住它落在 `0..=1` 里。
        let per_frame = effect_drawer_model::ticks_for_delta(1.0 / 60.0);
        assert!(per_frame <= 1, "per_frame={per_frame}");
        // 1/600 s（物理子步）比一帧还小一个数量级 ⇒ 60·(1/600) = 0.1 ⇒ 截断成 0。
        assert_eq!(
            effect_drawer_model::ticks_for_delta(effect_drawer::FIXED_STEP_SECONDS),
            0
        );
    }

    #[cfg(target_pointer_width = "64")]
    #[test]
    fn linux_drawer_layout() {
        use std::mem::{offset_of, size_of};
        let base = size_of::<Base<Control>>();
        assert!(matches!(base, 24 | 32));
        assert_eq!(
            [
                offset_of!(EffectDrawer, pending_effects),
                offset_of!(EffectDrawer, base),
                offset_of!(EffectDrawer, groups),
                offset_of!(EffectDrawer, obstacles),
                offset_of!(EffectDrawer, clock),
            ],
            [0, 24, 24 + base, 72 + base, 80 + base],
        );
        assert_eq!(size_of::<EffectDrawer>(), 88 + base);
    }

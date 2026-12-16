    use super::*;

    /// 时长 = `2π / 4π` = 0.5 s，与 500 ms 长按阈值**数值相同**（推断：同一个常量）。
    #[test]
    fn spin_duration_is_half_a_second() {
        assert!((lpa::SPIN_DURATION_SECS - 0.5).abs() < 1e-12);
        assert!((lpa::SPIN_LIMIT / lpa::SPIN_RATE - 0.5).abs() < 1e-12);
        assert!((lpa::SPIN_LIMIT - std::f64::consts::TAU).abs() < 1e-12);
    }

    /// 哨兵是 `nanos = 1e9`：`STOPPED` 不跑，`started` 跑，`stopped()` 只改 nanos。
    #[test]
    fn sentinel_nanos_marks_the_stopped_state() {
        assert!(!SpinState::STOPPED.is_running());
        let s = SpinState::started(7, 123);
        assert!(s.is_running());
        let off = s.stopped();
        assert!(!off.is_running());
        assert_eq!(off.secs, 7, "stopped() 只写 nanos");
        assert_eq!(off.nanos, lpa::SENTINEL_NANOS);
    }

    /// `_draw` 的两条弧：黑 `(-0.2 → angle+0.2)`、白 `(0 → angle)`，点数 30、不抗锯齿。
    ///
    /// 这是验收脚本里「arc_total == 2」那条断言在 Rust 侧的对应物。
    #[test]
    fn draw_plan_is_two_arcs_with_the_documented_arguments() {
        let g = lpa::geometry((10.0, 20.0), (60.0, 90.0), 0, 0.0);
        let plan = lpa::draw_plan(g, 1.5);
        assert_eq!(plan.len(), 2);
        for call in &plan {
            assert_eq!(call.esi, 0x1e, "点数是 0x1e = 30（观测）");
            assert_eq!(call.ecx, 0, "antialiased = 0（观测）");
            // xmm0/xmm1 = center、xmm2 = radius —— 两次绘制共用。
            assert_eq!(call.xmm0, g.v8);
            assert_eq!(call.xmm1, g.y);
            assert_eq!(call.xmm2, g.v10);
        }
        // 黑：角度两端各外扩 0.2，线宽按 0.2 那圈加粗。
        assert!((plan[0].xmm3 - (-0.2)).abs() < 1e-6);
        assert!((plan[0].xmm4 - 1.7).abs() < 1e-5);
        assert_eq!(plan[0].color, FxColor::BLACK);
        // 白：从 0 扫到 angle，线宽是 v4c。
        assert_eq!(plan[1].xmm3, 0.0);
        assert!((plan[1].xmm4 - 1.5).abs() < 1e-6);
        assert!((plan[1].xmm5 - g.v4c).abs() < 1e-6);
        assert_eq!(plan[1].color, FxColor::WHITE);
    }

    /// `arc_args` 是**纯搬运**：`DrawCall` 的 8 个槽一个不丢、一个不错位。
    #[test]
    fn arc_args_maps_every_slot_without_reordering() {
        let call = DrawCall {
            xmm0: 1.0,
            xmm1: 2.0,
            xmm2: 3.0,
            xmm3: 4.0,
            xmm4: 5.0,
            xmm5: 6.0,
            color: FxColor::WHITE,
            esi: 0x1e,
            ecx: 1,
        };
        let (center, radius, start, end, points, color, width, aa) = arc_args(&call);
        assert_eq!(center, (1.0, 2.0));
        assert_eq!(radius, 3.0);
        assert_eq!(start, 4.0);
        assert_eq!(end, 5.0);
        assert_eq!(points, 30);
        assert_eq!(color, FxColor::WHITE);
        assert_eq!(width, 6.0);
        assert!(aa, "ecx != 0 ⇒ antialiased");
    }

    /// `split_secs` 把累加的 f64 拆成 `(secs, nanos)`，且与 `elapsed_secs` 往返一致。
    #[test]
    fn split_secs_round_trips_through_elapsed_secs() {
        for e in [0.0_f64, 0.25, 0.5, 1.0, 1.75] {
            let (secs, nanos) = split_secs(e);
            let back = lpa::elapsed_secs(SpinState::started(0, 0), secs, nanos);
            assert!((back - e).abs() < 1e-6, "e={e} back={back}");
        }
        assert_eq!(split_secs(-1.0), (0, 0), "负值夹到 0");
        // 1e9 ns 是哨兵值，绝不能出现在"正在跑"的状态里。
        let (_, nanos) = split_secs(0.999_999_999_9);
        assert!(nanos < lpa::NANOS_PER_SEC, "nanos={nanos} 不得等于哨兵");
    }

    /// 0.5 s 正好越过终点：`angle = 0.5 × 4π = 2π`，而判据是**严格大于**。
    #[test]
    fn finish_threshold_is_strictly_greater_than_two_pi() {
        assert!(!lpa::is_finished(lpa::spin_angle(lpa::SPIN_DURATION_SECS)));
        assert!(lpa::is_finished(lpa::spin_angle(lpa::SPIN_DURATION_SECS + 1e-6)));
        let g = lpa::geometry((0.0, 0.0), (10.0, 30.0), 0, 0.0);
        assert!(matches!(
            lpa::draw_frame(SpinState::STOPPED, 0, 0, g),
            Frame::Idle
        ));
        assert!(matches!(
            lpa::draw_frame(SpinState::started(0, 0), 1, 0, g),
            Frame::Finished(_)
        ));
        assert!(matches!(
            lpa::draw_frame(SpinState::started(0, 0), 0, 0, g),
            Frame::Drawing(_)
        ));
    }

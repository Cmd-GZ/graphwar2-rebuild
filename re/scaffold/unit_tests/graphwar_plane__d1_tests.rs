    use super::*;
    use crate::_scaffold::graphwar_plane_model::{
        is_partial_update_tag, PixelRect, ENTITY_TAG_A, ENTITY_TAG_B,
    };

    #[test]
    fn canvas_and_curve_use_their_own_size_even_at_zero_width() {
        use serde_json::{json, Value};

        for line in include_str!("../../fixtures/plane_transform_truth.jsonl").lines() {
            let row: Value = serde_json::from_str(line).unwrap();
            let transform = |index: usize| {
                let dims: [u32; 2] = serde_json::from_value(row["sizes"][index].clone()).unwrap();
                let [w, h] = dims.map(f32::from_bits);
                let ((x, y), s) = board_transform_args(Vector2::new(w, h));
                let (sx, sy) = board_scale_xy(s, false, true);
                [x, y, sx, sy].map(f32::to_bits)
            };
            let [x, y, sx, sy] = transform(0);
            assert_eq!(row["canvas"], json!([x, y, 0, sx, sy]));
            assert_eq!(row["curve"], json!(transform(1)));
        }
    }

    #[test]
    fn child_classes_match_the_original_init_calls() {
        for row in include_str!("../../fixtures/plane_init_truth.jsonl").lines() {
            let value: serde_json::Value = serde_json::from_str(row).unwrap();
            assert_eq!(value["created"], serde_json::json!(gp::PLANE_CHILD_CLASSES));
            assert_eq!(value["fields"], serde_json::json!([21, 22, 23]));
        }
    }
    /// 默认缩放取的是 `PX_PER_UNIT`（1000/50 = 20），棋盘框是 50×30 个单位 ⇒ 1000×600 像素。
    #[test]
    fn default_scale_maps_the_board_onto_the_canvas() {
        assert!((DEFAULT_BOARD_SCALE - 20.0).abs() < 1e-9);
        assert!((gp::BOARD_RECT.2 * DEFAULT_BOARD_SCALE as f32 - gp::CANVAS_W as f32).abs() < 1e-3);
        assert!((gp::BOARD_RECT.3 * DEFAULT_BOARD_SCALE as f32 - gp::CANVAS_H as f32).abs() < 1e-3);
        // 棋盘框的角在像素空间里正好是 (0,0) 与 (1000,600)。
        let (x0, y0) = gp::to_pixel(gp::BOARD_RECT.0 as f64, gp::BOARD_RECT.1 as f64);
        assert_eq!((x0, y0), (0, 0), "左下角 → 画布原点");
        let (x1, y1) = gp::to_pixel(
            (gp::BOARD_RECT.0 + gp::BOARD_RECT.2) as f64,
            (gp::BOARD_RECT.1 + gp::BOARD_RECT.3) as f64,
        );
        assert_eq!((x1, y1), (1000, 600), "右上角 → 画布右下角");
    }

    /// 脏矩形的换算与手算一致，且**只接受两个 tag**。
    #[test]
    fn partial_update_rect_matches_the_hand_computed_pixels() {
        // (5, 5) → (600, 400)；半宽 = ceil(1.5)*20 = 40。
        let mut plane = crate::_scaffold::graphwar_plane_model::PlaneIntent::new();
        let r = plane.on_obstacle_partial_update(ENTITY_TAG_A, 5.0, 5.0, 1.5);
        assert_eq!(
            r,
            PixelRect {
                min_x: 560,
                min_y: 360,
                max_x: 640,
                max_y: 440
            }
        );
        assert_eq!((r.width(), r.height()), (80, 80), "0x4be41f");
        assert_eq!(plane.partial_updates.len(), 1);
        // 第二个合法 tag 也收。
        plane.on_obstacle_partial_update(ENTITY_TAG_B, -5.0, -5.0, 0.5);
        assert_eq!(plane.partial_updates.len(), 2);
        assert!(!is_partial_update_tag(0));
        assert!(!is_partial_update_tag(0x27));
    }

    /// `ready_plan()` 给出的信号名 / 处理者名 / 3 个事件名就是本类用的那几个字符串。
    #[test]
    fn ready_plan_supplies_the_names_the_node_class_uses() {
        let mut plane = crate::_scaffold::graphwar_plane_model::PlaneIntent::new();
        let ((signal, handler), events) = plane.ready_plan();
        assert_eq!(signal, "resized");
        assert_eq!(handler, "on_resized");
        assert_eq!(events.len(), 3);
        assert_eq!(events[0], "add_obstacle_event");
        assert_eq!(events[1], "destroy_obstacle_event");
        assert_eq!(events[2], "clear_obstacles_event");
        assert!(plane.ready, "ready_plan() 会把标志置 true");
    }

    #[test]
    fn process_plan_counts_rectangles_instead_of_static_call_sites() {
        let mut plane = crate::_scaffold::graphwar_plane_model::PlaneIntent::new();
        assert_eq!(plane.process_plan(), (0, false));
        for count in 1..=3 {
            plane.on_obstacle_partial_update(ENTITY_TAG_A, 0., 0., 0.5);
            assert_eq!(plane.process_plan(), (count, true));
        }
    }

    // -----------------------------------------------------------------------
    // 曲线喂点：常量与算式（**不碰引擎**）
    // -----------------------------------------------------------------------

    /// `30.0` 是从 `.rodata 0x19ef90` 逐位读出来的，不是我方挑的数。
    #[test]
    fn reveal_rate_is_the_bit_exact_rodata_constant() {
        assert_eq!(REVEAL_POINTS_PER_TICK, 30.0);
        assert_eq!(REVEAL_POINTS_PER_TICK.to_bits(), 0x403e_0000_0000_0000);
        // `0x708` = 1800（`0x3be60b` 的 `add $0x708,%edi`）。
        assert_eq!(ACTIVE_TAIL_POINTS, 1800);
        assert_eq!(ACTIVE_TAIL_POINTS / REVEAL_POINTS_PER_TICK as usize, 60, "60 tick 的淡出窗");
    }

    /// `new_len = min(points.len(), trunc(30*(fractional_tick - active_tick)))`（`0x4b67a0`–`0x4b6812`）。
    #[test]
    fn revealed_points_follows_the_decoded_formula() {
        // 还没起飞 ⇒ 0（负数走的是 0，不是回绕）。
        assert_eq!(revealed_points(9.0, 10, 100), 0);
        assert_eq!(revealed_points(10.0, 10, 100), 0);
        // 起飞 2 个 tick ⇒ 60 点。
        assert_eq!(revealed_points(12.0, 10, 100), 60);
        // 小数部分参与（原版是 f64 乘 30 再截断）。
        assert_eq!(revealed_points(12.5, 10, 100), 75);
        assert_eq!(revealed_points(12.999, 10, 100), 89, "89.97 ⇒ 截断成 89");
        // 满了就封顶（`0x4b6812` 的 `cmovb`）。
        assert_eq!(revealed_points(100.0, 10, 100), 100);
        // NaN / 无穷不 panic。
        assert_eq!(revealed_points(f64::NAN, 10, 100), 0);
        assert_eq!(revealed_points(f64::INFINITY, 10, 100), 100);
    }

    /// 活跃谓词（`0x3be5f6`–`0x3be611`）：`active_tick < tick` 且 `30*d < len + 1800`。
    #[test]
    fn active_predicate_matches_the_decoded_window() {
        // 严格大于：tick == active_tick 不算在场（`jbe`）。
        assert!(!is_active_function(10, 10, 100));
        assert!(!is_active_function(9, 10, 100));
        assert!(is_active_function(11, 10, 100));
        // 1800 点 = 60 tick 的尾巴：len=100 ⇒ 100+1800=1900 ⇒ d < 1900/30 = 63.33 ⇒ d ≤ 63。
        assert!(is_active_function(10 + 63, 10, 100), "d=63 ⇒ 1890 < 1900");
        assert!(!is_active_function(10 + 64, 10, 100), "d=64 ⇒ 1920 >= 1900");
        // 空曲线也有 60 tick 的尾巴（len=0 ⇒ 只留 1800/30 = 60）。
        assert!(is_active_function(10 + 59, 10, 0));
        assert!(!is_active_function(10 + 60, 10, 0));
        assert!(is_active_function(143_165_577, 0, 31)); // 30*d 回绕为 14
        assert!(!is_active_function(1, -1, 31));
        assert!(!is_active_function(1 << 32, 0, 31));
    }

    /// `drive_frame` 的定步逻辑（`0x519840` 的 `add $0xfe502a` = 16_666_666 ns/tick）：
    /// 每过一个 tick 周期补 1 个 tick，余数留到下一帧（帧率抖动不会丢/多 tick）。
    #[test]
    fn drive_frame_advances_at_the_fixed_60hz_step() {
        const P: u64 = crate::graphwar_tick_handler::NANOS_PER_TICK as u64;
        // 正好一个周期（用纳秒精确表示，避免 `1.0/60.0` 的 0.67 ns 表示误差）⇒ 1 个 tick、余数 0
        let step_s = P as f64 / crate::graphwar_tick_handler::NANOS_PER_SECOND as f64;
        assert_eq!(ticks_for_frame(0, step_s, 600), (1, 0));
        // 1/60 s 的 f64 表示是 16666666.67 ns ⇒ round **进到** 16666667 ⇒ 余 1 ns
        // （原版同样按纳秒记累加器，1 ns 的余数不丢，下一帧会补进去）
        assert_eq!(ticks_for_frame(0, 1.0 / 60.0, 600), (1, 1));
        // 一秒 = 1e9 ns ⇒ 60 个 tick（60×16666666 = 999999960）⇒ 余 40 ns
        assert_eq!(ticks_for_frame(0, 1.0, 600), (60, 40));
        // 半周期 ⇒ 0 个 tick，余数 = 半个周期
        assert_eq!(ticks_for_frame(0, 0.5 / 60.0, 600), (0, P / 2));
        // 余数跨帧累计：两次半周期 ⇒ 1 个 tick
        let (_, rest) = ticks_for_frame(0, 0.5 / 60.0, 600);
        assert_eq!(ticks_for_frame(rest, 0.5 / 60.0, 600), (1, 0));
        // 卡顿保护：一帧最多 600 个，超出把余数清零（不滚雪球）
        assert_eq!(ticks_for_frame(0, 100.0, 600), (600, 0));
        // 非有限 / 负数 ⇒ 不动
        assert_eq!(ticks_for_frame(0, f64::NAN, 600), (0, 0));
        assert_eq!(ticks_for_frame(0, -1.0, 600), (0, 0));
        assert_eq!(ticks_for_frame(P / 3, f64::INFINITY, 600), (0, P / 3));
    }

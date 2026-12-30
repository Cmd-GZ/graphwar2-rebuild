    //! T115（`docs/06-verification.md` (6-162)）：段级"输入 → 输出"断言 + 逐位真值回放。
    //!
    //! 真值两条来源：
    //!  1. **反汇编常数/分支**（写死在下面每条的注释里，地址可复核）；
    //!  2. **段级值级对拍**：`fixtures/f3_heavy2_segtruth.tsv` —— 真机器码在 unicorn 下
    //!     段内单步执行得到的输出。生成器 `tools/heavy2_seg_truth.py`，正/负对照见 `--controls`。
    use super::*;
    use crate::graphwar_plane::to_pixel;
    use crate::_scaffold::re_meta::graphwar_shot_calculator::ShotConfig;

    /// S6 像素换算：`col = sat_i32(1000*x/50 + 500)`、`row = sat_i32(1000*y/50 + 300)`。
    #[test]
    fn mask_pixel_matches_disasm_arithmetic() {
        // 棋盘原点 (0,0) → 掩膜中心 (500, 300)（`addsd 500.0` / `addsd 300.0`）
        assert_eq!(to_pixel(0.0, 0.0), (500, 300));
        // x = 25 上界 → 1000*25/50 + 500 = 1000 ⇒ 正好出界（`cmp eax,0x3e7; ja`）
        assert_eq!(to_pixel(25.0, 0.0), (1000, 300));
        assert_eq!(GraphwarObstacleData::index_of(25.0, 0.0), None);
        // x = 24.95 → 999
        assert_eq!(to_pixel(24.95, 0.0), (999, 300));
        assert!(GraphwarObstacleData::index_of(24.95, 0.0).is_some());
        // y = 15 上界 → 300 + 300 = 600 ⇒ 出界（`cmp ecx,0x257; ja`，599 = 0x257）
        assert_eq!(to_pixel(0.0, 15.0), (500, 600));
        assert_eq!(GraphwarObstacleData::index_of(0.0, 15.0), None);
        assert!(GraphwarObstacleData::index_of(0.0, 14.95).is_some());
        // NaN：`ucomisd xmm0,xmm0` + `jp` ⇒ 该分量退回 0（不是 saturating 的 MIN/MAX）
        assert_eq!(to_pixel(f64::NAN, 0.0).0, 0);
        // ±inf：`maxsd/minsd` 饱和到 i32 两端
        assert_eq!(to_pixel(f64::INFINITY, 0.0).0, i32::MAX);
        assert_eq!(to_pixel(f64::NEG_INFINITY, 0.0).0, i32::MIN);
    }

    /// 掩膜口径：`0xFF` = 空；画布外 = 命中（`0x3c3868 ja` 那一支）。
    #[test]
    fn mask_allows_canvas_and_ff() {
        let mut mask = GraphwarObstacleData::new();
        let origin = Vector2D::new(0.0, 0.0);
        assert!(!mask.is_obstacle(&origin));
        // 把中心那格写成 1（S6 的初始化就是写 1：`0x3c37a5 mov byte [rax+r15],1`）
        let idx = GraphwarObstacleData::index_of(0.0, 0.0).unwrap();
        mask.cells[idx] = 1;
        assert!(mask.is_obstacle(&origin));
        // 画布外
        assert!(mask.is_obstacle(&Vector2D::new(100.0, 0.0)));
    }

    #[test]
    fn shot_layout() {
        use std::mem::{offset_of, size_of};
        assert_eq!(size_of::<Vector2D<f64>>(), 16);
        assert_eq!(offset_of!(Vector2D<f64>, x), 0);
        assert_eq!(offset_of!(Vector2D<f64>, y), 8);
        assert_eq!(size_of::<FunctionResult>(), 32);
        assert_eq!(offset_of!(FunctionResult, points), 0);
        assert_eq!(offset_of!(FunctionResult, owner), 24);
        assert_eq!(offset_of!(FunctionResult, flip), 28);
        assert_eq!(size_of::<GraphwarShotResult>(), 32);
        assert_eq!(size_of::<GraphwarShotCalculator>(), 64);
        assert_eq!(offset_of!(GraphwarShotCalculator, step), 0);
        assert_eq!(offset_of!(GraphwarShotCalculator, mask), 8);
        assert_eq!(offset_of!(GraphwarShotCalculator, positions), 16);
        assert_eq!(offset_of!(GraphwarShotCalculator, life), 24);
        assert_eq!(offset_of!(GraphwarShotCalculator, turn), 32);
        assert_eq!(offset_of!(GraphwarShotCalculator, functions), 40);
        assert_eq!(offset_of!(GraphwarShotCalculator, teams), 48);
        assert_eq!(offset_of!(GraphwarShotCalculator, rasterize_obstacles), 56);
        assert_eq!(offset_of!(GraphwarShotCalculator, function_mode), 57);
        assert_eq!(offset_of!(GraphwarShotCalculator, enabled), 58);
        assert_eq!(offset_of!(GraphwarShotCalculator, count_obstacles), 59);
        let cfg = ShotConfig::default();
        assert!(cfg.mask.lock().unwrap().cells.is_empty());
    }

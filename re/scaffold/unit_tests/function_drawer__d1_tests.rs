    use super::*;
    use godot::obj::EngineEnum;

    /// 增量追加的判定就是 `append_window`：10 → 12 只补 2 个，12 → 5 一个都不补。
    #[test]
    fn append_window_is_the_only_increment_rule() {
        assert_eq!(function_drawer::append_window(0, 10), Some(0..10));
        assert_eq!(function_drawer::append_window(10, 12), Some(10..12));
        assert_eq!(
            function_drawer::append_window(10, 12).map(|r| r.len()),
            Some(2),
            "10 → 12 只补 2 个点（不是重画 12 个）"
        );
        assert_eq!(function_drawer::append_window(12, 12), None, "相等也不补");
        assert_eq!(function_drawer::append_window(12, 5), None, "变短一个点都不补");
        assert_eq!(function_drawer::append_window(0, 0), None);
    }

    /// `add_point` 的 index 取自纯逻辑（原版 `esi = 0xffffffff`），不是 gdext 的默认值。
    #[test]
    fn add_point_index_comes_from_the_pure_module() {
        assert_eq!(ADD_POINT_INDEX, -1);
        assert_eq!(ADD_POINT_INDEX as u32, 0xffff_ffff, "原版 esi = 0xffffffff");
    }

    /// 打包色 -> `Color`：**低字节是 R**（`0x498d74`–`0x498da1`），alpha 恒 1。
    #[test]
    fn packed_color_low_byte_is_red() {
        let c = color_from_packed(0x11_22_33);
        assert!((c.r - 0x33 as f32 / 255.0).abs() < 1e-6, "r = 低字节 = 0x33");
        assert!((c.g - 0x22 as f32 / 255.0).abs() < 1e-6, "g = 次字节 = 0x22");
        assert!((c.b - 0x11 as f32 / 255.0).abs() < 1e-6, "b = 第三字节 = 0x11");
        assert!((c.a - 1.0).abs() < 1e-6, "alpha 恒 1（原版常量槽 0x19cf70 的尾车道）");
        // 低字节=R ⇒ `0x0000ff` 才是纯红，`0xff0000` 是纯蓝
        // （写成 `0xRRGGBB` 的直觉会反过来；headless 脚本里那条断言是同口径）。
        let red = color_from_packed(0x00_00_ff);
        assert!((red.r - 1.0).abs() < 1e-6, "0x0000ff → 纯红，r={}", red.r);
        assert!(red.g.abs() < 1e-6 && red.b.abs() < 1e-6);
        let blue = color_from_packed(0xff_00_00);
        assert!((blue.b - 1.0).abs() < 1e-6, "0xff0000 → 纯蓝，b={}", blue.b);
        assert!(blue.r.abs() < 1e-6 && blue.g.abs() < 1e-6);
        // 只取低 24 位：高位（含 i64 的符号扩展）不进颜色。
        let high = color_from_packed(0x1234_5678_9abc_deff_u64 as i64);
        assert!((high.r - 1.0).abs() < 1e-6, "r={}", high.r);
        assert!((high.g - 0xde as f32 / 255.0).abs() < 1e-6, "g={}", high.g);
        assert!((high.b - 0xbc as f32 / 255.0).abs() < 1e-6, "b={}", high.b);
    }

    /// 宽度常量是 `.rodata 0x1baff8` 那 4 个字节：`00 00 00 3e` = `0x3e000000` = 0.125。
    #[test]
    fn line_width_is_the_bit_pattern_from_rodata() {
        assert_eq!(LINE_WIDTH.to_bits(), 0x3e00_0000);
        assert!((LINE_WIDTH - 0.125).abs() < f32::EPSILON);
        // 接点样式 = 2（`mov esi, 0x2`）。
        assert_eq!(LINE_JOINT_MODE, LineJointMode::ROUND);
        assert_eq!(LineJointMode::ROUND.ord(), 2);
    }

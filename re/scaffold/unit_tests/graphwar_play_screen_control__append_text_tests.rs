    use super::*;

    /// 记录所有调用的假宿主：`(方法名, 实参文本)`。
    #[derive(Default)]
    struct Recorder {
        ops: Vec<String>,
        size: (f32, f32),
    }

    impl RichTextDebugSink for Recorder {
        type Label = ();
        fn debug_text_label(&mut self) -> () {
            self.ops.push("label".into());
        }
        fn push_color(&mut self, _l: (), color: [f32; 4]) {
            self.ops.push(format!("push_color({:?})", color));
        }
        fn get_size(&mut self, _l: ()) -> (f32, f32) {
            self.ops.push("get_size".into());
            self.size
        }
        fn push_font_size(&mut self, _l: (), size: i32) {
            self.ops.push(format!("push_font_size({})", size));
        }
        fn push_outline_size(&mut self, _l: (), size: i32) {
            self.ops.push(format!("push_outline_size({})", size));
        }
        fn push_outline_color(&mut self, _l: (), color: [f32; 4]) {
            self.ops.push(format!("push_outline_color({:?})", color));
        }
        fn append_text(&mut self, _l: (), text: &str) {
            self.ops.push(format!("append_text({:?})", text));
        }
        fn pop(&mut self, _l: ()) {
            self.ops.push("pop".into());
        }
    }

    /// 颜色常量必须是真二进制 `.rodata` 槽里的位模式（不是"看起来像白/黑"）。
    #[test]
    fn colors_are_the_rodata_bit_patterns() {
        // 0x198ed0: 00 00 80 3f ×4 ⇒ 0x3f800000
        for c in DEBUG_TEXT_COLOR {
            assert_eq!(c.to_bits(), 0x3f80_0000);
        }
        // 0x197110: 00000000 00000000 00000000 3f800000
        assert_eq!(DEBUG_OUTLINE_COLOR[0].to_bits(), 0x0000_0000);
        assert_eq!(DEBUG_OUTLINE_COLOR[1].to_bits(), 0x0000_0000);
        assert_eq!(DEBUG_OUTLINE_COLOR[2].to_bits(), 0x0000_0000);
        assert_eq!(DEBUG_OUTLINE_COLOR[3].to_bits(), 0x3f80_0000);
        // 25.0 的位模式（x86 槽 0x1b9b8c = 00 00 c8 41）
        assert_eq!(FONT_SIZE_DIVISOR.to_bits(), 0x41c8_0000);
    }

    /// 顺序 + 实参：push_color → get_size → push_font_size → push_outline_size →
    /// push_outline_color → append_text(text) → append_text("\n") → pop×3。
    #[test]
    fn debug_text_operation_sequence_is_the_binary_one() {
        let mut s = Recorder {
            size: (100.0, 40.0),
            ..Default::default()
        };
        GraphwarPlayScreenControl::default().append_debug_text(&mut s, "hello".into());
        assert_eq!(
            s.ops,
            vec![
                "label",
                "push_color([1.0, 1.0, 1.0, 1.0])",
                "get_size",
                "push_font_size(4)",       // (100 / 25) as i32
                "push_outline_size(4)",
                "push_outline_color([0.0, 0.0, 0.0, 1.0])",
                "append_text(\"hello\")",
                "append_text(\"\\n\")",
                "pop",
                "pop",
                "pop",
            ]
        );
    }

    /// 字号 = `(width / 25.0) as i32`：截断（不是四舍五入）+ 负值截向 0。
    #[test]
    fn font_size_is_width_over_twenty_five_truncated() {
        assert_eq!(font_size_for_width(0.0), 0);
        assert_eq!(font_size_for_width(24.9), 0);
        assert_eq!(font_size_for_width(25.0), 1);
        assert_eq!(font_size_for_width(99.0), 3);
        assert_eq!(font_size_for_width(100.0), 4);
        assert_eq!(font_size_for_width(-25.0), -1); // fcvtzs / cvttss2si 都截向 0
        assert_eq!(font_size_for_width(f32::NAN), 0); // `as i32` 饱和 ⇒ NaN → 0
        assert_eq!(font_size_for_width(f32::INFINITY), i32::MAX); // 饱和
    }

    /// pop 次数：debug = 3，function_entry = 4（两构建都数过）。
    #[test]
    fn pop_counts_are_three_and_four() {
        let mut s = Recorder {
            size: (50.0, 10.0),
            ..Default::default()
        };
        GraphwarPlayScreenControl::default().append_debug_text(&mut s, "x".into());
        assert_eq!(s.ops.iter().filter(|o| *o == "pop").count(), DEBUG_TEXT_POPS);
        assert_eq!(DEBUG_TEXT_POPS, 3);

        let mut s = Recorder {
            size: (50.0, 10.0),
            ..Default::default()
        };
        GraphwarPlayScreenControl::append_function_entry(
            &mut s, "A".into(), "x+1".into(), false, [0.0, 0.0, 0.0, 0.0],
        );
        assert_eq!(s.ops.iter().filter(|o| *o == "pop").count(), FUNCTION_ENTRY_POPS);
        assert_eq!(FUNCTION_ENTRY_POPS, 4);
    }

    /// 三段文本的拼接顺序 + 前缀二选一 + `": "` 后缀（全部来自反汇编串槽）。
    #[test]
    fn function_entry_text_order_and_prefix_selection() {
        let mut s = Recorder {
            size: (75.0, 10.0),
            ..Default::default()
        };
        GraphwarPlayScreenControl::append_function_entry(
            &mut s, "3".into(), "x+1".into(), false, [1.0, 0.5, 0.25, 1.0],
        );
        assert_eq!(s.ops[1], "push_color([1.0, 0.5, 0.25, 1.0])"); // 颜色来自入参
        assert_eq!(s.ops[2], "get_size");
        assert_eq!(s.ops[3], "push_font_size(3)"); // 75/25
        assert_eq!(s.ops[4], "push_outline_size(4)");
        assert_eq!(s.ops[5], "push_outline_color([0.0, 0.0, 0.0, 1.0])");
        assert_eq!(s.ops[6], format!("append_text({:?})", "3: ")); // arg1 + ": "
        assert_eq!(s.ops[7], format!("append_text({:?})", "f(x) = "));
        // 每个运算符前后各有一个零宽空格
        assert_eq!(s.ops[8], format!("append_text({:?})", "x\u{200b}+\u{200b}1"));
        assert_eq!(s.ops[9], format!("append_text({:?})", "\n"));

        let mut s = Recorder {
            size: (75.0, 10.0),
            ..Default::default()
        };
        GraphwarPlayScreenControl::append_function_entry(
            &mut s, "3".into(), "2x".into(), true, [0.0, 0.0, 0.0, 1.0],
        );
        assert_eq!(s.ops[7], format!("append_text({:?})", "dy/dx = "));
    }

    /// 零宽空格：U+200B = 3 字节 `e2 80 8b`；7 个运算符、顺序照原版。
    #[test]
    fn zero_width_space_is_the_three_byte_utf8_one() {
        assert_eq!(ZERO_WIDTH_SPACE as u32, 0x200b);
        let mut buf = [0u8; 4];
        assert_eq!(ZERO_WIDTH_SPACE.encode_utf8(&mut buf).as_bytes(), &[0xe2, 0x80, 0x8b]);
        assert_eq!(ZERO_WIDTH_OPERATORS, ['+', '-', '*', '/', '^', '(', ')']);
    }

    /// 7 次 replace 逐个生效；**不是**幂等（原版每调一次就再插一层 —— 如实断言）。
    #[test]
    fn operator_wrapping_covers_all_seven_and_is_not_idempotent() {
        let wrapped = wrap_operators_with_zero_width_space("f(x)=x^2*3/4-1+2");
        for op in ZERO_WIDTH_OPERATORS {
            let pat = format!("\u{200b}{op}\u{200b}");
            assert!(wrapped.contains(&pat), "缺 {:?} 的零宽空格: {:?}", op, wrapped);
        }
        // 7 个运算符产生 14 个零宽空格，重复处理会叠加。
        let zwsp = |s: &str| s.matches(ZERO_WIDTH_SPACE).count();
        assert_eq!(zwsp(&wrapped), 14);
        let twice = wrap_operators_with_zero_width_space(&wrapped);
        assert_eq!(zwsp(&twice), 28);
    }

    /// 前缀串的字节数必须与 `csel/cinc` 的 7/8 对上。
    #[test]
    fn prefix_lengths_match_the_cinc_immediates() {
        assert_eq!(FUNCTION_PREFIX, "f(x) = ");
        assert_eq!(FUNCTION_PREFIX.len(), 7); // 0x3df228 cinc x2, #7, ne
        assert_eq!(DERIVATIVE_PREFIX, "dy/dx = ");
        assert_eq!(DERIVATIVE_PREFIX.len(), 8);
        assert_eq!(ENTRY_LABEL_SUFFIX, ": ");
        assert_eq!(ENTRY_LABEL_SUFFIX.as_bytes(), &[0x3a, 0x20]); // strh #0x203a
        assert_eq!(NEWLINE.as_bytes(), &[0x0a]);
    }

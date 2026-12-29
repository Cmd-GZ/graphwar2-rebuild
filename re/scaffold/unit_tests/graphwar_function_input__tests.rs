    use super::*;
    use crate::_scaffold::re_meta::graphwar_function_input::{
        function_at, ghidra, named_functions, Grade, EXPORTS, FN_DELETE_TOKEN_AFTER_CARET,
        FN_DELETE_TOKEN_AT_CARET, FN_FORCE_UPDATE_CB, FN_GUI_INPUT, FN_MOVE_CARET_LEFT,
        FN_MOVE_CARET_RIGHT, FN_PROCESS, FN_READY, FUNCTIONS, SOURCE_FILE, VIRTUALS,
    };

    #[test]
    fn seven_unique_anchors_are_exactly_the_named_functions() {
        let mut addrs: Vec<u64> = named_functions().iter().map(|f| f.vaddr).collect();
        assert_eq!(addrs.len(), 7);
        addrs.sort_unstable();
        assert_eq!(
            addrs,
            vec![
                FN_FORCE_UPDATE_CB,
                FN_MOVE_CARET_LEFT,
                FN_MOVE_CARET_RIGHT,
                FN_DELETE_TOKEN_AT_CARET,
                FN_DELETE_TOKEN_AFTER_CARET,
                FN_READY,
                FN_PROCESS,
            ]
        );
    }

    #[test]
    fn function_table_is_sorted_and_ghidra_offset_holds() {
        assert_eq!(FUNCTIONS.len(), 17);
        let mut prev = 0u64;
        for f in FUNCTIONS.iter() {
            assert!(f.vaddr > prev, "表必须按地址升序：{:#x}", f.vaddr);
            prev = f.vaddr;
            assert_eq!(ghidra(f.vaddr), f.vaddr + 0x10_0000);
            assert!(function_at(f.vaddr).is_some());
        }
        assert!(function_at(0x4f44_c1).is_none());
    }

    #[test]
    fn fold_table_has_28_distinct_entries_inside_the_table_range() {
        assert_eq!(COMPOSED_FOLDS.len(), 28);
        let mut froms: Vec<char> = COMPOSED_FOLDS.iter().map(|(a, _)| *a).collect();
        froms.sort_unstable();
        froms.dedup();
        assert_eq!(froms.len(), 28);
        for (c, _) in COMPOSED_FOLDS.iter() {
            assert!(
                *c >= FOLD_TABLE_RANGE.0 && *c <= FOLD_TABLE_RANGE.1,
                "{c:?} 不在跳转表覆盖的 0xB2..=0x177 里"
            );
        }
        for (_, c) in COMPOSED_FOLDS.iter() {
            assert!(c.is_ascii(), "{c:?} 应该折成 ASCII");
        }
    }

    #[test]
    fn fold_semantics_dead_keys_and_superscripts() {
        assert_eq!(fold_composed('â'), Some('a'));
        assert_eq!(fold_composed('ê'), Some('e'));
        assert_eq!(fold_composed('î'), Some('i'));
        assert_eq!(fold_composed('ô'), Some('o'));
        assert_eq!(fold_composed('û'), Some('u'));
        assert_eq!(fold_composed('ŷ'), Some('y'));
        assert_eq!(fold_composed('ĉ'), Some('c'));
        assert_eq!(fold_composed('²'), Some('2'));
        assert_eq!(fold_composed('³'), Some('3'));
        assert_eq!(fold_composed('¹'), Some('1'));
        assert_eq!(fold_composed('·'), Some('.'));
        // 不在表里的一律不折（注意 π 不折：π 的规范化在解析器）
        for c in ['x', 'y', '1', '(', '+', 'π', 'é', 'à', ' ', '^'] {
            assert_eq!(fold_composed(c), None, "{c:?} 不在 0x1c3d5c 表的非默认项里");
        }
    }

    #[test]
    fn ascii_keys_are_delegated_to_the_base_class() {
        // 本轮最重要的一条：ASCII 不在跳转表里（198 项只覆盖 0xB2..=0x177）
        for c in [
            '0', '9', '(', ')', '+', '-', '*', '/', 'x', 'y', '\'', 's', 'n', 'e', ' ',
        ] {
            assert_eq!(gui_input_key_action(true, false, 0, c as u32), None, "{c:?}");
            assert_eq!(gui_input_key_action(true, false, 94, c as u32), None, "{c:?}");
        }
    }

    #[test]
    fn dead_key_requires_label_and_zero_unicode() {
        assert_eq!(gui_input_key_action(true, false, 94, 0).as_deref(), Some("^"));
        assert_eq!(gui_input_key_action(true, false, 94, 94), None);
        assert_eq!(gui_input_key_action(true, false, 0, 0), None);
    }

    #[test]
    fn key_property_reads_and_text_match_the_original() {
        use serde_json::{json, Value};
        use std::cell::RefCell;

        for line in include_str!("../../fixtures/function_input_truth.jsonl").lines() {
            let row: Value = serde_json::from_str(line).unwrap();
            let reads = RefCell::new(Vec::new());
            let read = |field: &'static str| {
                reads.borrow_mut().push(field);
                &row[field]
            };
            let text = if row["key"] == true {
                read_key(
                    read("pressed").as_bool().unwrap(),
                    || read("echo").as_bool().unwrap(),
                    || read("label").as_u64().unwrap() as u32,
                    || read("unicode").as_u64().unwrap() as u32,
                )
            } else {
                None
            };
            assert_eq!(json!(reads.into_inner()), row["reads"], "{line}");
            let insert = row["ops"].as_array().unwrap().iter()
                .find(|op| op[0] == "insert").and_then(|op| op[1].as_str());
            assert_eq!(text.as_deref(), insert, "{line}");
        }
    }

    #[test]
    fn the_only_text_transform_is_space_stripping() {
        assert_eq!(strip_spaces("sin ( x )"), "sin(x)");
        assert_eq!(strip_spaces("   "), "");
        // 只吃 ASCII 空格：其它空白 / π / 运算符都不动
        assert_eq!(strip_spaces("x\t+\nπ"), "x\t+\nπ");
        // pi 的规范化在解析器（MathFunction::new），不在输入框
        assert_eq!(strip_spaces("pi"), "pi");
        assert_eq!(STRIPPED_CHAR, ' ');
        let once = strip_spaces("a b  c");
        assert_eq!(strip_spaces(&once), once);
    }

    #[test]
    fn submit_path_does_not_clean_the_text() {
        assert_eq!(submit_intent("sin( x )"), ("fire", "sin( x )"));
        assert_eq!(submit_intent(""), ("fire", ""));
    }

    #[test]
    fn backspace_plan_is_one_call_per_char() {
        assert_eq!(delete_chars_at_caret_plan(0).len(), 0);
        assert_eq!(delete_chars_at_caret_plan(3), vec![BACKSPACE_METHOD; 3]);
        assert_eq!(BACKSPACE_METHOD.len(), 20);
        assert_eq!(REFRESH_METHOD.len(), 15);
        assert_eq!(REFRESH_PREFIX.len(), 12);
        assert!(REFRESH_METHOD.starts_with(REFRESH_PREFIX));
    }

    #[test]
    fn buffer_insert_is_verbatim_and_deletion_backs_off_the_caret() {
        let mut b = Buffer::with_caret_at_end("sin(x)");
        assert_eq!(b.caret(), 6);
        b.insert_text_at_caret("+1"); // 原样插入，不做任何规范化
        assert_eq!(b.text(), "sin(x)+1");
        assert_eq!(b.caret(), 8);
        assert_eq!(b.delete_chars_at_caret(2), 2);
        assert_eq!(b.text(), "sin(x)");
        b.move_caret_home();
        assert_eq!(b.delete_chars_at_caret(5), 0);
        assert_eq!(b.text(), "sin(x)");
    }

    #[test]
    fn buffer_run_plan_matches_the_delete_count() {
        let mut b = Buffer::with_caret_at_end("sqrt(x)");
        let plan = delete_chars_at_caret_plan(3);
        assert_eq!(b.run_plan(&plan), 3);
        assert_eq!(b.text(), "sqrt");
        assert_eq!(b.caret(), 4);
    }

    #[test]
    fn caret_moves_are_clamped() {
        let mut b = Buffer::new("^a");
        b.move_caret_left(3);
        assert_eq!(b.caret(), 0);
        b.move_caret_right(9);
        assert_eq!(b.caret(), 2);
        b.move_caret_home();
        assert_eq!(b.caret(), 0);
        b.move_caret_end();
        assert_eq!(b.caret(), 2);
        assert!(!b.is_empty() && b.len() == 2);
    }

    /// Windows RVA 0x35c9b 的 /30 与 0x35cca 的超宽分支，包含不加最小字号的窄框。
    #[test]
    fn font_size_tracks_viewport_and_shrinks_to_the_input_width() {
        assert_eq!(update_sizes("", 400.0, 1920.0), 64);
        assert_eq!(update_sizes("x", 400.0, 1080.0), 36);
        assert_eq!(update_sizes("x", 400.0, 1929.0), 64);
        assert_eq!(update_sizes("xxxxxxxxxx", 352.0, 1920.0), 64);
        assert_eq!(update_sizes("xxxxxxxxxx", 100.0, 1920.0), 18);
        assert_eq!(update_sizes("xxxxxxxxxx", 0.0, 1920.0), 0);
        assert_eq!(update_sizes("x", 400.0, 29.0), 0);
    }

    /// Windows 先转 Rust String 再取 len；空格和多字节字符都参加字号估算。
    #[test]
    fn font_size_uses_raw_utf8_byte_length() {
        assert_eq!(update_sizes("πππππ", 100.0, 1920.0), 18);
        assert_eq!(update_sizes("xxxxx", 100.0, 1920.0), 36);
        assert_eq!(update_sizes("x        x", 100.0, 1920.0), 18);
        assert_eq!(update_sizes("xx", 100.0, 1920.0), 64);
    }

    #[test]
    fn signal_wiring_is_exactly_three_pairs() {
        assert_eq!(SIGNAL_WIRING.len(), 3);
        assert_eq!(
            handler_for_signal("text_submitted"),
            Some("on_text_submitted")
        );
        assert_eq!(handler_for_signal("text_changed"), Some("on_text_change"));
        assert_eq!(handler_for_signal("size_changed"), Some("on_size_changed"));
        // 只取刷新方法的前缀也不应命中信号表。
        assert_eq!(handler_for_signal("force_update"), None);
        assert_eq!(signal_for_handler("force_update_cb"), None);
        for (_, h) in SIGNAL_WIRING.iter() {
            assert!(EXPORTS.iter().any(|e| e.name == *h), "{h} 必须是 #[func]");
        }
    }

    #[test]
    fn exports_match_the_extension_api_dump() {
        let names: Vec<&str> = EXPORTS.iter().map(|e| e.name).collect();
        assert_eq!(
            names,
            vec![
                "on_text_change",
                "on_text_submitted",
                "on_size_changed",
                "force_update_cb"
            ]
        );
        for e in EXPORTS.iter() {
            assert_eq!(e.name.len() as u32, e.name_len, "{}", e.name);
        }
    }

    #[test]
    fn virtuals_are_ready_process_gui_input_and_point_at_the_right_impls() {
        let names: Vec<&str> = VIRTUALS.iter().map(|v| v.name).collect();
        assert_eq!(names, vec!["ready", "process", "gui_input"]);
        for v in VIRTUALS.iter() {
            assert_eq!(v.name.len() as u32, v.name_len, "{}", v.name);
        }
        assert_eq!(VIRTUALS[0].implementation, FN_READY);
        assert_eq!(VIRTUALS[1].implementation, FN_PROCESS);
        assert_eq!(VIRTUALS[2].implementation, FN_GUI_INPUT);
        // gui_input 是唯一没有 Location 锚的实现
        assert_eq!(function_at(FN_GUI_INPUT).unwrap().grade, Grade::Observed);
        assert_eq!(function_at(FN_READY).unwrap().grade, Grade::Observed);
    }

    #[test]
    fn constants_are_the_documented_strings() {
        assert_eq!(CLASS, "GraphwarFunctionInput");
        assert_eq!(CLASS.len(), 21); // 0x1c41e1，指令立即数 0x15
        assert_eq!(SOURCE_FILE, "src/graphwar_function_input.rs");
        assert_eq!(CARET_CHAR, '^');
        assert_eq!(FOLD_TABLE_RANGE, ('\u{00b2}', '\u{0177}'));
    }

    // ---- token 删除（T80：`0x4f44c0` / `0x4f4a60` 的立即数表）-------------

    /// 期望值**逐条来自反汇编立即数**（不是照抄我方实现）：
    /// `0x4f462a mov $0x74727173`+`xor byte[r12+4],0x28` = `sqrt(`；
    /// `0x4f46a2..0x4f46d4` 六个 `cmp dword`；`0x4f4753..0x4f4801` 七组 `xor word`+`xor byte`；
    /// `0x4f4870..0x4f48ad` 七个 `cmp word`。
    #[test]
    fn at_caret_tables_are_the_disassembly_immediates() {
        assert_eq!(
            DELETE_TOKEN_TOKENS_AT_CARET,
            [
                (5, &["sqrt("][..]),
                (4, &["abs(", "sin(", "cos(", "tan(", "exp(", "sqrt"][..]),
                (3, &["ln(", "abs", "sin", "cos", "tan", "exp", "sqr"][..]),
                (2, &["ln", "ab", "si", "co", "ta", "ex", "sq"][..]),
            ]
        );
    }

    /// `0x4f4ca7 cmp dword,0x28747271` = `qrt(`（4 档）；`0x4f4eed cmp word,0x286e` = `n(`（2 档）。
    #[test]
    fn after_caret_tables_carry_the_half_token_suffixes() {
        assert_eq!(
            DELETE_TOKEN_TOKENS_AFTER_CARET,
            [
                (5, &["sqrt("][..]),
                (
                    4,
                    &["abs(", "sin(", "cos(", "tan(", "exp(", "sqrt", "qrt("][..]
                ),
                (3, &["ln(", "abs", "sin", "cos", "tan", "exp", "qrt", "bs(", "in(", "os(", "an(", "xp(", "rt("][..]),
                (
                    2,
                    &["n(", "ln", "bs", "in", "os", "an", "xp", "rt", "s(", "p(", "t("][..]
                ),
            ]
        );
    }

    /// 每一档的 token 都真的能命中；末尾的 caret 在末尾 ⇒ 按"最长档"命中。
    #[test]
    fn every_at_caret_token_is_recognised_with_its_own_length() {
        for (n, tokens) in DELETE_TOKEN_TOKENS_AT_CARET.iter() {
            for t in tokens.iter() {
                let text = format!("x+{t}");
                assert_eq!(
                    token_len_at_caret(&text, text.chars().count()),
                    *n,
                    "token {t:?} 应删 {n} 个"
                );
            }
        }
    }

    #[test]
    fn substr_matches_both_original_macos_slices() {
        for row in include_str!("../../fixtures/input_substr.jsonl").lines() {
            let (text, start, count, expected): (String, usize, usize, String) =
                serde_json::from_str(row).unwrap();
            assert_eq!(GraphwarFunctionInput::substr(&text, start, count), expected, "{row}");
        }
    }

    /// 默认臂：`0x4f48c7 mov esi,1` —— 表外的字符只删 1 个。
    #[test]
    fn at_caret_default_arm_deletes_one() {
        assert_eq!(token_len_at_caret("x+y", 3), 1);
        assert_eq!(token_len_at_caret("x+z", 3), 1);
        assert_eq!(token_len_at_caret("", 0), 1, "原版由 0x4f4410 吸收空删");
        // 长度不够就落到更短的档：caret=3 时 "sin" 无法匹配（左边只有 3 个字符 ⇒ 恰好命中 3 档）
        assert_eq!(token_len_at_caret("sin", 3), 3);
        assert_eq!(token_len_at_caret("in", 2), 1, "「in」不在 2 档表里（只有 in( 在 3 档）");
    }

    /// 端到端：`Buffer` 上的删除效果（`0x4f4410` 的 N 次退格）。
    #[test]
    fn buffer_deletes_whole_tokens_leftwards() {
        let mut b = Buffer::with_caret_at_end("x+sin(");
        assert_eq!(b.delete_token_at_caret(), 4);
        assert_eq!(b.text(), "x+");
        let mut b = Buffer::with_caret_at_end("x+sqrt");
        assert_eq!(b.delete_token_at_caret(), 4);
        assert_eq!(b.text(), "x+");
        let mut b = Buffer::with_caret_at_end("x+sqrt(");
        assert_eq!(b.delete_token_at_caret(), 5);
        assert_eq!(b.text(), "x+");
        let mut b = Buffer::with_caret_at_end("x+sq");
        assert_eq!(b.delete_token_at_caret(), 2);
        assert_eq!(b.text(), "x+");
        let mut b = Buffer::with_caret_at_end("x+q");
        assert_eq!(b.delete_token_at_caret(), 1);
        assert_eq!(b.text(), "x+");
    }

    /// 右删：候选是 caret **右侧** n 个字符；命中后 caret 先右移 n 再退格（`0x4f4fcf`/`0x4f4fee`）。
    #[test]
    fn buffer_deletes_whole_tokens_rightwards() {
        // caret 在 "s|qrt(" ⇒ 右侧 4 个字符 "qrt(" ⇒ 删 4
        let mut b = Buffer::new("sqrt(x)");
        b.move_caret_right(1);
        assert_eq!(b.delete_token_after_caret(), 4);
        assert_eq!(b.text(), "sx)");
        // caret 在 "sq|rt(" ⇒ 右侧 3 个字符 "rt(" ⇒ 删 3
        let mut b = Buffer::new("sqrt(x)");
        b.move_caret_right(2);
        assert_eq!(b.delete_token_after_caret(), 3);
        assert_eq!(b.text(), "sqx)");
        // caret 在 "s|in(" ⇒ 右侧 3 个字符 "in(" ⇒ 删 3
        let mut b = Buffer::new("sin(x)");
        b.move_caret_right(1);
        assert_eq!(b.delete_token_after_caret(), 3);
        assert_eq!(b.text(), "sx)");
        // 表外字符 ⇒ 删 1
        let mut b = Buffer::new("q+z");
        assert_eq!(b.delete_token_after_caret(), 1);
        assert_eq!(b.text(), "+z");
    }

    /// caret 已在末尾 ⇒ 原版在 `0x4f4f97 cmp rbx,r14 ; jbe` 直接结束，什么都不删。
    #[test]
    fn after_caret_at_end_is_a_noop() {
        let mut b = Buffer::with_caret_at_end("x+sin(");
        assert_eq!(b.delete_token_after_caret(), 0);
        assert_eq!(b.text(), "x+sin(");
    }

//! 最后一批杂项小模块的验收（`docs/16-client.md` §33）。
//!
//! 两种构建均使用库中的 token、事件与控制器。玩家版测试单独引入战役存档夹具。
//!
//! ⚠️ 按 `AGENTS.md` §0 第 2 条：这些断言是**回归保护**，不是复原证据。
//! 复原证据是 `docs/16-client.md` §33 里逐条标的地址与字节。

use gw2_rebuild::function_token::FunctionToken as Token;

// Match the ABI check in function_token_truth.rs without inspecting unused payload bytes.
fn token_tag(token: Token) -> u64 {
    // SAFETY: FunctionToken is repr(u64). Its first word is the initialized discriminant.
    unsafe { std::ptr::addr_of!(token).cast::<u64>().read() }
}

#[path = "support/campaign_model.rs"]
mod graphwar_campaign_control;

// ===========================================================================
// §33.10 function_token：字符串 → token
// ===========================================================================
mod function_token_tests {
    use super::{token_tag, Token};
    use gw2_rebuild::{function_token as ft, E, PI};

    fn tok(s: &str) -> Token {
        Token::new(s).unwrap_or_else(|| panic!("{s:?} 应该能切出 token"))
    }

    #[test]
    fn regex_pattern_is_the_byte_exact_original() {
        // .rodata arm64 0x19dcb4 / x86 0x1c4347，两份逐字节相同（77 字节）
        assert_eq!(ft::TOKEN_PATTERN.len(), 77);
        assert!(ft::TOKEN_PATTERN.starts_with(r"[0-9]*\.?[0-9]+|"));
        assert!(ft::TOKEN_PATTERN.ends_with("|exp|e"));
        // 交替顺序即优先级：y' 必须在 y 之前、exp 必须在 e 之前
        let yp = ft::TOKEN_PATTERN.find("y'").unwrap();
        let y = ft::TOKEN_PATTERN.find("|y|").unwrap();
        assert!(yp < y, "`y'` 必须在 `y` 之前，否则会被切成 y + 残渣");
        let exp = ft::TOKEN_PATTERN.find("|exp|").unwrap();
        let e = ft::TOKEN_PATTERN.rfind("|e").unwrap();
        assert!(exp < e);
    }

    #[test]
    fn numbers_win_over_symbol_table() {
        assert_eq!(tok("0.5"), Token::CONST(0.5));
        assert_eq!(tok("7"), Token::CONST(7.0));
        assert_eq!(token_tag(tok("7")), 17);
    }

    #[test]
    fn brackets_are_18_and_19() {
        assert_eq!(token_tag(tok("(")), 18);
        assert_eq!(token_tag(tok(")")), 19);
        assert_eq!(tok("("), Token::LEFT_BRACKET);
        assert_eq!(tok(")"), Token::RIGHT_BRACKET);
    }

    #[test]
    fn every_operator_and_function_maps_like_the_jump_table() {
        // See fixtures/function_token_truth.jsonl for the tag-to-variant mapping.
        let cases = [
            ("x", Token::VAR_X, 0),
            ("y", Token::VAR_Y, 1),
            ("y'", Token::VAR_DY, 2),
            ("+", Token::ADD, 3),
            ("-", Token::SUBTRACT, 4),
            ("*", Token::MULTIPLY, 6),
            ("/", Token::DIVIDE, 7),
            ("^", Token::POW, 8),
            ("sqrt", Token::SQRT, 9),
            ("log", Token::LOG, 10),
            ("ln", Token::LN, 11),
            ("exp", Token::EXP, 12),
            ("abs", Token::ABS, 13),
            ("sin", Token::SIN, 14),
            ("cos", Token::COS, 15),
            ("tan", Token::TAN, 16),
        ];
        for (s, f, tag) in cases {
            let parsed = tok(s);
            assert_eq!(parsed, f, "{s:?}");
            assert_eq!(token_tag(parsed), tag, "{s:?}");
        }
    }

    #[test]
    fn n_and_e_are_pi_and_e() {
        assert_eq!(tok("n"), Token::CONST(PI));
        assert_eq!(tok("e"), Token::CONST(E));
        // "pi" 在 MathFunction::new 里已被换成 "n"，但这一臂原版仍在（死臂），行为一致
        assert_eq!(tok("pi"), Token::CONST(PI));
    }

    #[test]
    fn caret_alias_is_tag_8() {
        assert_eq!(Token::new("\u{02c6}"), Some(Token::POW));
        // 普通 ^ 也还是 8
        assert_eq!(Token::new("^"), Some(Token::POW));
    }

    #[test]
    fn unrecognised_fragment_has_no_token() {
        // 原版返回 tag 20；FunctionToken 只到 19，所以映射成 None
        assert_eq!(Token::new("%"), None);
        assert_eq!(Token::new("xyz"), None);
    }
}

// ===========================================================================
// §33.10 polish_notation_converter：中缀 → 前缀
// ===========================================================================
mod polish_tests {
    //! `polish_notation_converter` 的 `reorder_recursive`：**真值全部来自 unicorn 直调**。
    //!
    //! 真值来源（`fixtures/test_expectation_plan3.tsv` 的 M01–M16）：
    //! `tools/gen_test_expectations3.py --section reorder` 把**每一行测试里那份中缀 token 序列**
    //! 直接喂原版 `PolishNotationConverter::reorder_recursive`（ELF vaddr **`0x4f5450`**，
    //! 见 `src/polish_notation_converter.rs` 文件头），把返回的前缀 token 记进
    //! `fixtures/test_expectation_truth3.tsv`（`M/M0x/expected`）。
    //!
    //! ⚠️ 两条口径：
    //! * 只钉 `tag` 序列 + `CONST` 的 `value` **位型**：真函数只给 CONST 写 value，
    //!   非 CONST token 的 value 槽是堆上残留（实测，见脚本文件头口径第 1 条）。
    //! * **不能**改用 `MathFunction::new 0x4ed670` 的输出当真值：那条路径是「文本 → 分词 → reorder」，
    //!   多了一趟分词（`-x` 在解析器路径上分词成 tag 5 `UnaryMinus`，而这里的输入是
    //!   `Token::new("-")` = tag 4 `Sub`）——两份口径不同，混用会把分词器的行为记成转换器的行为。

    use super::{token_tag, Token};
    use gw2_rebuild::function_token::PRECEDENCE;
    use gw2_rebuild::polish_notation_converter::{self as pnc, PolishNotationConverter};

    fn infix(s: &[&str]) -> Vec<Token> {
        s.iter().map(|t| Token::new(t).expect("token")).collect()
    }

    fn to_prefix(s: &[&str]) -> Vec<Token> {
        PolishNotationConverter::to_polish_notation(infix(s))
    }

    /// 逐 token 对拍原版 `0x4f5450` 的结果。只有 CONST 的载荷有定义，按位比较。
    fn assert_reorder(infix_tokens: &[&str], real: &[Token]) {
        let got = to_prefix(infix_tokens);
        assert_eq!(
            got.len(),
            real.len(),
            "reorder({infix_tokens:?}) 的 token 个数与真二进制 0x4f5450 不一致"
        );
        for (i, (&g, &expected)) in got.iter().zip(real).enumerate() {
            assert_eq!(
                token_tag(g),
                token_tag(expected),
                "reorder({infix_tokens:?}) 第 {i} 个 token 的 tag 与真二进制 0x4f5450 不一致"
            );
            if let (Token::CONST(value), Token::CONST(val)) = (g, expected) {
                assert_eq!(
                    value.to_bits(),
                    val.to_bits(),
                    "reorder({infix_tokens:?}) 第 {i} 个 CONST 的 value 位型与真二进制不一致"
                );
            }
        }
    }

    #[test]
    fn empty_input_stays_empty() {
        // 真值 M01：真 reorder 拿到空 Vec 时输出也是空（`len==0` 连 call 都不做）
        assert!(pnc::PolishNotationConverter::to_polish_notation(vec![]).is_empty());
    }

    #[test]
    fn single_atom_passes_through() {
        // 真值 M02：[VarX] → [VarX]
        assert_reorder(&["x"], &[Token::VAR_X]);
    }

    #[test]
    fn multiplication_binds_tighter_than_addition() {
        // 真值 M03：+ 1 * 2 3
        assert_reorder(
            &["1", "+", "2", "*", "3"],
            &[
                Token::ADD,
                Token::CONST(1.0),
                Token::MULTIPLY,
                Token::CONST(2.0),
                Token::CONST(3.0),
            ],
        );
    }

    #[test]
    fn brackets_change_the_root() {
        // 真值 M04：* + 1 2 3
        assert_reorder(
            &["(", "1", "+", "2", ")", "*", "3"],
            &[
                Token::MULTIPLY,
                Token::ADD,
                Token::CONST(1.0),
                Token::CONST(2.0),
                Token::CONST(3.0),
            ],
        );
    }

    #[test]
    fn brackets_never_reach_the_output() {
        // 真值 M05：真 reorder 的 5 个输出 token 里没有 18/19
        let out = to_prefix(&["(", "1", "+", "2", ")", "*", "3"]);
        assert_eq!(out.len(), 5, "真值 M05：输出 5 个 token");
        assert!(!out
            .iter()
            .any(|t| matches!(t, Token::LEFT_BRACKET | Token::RIGHT_BRACKET)));
    }

    #[test]
    fn subtraction_is_left_associative() {
        // 真值 M06：- - 1 2 3 （平级取后出现的当根 = 左结合）
        assert_reorder(
            &["1", "-", "2", "-", "3"],
            &[
                Token::SUBTRACT,
                Token::SUBTRACT,
                Token::CONST(1.0),
                Token::CONST(2.0),
                Token::CONST(3.0),
            ],
        );
    }

    #[test]
    fn pow_is_left_associative() {
        // 真值 M07：^ ^ 2 3 2（docs/03 的「`^` 左结合」机制就在这条判据里）
        assert_reorder(
            &["2", "^", "3", "^", "2"],
            &[
                Token::POW,
                Token::POW,
                Token::CONST(2.0),
                Token::CONST(3.0),
                Token::CONST(2.0),
            ],
        );
    }

    #[test]
    fn mixed_same_precedence_is_left_associative() {
        // 真值 M08：* / 1 2 3
        assert_reorder(
            &["1", "/", "2", "*", "3"],
            &[
                Token::MULTIPLY,
                Token::DIVIDE,
                Token::CONST(1.0),
                Token::CONST(2.0),
                Token::CONST(3.0),
            ],
        );
    }

    #[test]
    fn unary_function_wraps_everything_to_its_right() {
        // 真值 M09：sin x（括号在转换器里被消化掉）
        assert_reorder(&["sin", "(", "x", ")"], &[Token::SIN, Token::VAR_X]);
    }

    #[test]
    fn unary_functions_are_right_associative() {
        // 真值 M10：sin cos x（先出现的当根 = 右结合）
        assert_reorder(
            &["sin", "cos", "x"],
            &[Token::SIN, Token::COS, Token::VAR_X],
        );
    }

    /// ⚠️ 这条的名称有歧义，**读清楚再改**：
    ///
    /// * `FunctionToken::new("-")`（跳跃表 `0x1c3d5c` 那条）给的确实是**二元减 tag 4**
    ///   ⇒ 「**词法器不产 tag 5**」这句只说对了一半；
    /// * 但 `MathFunction::new 0x4ed670` 这条**完整路径**上，前缀位置的 `-` 最终是
    ///   **tag 5 `UnaryMinus`**（`fixtures/parse.tsv` 的真值：`-` → `[5]`、`--x` → `[5,5,0]`、
    ///   `-x^2` → `[5,8,0,17:2.0]`，全部 unicorn 直调产物）⇒ 产生点在**分词那一趟**，
    ///   触发点为 `0x4edb75`（首位）和 `0x4ede28`（后续），见 `tools/math_function_oracle.py`。
    /// * **本测试钉的是转换器**：拿 tag 4 的中缀输入喂 `0x4f5450`，真值 M11 = `[Sub, CONST0, VarX]`
    ///   （补洞的是转换器，不是分词器）。
    #[test]
    fn raw_sub_and_contextual_minus_are_distinct() {
        assert_eq!(Token::new("-").unwrap(), Token::SUBTRACT);
        assert_ne!(Token::new("-").unwrap(), Token::UNARY_MINUS);
        // 真值 M11：4 17:0 0
        assert_reorder(
            &["-", "x"],
            &[Token::SUBTRACT, Token::CONST(0.0), Token::VAR_X],
        );
    }

    #[test]
    fn unary_minus_token_if_present_binds_looser_than_pow() {
        // 单个片段只产 tag 4，转换器可接收改写后的 tag 5。
        // 一元（`neg` = 5，或 `sqrt..tan` = 9..=16）走"不递归、接着扫右边"那条路。
        //
        // 真值 M12：把 `[UnaryMinus, VarX, Pow, Const(2)]` 这份**中缀** token 喂 `0x4f5450`
        // ⇒ `[UnaryMinus, Pow, VarX, Const(2)]`（即 `-(x^2)`：tag 5 比 `^` 松）。
        assert_eq!(token_tag(Token::UNARY_MINUS), 5);
        let input = vec![
            Token::UNARY_MINUS,
            Token::VAR_X,
            Token::POW,
            Token::CONST(2.0),
        ];
        assert_eq!(
            PolishNotationConverter::to_polish_notation(input),
            vec![
                Token::UNARY_MINUS,
                Token::POW,
                Token::VAR_X,
                Token::CONST(2.0)
            ]
        );
    }

    #[test]
    fn missing_right_operand_of_plus_becomes_const_zero() {
        // 真值 M13：[Const1, Add] → `+ 1 CONST0`（补洞在转换器里）
        assert_reorder(
            &["1", "+"],
            &[Token::ADD, Token::CONST(1.0), Token::CONST(0.0)],
        );
    }

    #[test]
    fn missing_left_operand_of_minus_becomes_const_zero() {
        // 真值 M14：[Add, Const1] → `+ CONST0 1`
        assert_reorder(
            &["+", "1"],
            &[Token::ADD, Token::CONST(0.0), Token::CONST(1.0)],
        );
    }

    #[test]
    fn only_plus_and_minus_fill_holes() {
        // 真值 M15：`*` 打头**不补** 0（输出 2 个 token：Mul, Const2）
        assert_reorder(&["*", "2"], &[Token::MULTIPLY, Token::CONST(2.0)]);
        // 正对照：同一个位置换成 `+` 就补（真值 M14 已给），这里只钉"不补"
        assert_eq!(to_prefix(&["*", "2"]).len(), 2, "真值 M15：只有 2 个 token");
    }

    #[test]
    fn precedence_table_is_the_binary_copy() {
        // Linux 0x1c4838 与 Windows RVA 0x14ce994。0x1c4888 仅有前 18 项。
        assert_eq!(
            PRECEDENCE,
            [2, 2, 2, 7, 7, 4, 6, 6, 4, 3, 3, 3, 3, 3, 3, 3, 3, 2, 1, 1]
        );
        // 数值越大 = 结合越松
        let precedence = |t| PRECEDENCE[token_tag(t) as usize];
        assert!(precedence(Token::ADD) > precedence(Token::MULTIPLY));
        assert!(precedence(Token::MULTIPLY) > precedence(Token::POW));
        assert!(precedence(Token::POW) > precedence(Token::SIN));
        assert!(precedence(Token::SIN) > precedence(Token::VAR_X));
    }

    #[test]
    fn masks_are_the_three_bt_constants() {
        assert_eq!(pnc::MASK_NOT_BINARY, 0x3fe27);
        assert_eq!(pnc::MASK_NOT_BINARY_OR_BRACKET, 0xffe27);
        assert_eq!(pnc::MASK_LEAF, 0xe0007);
        // 掩码 1：二元操作符不在里面
        for f in [
            Token::ADD,
            Token::SUBTRACT,
            Token::MULTIPLY,
            Token::DIVIDE,
            Token::POW,
        ] {
            assert_eq!(pnc::MASK_NOT_BINARY & (1u64 << token_tag(f)), 0, "{f:?}");
        }
        // 一元与原子在里面
        for f in [
            Token::VAR_X,
            Token::UNARY_MINUS,
            Token::SIN,
            Token::CONST(0.0),
        ] {
            assert_ne!(pnc::MASK_NOT_BINARY & (1u64 << token_tag(f)), 0, "{f:?}");
        }
        // 掩码 2 = 掩码 1 + 括号
        assert_ne!(
            pnc::MASK_NOT_BINARY_OR_BRACKET & (1u64 << token_tag(Token::LEFT_BRACKET)),
            0
        );
    }

    #[test]
    fn deep_nesting_still_reaches_atoms() {
        // 真值 M16（顺带）：`((x))` → `[VarX]`（真 reorder 输出 1 个 token）
        assert_reorder(&["(", "(", "x", ")", ")"], &[Token::VAR_X]);
        // sin(cos(tan(x))) → sin cos tan x
        assert_reorder(
            &["sin", "(", "cos", "(", "tan", "(", "x", ")", ")", ")"],
            &[Token::SIN, Token::COS, Token::TAN, Token::VAR_X],
        );
    }
}

// ===========================================================================
// §33.4 mode_manager
// ===========================================================================
mod mode_manager_tests {
    use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
    use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
    use gw2_rebuild::graphwar_mode_manager::*;
    use std::cell::RefCell;
    use std::rc::{Rc, Weak};

    fn room_modes(
        axis_mode: AxisMode,
        function_mode: FunctionMode,
        time_mode: TimeMode,
    ) -> Rc<RefCell<GraphwarModeManager>> {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let manager = GraphwarModeManager::new(&mut handler, queue, Weak::new());
        {
            let mut modes = manager.borrow_mut();
            modes.axis_mode = axis_mode;
            modes.function_mode = function_mode;
            modes.time_mode = time_mode;
            assert!(modes.event_queue.borrow().is_empty());
        }
        manager
    }

    #[test]
    fn discriminants_are_the_wire_values() {
        assert_eq!(AxisMode::NoAxis as u8, 0);
        assert_eq!(AxisMode::OnlyMain as u8, 1);
        assert_eq!(AxisMode::EveryFive as u8, 2);
        assert_eq!(AxisMode::EveryUnit as u8, 3);
        assert_eq!(FunctionMode::NormalFunction as u8, 0);
        assert_eq!(FunctionMode::DiffEqFunction as u8, 1);
        assert_eq!(TimeMode::Timer30s as u8, 0);
        assert_eq!(TimeMode::TimerInf as u8, 5);
    }

    #[test]
    fn time_mode_seconds_and_icons() {
        assert_eq!(TimeMode::Timer30s.seconds(), Some(30));
        assert_eq!(TimeMode::Timer5m.seconds(), Some(300));
        assert_eq!(TimeMode::TimerInf.seconds(), None);
        assert_eq!(TimeMode::TimerInf.icon(), "res://turn_inf.svg");
        assert_eq!(TimeMode::Timer1m.icon(), "res://turn_1m.svg");
    }

    #[test]
    fn setters_update_then_publish() {
        use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
        let manager = room_modes(AxisMode::NoAxis, FunctionMode::NormalFunction, TimeMode::Timer30s);
        let mut m = manager.borrow_mut();
        m.set_axis_mode(AxisMode::EveryUnit);
        m.set_function_mode(FunctionMode::DiffEqFunction);
        m.set_time_mode(TimeMode::Timer3m);
        assert_eq!(m.axis_mode, AxisMode::EveryUnit);
        assert_eq!(m.function_mode, FunctionMode::DiffEqFunction);
        assert_eq!(m.time_mode, TimeMode::Timer3m);
        assert_eq!(
            std::iter::from_fn(|| m.event_queue.borrow_mut().get_event()).collect::<Vec<_>>(),
            [
                GraphwarEvent::AxisModeInfo(ge::AxisModeInfoEvent {
                    axis_mode: m.axis_mode
                }),
                GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent {
                    function_mode: m.function_mode
                }),
                GraphwarEvent::TimeModeInfo(ge::TimeModeInfoEvent {
                    time_mode: m.time_mode
                }),
            ]
        );
    }

    #[test]
    fn send_all_info_events_is_three_and_in_order() {
        use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
        let manager = room_modes(
            AxisMode::OnlyMain,
            FunctionMode::NormalFunction,
            TimeMode::Timer2m,
        );
        let mut m = manager.borrow_mut();
        m.send_all_info_events();
        assert_eq!(
            std::iter::from_fn(|| m.event_queue.borrow_mut().get_event()).collect::<Vec<_>>(),
            [
                GraphwarEvent::AxisModeInfo(ge::AxisModeInfoEvent {
                    axis_mode: AxisMode::OnlyMain
                }),
                GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent {
                    function_mode: FunctionMode::NormalFunction
                }),
                GraphwarEvent::TimeModeInfo(ge::TimeModeInfoEvent {
                    time_mode: TimeMode::Timer2m
                }),
            ]
        );
    }
}

// ===========================================================================
// §33.3 event_queue
// ===========================================================================
/// 完整事件入队后检查判别值的 FIFO 顺序。Linux `add_event`（0x3d3530）及 `send_buffer`（0x3d3410）
/// 的完整载荷与暂存语义由 `tools/function_manager_oracle.py` 独立复核。
mod event_queue_tests {
    use gw2_rebuild::graphwar_event::{Event, GraphwarEvent, TickEvent, TickRequestEvent};
    use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;

    #[test]
    fn add_then_drain_is_fifo() {
        let mut q = GraphwarEventQueue::new();
        assert!(q.is_empty());
        q.add_event(GraphwarEvent::Tick(TickEvent { current_tick: 1 }));
        q.add_event(GraphwarEvent::TickRequest(TickRequestEvent {}));
        assert_eq!(q.len(), 2);
        let batch: Vec<_> = std::iter::from_fn(|| q.get_event()).map(|event| event.event()).collect();
        assert_eq!(batch, vec![Event::TickEvent, Event::TickRequest]);
        assert!(q.is_empty());
    }

    #[test]
    fn send_buffer_on_empty_queue_is_a_noop() {
        let mut q = GraphwarEventQueue::new();
        q.send_buffer();
        assert!(q.get_event().is_none());
    }
}

// ===========================================================================
// §33.2 crash_reporter + backtracer
// ===========================================================================
mod crash_tests {
    use gw2_rebuild::backtracer::{panic_log_line, version_line};
    use gw2_rebuild::graphwar_crash_reporter as cr;

    // ===================================================================
    // T73 真值表：`fixtures/test_expectation_truth4.tsv` 的 `R/*` 段
    // （生成器 `tools/gen_test_expectations4.py`，`--check` 可复算）
    // ===================================================================
    const TRUTH4: &str = include_str!("../fixtures/test_expectation_truth4.tsv");

    fn truth4(section: &str, key: &str) -> &'static str {
        for line in TRUTH4.lines() {
            let mut it = line.split('\t');
            if it.next() == Some(section) && it.next() == Some(key) {
                return it.next().unwrap_or("");
            }
        }
        panic!("truth4 里没有 {section}/{key}")
    }

    /// 从 AArch64 `MOVZ Wd, #imm16, LSL #hw<<4` 的 32 位字里解出立即数。
    ///
    /// 编码（ARM ARM C6.2.196）：`sf(1)=0 | opc(2)=10 | 100101(6) | hw(2) | imm16(16) | Rd(5)`。
    fn decode_movz(word: u32) -> Option<u64> {
        // MOVZ 32-bit：bit31..23 = 0b0_10_100101 ⇒ 与 0x7F80_0000 掩码后等于 0x5280_0000
        if word & 0x7F80_0000 != 0x5280_0000 {
            return None;
        }
        let hw = (word >> 21) & 0b11;
        let imm16 = ((word >> 5) & 0xFFFF) as u64;
        Some(imm16 << (hw * 16))
    }

    /// `CRASH_REPORT_PORT` 的真值来自**真二进制指令**，不是我方常量。
    ///
    /// ## 真值来源（T73 / 计划 D01，`逐位`）
    ///
    /// arm64 **Android 2.0.60**（未 strip，`.symtab` 有真名；sha256
    /// `8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df`）里
    /// `GraphwarCrashReporter::resolve_default_address`（ELF vaddr **`0x4ca8b4`**，980 字节）
    /// 有两条把端口materialize 的 `mov w8/w10,#imm`：
    /// * `0x4cab30: 5294fb88`
    /// * `0x4cab64: 5294fb8a`
    ///
    /// 本测试把这两个 32 位字**解码**成 MOVZ 立即数，再与 `CRASH_REPORT_PORT` 比 ——
    /// 常量抄错一位（42972 → 42973/49272…）这里立刻红。
    ///
    /// 复跑（取指）：`llvm-objdump -d --start-address=0x4ca8b4 --stop-address=0x4cac8c <arm64 .so>`
    /// 复跑（真值表）：`.reference/venv/bin/python tools/gen_test_expectations4.py --check`
    #[test]
    fn port_is_42972() {
        assert_eq!(cr::CRASH_REPORT_PORT, 42972);
        // 二进制身份：整份 arm64 .so 的 sha256（换构建 ⇒ 立刻发现）
        assert_eq!(
            truth4("R", "binary_sha256"),
            "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
        );
        assert_eq!(
            truth4("R", "port_function"),
            "GraphwarCrashReporter::resolve_default_address"
        );
        assert_eq!(truth4("R", "port_function_addr"), "0x4ca8b4");
        assert_eq!(truth4("R", "port_function_len"), "980");
        let func_addr = u64::from_str_radix(
            truth4("R", "port_function_addr").trim_start_matches("0x"),
            16,
        )
        .unwrap();
        let func_len: u64 = truth4("R", "port_function_len").parse().unwrap();

        let words = truth4("R", "port_words");
        let mut decoded = Vec::new();
        for part in words.split(',') {
            let (addr, word) = part.split_once(':').expect("addr:word");
            let addr = u64::from_str_radix(addr.trim_start_matches("0x"), 16).unwrap();
            let word = u32::from_str_radix(word.trim_start_matches("0x"), 16).unwrap();
            assert!(
                (func_addr..func_addr + func_len).contains(&addr),
                "0x{addr:x} 应落在 resolve_default_address 内"
            );
            let value = decode_movz(word).unwrap_or_else(|| panic!("0x{word:08x} 不是 MOVZ"));
            decoded.push(value);
        }
        assert_eq!(decoded.len(), 2, "函数体里应有两条端口立即数");
        assert_eq!(truth4("R", "port_value"), "42972");
        for (i, v) in decoded.iter().enumerate() {
            assert_eq!(
                *v,
                cr::CRASH_REPORT_PORT as u64,
                "第 {} 条 MOVZ 解出的端口 {v} 与我方常量不一致",
                i + 1
            );
        }
        assert_eq!(
            cr::CRASH_REPORT_PORT as u64,
            0xa7dc,
            "端口位型（mov w8,#0xa7dc）"
        );
    }

    // 旧的环境变量优先级和补全裸 IP 假设已由原版执行否定。
    // 目录、显式地址、发送与清空路径见 tests/crash_report_truth.rs。
    #[test]
    fn messages_are_the_ones_in_rodata() {
        assert!(cr::MESSAGES
            .contains(&"Crash report pending but no crash report server address is available."));
        assert!(cr::MESSAGES.contains(&"Crash report sent to "));
        assert_eq!(cr::CRASH_LOG_PATH, "user://crash_log.txt");
        assert_eq!(cr::TIMESTAMP_FORMAT, "%Y-%m-%d %H:%M:%S");
    }

    #[test]
    fn hook_renders_header_and_message_separately() {
        assert_eq!(
            version_line("2.0.60", None),
            "Graphwar version: 2.0.60 (unknown)\n"
        );
        assert_eq!(
            panic_log_line("TS", None, "panicked at src/x.rs:1:1:\nboom"),
            "[TS] PANIC in thread '<unnamed>': panicked at src/x.rs:1:1:\nboom\n"
        );
    }
}

// ===========================================================================
// §33.5 logger / §33.6 draw_util
// ===========================================================================
mod logger_draw_tests {
    use gw2_rebuild::graphwar_draw_util::{GraphwarDrawUtil, TeamOverview};
    use gw2_rebuild::graphwar_logger::GraphwarLogger;

    #[test]
    fn no_request_leaves_the_entire_log_available() {
        let mut logger = GraphwarLogger::new(0);
        assert!(logger.lines().is_empty());
        logger.log("a".into());
        logger.log("b".into());
        logger.process();
        assert_eq!(logger.lines(), ["a", "b"]);
    }

    #[test]
    fn absent_client_returns_four_zero_bytes() {
        let ov = GraphwarDrawUtil::get_team_overview(None);
        assert_eq!(std::mem::size_of::<TeamOverview>(), 4);
        assert_eq!(ov, TeamOverview::default());
        assert_eq!(ov.packed(), 0);
    }
}

// ===========================================================================
// §33.7 player_config / §33.8 campaign_control / §33.9 game_info
// ===========================================================================
mod config_campaign_tests {
    use super::graphwar_campaign_control::{
        get_level_as_int, CampaignProgress, CAMPAIGN_LEVEL_COUNT,
    };
    use gw2_rebuild::graphwar_event::{Event, GameInfoEvent, GraphwarEvent};
    #[cfg(not(feature = "player-build"))]
    use gw2_rebuild::_scaffold::events::{GAME_INFO_FIELDS, GAME_INFO_FIELD_COUNT};

    // PlayerConfig 状态/保存验收已迁到 tests/player_config_truth.rs，
    // 真值由原版机器码产生；不再断言旧的解锁集合与自建文本协议。

    #[test]
    fn campaign_level_number_is_scraped_from_text() {
        assert_eq!(get_level_as_int("level_7"), Some(7));
        assert_eq!(get_level_as_int("12"), Some(12));
        assert_eq!(get_level_as_int("no digits here"), None);
        assert_eq!(CAMPAIGN_LEVEL_COUNT, 21);
    }

    #[test]
    fn campaign_visibility_follows_progress() {
        let p = CampaignProgress {
            unlocked_through: 4,
        };
        assert!(p.is_level_visible(1));
        assert!(p.is_level_visible(5)); // 下一关也放出来
        assert!(!p.is_level_visible(6));
        assert!(!p.is_level_visible(0));
        assert!(!p.is_level_visible(22));
    }

    #[test]
    fn game_info_has_nine_fields_and_the_lan_tag() {
        #[cfg(not(feature = "player-build"))]
        {
            assert_eq!(GAME_INFO_FIELD_COUNT, 9);
            assert_eq!(GAME_INFO_FIELDS.len(), 9);
            assert_eq!(GAME_INFO_FIELDS[0], "room_name");
        }
        let game_info = gw2_rebuild::graphwar_game_info::GameInfo {
            room_name: String::new(),
            game_state: gw2_rebuild::graphwar_game_state_manager::GraphwarGameState::Disconnected,
            current_player_count: 0,
            address: (std::net::Ipv6Addr::UNSPECIFIED, 0).into(),
            axis_mode: gw2_rebuild::graphwar_mode_manager::AxisMode::EveryUnit,
            function_mode: gw2_rebuild::graphwar_mode_manager::FunctionMode::NormalFunction,
            turn_mode: gw2_rebuild::graphwar_turn_manager::TurnMode::SequentialTurns,
            time_mode: gw2_rebuild::graphwar_mode_manager::TimeMode::Timer1m,
            locked: false,
        };
        let encoded = serde_json::to_value(&game_info).unwrap();
        let fields = encoded.as_object().unwrap();
        assert_eq!(fields.len(), 9);
        assert!(fields.contains_key("room_name"));
        let event = GraphwarEvent::GameInfo(GameInfoEvent { game_info });
        assert_eq!(event.event(), Event::GameInfo);
        assert_eq!(event.event() as u16, 62);
        assert_eq!(event.event().wire_tag(), 62);
    }
}

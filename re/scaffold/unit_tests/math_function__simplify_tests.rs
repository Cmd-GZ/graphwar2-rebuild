    use super::*;
    use crate::_scaffold::token::Function::{self, *};
    use crate::_scaffold::token::{eval, parse};

    // Both tables share their inputs. H14 exercises argument reduction for sin(1e300).
    // Linux 0x4ebbe0 and Windows x64 RVA 0x2ce80 return different constant bits.
    #[cfg(all(target_os = "windows", target_arch = "x86_64"))]
    const TRUTH: &str = include_str!("../../fixtures/windows_simplify_truth.tsv");
    #[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
    const TRUTH: &str = include_str!("../../fixtures/simplify_truth.tsv");

    fn tag_of(v: u64) -> Function {
        use Function::*;
        match v {
            0 => VarX,
            1 => VarY,
            2 => VarDy,
            3 => Add,
            4 => Sub,
            5 => UnaryMinus,
            6 => Mul,
            7 => Divide,
            8 => Pow,
            9 => Sqrt,
            10 => Log,
            11 => Ln,
            12 => Exp,
            13 => Abs,
            14 => Sin,
            15 => Cos,
            16 => Tan,
            17 => Const,
            18 => LeftBracket,
            19 => RightBracket,
            other => panic!("未知 tag {other}"),
        }
    }

    /// `3:0x4008000000000000,17:0x…` → `Vec<Token>`
    fn parse_tokens(s: &str) -> Vec<Token> {
        if s.is_empty() {
            return Vec::new();
        }
        s.split(',')
            .map(|item| {
                let (t, b) = item.split_once(':').expect("token 编码 tag:bits");
                Token::from_parts(
                    tag_of(t.parse().unwrap()),
                    f64::from_bits(u64::from_str_radix(&b[2..], 16).unwrap()),
                )
            })
            .collect()
    }

    fn rows() -> Vec<Vec<&'static str>> {
        TRUTH
            .lines()
            .filter(|l| !l.starts_with('#') && !l.trim().is_empty())
            .map(|l| l.split('\t').collect())
            .collect()
    }

    /// **主判据**：104 条输入集，token 流 + 常量位型 + 消费计数逐位相同。
    #[test]
    fn simplify_recursive_matches_the_platform_fixture_bit_for_bit() {
        let mut n = 0usize;
        let mut folded = 0usize;
        for f in rows() {
            assert_eq!(f.len(), 9, "夹具列数不对: {f:?}");
            let id = f[0];
            let idx_in: usize = f[3].parse().unwrap();
            let toks = parse_tokens(f[4]);
            let want_idx: usize = f[5].parse().unwrap();
            let want = parse_tokens(f[6]);

            let mut i = idx_in;
            let got = MathFunction::simplify_recursive(&toks, &mut i);

            assert_eq!(i, want_idx, "{id}: 消费计数 i 与真二进制不同");
            assert_eq!(
                got.len(),
                want.len(),
                "{id}: token 数不同（我方 {got:?} / 二进制 {want:?}）"
            );
            for (k, (g, w)) in got.iter().zip(want.iter()).enumerate() {
                assert_eq!(g.tag(), w.tag(), "{id}: 第 {k} 个 token 的 tag 不同");
                assert_eq!(
                    g.value().to_bits(),
                    w.value().to_bits(),
                    "{id}: 第 {k} 个 token 的 value 位型不同（我方 {:?} / 二进制 0x{:016x}）",
                    g.value(),
                    w.value().to_bits()
                );
            }
            if got.len() == 1 && got[0].tag() == Const && want.len() == 1 {
                folded += 1;
            }
            n += 1;
        }
        assert_eq!(n, 104, "夹具行数（预注册 §2 的 A–K 家族合计 104 条）");
        assert!(folded >= 40, "真的发生了折叠的行数（实测 {folded}）");
    }

    /// **反面对照（判据非空）**：把 B03 的 `CONST(3)` 改 1 ulp，我方输出必须**不再**等于真值。
    ///
    /// 证明上面那条测试不是在"两边都读同一份夹具"里自证：它真的对输入敏感。
    #[test]
    fn the_truth_table_is_input_sensitive() {
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![Token::op(Mul), Token::constant(2.0), Token::constant(3.0)],
            &mut i,
        );
        assert_eq!(got.len(), 1);
        assert_eq!(got[0].value().to_bits(), 6.0f64.to_bits(), "真值 MUL(2,3) = 6.0");

        let one_ulp_up = f64::from_bits(3.0f64.to_bits() + 1);
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![
                Token::op(Mul),
                Token::constant(2.0),
                Token::constant(one_ulp_up),
            ],
            &mut i,
        );
        assert_eq!(got.len(), 1);
        assert_ne!(
            got[0].value().to_bits(),
            6.0f64.to_bits(),
            "输入改 1 ulp 后仍与真值相同 ⇒ 判据是空的"
        );
        assert_eq!(
            got[0].value().to_bits(),
            (2.0f64 * one_ulp_up).to_bits(),
            "扰动后必须等于 mulsd 的结果"
        );
    }

    /// 两个集合的**位掩码立即数**与机器码逐位相同（`0x4ebc45` / `0x4ebc50`）。
    #[test]
    fn operator_sets_are_the_two_immediates_from_the_machine_code() {
        let all = Function::ALL;
        let mut unary = 0u32;
        let mut leaf = 0u32;
        for t in all {
            if is_unary_tag(Token::op(t)) {
                unary |= 1 << (t as u32);
            }
            if is_leaf_tag(Token::op(t)) {
                leaf |= 1 << (t as u32);
            }
            assert!(
                !(is_unary_tag(Token::op(t)) && is_leaf_tag(Token::op(t))),
                "两个集合不许相交（机器码是两支互斥的 bt）"
            );
        }
        assert_eq!(unary, 0x1fe20, "`0x4ebc45 mov eax,0x1fe20`");
        assert_eq!(leaf, 0xe0007, "`0x4ebc50 mov eax,0xe0007`");
        // 剩下的必须是 5 个二元算子（没有第 20 种可能）
        let binary: Vec<Function> = all
            .iter()
            .copied()
            .filter(|t| !is_unary_tag(Token::op(*t)) && !is_leaf_tag(Token::op(*t)))
            .collect();
        assert_eq!(binary, vec![Add, Sub, Mul, Divide, Pow]);
    }

    /// `evaluate_token`（`0x4eb920`）的 18 个臂：只钉**能逐位钉住**的那几条，
    /// 其余（libm 臂）由主测试的 `.tsv` 覆盖。
    #[test]
    fn evaluate_token_arms_match_the_rodata_jump_table() {
        let bin = |t: Function, a: f64, b: f64| {
            MathFunction::evaluate_token(&Token::op(t), 0.0, 0.0, 0.0, a, b)
        };
        assert_eq!(bin(Add, 2.0, 3.0), 5.0);
        assert_eq!(bin(Sub, 2.0, 3.0), -1.0);
        assert_eq!(bin(Mul, 2.0, 3.0), 6.0);
        assert_eq!(bin(Divide, 6.0, 3.0), 2.0);
        assert_eq!(bin(Pow, 2.0, 10.0), 1024.0);
        assert_eq!(bin(UnaryMinus, 3.0, 0.0), -3.0);
        assert_eq!(bin(Abs, -3.5, 0.0), 3.5);
        assert_eq!(bin(Sqrt, 4.0, 0.0), 2.0);
        // `Const` 臂读**该 token 自己的** value（`0x4eb96f movsd xmm0,[rdi+8]`）
        assert_eq!(MathFunction::evaluate_token(&Token::constant(7.5), 0.0, 0.0, 0.0, 1.0, 2.0), 7.5);
        // `VAR_*` 臂返回 0.0（`0x4eb939 xorps xmm0,xmm0`）
        for t in [VarX, VarY, VarDy] {
            assert_eq!(bin(t, 1.0, 2.0), 0.0);
        }
        // `Div` 是裸 `divsd`：`0/0` 给**负 NaN**、`1/0` 给 `+inf`
        assert_eq!(bin(Divide, 0.0, 0.0).to_bits(), 0xfff8_0000_0000_0000);
        assert_eq!(bin(Divide, 1.0, 0.0), f64::INFINITY);
        // `Pow` 走 libm `pow`：`(-0.0)^-1 = -inf`（python `**` 会给 +inf ⇒ 预注册 §1.4）
        assert_eq!(bin(Pow, -0.0, -1.0), f64::NEG_INFINITY);
    }

    /// **生态结论（代码侧的一半）**：解析器不折、求值器不折，折叠只是**另一个函数**。
    ///
    /// 真二进制的调用图（`addr_probe.py callers 0x4ebbe0` = 7 条 `call rel32`，全在函数进化器
    /// `0x51b440` / `0x51d080` 与本函数自身里）⇒ 玩家输入的 `2*3+1` 在解析后**仍是 5 个 token**。
    /// 这条测试钉住的是：我方 `parse` 的产物**不是**折叠后的产物，
    /// 而 `eval` 直接吃解析产物、结果与折叠后求值相同（折叠不改数值）。
    #[test]
    fn parser_and_evaluator_do_not_fold_but_agree_in_value() {
        let toks = parse("2*3+1");
        assert_eq!(
            toks.iter().map(|t| t.tag() as u64).collect::<Vec<_>>(),
            vec![Add as u64, Mul as u64, Const as u64, Const as u64, Const as u64],
            "解析器不折叠（docs/06-verification.md (6-125.4a) 的值级读数：真解析器给 5 个 token）"
        );
        let mut i = 0;
        let folded = MathFunction::simplify_recursive(&toks, &mut i);
        assert_eq!(folded.len(), 1, "折叠才是把 5 个 token 压成 1 个");
        assert_eq!(folded[0].tag(), Const);
        assert_eq!(folded[0].value().to_bits(), 7.0f64.to_bits());
        // 折叠不改数值 ⇒ 两条路径的值必须逐位相同（这也是"它不该进玩家求值路径"的
        // 语义依据：接不接它，玩家看到的值都一样，接了只会把 AI 专用的中间结构写进
        // 玩家的函数文本）
        assert_eq!(
            eval(&toks, 0.0, 0.0, 0.0).to_bits(),
            eval(&folded, 0.0, 0.0, 0.0).to_bits()
        );
        assert_eq!(i, 5, "消费计数 = 5（1 个 + 挖掉 3 个 token 的子式 + 1）");
    }

    /// 三条"十进制反推会错"的活例子（`docs/06-verification.md` (6-156.3) 的教训）。
    #[test]
    fn decimal_arithmetic_would_get_these_wrong() {
        // exp(ln 7) 差 **1 ulp**：真值 6.999999999999999，不是 7.0
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![Token::op(Exp), Token::op(Ln), Token::constant(7.0)],
            &mut i,
        );
        assert_eq!(got.len(), 1);
        assert_eq!(got[0].value().to_bits(), 0x401b_ffff_ffff_ffff);
        assert_ne!(got[0].value().to_bits(), 7.0f64.to_bits());
        // (1+1)^(2*2) = 16，不是 2^2
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![
                Token::op(Pow),
                Token::op(Add),
                Token::constant(1.0),
                Token::constant(1.0),
                Token::op(Mul),
                Token::constant(2.0),
                Token::constant(2.0),
            ],
            &mut i,
        );
        assert_eq!(got.len(), 1);
        assert_eq!(got[0].value().to_bits(), 16.0f64.to_bits());
        // sqrt(-1) 是 `sqrtsd` 给的**负** NaN
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![Token::op(Sqrt), Token::constant(-1.0)],
            &mut i,
        );
        assert_eq!(got[0].value().to_bits(), 0xfff8_0000_0000_0000);
    }

    /// 部分折叠：外层不可折时，**子式已经被折过了**（`E07` 直证；`I04` 是空右操作数）。
    #[test]
    fn partial_fold_keeps_the_simplified_subtree() {
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![
                Token::op(Add),
                Token::op(VarX),
                Token::op(Mul),
                Token::constant(2.0),
                Token::constant(3.0),
            ],
            &mut i,
        );
        assert_eq!(i, 5);
        assert_eq!(got.iter().map(|t| t.tag()).collect::<Vec<_>>(), vec![Add, VarX, Const]);
        assert_eq!(got[2].value().to_bits(), 6.0f64.to_bits(), "右子式必须已折成 CONST(6)");

        // I04：`[ADD, [ADD,1,2]]` ⇒ 左子式折成 C(3)、右子式是空流 ⇒ 外层不折
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![
                Token::op(Add),
                Token::op(Add),
                Token::constant(1.0),
                Token::constant(2.0),
            ],
            &mut i,
        );
        assert_eq!(i, 4);
        assert_eq!(got.iter().map(|t| t.tag()).collect::<Vec<_>>(), vec![Add, Const]);
        assert_eq!(got[1].value().to_bits(), 3.0f64.to_bits());
    }

    //! T108：`FunctionRandomizer::adjust_tokens`（linux `0x4ee0e0` / arm64 `0x447390`）。
    //!
    //! 期望值来源 = **反汇编读出的常量/分支**，不是"我方输出"：
    //!  * 权重表 `.rodata 0x1c47d0`（20 × int32）⇒ `1 + Σ arity` 决定补几个
    //!  * `rand % 50` 的两个阈值：`0x4ee254 cmp 0x19`（25）、`0x4ee2c0 cmp 0x2a`（42）
    //!  * 常量系数 `.rodata 0x19f758` = `10.2`；常量 token 的 tag = `0x11`（17 = `Const`）
    //!  * 非终态 tag：`cmovb` 那一臂给 0（`VarX`），否则给 `flag`（0/1 = `VarX`/`VarY`）
    //!
    //! 下面用注入分支样本检查边界。原版随机流另由工具对拍。
    use super::*;
    use crate::_scaffold::token::Function::{self, *};
    use crate::_scaffold::evolution_trials::Draws;
    use crate::_scaffold::token::parse;

    fn arity_sum(tokens: &[Token]) -> i32 {
        tokens.iter().map(|t| TOKEN_ARITY[t.tag() as usize]).sum()
    }

    #[test]
    fn arity_table_is_the_rodata_array() {
        // `.rodata 0x1c47d0` 80 字节 = 20 个 int32，本轮实读
        assert_eq!(TOKEN_ARITY.len(), 20);
        assert_eq!(&TOKEN_ARITY[..3], &[-1, -1, -1]); // VarX/VarY/VarDy
        assert_eq!(&TOKEN_ARITY[3..9], &[1, 1, 0, 1, 1, 1]); // Add..Pow（UnaryMinus=0）
        assert_eq!(&TOKEN_ARITY[17..], &[-1, -1, -1]); // Const / L / R 括号
        assert_eq!(ADJUST_CONST_RANGE.to_bits(), 0x4024_6666_6666_6666); // 10.2
        // 完整前缀表达式 Σ = -1 ⇒ 一个都不补
        for text in ["x", "x+1", "sin(x)", "(x*2)-1", "0.00"] {
            let toks = parse(text);
            assert_eq!(arity_sum(&toks), -1, "{text} 的 Σ 应是 -1");
        }
        // 缺操作数：单个二元算子 ⇒ Σ = +1 ⇒ 补 2 个
        assert_eq!(arity_sum(&[Token::op(Function::Add)]), 1);
    }

    #[test]
    fn adjust_tokens_fills_missing_operands_with_injected_rng() {
        let mut rng = Draws::new(&[24, 30], &[], &[25.5]);
        let out = FunctionRandomizer::default().adjust_tokens(vec![Token::op(Add)], &mut rng);
        assert_eq!(out, [Token::op(Add), Token::constant(25.5), Token::op(VarX)]);
        assert_eq!(rng.requested, [(0., 10.2)]);
    }

    #[test]
    fn adjust_tokens_third_branch_uses_the_flag() {
        for (diff_eq, tag) in [(false, VarX), (true, VarY)] {
            let mut rng = Draws::new(&[42, 49], &[], &[]);
            let out = FunctionRandomizer { diff_eq }.adjust_tokens(vec![Token::op(Add)], &mut rng);
            assert_eq!(out, [Token::op(Add), Token::op(tag), Token::op(tag)]);
        }
    }

    #[test]
    fn adjust_tokens_stops_at_the_first_complete_expression() {
        let mut tokens = parse("sin(x)+1");
        let randomizer = FunctionRandomizer { diff_eq: true };
        let mut rng = Draws::default();
        assert_eq!(randomizer.adjust_tokens(tokens.clone(), &mut rng), tokens);
        tokens.extend([Token::op(Add), Token::constant(2.)]);
        assert_eq!(randomizer.adjust_tokens(tokens, &mut rng), parse("sin(x)+1"));
    }

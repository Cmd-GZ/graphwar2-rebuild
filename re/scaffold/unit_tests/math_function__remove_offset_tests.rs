    use super::*;
    use crate::_scaffold::token::Function;

    /// 快捷构造：`c(3.0)` = `CONST 3`。
    fn c(v: f64) -> Token {
        Token::constant(v)
    }

    /// 真值的**来源**：`docs/06-verification.md` (6-125.4b) 用 unicorn 直调 `0x4eb830` 得到的输入输出表
    /// （T79，逐位）；下面每条都逐行对应那张表，**不是**我跑我方实现抄回来的输出。
    fn run(tokens: Vec<Token>) -> Vec<Token> {
        let mut f = MathFunction::from_tokens(tokens);
        f.remove_offset();
        f.into_tokens()
    }

    fn tags(tokens: &[Token]) -> Vec<u64> {
        tokens.iter().map(|t| t.tag() as u64).collect()
    }

    /// 表 1–2：最外层 `± CONST` 被剥掉（`4eb868` 的 {3,4} 两支都走同一条路）。
    #[test]
    fn strips_outer_add_or_sub_const() {
        let x = Token::op(Function::VarX);
        assert_eq!(
            run(vec![Token::op(Function::Add), x, c(3.0)]),
            vec![x],
            "真函数：[ADD,VAR_X,C(3)] -> [VAR_X]"
        );
        assert_eq!(
            run(vec![Token::op(Function::Sub), x, c(3.0)]),
            vec![x],
            "真函数：[SUB,VAR_X,C(3)] -> [VAR_X]"
        );
    }

    /// 表 3：**连剥两层**（`4eb8e7 jne` 回跳那一轮）。
    #[test]
    fn strips_repeatedly() {
        let v = run(vec![
            Token::op(Function::Sub),
            Token::op(Function::Add),
            Token::op(Function::VarX),
            c(3.0),
            c(1.0),
        ]);
        assert_eq!(tags(&v), vec![0], "真函数：[SUB,ADD,VAR_X,C(3),C(1)] -> [VAR_X]");
    }

    /// 表 4：中间的表达式**整棵**保留（一元 `sin` 那个子树不动）。
    #[test]
    fn keeps_middle_expression_intact() {
        let v = run(vec![
            Token::op(Function::Add),
            Token::op(Function::Sin),
            Token::op(Function::VarX),
            c(3.0),
        ]);
        assert_eq!(
            tags(&v),
            vec![Function::Sin as u64, Function::VarX as u64],
            "真函数：[ADD,SIN,VAR_X,C(3)] -> [SIN,VAR_X]"
        );
    }

    /// 表 5：中间是**一个常量**也算"完整表达式"（`n == len-1` 成立）。
    #[test]
    fn keeps_middle_constant() {
        let v = run(vec![Token::op(Function::Add), c(8.0), c(3.0)]);
        assert_eq!(tags(&v), vec![Function::Const as u64]);
        assert_eq!(v[0].value(), 8.0, "留下的必须是**中间**那个 8，不是末位的 3");
    }

    /// 表 6–8：四条"剥不动"的路（首 token 不是 ±、或 n != len-1）。
    #[test]
    fn leaves_non_matching_sequences_alone() {
        let x = Token::op(Function::VarX);
        let y = Token::op(Function::VarY);
        for (input, why) in [
            (
                vec![Token::op(Function::Mul), x, c(3.0)],
                "[MUL,…]：4eb868 的 tag 只认 3/4",
            ),
            (vec![Token::op(Function::Add), x], "[ADD,VAR_X]：n(1) != len-1(1)? 相等但末 token 非 CONST"),
            (
                vec![Token::op(Function::Add), x, y, c(3.0)],
                "[ADD,VAR_X,VAR_Y,C]：n=2 != len-1=3",
            ),
            (
                vec![Token::op(Function::Add), x, c(3.0), c(4.0)],
                "[ADD,VAR_X,C(3),C(4)]：中间不是**一个**表达式（n=2 != 3）",
            ),
            (
                vec![Token::op(Function::Add), c(1.0), Token::op(Function::Add), x, c(2.0)],
                "[ADD,C(1),ADD,VAR_X,C(2)]：n=2 != len-1=4",
            ),
            (
                vec![Token::op(Function::Add), x, c(3.0), Token::op(Function::Add)],
                "[ADD,VAR_X,C(3),ADD]：4eb899 要求末 token 是 0x11=CONST",
            ),
        ] {
            let before = input.clone();
            assert_eq!(run(input), before, "{why}");
        }
    }

    /// 表 10 / 12：中间是**复合表达式**时的两层剥离。
    #[test]
    fn strips_two_layers_through_composite_middle() {
        let x = Token::op(Function::VarX);
        let v = run(vec![
            Token::op(Function::Add),
            Token::op(Function::Add),
            x,
            c(1.0),
            c(2.0),
        ]);
        assert_eq!(tags(&v), vec![0], "真函数：[ADD,ADD,VAR_X,C(1),C(2)] -> [VAR_X]");

        let add = Token::op(Function::Add);
        let sub = Token::op(Function::Sub);
        let v = run(vec![sub, sub, sub, x, c(1.0), c(2.0), c(3.0)]);
        assert_eq!(tags(&v), vec![0], "真函数：[SUB×3,VAR_X,C1,C2,C3] -> [VAR_X]");
        assert_eq!(add.tag(), Function::Add);
    }

    /// 空表：`4eb83f test rbx,rbx ; je` ⇒ 立刻返回。
    #[test]
    fn empty_is_noop() {
        assert!(run(Vec::new()).is_empty());
    }

    /// 端到端：`x+3` 剥成 `x`（`parse` 给的 token 流形状见 `parser_tests::balanced_texts_are_unaffected`）。
    #[test]
    fn parse_then_remove_offset() {
        let mut f = MathFunction::from_text("x+3");
        assert_eq!(tags(f.tokens()), vec![3, 0, 17]);
        f.remove_offset();
        assert_eq!(tags(f.tokens()), vec![0]);
        assert_eq!(f.eval(2.0, 0.0, 0.0), 2.0, "剥偏移不改变函数值（x+3 的偏移是 +3）");
    }

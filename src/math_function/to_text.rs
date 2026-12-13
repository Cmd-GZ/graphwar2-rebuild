//! 原版 `MathFunction::to_string_recursive`，Linux 0x4ec160..0x4ed66e，Android 0x445a38。
//! 两个平台都向首个地址参数写入一个新 String。Ghidra 切出的 0x4eccb3
//! 包含 src/math_function.rs:285:28 的错误分支。见 docs/06 §40。

use super::MathFunction;
use crate::function_token::FunctionToken::*;

/// 0x4ec9c9 的浮点参数，0x19f3e0 的精度。常数按固定两位小数打印。
pub const CONST_DECIMALS: usize = 2;

pub fn const_text(value: f64) -> String {
    format!("{value:.CONST_DECIMALS$}")
}

impl MathFunction {
    /// Windows RVA 0x2f550。原版固有方法直接返回递归生成的 String。
    #[allow(clippy::inherent_to_string)]
    pub fn to_string(&self) -> String {
        self.to_string_recursive(&mut 0)
    }

    /// 自 0x4ec174 取当前游标，0x4ec195 在分派前自增。
    /// 每次调用独立构造一个字符串，0x4ece5b 返回前已释放中间子串。
    /// 越过末尾时返回空串。括号在转换前缀时已消去，直接传入会走 0x4ece6d。
    pub fn to_string_recursive(&self, pos: &mut usize) -> String {
        let start = *pos;
        let out = if let Some(&token) = self.tokens.get(start) {
            *pos += 1;
            match token {
                VAR_X => "x".to_owned(),
                VAR_Y => "y".to_owned(),
                VAR_DY => "y'".to_owned(),
                CONST(value) => const_text(value),
                UNARY_MINUS => "-".to_owned() + &self.to_string_recursive(pos),
                LEFT_BRACKET | RIGHT_BRACKET => panic!("Invalid token {token:?}"),
                _ => {
                    // 例如 0x4ec407 的 "(" 与 0x4ec21b 的 "tan("。
                    let (prefix, operator) = match token {
                        ADD => ("(", Some('+')),
                        SUBTRACT => ("(", Some('-')),
                        MULTIPLY => ("(", Some('*')),
                        DIVIDE => ("(", Some('/')),
                        POW => ("(", Some('^')),
                        SQRT => ("sqrt(", None),
                        LOG => ("log(", None),
                        LN => ("ln(", None),
                        EXP => ("exp(", None),
                        ABS => ("abs(", None),
                        SIN => ("sin(", None),
                        COS => ("cos(", None),
                        TAN => ("tan(", None),
                        _ => unreachable!(),
                    };
                    let mut out = prefix.to_owned();
                    let left = self.to_string_recursive(pos);
                    out.push_str(&left);
                    if let Some(op) = operator {
                        // 0x4ec42c、0x4ec46a、0x4ec48b 分别求左、追加减号、求右。
                        out.push(op);
                        let right = self.to_string_recursive(pos);
                        out.push_str(&right);
                    }
                    out.push(')');
                    out
                }
            }
        } else {
            String::new()
        };
        #[cfg(test)]
        crate::_scaffold::token::truth::returned(start, *pos, &out);
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::math_function::{to_text, try_to_text};
    use crate::{Function, Function::*, Token};

    fn t(tag: Function) -> Token {
        Token::op(tag)
    }

    /// `MathFunction::to_string_recursive` 的**真值来自 unicon 直调 `0x4ec160`**
    /// （本轮的 `gwemu` 复跑，与 `fixtures/to_text.tsv` 同源；`pos` 的回传值也一并比）。
    ///
    /// ```text
    /// [(VAR_X)]                        -> "x"        pos_after=1
    /// [(ADD, VAR_X, C(3))]             -> "(x+3.00)" pos_after=3
    /// [(SIN, VAR_X)]                   -> "sin(x)"   pos_after=2
    /// [(NEG, VAR_X)]                   -> "-x"       pos_after=2
    /// [(CONST 3.14159)]                -> "3.14"     pos_after=1
    /// [(MUL, C(2), VAR_X)]             -> "(2.00*x)" pos_after=3
    /// [(ADD, VAR_X)]                   -> "(x+)"     pos_after=2   ← 缺右操作数给空串
    /// [(ADD, VAR_X, C(3), C(4))]       -> "(x+3.00)" pos_after=3   ← 多余 token 不吃
    /// ```
    #[test]
    fn to_string_recursive_matches_the_real_function() {
        let cases: Vec<(Vec<Token>, &str, usize)> = vec![
            (vec![t(VarX)], "x", 1),
            (vec![t(Add), t(VarX), Token::constant(3.0)], "(x+3.00)", 3),
            (vec![t(Sin), t(VarX)], "sin(x)", 2),
            (vec![t(UnaryMinus), t(VarX)], "-x", 2),
            (vec![Token::constant(3.14159)], "3.14", 1),
            (vec![t(Mul), Token::constant(2.0), t(VarX)], "(2.00*x)", 3),
            (vec![t(Add), t(VarX)], "(x+)", 2),
            (
                vec![t(Add), t(VarX), Token::constant(3.0), Token::constant(4.0)],
                "(x+3.00)",
                3,
            ),
        ];
        for (tokens, want, want_pos) in cases {
            let f = MathFunction::from_tokens(tokens.clone());
            let mut pos = 0usize;
            let out = f.to_string_recursive(&mut pos);
            assert_eq!(out, want, "token 流 {tokens:?}");
            assert_eq!(
                pos, want_pos,
                "`pos` 必须前进到子式之后（token 流 {tokens:?}）"
            );
        }
    }

    /// 起点不在 0 时也一样（原版第 3 个参数就是 `&mut pos`）。
    #[test]
    fn to_string_recursive_starts_at_the_given_pos() {
        let f =
            MathFunction::from_tokens(vec![t(Sin), t(VarX), t(Add), t(VarY), Token::constant(1.0)]);
        let mut pos = 2usize;
        let out = f.to_string_recursive(&mut pos);
        assert_eq!(out, "(y+1.00)");
        assert_eq!(pos, 5);
    }

    #[test]
    fn leaves_and_functions() {
        assert_eq!(to_text(&[t(VarX)]), "x");
        assert_eq!(to_text(&[t(VarY)]), "y");
        assert_eq!(to_text(&[t(VarDy)]), "y'");
        assert_eq!(to_text(&[t(Sin), t(VarX)]), "sin(x)");
        assert_eq!(to_text(&[t(Tan), t(Sin), t(VarX)]), "tan(sin(x))");
        assert_eq!(to_text(&[t(Sqrt), t(Abs), t(VarX)]), "sqrt(abs(x))");
        // 函数括号 + 二元括号两层都在（真二进制 `sqrt((x+1.00))`，见 docs/119 §3.2）
        let toks = [t(Sqrt), t(Add), t(VarX), Token::constant(1.0)];
        assert_eq!(to_text(&toks), "sqrt((x+1.00))");
    }

    #[test]
    fn binary_ops_are_always_parenthesised() {
        let toks = [
            t(Add),
            t(Mul),
            Token::constant(2.0),
            t(VarX),
            Token::constant(1.0),
        ];
        assert_eq!(to_text(&toks), "((2.00*x)+1.00)");
        // ^ 的左结合结构原样保留：((x^2.00)^3.00)
        let toks = [
            t(Pow),
            t(Pow),
            t(VarX),
            Token::constant(2.0),
            Token::constant(3.0),
        ];
        assert_eq!(to_text(&toks), "((x^2.00)^3.00)");
    }

    #[test]
    fn unary_minus_has_no_parentheses() {
        assert_eq!(to_text(&[t(UnaryMinus), t(VarX)]), "-x");
        assert_eq!(to_text(&[t(UnaryMinus), t(UnaryMinus), t(VarX)]), "--x");
        let toks = [t(Mul), t(UnaryMinus), Token::constant(1.06), t(VarX)];
        assert_eq!(to_text(&toks), "(-1.06*x)");
    }

    #[test]
    fn constants_use_two_decimals() {
        assert_eq!(const_text(0.0), "0.00");
        assert_eq!(const_text(-0.0), "-0.00");
        assert_eq!(const_text(1.0), "1.00");
        assert_eq!(const_text(0.5), "0.50");
        assert_eq!(const_text(12.3456), "12.35");
        assert_eq!(const_text(f64::NAN), "NaN");
        assert_eq!(const_text(f64::INFINITY), "inf");
        assert_eq!(const_text(f64::NEG_INFINITY), "-inf");
        // 没有 π / e 特判
        assert_eq!(const_text(crate::PI), "3.14");
        assert_eq!(const_text(crate::E), "2.72");
    }

    #[test]
    fn missing_operands_become_empty_text() {
        assert_eq!(to_text(&[]), "");
        assert_eq!(to_text(&[t(Sin)]), "sin()");
        assert_eq!(to_text(&[t(Add), t(VarX)]), "(x+)");
        assert_eq!(to_text(&[t(UnaryMinus)]), "-");
    }

    #[test]
    fn brackets_are_reported_not_panicked() {
        let toks = [t(VarX), t(LeftBracket), t(RightBracket)];
        assert_eq!(to_text(&toks), "x"); // 只消费第一个 token，与二进制一致
        assert_eq!(try_to_text(&toks).as_deref(), Some("x"));
        assert_eq!(try_to_text(&[t(LeftBracket)]), None);
        assert_eq!(to_text(&[t(LeftBracket)]), "");
    }

    #[test]
    fn extra_tokens_are_left_unconsumed() {
        // 二进制只消费一棵子树；多出来的 token 不参与输出
        assert_eq!(to_text(&[t(VarX), t(VarY)]), "x");
    }
}

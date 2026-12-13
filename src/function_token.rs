//! 原版 `function_token::FunctionToken`（Linux `0x47fd60`，Android `0x3c0da0`）。
//!
//! 该构造函数只看一个片段。完整公式的大小写、π 替换和正则匹配位于
//! [`crate::math_function::MathFunction::new`]。例如这里能直接接受 `"1e-2"` 与 `"ˆ"`，
//! 正则却不会把它们整段传进来。两套入口的真值见 `tools/math_function_oracle.py`。

/// Linux 0x47ffb0 / Android 0x3c10fc 的格式化分派逐项给出名称。
/// tag 占 8 字节，只有 CONST 读 +8 的 f64。None 用 tag 20。
/// 原版是否显式声明 repr 未知，这里固定观测到的判别值布局。
#[allow(non_camel_case_types)]
#[derive(Debug, Clone, Copy, PartialEq)]
#[repr(u64)]
pub enum FunctionToken {
    VAR_X = 0,
    VAR_Y = 1,
    VAR_DY = 2,
    ADD = 3,
    SUBTRACT = 4,
    UNARY_MINUS = 5,
    MULTIPLY = 6,
    DIVIDE = 7,
    POW = 8,
    SQRT = 9,
    LOG = 10,
    LN = 11,
    EXP = 12,
    ABS = 13,
    SIN = 14,
    COS = 15,
    TAN = 16,
    CONST(f64) = 17,
    LEFT_BRACKET = 18,
    RIGHT_BRACKET = 19,
}

/// 原版正则，Linux `0x1c4347`、Android `0x19dcb4` 共 77 字节。
/// `y'` 先于 `y`，`exp` 先于 `e`。`5.` 只匹配 `5`，`.5` 则整段匹配。
pub const TOKEN_PATTERN: &str =
    r"[0-9]*\.?[0-9]+|\(|\)|x|y'|y|\+|-|\*|/|\^|sqrt|log|abs|sin|cos|tan|ln|n|exp|e";

/// `pi` 在完整公式中先替换成 `n`。直接调用片段构造函数也识别 `pi`。
pub const PI_ALIAS_UNREACHABLE: &str = "pi";
/// U+02C6，构造函数认得的第二个 ^ 写法，未列入正则。
pub const CARET_ALIAS: char = 'ˆ';

/// Linux 0x1c4838、Android 0x19e18c 和 Windows RVA 0x14ce994 的完整 20 项表。
/// 数值越小，结合越紧。括号的值为 1，转换器在比较前单独处理括号。
pub const PRECEDENCE: [u32; 20] = [
    2, 2, 2, 7, 7, 4, 6, 6, 4, 3, 3, 3, 3, 3, 3, 3, 3, 2, 1, 1,
];

impl FunctionToken {
    /// Windows RVA 0x4a330。0x4a343 的 setb 是无符号严格小于。
    pub fn precedes(&self, other: &Self) -> bool {
        PRECEDENCE[self.tag() as usize] < PRECEDENCE[other.tag() as usize]
    }

    /// `0x4eda69` 经槽 `0x9bac20` 调用。先试浮点数，失败再按字节长度分派。
    /// 未识别返回 tag 20（Linux `0x47fd85`），用 `None` 表示。
    pub fn new(text: &str) -> Option<Self> {
        if let Ok(value) = text.parse::<f64>() {
            return Some(Self::CONST(value));
        }
        Some(match text {
            // 1 字节：0x3c0e90 的 82 项字符跳转表（覆盖 '('.=0x79 即 'y'）
            "x" => Self::VAR_X,
            "y" => Self::VAR_Y,
            "+" => Self::ADD,
            "-" => Self::SUBTRACT,
            "*" => Self::MULTIPLY,
            "/" => Self::DIVIDE,
            "^" | "ˆ" => Self::POW,
            "(" => Self::LEFT_BRACKET,
            ")" => Self::RIGHT_BRACKET,
            "n" => Self::CONST(crate::PI),
            "e" => Self::CONST(crate::E),
            // 2 字节：0x3c0de8 的四次 16 位比较
            "y'" => Self::VAR_DY,
            "ln" => Self::LN,
            PI_ALIAS_UNREACHABLE => Self::CONST(crate::PI),
            // 3 字节：0x3c0ee0 的六次 (16 位 + 8 位) 比较
            "log" => Self::LOG,
            "abs" => Self::ABS,
            "sin" => Self::SIN,
            "cos" => Self::COS,
            "tan" => Self::TAN,
            "exp" => Self::EXP,
            // 4 字节：0x3c0e64 的一次 32 位比较
            "sqrt" => Self::SQRT,
            _ => return None,
        })
    }
}

/// 兼容既有调用者。片段解析统一走原版类型方法。
pub fn new(text: &str) -> Option<FunctionToken> {
    FunctionToken::new(text)
}

pub fn new_with_caret_alias(text: &str) -> Option<FunctionToken> {
    FunctionToken::new(text)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{Function, Token};

    #[test]
    fn numbers_become_const_tokens() {
        assert_eq!(new("0.5"), Some(Token::constant(0.5)));
        assert_eq!(new("12"), Some(Token::constant(12.0)));
        // 原版正则允许 ".5"（`[0-9]*` 可以为空）
        assert_eq!(new(".5"), Some(Token::constant(0.5)));
    }

    #[test]
    fn single_char_tokens_match_the_jump_table() {
        for (s, f) in [
            ("x", Function::VarX),
            ("y", Function::VarY),
            ("+", Function::Add),
            ("-", Function::Sub),
            ("*", Function::Mul),
            ("/", Function::Divide),
            ("^", Function::Pow),
            ("(", Function::LeftBracket),
            (")", Function::RightBracket),
        ] {
            assert_eq!(new(s), Some(Token::op(f)), "token {s:?}");
        }
    }

    #[test]
    fn brackets_are_tags_18_and_19() {
        // 这两个值决定 polish_notation_converter 的深度计数
        assert_eq!(Function::LeftBracket as u64, 18);
        assert_eq!(Function::RightBracket as u64, 19);
        assert_eq!(new("(").unwrap().tag() as u64, 18);
        assert_eq!(new(")").unwrap().tag() as u64, 19);
    }

    #[test]
    fn word_tokens() {
        for (s, f) in [
            ("sqrt", Function::Sqrt),
            ("log", Function::Log),
            ("ln", Function::Ln),
            ("exp", Function::Exp),
            ("abs", Function::Abs),
            ("sin", Function::Sin),
            ("cos", Function::Cos),
            ("tan", Function::Tan),
            ("y'", Function::VarDy),
        ] {
            assert_eq!(new(s), Some(Token::op(f)), "token {s:?}");
        }
    }

    #[test]
    fn n_and_e_are_constants_not_functions() {
        assert_eq!(new("n"), Some(Token::constant(std::f64::consts::PI)));
        assert_eq!(new("e"), Some(Token::constant(std::f64::consts::E)));
    }

    #[test]
    fn caret_alias_maps_to_pow() {
        assert_eq!(
            new_with_caret_alias("\u{02c6}"),
            Some(Token::op(Function::Pow))
        );
    }

    #[test]
    fn unknown_fragment_is_none() {
        assert_eq!(new("%"), None);
        assert_eq!(new("sinx"), None);
    }
}

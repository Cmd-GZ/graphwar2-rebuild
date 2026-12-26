//! Lexical token representation, regex pattern, and operator precedence table for formulas.
//!
//! [`FunctionToken::new`] parses a single pre-split fragment, while full-formula normalization
//! (lowercasing, `"pi"` substitution, and regex splitting) happens in
//! [`crate::math_function::MathFunction::new`].

/// Token variants produced when lexing and converting mathematical expressions.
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

/// Regular expression used to split normalized formula strings into token fragments.
///
/// Longer prefixes appear before shorter ones (`y'` before `y`, `exp` before `e`).
pub const TOKEN_PATTERN: &str =
    r"[0-9]*\.?[0-9]+|\(|\)|x|y'|y|\+|-|\*|/|\^|sqrt|log|abs|sin|cos|tan|ln|n|exp|e";

/// Fragment alias for pi (`"pi"` is replaced with `"n"` before regex tokenization in full formulas).
pub const PI_ALIAS_UNREACHABLE: &str = "pi";
/// Modifier letter circumflex accent accepted as an exponentiation alias by fragment parsing.
pub const CARET_ALIAS: char = 'ˆ';

/// Operator precedence table indexed by [`FunctionToken`] discriminant.
///
/// Smaller numbers bind tighter. Brackets have precedence `1` and are handled explicitly
/// by the shunting-yard converter before operator comparison.
pub const PRECEDENCE: [u32; 20] = [
    2, 2, 2, 7, 7, 4, 6, 6, 4, 3, 3, 3, 3, 3, 3, 3, 3, 2, 1, 1,
];

impl FunctionToken {
    /// Discriminant used by the precedence, arity and operator tables.
    pub(crate) const fn index(self) -> usize {
        match self {
            Self::VAR_X => 0,
            Self::VAR_Y => 1,
            Self::VAR_DY => 2,
            Self::ADD => 3,
            Self::SUBTRACT => 4,
            Self::UNARY_MINUS => 5,
            Self::MULTIPLY => 6,
            Self::DIVIDE => 7,
            Self::POW => 8,
            Self::SQRT => 9,
            Self::LOG => 10,
            Self::LN => 11,
            Self::EXP => 12,
            Self::ABS => 13,
            Self::SIN => 14,
            Self::COS => 15,
            Self::TAN => 16,
            Self::CONST(_) => 17,
            Self::LEFT_BRACKET => 18,
            Self::RIGHT_BRACKET => 19,
        }
    }

    /// Returns `true` if `self` binds strictly tighter than `other`.
    pub fn precedes(&self, other: &Self) -> bool {
        PRECEDENCE[self.index()] < PRECEDENCE[other.index()]
    }

    /// Parses a single lexical fragment into a [`FunctionToken`], trying `f64` first and
    /// falling back to fixed operator, variable, constant, and function names.
    pub fn new(text: &str) -> Option<Self> {
        if let Ok(value) = text.parse::<f64>() {
            return Some(Self::CONST(value));
        }
        Some(match text {
            // Single-byte tokens (plus two-byte UTF-8 circumflex alias)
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
            // Two-byte tokens
            "y'" => Self::VAR_DY,
            "ln" => Self::LN,
            PI_ALIAS_UNREACHABLE => Self::CONST(crate::PI),
            // Three-byte tokens
            "log" => Self::LOG,
            "abs" => Self::ABS,
            "sin" => Self::SIN,
            "cos" => Self::COS,
            "tan" => Self::TAN,
            "exp" => Self::EXP,
            // Four-byte token
            "sqrt" => Self::SQRT,
            _ => return None,
        })
    }
}

/// Convenience wrapper around [`FunctionToken::new`].
pub fn new(text: &str) -> Option<FunctionToken> {
    FunctionToken::new(text)
}

/// Convenience wrapper around [`FunctionToken::new`] preserving caret-alias support.
pub fn new_with_caret_alias(text: &str) -> Option<FunctionToken> {
    FunctionToken::new(text)
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/function_token.rs"]
mod tests;

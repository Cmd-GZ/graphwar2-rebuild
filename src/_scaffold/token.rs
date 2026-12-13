//! Numeric view for existing offline tools and tag tables. Only CONST carries
//! a payload. A zero in other slots is a fixture convention.

use crate::function_token::FunctionToken;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u64)]
pub enum Function {
    VarX = 0,
    VarY = 1,
    VarDy = 2,
    Add = 3,
    Sub = 4,
    UnaryMinus = 5,
    Mul = 6,
    Divide = 7,
    Pow = 8,
    Sqrt = 9,
    /// 注意：是 log10，不是自然对数。
    Log = 10,
    Ln = 11,
    Exp = 12,
    Abs = 13,
    Sin = 14,
    Cos = 15,
    Tan = 16,
    Const = 17,
    LeftBracket = 18,
    RightBracket = 19,
}

impl Function {
    pub const ALL: [Self; 20] = [
        Self::VarX,
        Self::VarY,
        Self::VarDy,
        Self::Add,
        Self::Sub,
        Self::UnaryMinus,
        Self::Mul,
        Self::Divide,
        Self::Pow,
        Self::Sqrt,
        Self::Log,
        Self::Ln,
        Self::Exp,
        Self::Abs,
        Self::Sin,
        Self::Cos,
        Self::Tan,
        Self::Const,
        Self::LeftBracket,
        Self::RightBracket,
    ];
}

impl FunctionToken {
    pub const fn tag(self) -> Function {
        match self {
            Self::VAR_X => Function::VarX,
            Self::VAR_Y => Function::VarY,
            Self::VAR_DY => Function::VarDy,
            Self::ADD => Function::Add,
            Self::SUBTRACT => Function::Sub,
            Self::UNARY_MINUS => Function::UnaryMinus,
            Self::MULTIPLY => Function::Mul,
            Self::DIVIDE => Function::Divide,
            Self::POW => Function::Pow,
            Self::SQRT => Function::Sqrt,
            Self::LOG => Function::Log,
            Self::LN => Function::Ln,
            Self::EXP => Function::Exp,
            Self::ABS => Function::Abs,
            Self::SIN => Function::Sin,
            Self::COS => Function::Cos,
            Self::TAN => Function::Tan,
            Self::CONST(_) => Function::Const,
            Self::LEFT_BRACKET => Function::LeftBracket,
            Self::RIGHT_BRACKET => Function::RightBracket,
        }
    }

    pub const fn from_parts(tag: Function, value: f64) -> Self {
        match tag {
            Function::VarX => Self::VAR_X,
            Function::VarY => Self::VAR_Y,
            Function::VarDy => Self::VAR_DY,
            Function::Add => Self::ADD,
            Function::Sub => Self::SUBTRACT,
            Function::UnaryMinus => Self::UNARY_MINUS,
            Function::Mul => Self::MULTIPLY,
            Function::Divide => Self::DIVIDE,
            Function::Pow => Self::POW,
            Function::Sqrt => Self::SQRT,
            Function::Log => Self::LOG,
            Function::Ln => Self::LN,
            Function::Exp => Self::EXP,
            Function::Abs => Self::ABS,
            Function::Sin => Self::SIN,
            Function::Cos => Self::COS,
            Function::Tan => Self::TAN,
            Function::Const => Self::CONST(value),
            Function::LeftBracket => Self::LEFT_BRACKET,
            Function::RightBracket => Self::RIGHT_BRACKET,
        }
    }

    pub const fn op(tag: Function) -> Self {
        Self::from_parts(tag, 0.0)
    }

    pub const fn constant(value: f64) -> Self {
        Self::CONST(value)
    }

    pub const fn value(self) -> f64 {
        match self {
            Self::CONST(value) => value,
            _ => 0.0,
        }
    }
}

impl crate::math_function::MathFunction {
    /// Compatibility spelling for the original `evaluate` entry.
    pub fn eval(&self, x: f64, y: f64, dy: f64) -> f64 {
        self.evaluate(x, y, dy)
    }
}

/// Legacy inspection API for untrusted prefix buffers. Validate just the
/// subtree that will be consumed, leaving trailing tokens untouched.
pub fn try_to_text(tokens: &[FunctionToken]) -> Option<String> {
    use crate::math_function::{MathFunction, TOKEN_ARITY};

    let mut missing = 1isize;
    let mut end = 0;
    for token in tokens {
        if missing == 0 {
            break;
        }
        if !is_printable(token.tag()) {
            return None;
        }
        missing += TOKEN_ARITY[token.tag() as usize] as isize;
        end += 1;
    }
    let function = MathFunction::from_tokens(tokens[..end].to_vec());
    Some(function.to_string())
}

pub fn to_text(tokens: &[FunctionToken]) -> String {
    try_to_text(tokens).unwrap_or_default()
}

pub fn is_printable(tag: Function) -> bool {
    !matches!(tag, Function::LeftBracket | Function::RightBracket)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct InvalidToken {
    pub tag: u64,
}

#[cfg(test)]
pub(crate) mod truth {
    use super::*;
    use crate::math_function::MathFunction;
    use serde::Deserialize;
    use std::cell::RefCell;

    type Return = (usize, usize, usize, String);

    thread_local! {
        static TRACE: RefCell<Option<Vec<Return>>> = const { RefCell::new(None) };
    }

    pub(crate) fn returned(start: usize, end: usize, output: &String) {
        TRACE.with(|trace| {
            if let Some(returns) = trace.borrow_mut().as_mut() {
                returns.push((start, end, output.capacity(), output.clone()));
            }
        });
    }

    #[derive(Deserialize)]
    struct Case {
        index: Option<usize>,
        tags: Option<Vec<usize>>,
        start: usize,
        end: usize,
        frames: Vec<Return>,
        error: Option<String>,
    }

    fn decode(line: &str) -> Vec<FunctionToken> {
        let (encoded, _) = line.split_once('\t').unwrap();
        if encoded == "-" {
            return vec![];
        }
        encoded
            .split(';')
            .map(|pair| {
                let (tag, payload) = pair.split_once(':').unwrap();
                FunctionToken::from_parts(
                    Function::ALL[tag.parse::<usize>().unwrap()],
                    f64::from_bits(u64::from_str_radix(payload, 16).unwrap()),
                )
            })
            .collect()
    }

    #[test]
    fn recursive_strings_match_every_original_return() {
        let mut source = include_str!("../../fixtures/to_text.tsv")
            .lines()
            .enumerate();
        for (id, line) in include_str!("../../fixtures/function_string_truth.jsonl")
            .lines()
            .enumerate()
        {
            let case: Case = serde_json::from_str(line).unwrap();
            let tokens = match (case.index, case.tags) {
                (Some(i), None) => {
                    let (j, encoded) = source.next().unwrap();
                    assert_eq!(i, j);
                    decode(encoded)
                }
                (None, Some(tags)) => tags
                    .into_iter()
                    .map(|i| FunctionToken::from_parts(Function::ALL[i], 2.0))
                    .collect(),
                _ => panic!("missing or ambiguous input for {id}"),
            };
            let function = MathFunction::from_tokens(tokens);
            let mut pos = case.start;
            TRACE.with(|t| t.replace(Some(Vec::new())));
            let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                function.to_string_recursive(&mut pos)
            }));
            let trace = TRACE.with(|t| t.take().unwrap());
            assert_eq!(pos, case.end, "cursor {id}");
            assert_eq!(trace, case.frames, "returns {id}");
            match case.error {
                Some(msg) => assert_eq!(result.unwrap_err().downcast_ref::<String>(), Some(&msg)),
                None => assert_eq!(result.unwrap(), case.frames.last().unwrap().3),
            }
        }
        assert!(source.next().is_none());
    }
}

//! Mathematical expression parsing, prefix-tree evaluation, constant folding, and random function mutation.

use crate::_scaffold::function_math;
use crate::function_token::FunctionToken::*;
use crate::function_token::{FunctionToken, TOKEN_PATTERN};
use crate::polish_notation_converter::PolishNotationConverter;
use crate::Function;
#[cfg(all(test, not(feature = "player-build")))]
use crate::Function::*;
use crate::Token;
use regex::Regex;

pub use crate::_scaffold::token::{is_printable, to_text, try_to_text, InvalidToken};

pub const CONST_DECIMALS: usize = 2;

pub fn const_text(value: f64) -> String {
    format!("{value:.CONST_DECIMALS$}")
}

fn normalize(mut text: String) -> String {
    text.make_ascii_lowercase();
    text.replace("pi", "n").replace("π", "n")
}

/// Tokenize normalized input without unary-minus rewriting or implicit multiplication.
pub fn lex(text: &str) -> Vec<Token> {
    let text = normalize(text.to_owned());
    Regex::new(TOKEN_PATTERN)
        .expect("original token regex")
        .find_iter(&text)
        .filter_map(|m| FunctionToken::new(m.as_str()))
        .collect()
}

/// Parse an expression string into a Polish-notation prefix token vector.
pub fn parse(text: &str) -> Vec<Token> {
    MathFunction::new(text.to_owned()).into_tokens()
}

/// IEEE-754 hardware square root (preserving negative NaN on negative inputs).
fn m_sqrt(x: f64) -> f64 {
    x.sqrt()
}

/// Euclidean distance computed directly via `sqrt(a * a + b * b)`.
pub(crate) fn m_hypot(a: f64, b: f64) -> f64 {
    m_sqrt(a * a + b * b)
}

/// IEEE-754 floating-point division.
fn m_div(a: f64, b: f64) -> f64 {
    a / b
}

/// Floating-point exponentiation via the platform math backend.
fn m_pow(a: f64, b: f64) -> f64 {
    function_math::pow(a, b)
}

/// Base-10 logarithm via the platform math backend.
pub(crate) fn m_log10(v: f64) -> f64 {
    function_math::log10(v)
}

/// Natural logarithm via the platform math backend.
pub(crate) fn m_ln(v: f64) -> f64 {
    function_math::ln(v)
}

/// Evaluate a prefix token slice at `(x, y, dy)`.
pub fn eval(tokens: &[Token], x: f64, y: f64, dy: f64) -> f64 {
    MathFunction::evaluate_recursive(tokens, &mut 0, x, y, dy)
}

/// Per-tag arity delta (`+1` for binary operators, `0` for unary operators, `-1` for leaves and brackets).
pub const TOKEN_ARITY: [i32; 20] =
    [-1, -1, -1, 1, 1, 0, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, -1, -1, -1];

/// Standard deviation used when drawing random constant tokens.
pub const ADJUST_CONST_RANGE: f64 = 10.2;

/// Random draw interface used by [`FunctionRandomizer`].
pub trait FunctionRng {
    fn word(&mut self) -> u32;
    fn index(&mut self) -> usize;
    fn normal(&mut self, mean: f64, sigma: f64) -> f64;
}

/// Random expression generator and mutator used by the AI function evolutionator.
#[repr(transparent)]
#[derive(Clone, Copy, Debug, Default)]
pub struct FunctionRandomizer {
    pub diff_eq: bool,
}


pub(crate) use m_hypot as hypot;

/// Prefix-encoded mathematical function (`Vec<Token>`).
#[derive(Debug, Clone, Default, PartialEq)]
#[repr(transparent)]
pub struct MathFunction {
    pub(crate) tokens: Vec<Token>,
}

/// Whether `tag` is one of the 9 unary operators.
fn is_unary_tag(tag: Token) -> bool {
    matches!(
        tag,
        UNARY_MINUS | SQRT | LOG | LN | EXP | ABS | SIN | COS | TAN
    )
}

/// Whether `tag` is a leaf token (variables, constants, or unconsumed brackets).
fn is_leaf_tag(tag: Token) -> bool {
    matches!(
        tag,
        VAR_X | VAR_Y | VAR_DY | CONST(_) | LEFT_BRACKET | RIGHT_BRACKET
    )
}

impl MathFunction {
    /// Parse `text` into infix tokens, rewrite unary minus and implicit multiplication,
    /// and convert to Polish prefix notation.
    pub fn new(text: String) -> Self {
        let input = Self::create_regular_notation_tokens(text);
        Self { tokens: PolishNotationConverter::to_polish_notation(input) }
    }

    /// Tokenize `text` and apply unary-minus disambiguation and implicit `*` insertion.
    fn create_regular_notation_tokens(text: String) -> Vec<Token> {
        let text = normalize(text);
        let regex = Regex::new(TOKEN_PATTERN).unwrap();
        let fragments: Vec<_> = regex.find_iter(&text).map(|m| m.as_str()).collect();
        let tokens: Vec<_> = fragments.into_iter().map(FunctionToken::new).collect();
        let raw: Vec<_> = tokens.into_iter().flatten().collect();

        let mut input = Vec::new();
        let Some(&first) = raw.first() else { return input };
        input.push(if first == SUBTRACT { UNARY_MINUS } else { first });
        for pair in raw.windows(2) {
            let previous = pair[0].tag();
            let mut next = pair[1];
            if (3..=16).contains(&(previous as u64)) || previous == Function::LeftBracket {
                if next == SUBTRACT {
                    next = UNARY_MINUS;
                }
            } else if (0x7fe27_u64 >> next.tag() as u64) & 1 != 0 {
                // Insert implicit multiplication after a value or closing bracket when the next token begins a term.
                input.push(MULTIPLY);
            }
            input.push(next);
        }
        input
    }

    pub fn from_tokens(tokens: Vec<Token>) -> Self {
        Self { tokens }
    }

    pub fn from_text(text: &str) -> Self {
        Self::new(text.to_owned())
    }

    pub fn tokens(&self) -> &[Token] {
        &self.tokens
    }

    pub fn into_tokens(self) -> Vec<Token> {
        self.tokens
    }

    pub fn len(&self) -> usize {
        self.tokens.len()
    }

    pub fn is_empty(&self) -> bool {
        self.tokens.is_empty()
    }

    /// Evaluate the root prefix tree at `(x, y, dy)`.
    pub fn evaluate(&self, x: f64, y: f64, dy: f64) -> f64 {
        Self::evaluate_recursive(&self.tokens, &mut 0, x, y, dy)
    }

    /// Fold constant subtrees in the root prefix expression without mutating `self`.
    pub fn simplify(&self) -> Self {
        Self { tokens: Self::simplify_recursive(&self.tokens, &mut 0) }
    }

    /// Prepend `ADD` and append `CONST(offset)` to shift the function vertically.
    pub fn add_offset(&mut self, offset: f64) {
        self.tokens.insert(0, ADD);
        self.tokens.push(CONST(offset));
    }

    /// Recursively evaluate one prefix subtree starting at `*i`, returning `0.0` past the end.
    pub fn evaluate_recursive(tokens: &[Token], i: &mut usize, x: f64, y: f64, dy: f64) -> f64 {
        let Some(token) = tokens.get(*i) else { return 0.0 };
        *i += 1;
        let (left, right) = if is_unary_tag(*token) {
            (Self::evaluate_recursive(tokens, i, x, y, dy), 0.0)
        } else if is_leaf_tag(*token) {
            (0.0, 0.0)
        } else {
            let left = Self::evaluate_recursive(tokens, i, x, y, dy);
            let right = Self::evaluate_recursive(tokens, i, x, y, dy);
            (left, right)
        };

        match *token {
            VAR_X => x,
            VAR_Y => y,
            VAR_DY => dy,
            _ => Self::evaluate_token(token, left, right),
        }
    }

    /// Repeatedly strip outer `(+ <expr> <const>)` and `(- <expr> <const>)` vertical offsets.
    pub fn remove_offset(&mut self) {
        let mut len = self.tokens.len();
        while len != 0 {
            let first = self.tokens[0];
            if !matches!(first, ADD | SUBTRACT) {
                return;
            }
            let mut n = 1usize;
            Self::evaluate_recursive(&self.tokens, &mut n, 0.0, 0.0, 0.0);
            if n != len - 1 {
                return;
            }
            if !matches!(self.tokens[len - 1], CONST(_)) {
                return;
            }
            self.tokens.pop();
            self.tokens.remove(0);
            len = self.tokens.len();
        }
    }

    /// Evaluate a single operator or constant token given pre-evaluated operands `a` and `b`.
    pub fn evaluate_token(t: &Token, a: f64, b: f64) -> f64 {
        match *t {
            VAR_X | VAR_Y | VAR_DY => 0.0,
            ADD => a + b,
            SUBTRACT => a - b,
            UNARY_MINUS => -a,
            MULTIPLY => a * b,
            DIVIDE => m_div(a, b),
            POW => m_pow(a, b),
            SQRT => m_sqrt(a),
            LOG => m_log10(a),
            LN => m_ln(a),
            EXP => function_math::exp(a),
            ABS => a.abs(),
            SIN => function_math::sin(a),
            COS => function_math::cos(a),
            TAN => function_math::tan(a),
            CONST(value) => value,
            LEFT_BRACKET | RIGHT_BRACKET => panic!("Invalid token {t:?}"),
        }
    }

    /// Recursively fold constant subexpressions in a prefix token vector into single `CONST` nodes.
    pub fn simplify_recursive(tokens: &Vec<Token>, i: &mut usize) -> Vec<Token> {
        let mut out: Vec<Token> = Vec::new();
        if *i >= tokens.len() {
            return out;
        }
        let t = tokens[*i];
        *i += 1;

        if is_unary_tag(t) {
            let sub = Self::simplify_recursive(tokens, i);
            if let [CONST(value)] = sub.as_slice() {
                out.push(CONST(Self::evaluate_token(&t, *value, 0.0)));
                return out;
            }
            out.push(t);
            out.extend_from_slice(&sub);
            return out;
        }

        if is_leaf_tag(t) {
            out.push(t);
            return out;
        }

        let left = Self::simplify_recursive(tokens, i);
        let right = Self::simplify_recursive(tokens, i);
        if let ([CONST(a)], [CONST(b)]) = (left.as_slice(), right.as_slice()) {
            out.push(CONST(Self::evaluate_token(&t, *a, *b)));
            return out;
        }
        out.push(t);
        out.extend_from_slice(&left);
        out.extend_from_slice(&right);
        out
    }
}

impl FunctionRandomizer {
    /// Repair a token sequence into a single complete prefix tree by truncating trailing tokens
    /// or appending random leaf operands.
    pub fn adjust_tokens(self, mut tokens: Vec<Token>, rng: &mut impl FunctionRng) -> Vec<Token> {
        let mut missing = 1i32;
        for (i, t) in tokens.iter().enumerate() {
            missing += TOKEN_ARITY[t.tag() as usize];
            if missing == 0 {
                tokens.truncate(i + 1);
                return tokens;
            }
        }
        for _ in 0..missing {
            tokens.push(match rng.word() % 50 {
                0..=24 => CONST(rng.normal(0.0, ADJUST_CONST_RANGE)),
                42..=49 if self.diff_eq => VAR_Y,
                _ => VAR_X,
            });
        }
        tokens
    }

    /// Generate a raw unadjusted slice of random tokens with length drawn from `Normal(10.0, 5.0)`.
    pub fn create_random_region(self, rng: &mut impl FunctionRng) -> Vec<Token> {
        let len = rng.normal(10.0, 5.0) as i32;
        let mut tokens = Vec::new();
        for _ in 0..len {
            tokens.push(self.draw_token(rng));
        }
        tokens
    }

    /// Generate a complete random [`MathFunction`] by creating a random region, repairing arity,
    /// and applying one fine-tune mutation pass.
    pub fn create_random_function(&self, rng: &mut impl FunctionRng) -> MathFunction {
        let region = self.create_random_region(rng);
        let tokens = self.adjust_tokens(region, rng);
        MathFunction { tokens: Self::mutate_fine_tune(tokens, rng) }
    }

    pub(crate) fn draw_token(self, rng: &mut impl FunctionRng) -> Token {
        let tag = self.draw_tag(rng.word());
        if tag == Function::Const {
            CONST(rng.normal(0.0, ADJUST_CONST_RANGE))
        } else {
            Token::op(tag)
        }
    }

    pub(crate) fn draw_tag(self, word: u32) -> Function {
        match word % 85 {
            0..=10 => Function::Const,
            11..=16 => Function::VarX,
            17..=20 if self.diff_eq => Function::VarY,
            17..=20 => Function::VarX,
            21..=30 => Function::Add,
            31..=35 => Function::Sub,
            36..=46 => Function::Mul,
            47..=53 => Function::Divide,
            54..=55 => Function::Pow,
            56 => Function::Sqrt,
            57 => Function::Log,
            58 => Function::Ln,
            59..=64 => Function::Exp,
            65..=71 => Function::Abs,
            72..=78 => Function::Sin,
            79..=83 => Function::Cos,
            _ => Function::Tan,
        }
    }

    /// Perturb one randomly chosen leaf (`CONST`, `VAR_X`, or `VAR_Y`) in `tokens`.
    pub fn mutate_fine_tune(mut tokens: Vec<Token>, rng: &mut impl FunctionRng) -> Vec<Token> {
        let leaves = tokens.iter().enumerate()
            .filter(|(_, t)| matches!(t, VAR_X | VAR_Y | CONST(_)));
        let count = leaves.clone().count();
        if count == 0 {
            return tokens;
        }
        let (i, leaf) = leaves.into_iter().nth(rng.index() % count).unwrap();
        if let CONST(value) = *leaf {
            tokens[i] = CONST(if (rng.word() as i32) < 0 {
                rng.normal(0.0, ADJUST_CONST_RANGE)
            } else {
                value * (1.0 + rng.normal(0.0, 1.0))
            });
        } else {
            tokens.insert(i, CONST(rng.normal(0.0, ADJUST_CONST_RANGE)));
            let op = if (rng.word() as i32) >= 0 {
                ADD
            } else if (rng.word() as i32) >= 0 {
                DIVIDE
            } else {
                MULTIPLY
            };
            tokens.insert(i, op);
        }
        tokens
    }

    /// Mutate `tokens` either by fine-tuning a leaf or by replacing a random token subrange.
    pub fn mutate_function(&self, tokens: Vec<Token>, rng: &mut impl FunctionRng) -> Vec<Token> {
        if (rng.word() as i32) < 0 {
            Self::mutate_fine_tune(tokens, rng)
        } else {
            self.replace_region(tokens, rng)
        }
    }

    /// Splice a random token region (or an empty slice when `tokens.len() >= 20`) into `tokens`
    /// and repair prefix arity.
    pub(crate) fn replace_region(self, mut tokens: Vec<Token>, rng: &mut impl FunctionRng) -> Vec<Token> {
        let replacement = if tokens.len() < 20 {
            self.create_random_region(rng)
        } else {
            Vec::new()
        };
        if tokens.is_empty() {
            tokens = replacement;
        } else {
            let first = rng.index() % tokens.len();
            let end = first + rng.index() % (tokens.len() - first);
            drop(tokens.splice(first..end, replacement).collect::<Vec<_>>());
        }
        self.adjust_tokens(tokens, rng)
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/math_function__parser_tests.rs"]
mod parser_tests;

#[cfg(test)]
#[derive(Default)]
struct Draws {
    words: std::vec::IntoIter<u32>,
    indices: std::vec::IntoIter<usize>,
    samples: std::vec::IntoIter<f64>,
    requested: Vec<(f64, f64)>,
}

#[cfg(test)]
impl Draws {
    fn new(words: &[u32], indices: &[usize], samples: &[f64]) -> Self {
        Self {
            words: words.to_vec().into_iter(),
            indices: indices.to_vec().into_iter(),
            samples: samples.to_vec().into_iter(),
            requested: Vec::new(),
        }
    }
}

#[cfg(test)]
impl FunctionRng for Draws {
    fn word(&mut self) -> u32 { self.words.next().expect("unexpected u32") }
    fn index(&mut self) -> usize { self.indices.next().expect("unexpected index") }
    fn normal(&mut self, mean: f64, sigma: f64) -> f64 {
        self.requested.push((mean, sigma));
        self.samples.next().expect("unexpected normal draw")
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/math_function__denom_randomizer_tests.rs"]
mod denom_randomizer_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/math_function__remove_offset_tests.rs"]
mod remove_offset_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/math_function__simplify_tests.rs"]
mod simplify_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/math_function__randomizer_region_tests.rs"]
mod randomizer_region_tests;

impl MathFunction {
    #[allow(clippy::inherent_to_string)]
    pub fn to_string(&self) -> String {
        self.to_string_recursive(&mut 0)
    }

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

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/math_function__to_text_tests.rs"]
mod to_text_tests;

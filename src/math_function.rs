//! Mathematical expression parsing, prefix-tree evaluation, constant folding, and random function mutation.

use crate::function_math;
use crate::function_token::FunctionToken::*;
use crate::function_token::{FunctionToken, TOKEN_PATTERN};
use crate::polish_notation_converter::PolishNotationConverter;
#[cfg(all(test, not(feature = "player-build")))]
use crate::Function::{self, *};
use crate::Token;
#[cfg(feature = "player-build")]
use rand::{random, thread_rng};
#[cfg(feature = "player-build")]
use rand_distr::{Distribution, Normal};
#[cfg(not(feature = "player-build"))]
use crate::_scaffold::evolution_trials::random;
#[cfg(not(feature = "player-build"))]
pub use crate::_scaffold::evolution_trials::FunctionRng;
use regex::Regex;

#[cfg(all(test, target_os = "windows", target_arch = "x86_64"))]
#[path = "../re/tests/support/windows_kernels.rs"]
mod windows_kernels;

#[cfg(not(feature = "player-build"))]
pub use crate::_scaffold::token::{
    const_text, eval, is_printable, parse, to_text, try_to_text, InvalidToken, CONST_DECIMALS,
};

fn normalize(text: &mut String) {
    text.make_ascii_lowercase();
    *text = text.replace("pi", "n");
    *text = text.replace("π", "n");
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

/// Per-tag arity delta (`+1` for binary operators, `0` for unary operators, `-1` for leaves and brackets).
pub const TOKEN_ARITY: [i32; 20] =
    [-1, -1, -1, 1, 1, 0, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, -1, -1, -1];

/// Standard deviation used when drawing random constant tokens.
pub const ADJUST_CONST_RANGE: f64 = 10.2;

// Keep the temporary RNG alive through the caller's statement.
#[cfg(feature = "player-build")]
macro_rules! normal {
    ($mean:expr, $sigma:expr, $rng:ident) => {
        Normal::new($mean, $sigma).unwrap().sample(&mut thread_rng())
    };
}

#[cfg(not(feature = "player-build"))]
macro_rules! normal {
    ($mean:expr, $sigma:expr, $rng:ident) => {
        $rng.normal($mean, $sigma)
    };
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
    fn create_regular_notation_tokens(mut text: String) -> Vec<Token> {
        normalize(&mut text);
        let regex = Regex::new(TOKEN_PATTERN).unwrap();
        let fragments: Vec<_> = regex.find_iter(&text).map(|m| m.as_str()).collect();
        let tokens: Vec<_> = fragments.into_iter().map(FunctionToken::new).collect();
        let raw: Vec<_> = tokens.into_iter().flatten().collect();

        let mut input = Vec::new();
        let Some(&first) = raw.first() else { return input };
        input.push(if first == SUBTRACT { UNARY_MINUS } else { first });
        for pair in raw.windows(2) {
            let previous = pair[0];
            let mut next = pair[1];
            if (3..=16).contains(&previous.index()) || previous == LEFT_BRACKET {
                if next == SUBTRACT {
                    next = UNARY_MINUS;
                }
            } else if (0x7fe27_u64 >> next.index()) & 1 != 0 {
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
        self.evaluate_recursive(x, y, dy, &mut 0)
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
    pub fn evaluate_recursive(&self, x: f64, y: f64, dy: f64, i: &mut usize) -> f64 {
        let Some(token) = self.tokens.get(*i) else { return 0.0 };
        *i += 1;
        let (left, right) = match token {
            UNARY_MINUS | SQRT | LOG | LN | EXP | ABS | SIN | COS | TAN => {
                (self.evaluate_recursive(x, y, dy, i), 0.0)
            }
            VAR_X | VAR_Y | VAR_DY | CONST(_) | LEFT_BRACKET | RIGHT_BRACKET => (0.0, 0.0),
            ADD | SUBTRACT | MULTIPLY | DIVIDE | POW => {
                let left = self.evaluate_recursive(x, y, dy, i);
                let right = self.evaluate_recursive(x, y, dy, i);
                (left, right)
            }
        };

        Self::evaluate_token(token, x, y, dy, left, right)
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
            self.evaluate_recursive(0.0, 0.0, 0.0, &mut n);
            if n != len - 1 {
                return;
            }
            if !matches!(self.tokens[n], CONST(_)) {
                return;
            }
            self.tokens.remove(n);
            self.tokens.remove(0);
            len = self.tokens.len();
        }
    }

    /// Evaluate one token at the given coordinates with its operands already evaluated.
    #[inline]
    pub fn evaluate_token(t: &Token, x: f64, y: f64, dy: f64, a: f64, b: f64) -> f64 {
        match t {
            VAR_X => x,
            VAR_Y => y,
            VAR_DY => dy,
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
            CONST(value) => *value,
            invalid => panic!("Invalid token {invalid:?}"),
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
                out.push(CONST(Self::evaluate_token(&t, 0.0, 0.0, 0.0, *value, 0.0)));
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
            out.push(CONST(Self::evaluate_token(&t, 0.0, 0.0, 0.0, *a, *b)));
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
    pub fn adjust_tokens(
        self,
        mut tokens: Vec<Token>,
        #[cfg(not(feature = "player-build"))] rng: &mut impl FunctionRng,
    ) -> Vec<Token> {
        let mut missing = 1i32;
        for (i, t) in tokens.iter().enumerate() {
            missing += TOKEN_ARITY[t.index()];
            if missing == 0 {
                tokens.truncate(i + 1);
                return tokens;
            }
        }
        for _ in 0..missing {
            let token = match random::<u32>(#[cfg(not(feature = "player-build"))] rng) % 50 {
                0..=24 => CONST(normal!(0.0, ADJUST_CONST_RANGE, rng)),
                42..=49 if self.diff_eq => VAR_Y,
                _ => VAR_X,
            };
            tokens.push(token);
        }
        tokens
    }

    /// Generate a raw unadjusted slice of random tokens with length drawn from `Normal(10.0, 5.0)`.
    pub fn create_random_region(
        self,
        #[cfg(not(feature = "player-build"))] rng: &mut impl FunctionRng,
    ) -> Vec<Token> {
        let len = normal!(10.0, 5.0, rng) as i32;
        let mut tokens = Vec::new();
        for _ in 0..len {
            tokens.push(self.draw_token(#[cfg(not(feature = "player-build"))] rng));
        }
        tokens
    }

    /// Generate a complete random [`MathFunction`] by creating a random region, repairing arity,
    /// and applying one fine-tune mutation pass.
    pub fn create_random_function(
        &self,
        #[cfg(not(feature = "player-build"))] rng: &mut impl FunctionRng,
    ) -> MathFunction {
        let region = self.create_random_region(#[cfg(not(feature = "player-build"))] rng);
        let tokens = self.adjust_tokens(region, #[cfg(not(feature = "player-build"))] rng);
        let tokens = Self::mutate_fine_tune(tokens, #[cfg(not(feature = "player-build"))] rng);
        MathFunction { tokens }
    }

    pub(crate) fn draw_token(
        self,
        #[cfg(not(feature = "player-build"))] rng: &mut impl FunctionRng,
    ) -> Token {
        let word = random::<u32>(#[cfg(not(feature = "player-build"))] rng);
        self.token_for_word(word, || normal!(0.0, ADJUST_CONST_RANGE, rng))
    }

    pub(crate) fn token_for_word(self, word: u32, constant: impl FnOnce() -> f64) -> Token {
        match word % 85 {
            0..=10 => CONST(constant()),
            11..=16 => VAR_X,
            17..=20 if self.diff_eq => VAR_Y,
            17..=20 => VAR_X,
            21..=30 => ADD,
            31..=35 => SUBTRACT,
            36..=46 => MULTIPLY,
            47..=53 => DIVIDE,
            54..=55 => POW,
            56 => SQRT,
            57 => LOG,
            58 => LN,
            59..=64 => EXP,
            65..=71 => ABS,
            72..=78 => SIN,
            79..=83 => COS,
            _ => TAN,
        }
    }

    /// Perturb one randomly chosen leaf (`CONST`, `VAR_X`, or `VAR_Y`) in `tokens`.
    pub fn mutate_fine_tune(
        mut tokens: Vec<Token>,
        #[cfg(not(feature = "player-build"))] rng: &mut impl FunctionRng,
    ) -> Vec<Token> {
        let mut leaves = tokens.iter().enumerate()
            .filter(|(_, t)| matches!(t, VAR_X | VAR_Y | CONST(_)));
        let count = leaves.clone().count();
        if count == 0 {
            return tokens;
        }
        let index = random::<usize>(#[cfg(not(feature = "player-build"))] rng) % count;
        let (i, leaf) = leaves.nth(index).unwrap_or((0, &VAR_X));
        match *leaf {
            CONST(value) => {
                if (random::<u32>(#[cfg(not(feature = "player-build"))] rng) as i32) < 0 {
                    tokens[i] = CONST(normal!(0.0, ADJUST_CONST_RANGE, rng));
                } else {
                    tokens[i] = CONST(value * (1.0 + normal!(0.0, 1.0, rng)));
                }
            }
            VAR_X => {
                tokens.insert(i, CONST(normal!(0.0, ADJUST_CONST_RANGE, rng)));
                if (random::<u32>(#[cfg(not(feature = "player-build"))] rng) as i32) < 0 {
                    if (random::<u32>(#[cfg(not(feature = "player-build"))] rng) as i32) < 0 {
                        tokens.insert(i, MULTIPLY);
                    } else {
                        tokens.insert(i, DIVIDE);
                    }
                } else {
                    tokens.insert(i, ADD);
                }
            }
            VAR_Y => {
                tokens.insert(i, CONST(normal!(0.0, ADJUST_CONST_RANGE, rng)));
                if (random::<u32>(#[cfg(not(feature = "player-build"))] rng) as i32) < 0 {
                    if (random::<u32>(#[cfg(not(feature = "player-build"))] rng) as i32) < 0 {
                        tokens.insert(i, MULTIPLY);
                    } else {
                        tokens.insert(i, DIVIDE);
                    }
                } else {
                    tokens.insert(i, ADD);
                }
            }
            _ => {}
        }
        tokens
    }

    /// Mutate `tokens` either by fine-tuning a leaf or by replacing a random token subrange.
    pub fn mutate_function(
        &self,
        tokens: Vec<Token>,
        #[cfg(not(feature = "player-build"))] rng: &mut impl FunctionRng,
    ) -> Vec<Token> {
        if (random::<u32>(#[cfg(not(feature = "player-build"))] rng) as i32) < 0 {
            Self::mutate_fine_tune(tokens, #[cfg(not(feature = "player-build"))] rng)
        } else {
            self.replace_region(tokens, #[cfg(not(feature = "player-build"))] rng)
        }
    }

    /// Splice a random token region (or an empty slice when `tokens.len() >= 20`) into `tokens`
    /// and repair prefix arity.
    pub(crate) fn replace_region(
        self,
        mut tokens: Vec<Token>,
        #[cfg(not(feature = "player-build"))] rng: &mut impl FunctionRng,
    ) -> Vec<Token> {
        let replacement = if tokens.len() < 20 {
            self.create_random_region(#[cfg(not(feature = "player-build"))] rng)
        } else {
            Vec::new()
        };
        if tokens.is_empty() {
            tokens = replacement;
        } else {
            let first = random::<usize>(#[cfg(not(feature = "player-build"))] rng) % tokens.len();
            let end = first + random::<usize>(#[cfg(not(feature = "player-build"))] rng) % (tokens.len() - first);
            drop(tokens.splice(first..end, replacement).collect::<Vec<_>>());
        }
        self.adjust_tokens(tokens, #[cfg(not(feature = "player-build"))] rng)
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/math_function__parser_tests.rs"]
mod parser_tests;

#[cfg(all(test, not(feature = "player-build")))]
use crate::_scaffold::evolution_trials::Draws;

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
        // Keep recursive frames small when compiling without optimizations.
        #[cfg_attr(not(debug_assertions), inline(always))]
        fn binary(f: &MathFunction, op: &str, pos: &mut usize) -> String {
            "(".to_owned() + &f.to_string_recursive(pos) + op + &f.to_string_recursive(pos) + ")"
        }

        #[cfg_attr(not(debug_assertions), inline(always))]
        fn unary(f: &MathFunction, name: &str, pos: &mut usize) -> String {
            name.to_owned() + &f.to_string_recursive(pos) + ")"
        }

        let start = *pos;
        let out = if let Some(token) = self.tokens.get(start) {
            *pos += 1;
            match token {
                VAR_X => "x".to_owned(),
                VAR_Y => "y".to_owned(),
                VAR_DY => "y'".to_owned(),
                CONST(value) => format!("{value:.2}"),
                UNARY_MINUS => "-".to_owned() + &self.to_string_recursive(pos),
                LEFT_BRACKET | RIGHT_BRACKET => panic!("Invalid token {token:?}"),
                ADD => binary(self, "+", pos),
                SUBTRACT => binary(self, "-", pos),
                MULTIPLY => binary(self, "*", pos),
                DIVIDE => binary(self, "/", pos),
                POW => binary(self, "^", pos),
                SQRT => unary(self, "sqrt(", pos),
                LOG => unary(self, "log(", pos),
                LN => unary(self, "ln(", pos),
                EXP => unary(self, "exp(", pos),
                ABS => unary(self, "abs(", pos),
                SIN => unary(self, "sin(", pos),
                COS => unary(self, "cos(", pos),
                TAN => unary(self, "tan(", pos),
            }
        } else {
            String::new()
        };
        #[cfg(all(test, not(feature = "player-build")))]
        crate::_scaffold::token::truth::returned(start, *pos, &out);
        out
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/math_function__to_text_tests.rs"]
mod to_text_tests;

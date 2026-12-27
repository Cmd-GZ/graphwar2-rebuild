//! Isolated C ABI adapter for the compiled production crate; never part of the game.
//! rustc --edition=2021 --crate-type=cdylib re/tools/windows_path_probe.rs
//!   --extern gw2_rebuild=TARGET/libgw2_rebuild.rlib -L dependency=DEPENDENCIES
//!   -C target-feature=+crt-static -o .agent-work/windows_path_probe.dll
extern crate gw2_rebuild;

use gw2_rebuild::graphwar_mode_manager::FunctionMode;
use gw2_rebuild::graphwar_shot_calculator::GraphwarShotCalculator;
use gw2_rebuild::math_function::MathFunction;
use gw2_rebuild::Token;

#[repr(C)]
#[derive(Clone, Copy)]
pub struct WireToken {
    tag: u64,
    bits: u64,
}

// Match re/scaffold/token.rs without linking it into the player. Only CONST
// carries a payload. Never read a Rust enum's inactive bytes.
macro_rules! unit_tags {
    ($($tag:literal => $variant:ident),* $(,)?) => {
        impl WireToken {
            fn decode(self) -> Option<Token> {
                match self.tag {
                    $($tag => Some(Token::$variant),)*
                    17 => Some(Token::CONST(f64::from_bits(self.bits))),
                    _ => None,
                }
            }

            fn encode(token: Token) -> Self {
                match token {
                    $(Token::$variant => Self { tag: $tag, bits: 0 },)*
                    Token::CONST(value) => Self { tag: 17, bits: value.to_bits() },
                }
            }
        }
    };
}

unit_tags! {
    0 => VAR_X, 1 => VAR_Y, 2 => VAR_DY,
    3 => ADD, 4 => SUBTRACT, 5 => UNARY_MINUS, 6 => MULTIPLY, 7 => DIVIDE,
    8 => POW, 9 => SQRT, 10 => LOG, 11 => LN, 12 => EXP, 13 => ABS,
    14 => SIN, 15 => COS, 16 => TAN, 18 => LEFT_BRACKET, 19 => RIGHT_BRACKET,
}

unsafe fn tokens(input: *const WireToken, len: usize) -> Option<Vec<Token>> {
    if input.is_null() && len != 0 { return None; }
    if len == 0 { return Some(Vec::new()); }
    std::slice::from_raw_parts(input, len).iter().copied().map(WireToken::decode).collect()
}

#[no_mangle]
pub unsafe extern "C" fn probe_path(
    input: *const WireToken, len: usize, x: f64, y: f64, step: f64,
    flip: u8, ode: u8, output: *mut u64, cap: usize,
) -> i64 {
    let Some(tokens) = tokens(input, len) else { return -2; };
    let function = MathFunction::from_tokens(tokens);
    let mode = if ode != 0 { FunctionMode::DiffEqFunction } else { FunctionMode::NormalFunction };
    let points = GraphwarShotCalculator::calculate_function(&function, flip != 0, mode, x, y, step);
    if points.len() > cap || output.is_null() { return -1; }
    for (i, point) in points.iter().enumerate() {
        *output.add(i * 2) = point.x.to_bits();
        *output.add(i * 2 + 1) = point.y.to_bits();
    }
    points.len() as i64
}

#[no_mangle]
pub unsafe extern "C" fn probe_simplify(
    input: *const WireToken, len: usize, index: *mut usize,
    output: *mut WireToken, cap: usize,
) -> i64 {
    let Some(tokens) = tokens(input, len) else { return -2; };
    if index.is_null() || output.is_null() { return -2; }
    let result = MathFunction::simplify_recursive(&tokens, &mut *index);
    if result.len() > cap { return -1; }
    for (i, &token) in result.iter().enumerate() {
        *output.add(i) = WireToken::encode(token);
    }
    result.len() as i64
}

#[no_mangle]
pub unsafe extern "C" fn probe_eval(
    input: *const WireToken, len: usize, x: f64, y: f64, dy: f64,
) -> u64 {
    let Some(tokens) = tokens(input, len) else { return f64::NAN.to_bits(); };
    MathFunction::from_tokens(tokens).evaluate(x, y, dy).to_bits()
}

// Keep the old wrapper independent. A stale DLL must fail symbol lookup.
#[no_mangle]
pub unsafe extern "C" fn probe_eval_cursor(
    input: *const WireToken, len: usize, x: f64, y: f64, dy: f64, index: *mut usize,
) -> u64 {
    let Some(tokens) = tokens(input, len) else { return f64::NAN.to_bits(); };
    if index.is_null() { return f64::NAN.to_bits(); }
    MathFunction::from_tokens(tokens).evaluate_recursive(x, y, dy, &mut *index).to_bits()
}

//! Isolated C ABI adapter for the compiled production crate; never part of the game.
//! rustc --edition=2021 --crate-type=cdylib tools/windows_path_probe.rs
//!   --extern gw2_rebuild=TARGET/libgw2_rebuild.rlib -L dependency=DEPENDENCIES
//!   -C target-feature=+crt-static -o .agent-work/windows_path_probe.dll
extern crate gw2_rebuild;

use gw2_rebuild::{Function, Token};
use gw2_rebuild::graphwar_path_calculator::{calculate, Mode};
use gw2_rebuild::math_function::{eval, MathFunction};

#[repr(C)]
#[derive(Clone, Copy)]
pub struct WireToken {
    tag: u64,
    bits: u64,
}

unsafe fn tokens(input: *const WireToken, len: usize) -> Option<Vec<Token>> {
    if input.is_null() && len != 0 { return None; }
    if len == 0 { return Some(Vec::new()); }
    std::slice::from_raw_parts(input, len).iter().map(|raw| {
        if raw.tag > 19 { return None; }
        // Production Function is repr(u64), with every discriminant 0..=19 defined.
        let tag: Function = std::mem::transmute(raw.tag);
        Some(Token { tag, value: f64::from_bits(raw.bits) })
    }).collect()
}

#[no_mangle]
pub unsafe extern "C" fn probe_path(
    input: *const WireToken, len: usize, x: f64, y: f64, step: f64,
    flip: u8, ode: u8, output: *mut u64, cap: usize,
) -> i64 {
    let Some(tokens) = tokens(input, len) else { return -2; };
    let points = calculate(&tokens, x, y, step, flip != 0,
        if ode != 0 { Mode::Ode } else { Mode::Normal });
    if points.len() > cap || output.is_null() { return -1; }
    for (i, (x, y)) in points.iter().enumerate() {
        *output.add(i * 2) = x.to_bits();
        *output.add(i * 2 + 1) = y.to_bits();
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
    for (i, token) in result.iter().enumerate() {
        *output.add(i) = WireToken { tag: token.tag as u64, bits: token.value.to_bits() };
    }
    result.len() as i64
}

#[no_mangle]
pub unsafe extern "C" fn probe_eval(
    input: *const WireToken, len: usize, x: f64, y: f64, dy: f64,
) -> u64 {
    let Some(tokens) = tokens(input, len) else { return f64::NAN.to_bits(); };
    eval(&tokens, x, y, dy).to_bits()
}

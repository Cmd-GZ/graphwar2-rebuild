//! Original token ABI, diagnostic formatting and single-token dispatch.
use gw2_rebuild::{function_token::FunctionToken, math_function::MathFunction, Function};
use serde::Deserialize;
use std::mem::{align_of, size_of};
use std::panic::catch_unwind;

#[derive(Deserialize)]
struct Case {
    tag: usize,
    payload: String,
    a: String,
    b: String,
    value: String,
    formatted: String,
}

fn double(bits: &str) -> f64 {
    f64::from_bits(u64::from_str_radix(bits, 16).unwrap())
}

#[test]
fn token_layout_and_diagnostics_follow_the_supplied_images() {
    assert_eq!(size_of::<FunctionToken>(), 16);
    assert_eq!(align_of::<FunctionToken>(), 8);
    assert_eq!(size_of::<Option<FunctionToken>>(), 16);
    let mut tags = [false; 20];
    for line in include_str!("../fixtures/function_token_truth.jsonl").lines() {
        let case: Case = serde_json::from_str(line).unwrap();
        let payload = double(&case.payload);
        let token = FunctionToken::from_parts(Function::ALL[case.tag], payload);
        tags[case.tag] = true;
        // repr(u64) defines the first eight bytes. Never read the unused payload of a unit variant.
        let ptr = std::ptr::addr_of!(token);
        // SAFETY: token is a live, aligned repr(u64) enum with an initialized discriminant.
        assert_eq!(unsafe { ptr.cast::<u64>().read() }, case.tag as u64);
        assert_eq!(token.tag() as usize, case.tag);
        if let FunctionToken::CONST(value) = &token {
            assert_eq!(std::ptr::addr_of!(*value) as usize - ptr as usize, 8);
            assert_eq!(value.to_bits(), payload.to_bits());
        }
        assert_eq!(format!("Invalid token {token:?}"), case.formatted);
        let result =
            catch_unwind(|| MathFunction::evaluate_token(&token, double(&case.a), double(&case.b)));
        if case.value == "panic" {
            let error = result.unwrap_err();
            assert_eq!(error.downcast_ref::<String>(), Some(&case.formatted));
            let mut pos = 0;
            let recursive = catch_unwind(std::panic::AssertUnwindSafe(|| {
                MathFunction::evaluate_recursive(&[token], &mut pos, 1., 2., 3.)
            }));
            assert_eq!(
                recursive.unwrap_err().downcast_ref::<String>(),
                Some(&case.formatted)
            );
            assert_eq!(pos, 1);
        } else {
            let expected = double(&case.value);
            let actual = result.unwrap();
            if cfg!(all(
                target_os = "linux",
                target_arch = "x86_64",
                target_env = "gnu"
            )) || !expected.is_nan()
            {
                assert_eq!(actual.to_bits(), expected.to_bits(), "{line}");
            } else {
                assert!(actual.is_nan(), "{line}");
            }
        }
    }
    assert!(tags.into_iter().all(|seen| seen));
}

#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
#[path = "support/windows_function.rs"]
mod windows_function;

/// Windows 0x2c920 and 0x2c9b0, verified with the incomplete MUL(x, _) input.
/// A trailing constant fills that slot. No complete right operand remains for ADD.
#[test]
fn appending_an_offset_preserves_the_prefix_order() {
    use gw2_rebuild::graphwar_shot_calculator::{shifted_tokens, GraphwarShotCalculator};
    use FunctionToken::*;
    let tokens = [MULTIPLY, VAR_X];
    let mut f = MathFunction::new("x*".to_owned());
    assert_eq!(f.tokens(), &tokens);
    f.add_offset(3.125);
    assert_eq!(f.tokens(), &[ADD, MULTIPLY, VAR_X, CONST(3.125)]);
    assert_eq!(f.tokens(), shifted_tokens(&tokens, 3.125));
    assert_eq!(f.to_string(), "((x*3.12)+)");
    assert_eq!(f.evaluate(2., 0., 0.), 6.25);
    f.remove_offset();
    assert_eq!(f.tokens(), &[ADD, MULTIPLY, VAR_X, CONST(3.125)]);

    let mut g = MathFunction::new("x+1".to_owned());
    let c = GraphwarShotCalculator::calculate_function_offset(&g, &[1.25, -3.], true);
    assert_eq!(c, -2.75);
    g.add_offset(c);
    assert_eq!(g.evaluate(-1.25, 0., 0.), -3.);
    g.remove_offset();
    assert_eq!(g.tokens(), &[VAR_X]);

    let h = MathFunction::from_tokens(vec![ADD, CONST(3.), CONST(5.), VAR_Y]);
    assert_eq!(h.simplify().tokens(), &[CONST(8.)]);
    assert_eq!(h.tokens(), &[ADD, CONST(3.), CONST(5.), VAR_Y]);
}

#[test]
fn removing_offsets_follows_both_images_in_place() {
    #[derive(Deserialize)]
    struct Offset {
        before: Vec<(usize, String)>,
        after: Vec<(usize, String)>,
        panic: bool,
    }

    for line in include_str!("../fixtures/function_offset_truth.jsonl").lines() {
        let case: Offset = serde_json::from_str(line).unwrap();
        let mut tokens = Vec::with_capacity(case.before.len() + 3);
        for (tag, payload) in case.before {
            let value = if tag == 17 { double(&payload) } else { 0. };
            tokens.push(FunctionToken::from_parts(Function::ALL[tag], value));
        }
        let storage = (tokens.as_ptr(), tokens.capacity());
        let mut function = MathFunction::from_tokens(tokens);
        let result = catch_unwind(std::panic::AssertUnwindSafe(|| function.remove_offset()));
        assert_eq!(result.is_err(), case.panic, "{line}");
        let after = function.into_tokens();
        assert_eq!((after.as_ptr(), after.capacity()), storage);
        assert_eq!(after.len(), case.after.len(), "{line}");
        for (tok, (tag, payload)) in after.iter().zip(case.after) {
            assert_eq!(tok.tag() as usize, tag, "{line}");
            if let FunctionToken::CONST(v) = tok {
                assert_eq!(v.to_bits(), double(&payload).to_bits(), "{line}");
            }
        }
    }
}

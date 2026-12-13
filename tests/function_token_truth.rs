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

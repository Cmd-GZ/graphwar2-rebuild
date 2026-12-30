//! Original token ABI, diagnostic formatting and single-token dispatch.
use gw2_rebuild::{function_token::FunctionToken, math_function::MathFunction};
use serde::Deserialize;
use std::mem::{align_of, size_of};
use std::panic::catch_unwind;

// Keep the fixture decoder usable when the library excludes the research helpers.
fn fixture_token(tag: usize, payload: f64) -> FunctionToken {
    use FunctionToken::*;
    let token = [
        VAR_X, VAR_Y, VAR_DY, ADD, SUBTRACT, UNARY_MINUS, MULTIPLY, DIVIDE, POW, SQRT,
        LOG, LN, EXP, ABS, SIN, COS, TAN, CONST(payload), LEFT_BRACKET, RIGHT_BRACKET,
    ][tag];
    assert_eq!(tag_of(&token), tag);
    #[cfg(not(feature = "player-build"))]
    {
        use gw2_rebuild::_scaffold::token::Function;
        let from_parts = FunctionToken::from_parts(Function::ALL[tag], payload);
        assert_eq!(from_parts.tag() as usize, tag);
        if let CONST(value) = from_parts {
            assert_eq!(value.to_bits(), payload.to_bits());
        }
        return from_parts;
    }
    #[cfg(feature = "player-build")]
    token
}

fn tag_of(token: &FunctionToken) -> usize {
    // SAFETY: repr(u64) guarantees an initialized discriminant at offset zero.
    let tag = unsafe { std::ptr::from_ref(token).cast::<u64>().read() } as usize;
    #[cfg(not(feature = "player-build"))]
    assert_eq!(token.tag() as usize, tag);
    tag
}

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

// The two pinned Mac images tail-call these symbols with unmodified operands.
// Use the fixture tags verified by macos_token_dispatch.py, independent of the Rust enum.
#[cfg(target_os = "macos")]
fn macos_import(tag: usize, a: f64, b: f64) -> Option<f64> {
    use std::hint::black_box;
    unsafe extern "C" {
        fn pow(x: f64, y: f64) -> f64;
        fn log10(x: f64) -> f64;
        fn log(x: f64) -> f64;
        fn exp(x: f64) -> f64;
        fn sin(x: f64) -> f64;
        fn cos(x: f64) -> f64;
        fn tan(x: f64) -> f64;
    }

    // SAFETY: libSystem takes one or two scalar doubles. Keep the reference call indirect.
    let unary: unsafe extern "C" fn(f64) -> f64 = match tag {
        8 => {
            let binary: unsafe extern "C" fn(f64, f64) -> f64 = pow;
            return Some(unsafe { black_box(binary)(a, b) });
        }
        10 => log10,
        11 => log,
        12 => exp,
        14 => sin,
        15 => cos,
        16 => tan,
        _ => return None,
    };
    Some(unsafe { black_box(unary)(a) })
}

#[cfg(target_os = "macos")]
fn check_macos_paths(index: usize, token: FunctionToken, a: f64, b: f64, reference: f64) {
    use FunctionToken::{CONST, POW, VAR_DY, VAR_X, VAR_Y};
    let reference = reference.to_bits();
    let vars = [VAR_X, VAR_Y, VAR_DY];
    let (left, right) = (index % 3, (index + 1) % 3);
    let mut xyz = [f64::from_bits(0x4012aabb33114455); 3];
    xyz[left] = a;
    xyz[right] = b;
    for constant in [true, false] {
        let mut seq = vec![token, if constant { CONST(a) } else { vars[left] }];
        if token == POW {
            seq.push(if constant { CONST(b) } else { vars[right] });
        }
        let [x, y, dy] = if constant { [0.0; 3] } else { xyz };
        let mut pos = 0;
        let f = MathFunction::from_tokens(seq.clone());
        let actual = f.evaluate_recursive(x, y, dy, &mut pos);
        assert_eq!(pos, seq.len());
        assert_eq!(actual.to_bits(), reference, "recursive {index} {seq:?}");
        pos = 0;
        let simplified = MathFunction::simplify_recursive(&seq, &mut pos);
        assert_eq!(pos, seq.len());
        if constant {
            let [CONST(value)] = simplified.as_slice() else {
                panic!("expected folded constant {index} {seq:?}");
            };
            assert_eq!(value.to_bits(), reference, "fold {index} {seq:?}");
        } else {
            assert_eq!(simplified, seq, "retained {index}");
        }
    }
}

#[test]
fn token_layout_and_diagnostics_follow_the_supplied_images() {
    assert_eq!(size_of::<FunctionToken>(), 16);
    assert_eq!(align_of::<FunctionToken>(), 8);
    assert_eq!(size_of::<Option<FunctionToken>>(), 16);
    #[cfg(target_os = "macos")]
    let mut imports = 0;
    let mut tags = [0; 20];
    for line in include_str!("../fixtures/function_token_truth.jsonl").lines() {
        let case: Case = serde_json::from_str(line).unwrap();
        let payload = double(&case.payload);
        let token = fixture_token(case.tag, payload);
        tags[case.tag] += 1;
        // repr(u64) defines the first eight bytes. Never read the unused payload of a unit variant.
        let ptr = std::ptr::addr_of!(token);
        assert_eq!(tag_of(&token), case.tag);
        if let FunctionToken::CONST(value) = &token {
            assert_eq!(std::ptr::addr_of!(*value) as usize - ptr as usize, 8);
            assert_eq!(value.to_bits(), payload.to_bits());
        }
        assert_eq!(format!("Invalid token {token:?}"), case.formatted);
        let result = catch_unwind(|| {
            MathFunction::evaluate_token(&token, 0.0, 0.0, 0.0, double(&case.a), double(&case.b))
        });
        if case.value == "panic" {
            let error = result.unwrap_err();
            assert_eq!(error.downcast_ref::<String>(), Some(&case.formatted));
            let mut pos = 0;
            let recursive = catch_unwind(std::panic::AssertUnwindSafe(|| {
                MathFunction::from_tokens(vec![token]).evaluate_recursive(1., 2., 3., &mut pos)
            }));
            assert_eq!(
                recursive.unwrap_err().downcast_ref::<String>(),
                Some(&case.formatted)
            );
            assert_eq!(pos, 1);
        } else {
            let expected = double(&case.value);
            let actual = result.unwrap();
            #[cfg(target_os = "macos")]
            if let Some(reference) = macos_import(case.tag, double(&case.a), double(&case.b)) {
                assert_eq!(actual.to_bits(), reference.to_bits(), "{line}");
                check_macos_paths(imports, token, double(&case.a), double(&case.b), reference);
                imports += 1;
                continue;
            }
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
    #[cfg(target_os = "macos")]
    {
        assert_eq!(imports, 28);
        // Additional signed zeros, subnormals and quiet NaN payloads from the stub probe.
        for (a, b) in [
            (1, 0x8000000000000000),
            (0x7ff9141221000ff2, 0x3fffaabbccddff11),
            (0x8000000000000000, 0x80000000000000aa),
        ] {
            for tag in [8, 10, 11, 12, 14, 15, 16] {
                let token = fixture_token(tag, 0.0);
                // Keep literal inputs opaque to the compiler, including the exponent.
                let (a, b) = std::hint::black_box((f64::from_bits(a), f64::from_bits(b)));
                let reference = macos_import(tag, a, b).unwrap();
                let direct = MathFunction::evaluate_token(&token, 0., 0., 0., a, b);
                assert_eq!(
                    direct.to_bits(),
                    reference.to_bits(),
                    "token {imports} {token:?}"
                );
                check_macos_paths(imports, token, a, b, reference);
                imports += 1;
            }
        }
        assert_eq!(imports, 49);
    }
    assert_eq!(tags[..17], [4; 17]);
    assert_eq!(tags[17..], [12, 1, 1]);
}

#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
#[path = "support/windows_function.rs"]
mod windows_function;

/// Windows 0x2c920 and 0x2c9b0, verified with the incomplete MUL(x, _) input.
/// A trailing constant fills that slot. No complete right operand remains for ADD.
#[test]
fn appending_an_offset_preserves_the_prefix_order() {
    use gw2_rebuild::graphwar_shot_calculator::GraphwarShotCalculator;
    use FunctionToken::*;
    let tokens = [MULTIPLY, VAR_X];
    let mut f = MathFunction::new("x*".to_owned());
    assert_eq!(f.tokens(), &tokens);
    f.add_offset(3.125);
    assert_eq!(f.tokens(), &[ADD, MULTIPLY, VAR_X, CONST(3.125)]);
    #[cfg(not(feature = "player-build"))]
    assert_eq!(f.tokens(), gw2_rebuild::_scaffold::sampler::shifted_tokens(&tokens, 3.125));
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

    let mut outcomes = [0; 2];
    for line in include_str!("../fixtures/function_offset_truth.jsonl").lines() {
        let case: Offset = serde_json::from_str(line).unwrap();
        let mut tokens = Vec::with_capacity(case.before.len() + 3);
        for (tag, payload) in case.before {
            let value = if tag == 17 { double(&payload) } else { 0. };
            tokens.push(fixture_token(tag, value));
        }
        let storage = (tokens.as_ptr(), tokens.capacity());
        let mut function = MathFunction::from_tokens(tokens);
        let result = catch_unwind(std::panic::AssertUnwindSafe(|| function.remove_offset()));
        assert_eq!(result.is_err(), case.panic, "{line}");
        let after = function.into_tokens();
        assert_eq!((after.as_ptr(), after.capacity()), storage);
        assert_eq!(after.len(), case.after.len(), "{line}");
        for (tok, (tag, payload)) in after.iter().zip(case.after) {
            assert_eq!(tag_of(tok), tag, "{line}");
            if let FunctionToken::CONST(v) = tok {
                assert_eq!(v.to_bits(), double(&payload).to_bits(), "{line}");
            }
        }
        outcomes[usize::from(result.is_err())] += 1;
    }
    assert_eq!(outcomes, [106, 3], "normal returns and panics");
}

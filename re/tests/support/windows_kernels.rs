//! Compare the actual Rust numerical kernels to the historical Windows run.
//! Set GW2_WINDOWS_MATH_ORACLE=dll to use those same inputs with the pinned
//! original in this process and report host drift separately (C-12).
use crate::function_math;
use std::{collections::BTreeMap, env, mem};

#[path = "windows_image.rs"]
mod windows_image;
#[path = "windows_x87.rs"]
mod windows_x87;

fn bits(field: &str) -> u64 {
    u64::from_str_radix(field, 16).unwrap()
}

#[test]
fn matches_the_direct_original_windows_math_oracle() {
    let original = match env::var("GW2_WINDOWS_MATH_ORACLE") {
        Err(env::VarError::NotPresent) => None,
        Ok(mode) if mode == "dll" => Some(windows_image::image()),
        other => panic!("invalid GW2_WINDOWS_MATH_ORACLE: {other:?}"),
    };
    // The archived COFF call series used this precision. Restore the caller
    // even on an assertion failure. The evaluator suite also checks 0x037f.
    let _precision = windows_x87::Precision::select(0x027f);
    let mut checked = 0;
    let mut drift = BTreeMap::new();
    let mut errors = BTreeMap::new();
    for line in include_str!("../../fixtures/windows_math_truth.tsv").lines() {
        if line.starts_with('#') || line.starts_with("function\t") {
            continue;
        }
        let mut fields = line.split('\t');
        let op = fields.next().unwrap();
        let a = f64::from_bits(bits(fields.next().unwrap()));
        let archived = bits(fields.next().unwrap());
        let exponent = fields.next().unwrap();
        let (actual, offset) = match op {
            "sin" => (function_math::sin(a), 0x1375fb0),
            "cos" => (function_math::cos(a), 0x13752a0),
            "tan" => (function_math::tan(a), 0x1374bd0),
            "exp" => (function_math::exp(a), 0x1375480),
            "ln" => (function_math::ln(a), 0x1375890),
            "log10" => (function_math::log10(a), 0x1374b78),
            "pow" => (function_math::powf(a, f64::from_bits(bits(exponent))), 0x1375a50),
            _ => panic!("unknown oracle function {op}"),
        };
        assert_eq!(windows_x87::x87_control_word(), 0x027f);
        let expected = match original {
            None => archived,
            Some(base) => {
                // SAFETY: windows_image verified the PE hash before loading.
                // The COFF symbols have the scalar ABIs in windows_math_probe.py.
                let live = unsafe {
                    if op == "pow" {
                        let pow: unsafe extern "C" fn(f64, f64) -> f64 =
                            mem::transmute(base.add(offset));
                        pow(a, f64::from_bits(bits(exponent)))
                    } else {
                        let unary: unsafe extern "C" fn(f64) -> f64 =
                            mem::transmute(base.add(offset));
                        unary(a)
                    }
                }
                .to_bits();
                assert_eq!(windows_x87::x87_control_word(), 0x027f);
                if live != archived {
                    *drift.entry(op).or_insert(0usize) += 1;
                }
                live
            }
        };
        if actual.to_bits() != expected {
            let n = errors.entry(op).or_insert(0usize);
            *n += 1;
            if *n <= 2 {
                eprintln!(
                    "{line}: expected {expected:016x}, got {:016x}",
                    actual.to_bits()
                );
            }
        }
        checked += 1;
    }
    assert_eq!(checked, 30106);
    if original.is_some() {
        println!("COFF entries: {checked} inputs, archived vs DLL: {drift:?}");
    }
    assert!(
        errors.is_empty(),
        "numerical kernel differences: {errors:?}"
    );
}

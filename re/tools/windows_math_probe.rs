//! Isolated test adapter; not part of the game or the original extension ABI.
//! rustc --edition 2021 --crate-type cdylib re/tools/windows_math_probe.rs -o .agent-work/windows_math_probe.dll
#[path = "../../compat/math/windows_math.rs"]
mod windows_math;

#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
#[no_mangle]
pub extern "C" fn probe_control_word() -> u16 {
    let mut result = 0u16;
    // SAFETY: FNSTCW writes one live u16 and does not change the x87 environment.
    unsafe {
        core::arch::asm!(
            "fnstcw word ptr [{output}]",
            output = in(reg) &mut result,
            options(nostack, preserves_flags),
        );
    }
    result
}

#[no_mangle]
pub extern "C" fn probe_sin(value: f64) -> f64 {
    windows_math::sin(value)
}

#[no_mangle]
pub extern "C" fn probe_cos(value: f64) -> f64 {
    windows_math::cos(value)
}

#[no_mangle]
pub extern "C" fn probe_tan(value: f64) -> f64 {
    windows_math::tan(value)
}

#[no_mangle]
pub extern "C" fn probe_exp(value: f64) -> f64 {
    windows_math::exp(value)
}

#[no_mangle]
pub extern "C" fn probe_ln(value: f64) -> f64 {
    windows_math::ln(value)
}

#[no_mangle]
pub extern "C" fn probe_log10(value: f64) -> f64 {
    windows_math::log10(value)
}

#[no_mangle]
pub extern "C" fn probe_pow(value: f64, exponent: f64) -> f64 {
    windows_math::pow(value, exponent)
}

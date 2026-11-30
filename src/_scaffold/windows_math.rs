//! Runtime compatibility, not an original game module.
//!
//! The Windows fixture bundles MinGW x87 kernels and imports system MSVCRT.
//! UCRT differs in rounding, integer powers and NaN payloads. Direct original-DLL
//! comparisons are recorded in fixtures/windows_math_truth.tsv.
//! This module preserves numerical return bits, not CRT errno/matherr hooks or
//! floating-point exception flags. The x87 kernels inherit the caller's control
//! word, restoring it after temporarily selecting truncation for FRNDINT.

/*
 Adapted to Rust/x87 inline assembly on 2026-11-29 from mingw-w64 v12.0.0
 math/x86/{exp.def.h,log.def.h,pow.def.h}; original control-flow and numeric
 constants verified against graphwarrust.dll RVAs 0x1375480/0x1375890/0x1375a50.
 Changed: Rust bit classification, no errno/matherr hooks, balanced inline asm.
 The independent internal_logl.S/log2l.S/exp2l.S helpers are public domain.

 This Software is provided under the Zope Public License (ZPL) Version 2.1.

 Copyright (c) 2009, 2010 by the mingw-w64 project

 See the AUTHORS file for the list of contributors to the mingw-w64 project.

 This license has been certified as open source. It has also been designated
 as GPL compatible by the Free Software Foundation (FSF).

 Redistribution and use in source and binary forms, with or without
 modification, are permitted provided that the following conditions are met:

   1. Redistributions in source code must retain the accompanying copyright
      notice, this list of conditions, and the following disclaimer.
   2. Redistributions in binary form must reproduce the accompanying
      copyright notice, this list of conditions, and the following disclaimer
      in the documentation and/or other materials provided with the
      distribution.
   3. Names of the copyright holders must not be used to endorse or promote
      products derived from this software without prior written permission
      from the copyright holders.
   4. The right to distribute this software or to use it for any purpose does
      not give you the right to use Servicemarks (sm) or Trademarks (tm) of
      the copyright holders. Use of them is covered by separate agreement
      with the copyright holders.
   5. If any files are modified, you must cause the modified files to carry
      prominent notices stating that you changed the files and the date of
      any change.

 Disclaimer

 THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS ``AS IS'' AND ANY EXPRESSED
 OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES
 OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO
 EVENT SHALL THE COPYRIGHT HOLDERS BE LIABLE FOR ANY DIRECT, INDIRECT,
 INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
 LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA,
 OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF
 LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING
 NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE,
 EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
*/

// The underlying x87 kernels are also public-domain MinGW-w64 routines:
// mingw-w64-crt/math/x86/{sinl_internal.S,cosl_internal.S}.
#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
macro_rules! x87_trig {
    ($value:expr, $instruction:literal) => {{
    let value = $value;
    let bits = value.to_bits();
    if bits & 0x7ff0_0000_0000_0000 == 0x7ff0_0000_0000_0000 {
        // The original wrappers preserve NaN payloads; infinities return +qNaN.
        return if bits & 0x000f_ffff_ffff_ffff != 0 { value }
            else { f64::from_bits(0x7ff8_0000_0000_0000) };
    }
    let mut result = 0.0;
    // SAFETY: both pointers name live f64 locals. Every path balances the x87
    // stack; AX and both potentially touched x87 registers are declared clobbered.
    unsafe {
        core::arch::asm!(
            "fld qword ptr [{input}]",
            $instruction,
            "fnstsw ax",
            "test ax, 0x400",
            "jz 3f",
            "fldpi",
            "fadd st(0), st(0)",
            "fxch st(1)",
            "2:",
            "fprem1",
            "fnstsw ax",
            "test ax, 0x400",
            "jnz 2b",
            "fstp st(1)",
            $instruction,
            "3:",
            "fstp qword ptr [{output}]",
            input = in(reg) &value,
            output = in(reg) &mut result,
            out("ax") _,
            out("st(0)") _,
            out("st(1)") _,
            options(nostack),
        );
    }
    result
    }};
}

/// Original Windows x64 numerical result; CRT errno/matherr hooks are not exposed.
#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
pub(crate) fn sin(value: f64) -> f64 {
    x87_trig!(value, "fsin")
}

#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
pub(crate) fn cos(value: f64) -> f64 {
    x87_trig!(value, "fcos")
}

#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
pub(crate) fn sin(value: f64) -> f64 {
    value.sin()
}

#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
pub(crate) fn cos(value: f64) -> f64 {
    value.cos()
}

#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
type MathFn = unsafe extern "C" fn(f64) -> f64;

/// Resolve the same system CRT imports used by the original Windows evaluator.
#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
fn system_math(name: &'static [u8]) -> MathFn {
    #[link(name = "kernel32")]
    extern "system" {
        fn LoadLibraryExA(
            name: *const u8,
            file: *mut core::ffi::c_void,
            flags: u32,
        ) -> *mut core::ffi::c_void;
        fn GetProcAddress(
            module: *mut core::ffi::c_void,
            name: *const u8,
        ) -> *mut core::ffi::c_void;
    }
    // SAFETY: load only the Windows system DLL; keep it loaded for the cached
    // pointer's process lifetime. Both original imports have this exact C ABI.
    unsafe {
        let module = LoadLibraryExA(b"msvcrt.dll\0".as_ptr(), core::ptr::null_mut(), 0x800);
        assert!(!module.is_null(), "Windows system MSVCRT is missing");
        let symbol = GetProcAddress(module, name.as_ptr());
        assert!(
            !symbol.is_null(),
            "Windows system MSVCRT math import is missing"
        );
        core::mem::transmute::<*mut core::ffi::c_void, MathFn>(symbol)
    }
}

/// Both original evaluator tangent arms tail-call the system MSVCRT import.
#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
pub(crate) fn tan(value: f64) -> f64 {
    static FUNCTION: std::sync::OnceLock<MathFn> = std::sync::OnceLock::new();
    let function = FUNCTION.get_or_init(|| system_math(b"tan\0"));
    // SAFETY: system_math resolved the original C ABI function.
    unsafe { function(value) }
}

/// Original RVA 0x1374b78 is a system MSVCRT log10 import thunk.
#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
pub(crate) fn log10(value: f64) -> f64 {
    static FUNCTION: std::sync::OnceLock<MathFn> = std::sync::OnceLock::new();
    let function = FUNCTION.get_or_init(|| system_math(b"log10\0"));
    // SAFETY: system_math resolved the original C ABI function.
    unsafe { function(value) }
}

#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
pub(crate) fn tan(value: f64) -> f64 {
    value.tan()
}

/// Original exp RVA 0x1375480, including the split-constant x87 kernel.
#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
pub(crate) fn exp(value: f64) -> f64 {
    let magnitude = value.to_bits() & 0x7fff_ffff_ffff_ffff;
    if magnitude > 0x7ff0_0000_0000_0000 {
        return value;
    }
    if magnitude == 0 {
        return 1.0;
    }
    if value > f64::from_bits(0x4086_2e42_fefa_39ef) {
        return f64::INFINITY;
    }
    if value < f64::from_bits(0xc087_4910_d52d_3051) {
        return 0.0;
    }
    // Preserve the original 80-bit constants; c1 is not a binary64 value.
    let c0: [u8; 10] = [0, 0, 0, 0, 0, 0, 0xaa, 0xb8, 0xff, 0x3f];
    let c1: [u8; 10] = [0x20, 0xfa, 0xee, 0xc2, 0x5f, 0x70, 0xa5, 0xec, 0xed, 0x3f];
    let mut control = [0u16; 2];
    let mut result = 0.0;
    // SAFETY: all memory operands name live locals; every x87 stack entry is
    // removed and the caller's control word is restored before the arithmetic.
    unsafe {
        core::arch::asm!(
            "fld qword ptr [{input}]",
            "fldl2e",
            "fmul st(0), st(1)",
            "fnstcw word ptr [{control} + 2]",
            "mov ax, word ptr [{control} + 2]",
            "or ax, 0xc00",
            "mov word ptr [{control}], ax",
            "fldcw word ptr [{control}]",
            "frndint",
            "fld st(1)",
            "frndint",
            "fldcw word ptr [{control} + 2]",
            "fld st(1)",
            "fld tbyte ptr [{c0}]",
            "fld st(2)",
            "fmul st(0), st(1)",
            "fsubrp st(2), st(0)",
            "fld st(4)",
            "fsub st(0), st(3)",
            "fmulp st(1), st(0)",
            "faddp st(1), st(0)",
            "fld tbyte ptr [{c1}]",
            "fmul st(0), st(4)",
            "faddp st(1), st(0)",
            "f2xm1",
            "fld1",
            "faddp st(1), st(0)",
            "fstp st(1)",
            "fscale",
            "fstp st(1)",
            "fstp st(1)",
            "fstp qword ptr [{output}]",
            input = in(reg) &value,
            output = in(reg) &mut result,
            control = in(reg) &mut control,
            c0 = in(reg) &c0,
            c1 = in(reg) &c1,
            out("ax") _,
            out("st(0)") _, out("st(1)") _, out("st(2)") _,
            out("st(3)") _, out("st(4)") _, out("st(5)") _,
            options(nostack),
        );
    }
    result
}

/// Original log RVA 0x1375890 and __logl_internal RVA 0x1378a80.
#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
pub(crate) fn ln(value: f64) -> f64 {
    let bits = value.to_bits();
    let magnitude = bits & 0x7fff_ffff_ffff_ffff;
    if magnitude == 0 {
        return f64::NEG_INFINITY;
    }
    if magnitude > 0x7ff0_0000_0000_0000 {
        return value;
    }
    if bits >> 63 != 0 {
        return f64::from_bits(0x7ff8_0000_0000_0000);
    }
    if magnitude == 0x7ff0_0000_0000_0000 {
        return f64::INFINITY;
    }
    let one = 1.0f64;
    let limit = 0.29f64;
    let mut result = 0.0;
    // SAFETY: valid f64 operands and balanced x87 stack on both branch paths.
    unsafe {
        core::arch::asm!(
            "fldln2",
            "fld qword ptr [{input}]",
            "fld st(0)",
            "fsub qword ptr [{one}]",
            "fld st(0)",
            "fabs",
            "fcomp qword ptr [{limit}]",
            "fnstsw ax",
            "test ah, 0x45",
            "jz 2f",
            "fstp st(1)",
            "fyl2xp1",
            "jmp 3f",
            "2:",
            "fstp st(0)",
            "fyl2x",
            "3:",
            "fstp qword ptr [{output}]",
            input = in(reg) &value,
            output = in(reg) &mut result,
            one = in(reg) &one,
            limit = in(reg) &limit,
            out("ax") _,
            out("st(0)") _, out("st(1)") _, out("st(2)") _, out("st(3)") _,
            options(nostack),
        );
    }
    result
}

/// Original __powi RVA 0x1376110, for finite nonzero bases and nonzero n.
#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
fn integer_power(value: f64, n: i32) -> f64 {
    let magnitude = value.abs();
    let odd = n & 1 != 0;
    let mut exponent = n.unsigned_abs();
    let mut power = value;
    let mut result = if odd { magnitude } else { 1.0 };
    exponent >>= 1;
    let remaining = exponent;
    while exponent != 0 {
        power *= power;
        if exponent & 1 != 0 {
            result *= power;
        }
        exponent >>= 1;
    }
    if n < 0 {
        if result.is_infinite() && magnitude > 1.0 {
            // Original negative-exponent overflow branch recomputes from 1/|x|;
            // a reciprocal of the overflowed intermediate loses subnormal bits.
            power = 1.0 / magnitude;
            result = if odd { power } else { 1.0 };
            exponent = remaining;
            while exponent != 0 {
                power *= power;
                if exponent & 1 != 0 {
                    result *= power;
                }
                exponent >>= 1;
            }
        } else {
            result = 1.0 / result;
        }
    }
    if value.is_sign_negative() && odd {
        -result
    } else {
        result
    }
}

/// Original pow RVA 0x1375a50; generic log2l/exp2l intermediates stay on x87.
#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
pub(crate) fn pow(value: f64, exponent: f64) -> f64 {
    if exponent == 0.0 || value == 1.0 {
        return 1.0;
    }
    if value.is_nan() {
        return value;
    }
    if exponent.is_nan() {
        return exponent;
    }
    let magnitude = value.abs();
    if exponent.is_infinite() {
        return if magnitude == 1.0 {
            1.0
        } else if (magnitude > 1.0) != exponent.is_sign_negative() {
            f64::INFINITY
        } else {
            0.0
        };
    }
    let integer = exponent.trunc() == exponent;
    let odd = integer && (exponent * 0.5).trunc() != exponent * 0.5;
    if magnitude == 0.0 || magnitude.is_infinite() {
        let result = if (magnitude == 0.0) != exponent.is_sign_negative() {
            0.0
        } else {
            f64::INFINITY
        };
        return if value.is_sign_negative() && odd {
            -result
        } else {
            result
        };
    }
    if !integer {
        if value.is_sign_negative() {
            return f64::from_bits(0xfff8_0000_0000_0000);
        }
        if exponent == 0.5 {
            let mut result = 0.0;
            // SAFETY: original FSQRT branch, one live input/output, balanced stack.
            unsafe {
                core::arch::asm!(
                    "fld qword ptr [{input}]",
                    "fsqrt",
                    "fstp qword ptr [{output}]",
                    input = in(reg) &value,
                    output = in(reg) &mut result,
                    out("st(0)") _,
                    options(nostack),
                );
            }
            return result;
        }
    } else if exponent >= i32::MIN as f64 && exponent <= i32::MAX as f64 {
        return integer_power(value, exponent as i32);
    }
    let limit = 0.29f64;
    let mut control = [0u16; 2];
    let mut result = 0.0;
    // SAFETY: finite nonzero magnitude has finite log2, and multiplication by
    // finite binary64 exponent cannot overflow the x87 exponent range. All x87
    // entries are removed, with no intermediate binary64 rounding or CW changes.
    unsafe {
        core::arch::asm!(
            "fld1",
            "fld qword ptr [{input}]",
            "fld st(0)",
            "fsub st(0), st(2)",
            "fld st(0)",
            "fabs",
            "fcomp qword ptr [{limit}]",
            "fnstsw ax",
            "test ah, 0x45",
            "jz 2f",
            "fstp st(1)",
            "fyl2xp1",
            "jmp 3f",
            "2:",
            "fstp st(0)",
            "fyl2x",
            "3:",
            "fmul qword ptr [{exponent}]",
            "fld st(0)",
            "fnstcw word ptr [{control} + 2]",
            "mov ax, word ptr [{control} + 2]",
            "or ax, 0xc00",
            "mov word ptr [{control}], ax",
            "fldcw word ptr [{control}]",
            "frndint",
            "fldcw word ptr [{control} + 2]",
            "fsub st(1), st(0)",
            "fxch st(1)",
            "f2xm1",
            "fld1",
            "faddp st(1), st(0)",
            "fscale",
            "fstp st(1)",
            "fstp qword ptr [{output}]",
            input = in(reg) &magnitude,
            exponent = in(reg) &exponent,
            output = in(reg) &mut result,
            control = in(reg) &mut control,
            limit = in(reg) &limit,
            out("ax") _,
            out("st(0)") _, out("st(1)") _, out("st(2)") _, out("st(3)") _,
            options(nostack),
        );
    }
    if value.is_sign_negative() && odd {
        -result
    } else {
        result
    }
}

#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
pub(crate) fn exp(value: f64) -> f64 {
    value.exp()
}

#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
pub(crate) fn ln(value: f64) -> f64 {
    value.ln()
}

#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
pub(crate) fn log10(value: f64) -> f64 {
    value.log10()
}

#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
pub(crate) fn pow(value: f64, exponent: f64) -> f64 {
    value.powf(exponent)
}

#[cfg(all(test, target_os = "windows", target_arch = "x86_64"))]
mod tests {
    #[test]
    fn matches_the_direct_original_windows_math_oracle() {
        let mut checked = 0;
        for line in include_str!("../../fixtures/windows_math_truth.tsv").lines() {
            if line.starts_with('#') || line.starts_with("function\t") {
                continue;
            }
            let fields: Vec<_> = line.split('\t').collect();
            let input = f64::from_bits(u64::from_str_radix(fields[1], 16).unwrap());
            let expected = u64::from_str_radix(fields[2], 16).unwrap();
            let actual = match fields[0] {
                "sin" => super::sin(input),
                "cos" => super::cos(input),
                "tan" => super::tan(input),
                "exp" => super::exp(input),
                "ln" => super::ln(input),
                "log10" => super::log10(input),
                "pow" => {
                    let exponent = f64::from_bits(u64::from_str_radix(fields[3], 16).unwrap());
                    super::pow(input, exponent)
                }
                other => panic!("Unexpected oracle function {other}"),
            };
            assert_eq!(
                actual.to_bits(),
                expected,
                "{}({:016x})",
                fields[0],
                input.to_bits()
            );
            checked += 1;
        }
        assert_eq!(checked, 30106);
    }
}

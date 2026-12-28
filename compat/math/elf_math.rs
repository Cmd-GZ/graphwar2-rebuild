//! Match the Linux x86-64 game's libm imports.
//! `objdump -T libgraphwarrust.so` shows GLIBC_2.2.5 for all three. Newer toolchains
//! pick GLIBC_2.29 by default, which changes the sign of ln(-2.5)'s NaN.

#[link(name = "m")]
unsafe extern "C" {
    #[link_name = "log@GLIBC_2.2.5"]
    fn log_abi(x: f64) -> f64;
    #[link_name = "exp@GLIBC_2.2.5"]
    fn exp_abi(x: f64) -> f64;
    #[link_name = "pow@GLIBC_2.2.5"]
    fn pow_abi(x: f64, y: f64) -> f64;
}

// These libm entry points take scalars only, including ±0, ±inf and NaNs.
#[inline]
pub(crate) fn ln(x: f64) -> f64 {
    unsafe { log_abi(x) }
}

#[inline]
pub(crate) fn exp(x: f64) -> f64 {
    unsafe { exp_abi(x) }
}

#[inline]
pub(crate) fn pow(x: f64, y: f64) -> f64 {
    unsafe { pow_abi(x, y) }
}

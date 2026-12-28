//! Build compatibility for the platform math ABI used by function evaluation.

#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
mod windows_math;
#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
pub(crate) use windows_math::{cos, exp, ln, log10, pow as powf, sin, tan};

#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
mod elf_math;
#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
pub(crate) use elf_math::{exp, ln, pow as powf};

#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
#[inline]
pub(crate) fn sin(value: f64) -> f64 {
    value.sin()
}

#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
#[inline]
pub(crate) fn cos(value: f64) -> f64 {
    value.cos()
}

#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
#[inline]
pub(crate) fn tan(value: f64) -> f64 {
    value.tan()
}

#[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
#[inline]
pub(crate) fn log10(value: f64) -> f64 {
    value.log10()
}

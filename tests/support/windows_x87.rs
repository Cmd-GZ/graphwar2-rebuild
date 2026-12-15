//! Shared by the Rust tests and the standalone Windows oracle.
//! Build this file alone as a cdylib to control the probe's calling thread.
//! This code is never linked into the client.
#![cfg(all(target_os = "windows", target_arch = "x86_64"))]

#[no_mangle]
pub extern "C" fn x87_control_word() -> u16 {
    let mut word = 0u16;
    // SAFETY: FNSTCW writes two bytes and leaves the floating point stack alone.
    unsafe { core::arch::asm!("fnstcw word ptr [{}]", in(reg) &mut word, options(nostack)) };
    word
}

fn load(word: u16) {
    // SAFETY: the word is live and selects a test setting or restores the caller.
    unsafe { core::arch::asm!("fldcw word ptr [{}]", in(reg) &word, options(nostack)) };
}

#[no_mangle]
pub extern "C" fn x87_select(word: u16) -> u16 {
    if matches!(word, 0x027f | 0x037f) {
        load(word);
    }
    x87_control_word()
}

#[cfg(test)]
pub struct Precision(u16);

#[cfg(test)]
impl Precision {
    pub fn select(word: u16) -> Self {
        let guard = Self(x87_control_word());
        assert!(matches!(word, 0x027f | 0x037f));
        assert_eq!(x87_select(word), word);
        guard
    }
}

#[cfg(test)]
impl Drop for Precision {
    fn drop(&mut self) {
        load(self.0);
    }
}

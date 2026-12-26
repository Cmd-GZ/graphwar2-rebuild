//! Keep allocation, stack unwinding and stdout locking out of asynchronous callbacks.

use libc::{c_int, sigaction, SIGUSR1, SIGUSR2};
use std::mem::MaybeUninit;
use std::sync::atomic::{AtomicUsize, Ordering::Relaxed};
use std::sync::Mutex;

const SIGNALS: [c_int; 2] = [SIGUSR1, SIGUSR2];
static SAVED: Mutex<[Option<sigaction>; 2]> = Mutex::new([None, None]);

// A leading 1 followed by one bit per request in arrival order. Drop new
// requests on overflow rather than blocking an interrupted thread.
static PENDING: AtomicUsize = AtomicUsize::new(1);

extern "C" fn record(signal: c_int) {
    let bit = match signal {
        SIGUSR1 => 0,
        SIGUSR2 => 1,
        _ => return,
    };
    let _ = PENDING.try_update(Relaxed, Relaxed, |queue| {
        (queue <= usize::MAX >> 1).then_some((queue << 1) | bit)
    });
}

fn action(signal: c_int) -> Option<sigaction> {
    let mut current = MaybeUninit::uninit();
    // SAFETY: a successful query initializes the output action.
    unsafe {
        if sigaction(signal, std::ptr::null(), current.as_mut_ptr()) != 0 {
            return None;
        }
        Some(current.assume_init())
    }
}

pub(crate) fn install() {
    let handler = record as *const () as libc::sighandler_t;
    let mut saved = SAVED.lock().unwrap();
    for (signal, slot) in SIGNALS.into_iter().zip(saved.iter_mut()) {
        let Some(old) = action(signal) else { continue };
        if old.sa_sigaction != handler {
            // SAFETY: the C callback touches only a lock-free atomic. Save the
            // whole disposition, including the host's mask and action flags.
            if unsafe { libc::signal(signal, handler) } != libc::SIG_ERR {
                *slot = Some(old);
            }
        }
    }
}

pub(crate) fn dispatch(handler: extern "C" fn(c_int)) {
    if PENDING.load(Relaxed) == 1 {
        return;
    }
    let queue = PENDING.swap(1, Relaxed);
    let len = usize::BITS - queue.leading_zeros() - 1;
    for shift in (0..len).rev() {
        handler(SIGNALS[(queue >> shift) & 1]);
    }
}

pub(crate) fn restore() {
    let handler = record as *const () as libc::sighandler_t;
    let mut saved = SAVED.lock().unwrap();
    for (signal, slot) in SIGNALS.into_iter().zip(saved.iter_mut()) {
        let Some(old) = slot.take() else { continue };
        if action(signal).is_some_and(|a| a.sa_sigaction == handler) {
            // SAFETY: old came from sigaction for this signal. Leave a later
            // replacement alone when the extension shuts down.
            unsafe { sigaction(signal, &old, std::ptr::null_mut()) };
        }
    }
    PENDING.store(1, Relaxed);
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../../re/scaffold/unit_tests/linux_signals.rs"]
mod tests;

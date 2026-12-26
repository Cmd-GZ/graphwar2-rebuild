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

#[cfg(test)]
mod tests {
    use super::*;
    use std::process::Command;

    #[test]
    fn delivery_and_restore() {
        // Only the subprocess changes process-wide dispositions or calls raise.
        const CHILD: &str = "GW2_TEST_SIGNAL_CHILD";
        if std::env::var_os(CHILD).is_none() {
            let child = Command::new(std::env::current_exe().unwrap())
                .args([
                    "--exact",
                    "_scaffold::linux_signals::tests::delivery_and_restore",
                    "--nocapture",
                ])
                .env(CHILD, "1")
                .env("RUST_BACKTRACE", "0")
                .output()
                .unwrap();
            let stdout = String::from_utf8(child.stdout).unwrap();
            assert!(
                child.status.success(),
                "{stdout}\n{}",
                String::from_utf8_lossy(&child.stderr)
            );
            let msgs: Vec<_> = stdout
                .lines()
                .filter(|s| s.starts_with("Signal "))
                .collect();
            assert_eq!(msgs, ["Signal 12", "Signal 10", "Signal 10"]);
            assert_eq!(stdout.matches("Backtrace: ").count(), 3);
            assert!(!stdout.contains("disabled backtrace"));
            assert!(stdout.find("raised").unwrap() < stdout.find("Signal 12").unwrap());
            return;
        }

        // SAFETY: these dispositions apply only to the short-lived child.
        unsafe {
            libc::signal(SIGUSR1, libc::SIG_IGN);
            libc::signal(SIGUSR2, libc::SIG_DFL);
        }
        install();
        install();
        for signal in [SIGUSR2, SIGUSR1, SIGUSR1] {
            // SAFETY: the handler is installed on this child only.
            assert_eq!(unsafe { libc::raise(signal) }, 0);
        }
        println!("raised");
        dispatch(crate::backtracer::signal_handler);
        dispatch(crate::backtracer::signal_handler);

        // Fill every position, then verify overflow preserves outstanding work.
        for _ in 1..usize::BITS {
            record(SIGUSR1);
        }
        let full = 1usize << (usize::BITS - 1);
        assert_eq!(PENDING.load(Relaxed), full);
        record(SIGUSR2);
        assert_eq!(PENDING.load(Relaxed), full);

        // A new owner supersedes us on the second signal.
        unsafe { libc::signal(SIGUSR2, libc::SIG_IGN) };
        restore();
        restore();
        assert_eq!(PENDING.load(Relaxed), 1);
        for signal in SIGNALS {
            assert_eq!(action(signal).unwrap().sa_sigaction, libc::SIG_IGN);
        }
        install();
        restore();
        assert_eq!(action(SIGUSR2).unwrap().sa_sigaction, libc::SIG_IGN);
    }
}

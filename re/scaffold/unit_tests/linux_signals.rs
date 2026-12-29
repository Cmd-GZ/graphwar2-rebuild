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
                "linux_signals::tests::delivery_and_restore",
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
    dispatch(crate::backtracer::handle_interrupt);
    dispatch(crate::backtracer::handle_interrupt);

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

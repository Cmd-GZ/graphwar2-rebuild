use super::*;
use std::sync::{Arc, mpsc};

#[test]
fn receiver_can_disappear_before_the_first_clock_read() {
    let workers = Arc::new(Registry::default());
    workers.start();
    let (tx, rx) = mpsc::channel();
    let (result, done) = mpsc::channel();
    let registry = workers.clone();
    let thread = thread::spawn(move || {
        rx.recv().unwrap();
        let mut now = registry.clock();
        let start = now();
        result.send((start, now())).unwrap();
    });
    workers.retire(thread);
    tx.send(()).unwrap();
    let (first, next) = done.recv().unwrap();
    assert_eq!(first, Duration::ZERO);
    assert_eq!(next, Duration::MAX);
    // An unrelated active turn still has its normal budget.
    let mut active = workers.clock();
    assert_eq!(active(), Duration::ZERO);
    assert_ne!(active(), Duration::MAX);
    workers.shutdown();
}

#[test]
fn shutdown_waits_outside_the_lock_and_can_restart() {
    let workers = Arc::new(Registry::default());
    workers.start();
    let (result, done) = mpsc::channel();
    let registry = workers.clone();
    let thread = thread::spawn(move || {
        while !matches!(*registry.0.lock().unwrap(), Workers::Closing) {
            thread::yield_now();
        }
        result.send(()).unwrap();
    });
    workers.retire(thread);
    workers.shutdown();
    assert_eq!(done.try_recv(), Ok(()));
    workers.shutdown();
    workers.start();
    assert!(!workers.cancelled(thread::current().id()));
}

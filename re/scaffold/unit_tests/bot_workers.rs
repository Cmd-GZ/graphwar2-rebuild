use super::*;
use std::sync::{mpsc, Arc};
use std::thread;

const TIMEOUT: Duration = Duration::from_secs(3);

fn check_retired_search(already_started: bool) {
    let workers = Arc::new(Registry::default());
    workers.start();
    let (ready, started) = mpsc::channel();
    let (resume, gate) = mpsc::channel();
    let (result, done) = mpsc::channel();
    let registry = workers.clone();
    let thread = thread::spawn(move || {
        if !already_started {
            gate.recv_timeout(TIMEOUT).unwrap();
        }
        let before = Instant::now();
        let mut now = registry.clock();
        let start = now();
        if already_started {
            ready.send(()).unwrap();
            gate.recv_timeout(TIMEOUT).unwrap();
        }
        result
            .send((start, now(), now(), before.elapsed()))
            .unwrap();
    });
    if already_started {
        started.recv_timeout(TIMEOUT).unwrap();
    }
    workers.retire(thread);
    resume.send(()).unwrap();
    let (first, next, last, elapsed) = done.recv_timeout(TIMEOUT).unwrap();
    assert_eq!(first, Duration::ZERO);
    assert!(
        next <= last && last <= elapsed,
        "{next:?} / {last:?} > {elapsed:?}"
    );
    // An unrelated active turn still has its normal budget.
    let mut active = workers.clock();
    assert_eq!(active(), Duration::ZERO);
    assert_ne!(active(), Duration::MAX);
    workers.shutdown();
}

#[test]
fn receiver_can_disappear_before_the_first_clock_read() {
    check_retired_search(false);
}

#[test]
fn receiver_can_disappear_during_a_search() {
    check_retired_search(true);
}

#[test]
fn shutdown_waits_outside_the_lock_and_can_restart() {
    let workers = Arc::new(Registry::default());
    workers.start();
    let (ready, started) = mpsc::channel();
    let (result, done) = mpsc::channel();
    let registry = workers.clone();
    let thread = thread::spawn(move || {
        let mut active = registry.clock();
        let start = active();
        ready.send(()).unwrap();
        let deadline = Instant::now() + TIMEOUT;
        while !matches!(*registry.0.lock().unwrap(), Workers::Closing) {
            assert!(Instant::now() < deadline);
            thread::yield_now();
        }
        let mut late = registry.clock();
        result.send((start, active(), late(), late())).unwrap();
    });
    started.recv_timeout(TIMEOUT).unwrap();
    workers.retire(thread);
    workers.start(); // Repeated initialization must preserve outstanding handles.
    workers.shutdown();
    let (first, next, late_first, late_next) = done.try_recv().unwrap();
    assert_eq!((first, next), (Duration::ZERO, Duration::MAX));
    assert_eq!((late_first, late_next), (Duration::ZERO, Duration::MAX));
    workers.shutdown();
    workers.start();
    let mut active = workers.clock();
    assert_eq!(active(), Duration::ZERO);
    assert_ne!(active(), Duration::MAX);
}

#[test]
fn completed_workers_are_reaped_without_propagating_a_panic() {
    let workers = Registry::default();
    workers.start();
    for handle in [thread::spawn(|| {}), thread::spawn(|| panic!("worker"))] {
        let deadline = Instant::now() + TIMEOUT;
        while !handle.is_finished() {
            assert!(Instant::now() < deadline);
            thread::yield_now();
        }
        workers.retire(handle);
        assert!(matches!(&*workers.0.lock().unwrap(), Workers::Running(p) if p.is_empty()));
    }
    workers.shutdown();
}

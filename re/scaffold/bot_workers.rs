//! A dynamically loaded extension must not leave threads executing its code
//! after dlclose. This lifetime fence belongs to the host, not the original
//! bot state machine. Successful turns still receive and join in handle_tick.

use std::sync::Mutex;
use std::thread::{self, JoinHandle, ThreadId};
use std::time::{Duration, Instant};

#[derive(Default)]
enum Workers {
    #[default]
    Inactive,
    Running(Vec<JoinHandle<()>>),
    Closing,
}

pub(crate) static WORKERS: Registry = Registry(Mutex::new(Workers::Inactive));

#[derive(Default)]
pub(crate) struct Registry(Mutex<Workers>);

impl Registry {
    pub(crate) fn start(&self) {
        let mut workers = self.0.lock().unwrap();
        if !matches!(*workers, Workers::Running(_)) {
            *workers = Workers::Running(Vec::new());
        }
    }

    /// The receiver has gone away. Do not block the scene or join with a
    /// manager lock held. Preserve the handles even if the client is replaced.
    pub(crate) fn retire(&self, handle: JoinHandle<()>) {
        let mut workers = self.0.lock().unwrap();
        match &mut *workers {
            Workers::Inactive => return, // e.g. a library test without Godot
            Workers::Running(pending) => {
                pending.push(handle);
                // Only completed workers may be joined between turns.
                let mut done = Vec::new();
                let mut i = 0;
                while i < pending.len() {
                    if pending[i].is_finished() {
                        done.push(pending.swap_remove(i));
                    } else {
                        i += 1;
                    }
                }
                drop(workers);
                for thread in done {
                    let _ = thread.join();
                }
            }
            Workers::Closing => {
                drop(workers);
                let _ = handle.join();
            }
        }
    }

    fn cancelled(&self, id: ThreadId) -> bool {
        match &*self.0.lock().unwrap() {
            Workers::Inactive => false,
            Workers::Running(pending) => pending.iter().any(|h| h.thread().id() == id),
            Workers::Closing => true,
        }
    }

    /// Both searches read an initial timestamp and then check the budget at
    /// generation boundaries. Expire only a discarded job or a closing host.
    /// Keep the initial read real even if the receiver was dropped before the
    /// new thread started. MAX - MAX would otherwise disable the timeout.
    pub(crate) fn clock(&self) -> impl FnMut() -> Duration + '_ {
        let id = thread::current().id();
        let mut start = None;
        move || {
            if start.is_some() && self.cancelled(id) {
                return Duration::MAX;
            }
            let now = Instant::now();
            now.duration_since(*start.get_or_insert(now))
        }
    }

    pub(crate) fn shutdown(&self) {
        let old = std::mem::replace(&mut *self.0.lock().unwrap(), Workers::Closing);
        if let Workers::Running(pending) = old {
            for thread in pending {
                let _ = thread.join();
            }
        }
    }
}

#[cfg(test)]
mod tests {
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
}

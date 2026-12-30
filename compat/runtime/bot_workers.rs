//! A dynamically loaded extension must not leave threads executing its code
//! after dlclose. This lifetime fence belongs to the host, not the original
//! bot state machine. Successful turns still receive and join in handle_tick.

use std::sync::Mutex;
use std::thread::JoinHandle;
#[cfg(not(feature = "player-build"))]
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

    /// Keep unclaimed handles across client changes. While running, only
    /// wait for workers that have already finished.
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

    pub(crate) fn is_closing(&self) -> bool {
        matches!(*self.0.lock().unwrap(), Workers::Closing)
    }

    /// Retiring a handle leaves its search budget intact. Only unloading
    /// expires the next generation. Always read a real start time first so
    /// the elapsed time cannot become MAX - MAX.
    #[cfg(not(feature = "player-build"))]
    pub(crate) fn clock(&self) -> impl FnMut() -> Duration + '_ {
        let mut start = None;
        move || {
            if start.is_some() && self.is_closing() {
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

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../../re/scaffold/unit_tests/bot_workers.rs"]
mod tests;

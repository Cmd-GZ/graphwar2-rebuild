//! Process-wide monotonic unique ID generator (`GraphwarIdMaker`).

use std::sync::atomic::{AtomicU32, Ordering};

/// Zero-sized unique ID generator backed by a process-wide atomic counter.
pub struct GraphwarIdMaker;

impl GraphwarIdMaker {
    /// Returns the next unique ID, starting at `1` and wrapping on `u32` overflow.
    pub fn get_unique_id() -> u32 {
        static CURRENT_ID: AtomicU32 = AtomicU32::new(1);
        #[cfg(any(not(feature = "player-build"), target_os = "windows"))]
        if let Some(id) = crate::_scaffold::id_probe::take() {
            return id;
        }
        CURRENT_ID.fetch_add(1, Ordering::Relaxed)
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_id_maker.rs"]
mod tests;

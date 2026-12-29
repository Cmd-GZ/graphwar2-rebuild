//! Reverse-engineering audit metadata for `graphwar_target_manager`.

use crate::graphwar_event::Event;
use crate::graphwar_target_manager::GraphwarTargetManager;

impl GraphwarTargetManager {
    /// Drain queued event tags when the manager is detached for standalone unit tests.
    pub fn take_outbox(&mut self) -> Vec<Event> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut().drain_tags()
    }

    /// Number of pending events in the attached queue.
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }
}

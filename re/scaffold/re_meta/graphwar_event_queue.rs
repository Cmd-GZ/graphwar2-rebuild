//! FIFO snapshots for research and test callers.

use crate::graphwar_event::{Event, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;

impl GraphwarEventQueue {
    /// Collects the primary FIFO without disturbing buffered events.
    pub fn drain_entries(&mut self) -> Vec<GraphwarEvent> {
        std::iter::from_fn(|| self.get_event()).collect()
    }

    /// Projects the primary FIFO to its event tags.
    pub fn drain_tags(&mut self) -> Vec<Event> {
        std::iter::from_fn(|| self.get_event()).map(|entry| entry.event()).collect()
    }
}

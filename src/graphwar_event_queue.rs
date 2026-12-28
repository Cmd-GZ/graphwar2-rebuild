//! Shared FIFO event queue (`GraphwarEventQueue`) with optional batch staging for
//! level generation and deferred multi-event emission.

use std::collections::VecDeque;

use crate::graphwar_event::{Event, GraphwarEvent};

/// Outbound and internal event queue holding a primary FIFO `VecDeque` and an optional
/// staging `Vec` used while `buffering` is enabled.
#[repr(C)]
#[derive(Debug, Default)]
pub struct GraphwarEventQueue {
    queue: VecDeque<GraphwarEvent>,
    staged: Vec<GraphwarEvent>,
    buffering: bool,
}

impl GraphwarEventQueue {
    /// Creates an empty, unbuffered event queue.
    pub fn new() -> Self {
        Self {
            queue: VecDeque::new(),
            staged: Vec::new(),
            buffering: false,
        }
    }

    /// Appends `event` to the staging buffer when `buffering` is active, or directly to the
    /// primary FIFO queue otherwise.
    pub fn add_event(&mut self, event: GraphwarEvent) {
        if self.buffering {
            self.staged.push(event);
        } else {
            self.queue.push_back(event);
        }
    }

    /// Enables or disables staging new events into the temporary buffer.
    pub fn set_buffering(&mut self, buffering: bool) {
        self.buffering = buffering;
    }

    #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
    /// Returns whether new events are currently routed to the staging buffer.
    pub fn is_buffering(&self) -> bool {
        self.buffering
    }

    /// Clones all staged events in order onto the tail of the primary queue and clears the
    /// staging buffer without altering `buffering`.
    pub fn send_buffer(&mut self) {
        for entry in &self.staged {
            self.queue.push_back(entry.clone());
        }
        self.clear_buffer();
    }

    /// Clears all staged events while preserving allocated capacity.
    pub fn clear_buffer(&mut self) {
        self.staged.clear();
    }

    #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
    /// Returns the number of events currently held in the staging buffer.
    pub fn staged_len(&self) -> usize {
        self.staged.len()
    }

    /// Pops the next event from the head of the primary FIFO queue.
    pub fn get_event(&mut self) -> Option<GraphwarEvent> {
        self.queue.pop_front()
    }

    /// Drains all events from the primary FIFO queue in order.
    pub fn drain_entries(&mut self) -> Vec<GraphwarEvent> {
        self.queue.drain(..).collect()
    }

    /// Drains all events from the primary FIFO queue and projects them to their discriminants.
    pub fn drain_tags(&mut self) -> Vec<Event> {
        self.queue.drain(..).map(|entry| entry.event()).collect()
    }

    #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
    /// Clears both the primary queue and the staging buffer.
    pub fn clear(&mut self) {
        self.queue.clear();
        self.staged.clear();
    }

    /// Returns the number of events in the primary queue.
    pub fn len(&self) -> usize {
        self.queue.len()
    }

    /// Returns whether the primary queue contains no events.
    pub fn is_empty(&self) -> bool {
        self.queue.is_empty()
    }
}

#[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
#[path = "../re/scaffold/request_probe.rs"]
mod request_probe;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_event_queue.rs"]
mod tests;

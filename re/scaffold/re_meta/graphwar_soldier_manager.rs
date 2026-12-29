//! Reverse-engineering audit metadata for `graphwar_soldier_manager`.

use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_soldier_manager::GraphwarSoldierManager;

/// Wire tag index for `soldier_info_event`.
pub const EVENT_SOLDIER_INFO: u8 = 15;

/// Wire tag index for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u8 = 14;

/// ABI discriminant literal for `GraphwarEvent::SoldierInfo`.
pub const TAG_SOLDIER_INFO: u64 = 0x8000_0000_0000_000f;

/// ABI discriminant literal for `GraphwarEvent::EntityRemoved`.
pub const TAG_ENTITY_REMOVED: u64 = 0x8000_0000_0000_000e;

/// Standalone snapshot of an event emitted by [`GraphwarSoldierManager`](crate::graphwar_soldier_manager::GraphwarSoldierManager).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SoldierEvent {
    /// Ownership record `(soldier_id, player_id)`.
    SoldierInfo { first: u32, second: u32 },
    /// Cascaded soldier entity removal.
    EntityRemoved { entity_id: u32 },
}

impl SoldierEvent {
    /// Returns the internal event discriminant tag.
    pub const fn tag(&self) -> u64 {
        match self {
            SoldierEvent::SoldierInfo { .. } => 0x8000_0000_0000_000f,
            SoldierEvent::EntityRemoved { .. } => 0x8000_0000_0000_000e,
        }
    }

    /// Returns the payload size in bytes (excluding discriminant).
    pub const fn payload_len(&self) -> usize {
        4 * match self {
            SoldierEvent::SoldierInfo { .. } => 2,
            SoldierEvent::EntityRemoved { .. } => 1,
        }
    }
}

impl GraphwarSoldierManager {
    /// Drains pending events from an isolated event queue for standalone testing.
    pub fn take_outbox(&mut self) -> Vec<SoldierEvent> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue
            .borrow_mut()
            .drain_entries()
            .into_iter()
            .map(|event| match event {
                GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
                    soldier_id,
                    player_id,
                }) => SoldierEvent::SoldierInfo {
                    first: soldier_id,
                    second: player_id,
                },
                GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) => {
                    SoldierEvent::EntityRemoved { entity_id }
                }
                _ => unreachable!(),
            })
            .collect()
    }

    /// Returns the number of queued events in the attached event queue.
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }
}

//! Reverse-engineering audit metadata for `graphwar_soldier_manager`.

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

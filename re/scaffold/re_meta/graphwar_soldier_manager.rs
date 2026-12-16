//! Reverse-engineering audit metadata for `graphwar_soldier_manager`.

/// Wire tag index for `soldier_info_event`.
pub const EVENT_SOLDIER_INFO: u8 = 15;

/// Wire tag index for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u8 = 14;

/// ABI discriminant literal for `GraphwarEvent::SoldierInfo`.
pub const TAG_SOLDIER_INFO: u64 = 0x8000_0000_0000_000f;

/// ABI discriminant literal for `GraphwarEvent::EntityRemoved`.
pub const TAG_ENTITY_REMOVED: u64 = 0x8000_0000_0000_000e;

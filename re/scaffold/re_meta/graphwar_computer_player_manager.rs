//! Reverse-engineering audit metadata for `graphwar_computer_player_manager`.

/// Low-byte discriminant for `turn_info_event`.
pub const EVENT_TURN_INFO: u8 = 43;
/// Low-byte discriminant for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u8 = 14;
/// Low-byte discriminant for `bot_added_event`.
pub const EVENT_BOT_ADDED: u8 = 10;

/// In-memory `GraphwarEvent` tag word for `TurnInfo`.
pub const TAG_TURN_INFO: u64 = 0x8000_0000_0000_002b;
/// In-memory `GraphwarEvent` tag word for `EntityRemoved`.
pub const TAG_ENTITY_REMOVED: u64 = 0x8000_0000_0000_000e;

//! Reverse-engineering audit metadata for `graphwar_player_manager`.

pub const PLAYER_MAP_OFFSET: usize = 0x18;
pub const PLAYER_MAP_HASHER_OFFSET: usize = 0x20;
pub const PLAYER_INFO_PLAYER_OFFSET: usize = 0x08;
pub const PLAYER_INFO_CONNECTION_OFFSET: usize = 0x0c;
pub const CONNECTION_REMOVED_ID_OFFSET: usize = 0x20;
pub const CONNECTION_REMOVED_NONE_MARKER: u64 = 0x8000_0000_0000_0000;

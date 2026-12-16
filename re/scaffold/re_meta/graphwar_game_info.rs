//! Reverse-engineering audit metadata for `graphwar_game_info`.

/// Serde newtype variant name wrapping `GameInfo` in LAN broadcast packets.
pub const SERDE_NEWTYPE_HOST: &str = "GameInfoEvent";

/// Internal event discriminant for `GameInfoEvent`.
pub const GAME_INFO_EVENT_TAG: u16 = 62;

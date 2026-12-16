//! Room advertisement metadata shared across LAN discovery, lobby listings, and the server broker.

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_game_info::*;

/// Room summary broadcast over LAN beacons and broker room listings.
#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct GameInfo {
    pub room_name: String,
    pub game_state: crate::graphwar_game_state_manager::GraphwarGameState,
    pub current_player_count: u32,
    pub address: std::net::SocketAddr,
    pub axis_mode: crate::graphwar_mode_manager::AxisMode,
    pub function_mode: crate::graphwar_mode_manager::FunctionMode,
    pub turn_mode: crate::graphwar_turn_manager::TurnMode,
    pub time_mode: crate::graphwar_mode_manager::TimeMode,
    pub locked: bool,
}

/// Placeholder defaults for zero-initializing a `GameInfo` before populating room state.
impl Default for GameInfo {
    fn default() -> Self {
        Self {
            room_name: String::new(),
            game_state: crate::graphwar_game_state_manager::GraphwarGameState::Connecting,
            current_player_count: 0,
            address: std::net::SocketAddr::from(([0, 0, 0, 0], 0)),
            axis_mode: crate::graphwar_mode_manager::AxisMode::NoAxis,
            function_mode: crate::graphwar_mode_manager::FunctionMode::NormalFunction,
            turn_mode: crate::graphwar_turn_manager::TurnMode::SequentialTurns,
            time_mode: crate::graphwar_mode_manager::TimeMode::Timer30s,
            locked: false,
        }
    }
}

/// Number of serialized fields in [`GameInfo`].
pub const GAME_INFO_FIELD_COUNT: usize = 9;

/// Serialized JSON field names of [`GameInfo`] in declaration order.
pub const GAME_INFO_FIELDS: [&str; GAME_INFO_FIELD_COUNT] = [
    "room_name",
    "game_state",
    "current_player_count",
    "address",
    "axis_mode",
    "function_mode",
    "turn_mode",
    "time_mode",
    "locked",
];

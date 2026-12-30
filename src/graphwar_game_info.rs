//! Room advertisement metadata shared across LAN discovery, lobby listings, and the server broker.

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

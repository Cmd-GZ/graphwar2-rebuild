// In player tests the harness belongs to the integration test, never the game library.
#[cfg(not(feature = "player-build"))]
use gw2_rebuild::graphwar_play_screen_control as play_model;

#[cfg(feature = "player-build")]
use gw2_rebuild::{
    function_history_recorder, graphwar_backend, graphwar_color_manager, graphwar_function_manager,
    graphwar_game_client, graphwar_game_state_manager, graphwar_mode_manager, graphwar_name_manager,
    graphwar_soldier_manager, graphwar_tick_handler, graphwar_turn_manager, weak_caller,
};

#[cfg(feature = "player-build")]
#[allow(dead_code)]
mod play_model {
    use gw2_rebuild::graphwar_game_state_manager::GraphwarGameResult;
    pub use gw2_rebuild::graphwar_play_screen_control::*;

    include!("../../scaffold/play_screen_model.rs");
}

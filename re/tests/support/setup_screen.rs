// Exercise the same setup model in player tests without linking it into the game.
#[cfg(not(feature = "player-build"))]
use gw2_rebuild::graphwar_setup_control as setup_model;

#[cfg(feature = "player-build")]
use gw2_rebuild::{
    graphwar_backend, graphwar_campaign_control, graphwar_color_manager, graphwar_event as events,
    graphwar_name_manager, graphwar_player_manager, graphwar_root_node, graphwar_team_manager,
    graphwar_texture_loader,
};

#[cfg(feature = "player-build")]
#[allow(dead_code)]
mod setup_model {
    use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode};
    pub use gw2_rebuild::graphwar_setup_control::*;
    use gw2_rebuild::graphwar_turn_manager::TurnMode;

    include!("../../scaffold/graphwar_setup_control_model.rs");
}

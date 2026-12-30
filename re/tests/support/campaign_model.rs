//! Share the live controller and keep offline projections inside player tests.
#![cfg_attr(feature = "player-build", allow(dead_code))]

pub use gw2_rebuild::graphwar_campaign_control::*;

#[cfg(not(feature = "player-build"))]
pub use gw2_rebuild::_scaffold::campaign_model::*;

#[cfg(feature = "player-build")]
use gw2_rebuild::graphwar_level_manager::LevelModes;
#[cfg(feature = "player-build")]
include!("../../scaffold/campaign_save_model.rs");
#[cfg(feature = "player-build")]
include!("../../scaffold/campaign_level_diagnostics.rs");

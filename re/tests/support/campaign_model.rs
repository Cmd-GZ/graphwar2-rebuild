//! Share the live controller and keep offline projections inside player tests.
#![cfg_attr(feature = "player-build", allow(dead_code))]

pub use gw2_rebuild::graphwar_campaign_control::*;

#[cfg(feature = "player-build")]
include!("../../scaffold/campaign_save_model.rs");
#[cfg(feature = "player-build")]
include!("../../scaffold/campaign_level_diagnostics.rs");

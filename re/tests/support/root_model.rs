//! Keep the offline hosts and binary metadata in the integration test for player builds.
pub use gw2_rebuild::graphwar_root_node::*;

#[cfg(feature = "player-build")]
include!("../../scaffold/graphwar_root_node_model.rs");

#[cfg(feature = "player-build")]
#[path = "../../scaffold/re_meta/graphwar_root_node.rs"]
mod metadata;
#[cfg(feature = "player-build")]
pub use metadata::*;
#[cfg(feature = "player-build")]
use metadata::permissions_result::MESSAGE_PREFIX as PERMISSIONS_RESULT_PREFIX;

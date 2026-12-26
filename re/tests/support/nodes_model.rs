// Keep the offline traversal and address tables in the test crate for player builds.
#[cfg(not(feature = "player-build"))]
pub use gw2_rebuild::graphwar_nodes::*;

#[cfg(feature = "player-build")]
#[allow(dead_code)]
#[path = "../../scaffold/re_meta/graphwar_nodes.rs"]
mod metadata;

#[cfg(feature = "player-build")]
pub use metadata::*;

#[cfg(feature = "player-build")]
include!("../../scaffold/graphwar_nodes_model.rs");

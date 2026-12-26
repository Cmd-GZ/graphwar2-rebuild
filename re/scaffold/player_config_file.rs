//! Compatibility exports for profile I/O test doubles.
pub use crate::graphwar_player_config::{PlayerConfigEnv, PlayerConfigFile, PlayerConfigReadFile};
#[cfg(feature = "gdext-bindings")]
pub use crate::graphwar_player_config::{GodotPlayerConfigEnv, GodotPlayerConfigFile};

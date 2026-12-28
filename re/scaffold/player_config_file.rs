//! Compatibility exports for profile I/O test doubles.
use crate::graphwar_player_config::GraphwarPlayerConfig;
pub use crate::graphwar_player_config::{PlayerConfigEnv, PlayerConfigFile, PlayerConfigReadFile};
#[cfg(feature = "gdext-bindings")]
pub use crate::graphwar_player_config::{GodotPlayerConfigEnv, GodotPlayerConfigFile};

/// Construct a profile with injected file and environment services.
pub fn read_profile<F: PlayerConfigReadFile + ?Sized, E: PlayerConfigEnv + ?Sized>(
    file: &mut F,
    env: &mut E,
) -> GraphwarPlayerConfig {
    let mut config = GraphwarPlayerConfig::default();
    config.read_from(file, env);
    config
}

impl<F: PlayerConfigFile + ?Sized> crate::graphwar_player_screen_control::CosmeticSelection for F {
    fn choose_skin(&mut self, config: &mut GraphwarPlayerConfig, value: String) {
        config.change_skin(value, |profile| profile.write_to(self));
    }

    fn choose_face(&mut self, config: &mut GraphwarPlayerConfig, value: String) {
        config.change_face(value, |profile| profile.write_to(self));
    }

    fn choose_hat(&mut self, config: &mut GraphwarPlayerConfig, value: String) {
        config.change_hat(value, |profile| profile.write_to(self));
    }
}

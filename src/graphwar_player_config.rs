//! Persistent local player profile (`GraphwarPlayerConfig`), storing player name,
//! saved and active avatar cosmetics, audio mute state, purchase unlock state, and
//! change counter backed by `user://player.config`.

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_player_config::*;

/// Godot user path where the local player profile is persisted.
pub const PLAYER_CONFIG_PATH: &str = "user://player.config";

/// Local player profile shared across `GraphwarRootNode`, `PlayerShowcase`,
/// `GraphwarPlayerScreenControl`, and `GraphwarBackend`.
#[derive(Debug, Clone, PartialEq, Eq)]
#[repr(C)]
pub struct GraphwarPlayerConfig {
    pub name: String,
    pub saved_skin: String,
    pub saved_face: String,
    pub saved_hat: String,
    pub skin: String,
    pub face: String,
    pub hat: String,
    pub change_counter: u32,
    pub selection_unlocked: bool,
    pub muted: bool,
}

impl Default for GraphwarPlayerConfig {
    fn default() -> Self {
        Self::before_load(cfg!(target_os = "android"))
    }
}

impl GraphwarPlayerConfig {
    /// Returns platform defaults prior to loading `user://player.config` (unlocked on desktop,
    /// locked by default on Android).
    fn before_load(android: bool) -> Self {
        Self {
            name: String::new(),
            saved_skin: "yellow".into(),
            saved_face: "regular_eyes".into(),
            saved_hat: "soldier_helmet".into(),
            skin: "yellow".into(),
            face: "regular_eyes".into(),
            hat: "soldier_helmet".into(),
            change_counter: 0,
            selection_unlocked: !android,
            muted: false,
        }
    }

    /// Initializes platform defaults and loads existing settings from `user://player.config`.
    pub fn new<F: PlayerConfigReadFile + ?Sized, E: PlayerConfigEnv + ?Sized>(
        file: &mut F,
        env: &mut E,
    ) -> Self {
        let mut config = Self::default();
        config.load(file, env);
        config
    }

    /// Loads `user://player.config` key-value lines (`key: value`), copies active cosmetics into
    /// `saved_*` when `selection_unlocked` is set, and falls back to `USERNAME`, `USER`, or
    /// `"player"` when `name` remains empty.
    pub fn load<F: PlayerConfigReadFile + ?Sized, E: PlayerConfigEnv + ?Sized>(
        &mut self,
        file: &mut F,
        env: &mut E,
    ) {
        if file.open_read(PLAYER_CONFIG_PATH) {
            let content = file.get_as_text();
            for line in content.lines() {
                let parts: Vec<&str> = line.split(":").collect();
                if parts.len() >= 2 {
                    let key = parts[0].trim();
                    let value = parts[1].trim().to_string();
                    match key {
                        "name" => self.name = value.clone(),
                        "skin" => self.skin = value.clone(),
                        "face" => self.face = value.clone(),
                        "hat" => self.hat = value.clone(),
                        "muted" => self.muted = value.parse().unwrap_or(false),
                        _ => {}
                    }
                }
            }
            if self.selection_unlocked {
                self.saved_skin = self.skin.clone();
                self.saved_face = self.face.clone();
                self.saved_hat = self.hat.clone();
            }
            file.finish_read(content);
        }

        if self.name.is_empty() {
            if env.has_environment("USERNAME") {
                self.name = env.get_environment("USERNAME").to_string();
            } else if env.has_environment("USER") {
                self.name = env.get_environment("USER").to_string();
            } else {
                self.name = "player".to_string();
            }
        }
    }

    /// Updates `name`, saves the profile immediately, and increments `change_counter`.
    pub fn set_name<F: PlayerConfigFile + ?Sized>(
        &mut self,
        name: impl Into<String>,
        file: &mut F,
    ) {
        self.name = name.into();
        self.save(file);
        self.change_counter = self.change_counter.wrapping_add(1);
    }

    /// Updates `muted`, saves the profile immediately, and increments `change_counter`.
    pub fn set_muted<F: PlayerConfigFile + ?Sized>(&mut self, muted: bool, file: &mut F) {
        self.muted = muted;
        self.save(file);
        self.change_counter = self.change_counter.wrapping_add(1);
    }

    /// Updates the active skin (and `saved_skin` + disk file if unlocked) and increments `change_counter`.
    pub fn set_skin<F: PlayerConfigFile + ?Sized>(
        &mut self,
        skin: impl Into<String>,
        file: &mut F,
    ) {
        let skin = skin.into();
        if self.selection_unlocked {
            self.saved_skin = skin.clone();
            self.save(file);
        }
        self.skin = skin;
        self.change_counter = self.change_counter.wrapping_add(1);
    }

    /// Updates the active face (and `saved_face` + disk file if unlocked) and increments `change_counter`.
    pub fn set_face<F: PlayerConfigFile + ?Sized>(
        &mut self,
        face: impl Into<String>,
        file: &mut F,
    ) {
        let face = face.into();
        if self.selection_unlocked {
            self.saved_face = face.clone();
            self.save(file);
        }
        self.face = face;
        self.change_counter = self.change_counter.wrapping_add(1);
    }

    /// Updates the active hat (and `saved_hat` + disk file if unlocked) and increments `change_counter`.
    pub fn set_hat<F: PlayerConfigFile + ?Sized>(&mut self, hat: impl Into<String>, file: &mut F) {
        let hat = hat.into();
        if self.selection_unlocked {
            self.saved_hat = hat.clone();
            self.save(file);
        }
        self.hat = hat;
        self.change_counter = self.change_counter.wrapping_add(1);
    }

    /// Disables cosmetic persistence and resets `saved_*` fields to defaults without touching
    /// the active preview appearance or writing to disk.
    pub fn lock(&mut self) {
        self.selection_unlocked = false;
        self.saved_skin = "yellow".into();
        self.saved_face = "regular_eyes".into();
        self.saved_hat = "soldier_helmet".into();
        self.change_counter = self.change_counter.wrapping_add(1);
    }

    /// Enables cosmetic persistence and copies the current preview cosmetics into `saved_*`
    /// without writing to disk.
    pub fn unlock(&mut self) {
        self.selection_unlocked = true;
        self.saved_skin = self.skin.clone();
        self.saved_face = self.face.clone();
        self.saved_hat = self.hat.clone();
        self.change_counter = self.change_counter.wrapping_add(1);
    }

    /// Writes `name`, `saved_skin`, `saved_face`, `saved_hat`, and `muted` to `user://player.config`.
    pub fn save<F: PlayerConfigFile + ?Sized>(&self, file: &mut F) {
        if !file.open_write(PLAYER_CONFIG_PATH) {
            return;
        }
        let mut text = String::new();
        text.push_str("name: ");
        text.push_str(&self.name);
        text.push('\n');
        text.push_str("skin: ");
        text.push_str(&self.saved_skin);
        text.push('\n');
        text.push_str("face: ");
        text.push_str(&self.saved_face);
        text.push('\n');
        text.push_str("hat: ");
        text.push_str(&self.saved_hat);
        text.push('\n');
        text.push_str("muted: ");
        text.push_str(if self.muted { "true" } else { "false" });
        text.push('\n');
        file.finish_write(text);
    }
}

// Host interfaces for live profile I/O and test doubles.
pub trait PlayerConfigFile {
    fn open_write(&mut self, path: &str) -> bool;
    fn store_string(&mut self, text: &str);
    fn close(&mut self);

    /// Writes the complete profile once and closes the file.
    fn finish_write(&mut self, text: String) {
        self.store_string(&text);
        self.close();
        drop(text);
    }
}

pub trait PlayerConfigReadFile {
    fn open_read(&mut self, path: &str) -> bool;
    fn get_as_text(&mut self) -> String;
    fn close(&mut self);

    fn finish_read(&mut self, text: String) {
        self.close();
        drop(text);
    }
}

pub trait PlayerConfigEnv {
    type Value: std::fmt::Display;
    fn has_environment(&mut self, key: &str) -> bool;
    fn get_environment(&mut self, key: &str) -> Self::Value;
}

#[cfg(feature = "gdext-bindings")]
pub use godot_host::{GodotPlayerConfigEnv, GodotPlayerConfigFile};

#[cfg(feature = "gdext-bindings")]
mod godot_host {
    use super::{PlayerConfigEnv, PlayerConfigFile, PlayerConfigReadFile};
    use godot::classes::{file_access::ModeFlags, FileAccess, Os};
    use godot::prelude::*;

    #[derive(Default)]
    pub struct GodotPlayerConfigFile(Option<Gd<FileAccess>>);

    impl GodotPlayerConfigFile {
        fn open(&mut self, path: &str, mode: ModeFlags) -> bool {
            self.0 = FileAccess::open(path, mode);
            self.0.is_some()
        }

        fn close_file(&mut self, text: String) {
            if let Some(mut file) = self.0.take() {
                // Release the text before the file even if close unwinds.
                let _text = text;
                file.close();
            }
        }
    }

    impl PlayerConfigFile for GodotPlayerConfigFile {
        fn open_write(&mut self, path: &str) -> bool {
            self.open(path, ModeFlags::WRITE)
        }

        fn store_string(&mut self, text: &str) {
            if let Some(file) = self.0.as_mut() {
                file.store_string(text);
            }
        }

        fn close(&mut self) {
            self.close_file(String::new());
        }

        fn finish_write(&mut self, text: String) {
            if let Some(file) = self.0.as_mut() {
                file.store_string(&text);
            }
            self.close_file(text);
        }
    }

    impl PlayerConfigReadFile for GodotPlayerConfigFile {
        fn open_read(&mut self, path: &str) -> bool {
            self.open(path, ModeFlags::READ)
        }

        fn get_as_text(&mut self) -> String {
            self.0
                .as_ref()
                .map(|file| file.get_as_text().to_string())
                .unwrap_or_default()
        }

        fn close(&mut self) {
            self.close_file(String::new());
        }

        fn finish_read(&mut self, text: String) {
            self.close_file(text);
        }
    }

    #[derive(Default)]
    pub struct GodotPlayerConfigEnv;

    impl PlayerConfigEnv for GodotPlayerConfigEnv {
        type Value = GString;

        fn has_environment(&mut self, key: &str) -> bool {
            Os::singleton().has_environment(key)
        }

        fn get_environment(&mut self, key: &str) -> GString {
            Os::singleton().get_environment(key)
        }
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_player_config.rs"]
mod tests;

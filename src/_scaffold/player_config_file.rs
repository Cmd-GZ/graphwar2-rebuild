//! 自建 FileAccess 与 OS 环境变量接缝；业务状态与文本格式属于 graphwar_player_config。
//! 这些 trait 没有原版类型身份；在 `gdext-bindings` 特性下由真实 Godot `FileAccess` / `Os` 宿主实现。

/// open_write 对应 `FileAccess::open(path, WRITE=2)`，失败时不调用 `store_string`/`close`。
pub trait PlayerConfigFile {
    fn open_write(&mut self, path: &str) -> bool;
    fn store_string(&mut self, text: &str);
    fn close(&mut self);
}

/// open_read 对应 `FileAccess::open(path, READ=1)`，失败时不调用 `get_as_text`/`close`。
pub trait PlayerConfigReadFile {
    fn open_read(&mut self, path: &str) -> bool;
    fn get_as_text(&mut self) -> String;
    fn close(&mut self);
}

/// Godot OS 环境变量接缝，对应 `Os::singleton().has_environment` / `get_environment`。
pub trait PlayerConfigEnv {
    fn has_environment(&mut self, key: &str) -> bool;
    fn get_environment(&mut self, key: &str) -> String;
}

#[cfg(feature = "gdext-bindings")]
mod godot_host {
    use godot::classes::file_access::ModeFlags;
    use godot::classes::{FileAccess, Os};
    use godot::prelude::*;

    use super::{PlayerConfigEnv, PlayerConfigFile, PlayerConfigReadFile};

    /// 真实 Godot `FileAccess` 宿主：用于 `GraphwarPlayerConfig` 读写 `user://player.config`。
    #[derive(Default)]
    pub struct GodotPlayerConfigFile {
        file: Option<Gd<FileAccess>>,
    }

    impl PlayerConfigFile for GodotPlayerConfigFile {
        fn open_write(&mut self, path: &str) -> bool {
            self.file = FileAccess::open(&GString::from(path), ModeFlags::WRITE);
            self.file.is_some()
        }

        fn store_string(&mut self, text: &str) {
            if let Some(file) = self.file.as_mut() {
                file.store_string(&GString::from(text));
            }
        }

        fn close(&mut self) {
            if let Some(mut file) = self.file.take() {
                file.close();
            }
        }
    }

    impl PlayerConfigReadFile for GodotPlayerConfigFile {
        fn open_read(&mut self, path: &str) -> bool {
            self.file = FileAccess::open(&GString::from(path), ModeFlags::READ);
            self.file.is_some()
        }

        fn get_as_text(&mut self) -> String {
            self.file
                .as_ref()
                .map(|file| file.get_as_text().to_string())
                .unwrap_or_default()
        }

        fn close(&mut self) {
            if let Some(mut file) = self.file.take() {
                file.close();
            }
        }
    }

    /// 真实 Godot `Os` 环境变量宿主：用于 `GraphwarPlayerConfig::load` 的 OS 用户名回退。
    #[derive(Default)]
    pub struct GodotPlayerConfigEnv;

    impl PlayerConfigEnv for GodotPlayerConfigEnv {
        fn has_environment(&mut self, key: &str) -> bool {
            Os::singleton().has_environment(&GString::from(key))
        }

        fn get_environment(&mut self, key: &str) -> String {
            Os::singleton()
                .get_environment(&GString::from(key))
                .to_string()
        }
    }
}

#[cfg(feature = "gdext-bindings")]
pub use godot_host::{GodotPlayerConfigEnv, GodotPlayerConfigFile};

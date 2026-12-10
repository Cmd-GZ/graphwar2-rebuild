//! 自建 FileAccess 与 OS 环境变量接缝；业务状态与文本格式属于 graphwar_player_config。
//! 这些 trait 没有原版类型身份；真实 Godot 宿主尚待接入。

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

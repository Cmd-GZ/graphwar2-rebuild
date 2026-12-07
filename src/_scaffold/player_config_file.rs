//! 自建 FileAccess 接缝；业务状态与文本格式属于 graphwar_player_config。
//! 此 trait 没有原版类型身份；真实 Godot 宿主尚待接入。

/// open_write 对应 FileAccess::open(path, WRITE=2)，失败时不调用 store/close。
pub trait PlayerConfigFile {
    fn open_write(&mut self, path: &str) -> bool;
    fn store_string(&mut self, text: &str);
    fn close(&mut self);
}

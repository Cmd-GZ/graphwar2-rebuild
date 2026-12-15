//! 原版 `src/graphwar_version.rs` 的自由函数。
//! Android 0x3913e4 与 Linux 0x44e6f0 均返回容量 8、长度 6 的 String。
//! Linux 0x4b91d2 经 0x9bb910 调用。主界面 0x3a4723..0x3a47f9 内联了
//! 相同的构造过程。两处结果与四版 Mac 具名入口见 tools/panic_hook_oracle.py。

pub const FULL_VERSION: &str = "2.0.60";

/// 三次写入分别为 "2.0"、'.' 和 "60"。原版具体的拼接语法未知。
pub fn graphwar_version_get_full_version() -> String {
    let (major, minor) = FULL_VERSION.rsplit_once('.').unwrap();
    let mut version = String::from(major);
    version.push('.');
    version.push_str(minor);
    version
}

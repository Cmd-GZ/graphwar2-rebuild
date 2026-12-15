//! 原版玩家档案：七个 String、变更计数与两个 bool（Linux 对象大小 0xb0）。
//!
//! `name +0x00`；保存用外观 `+0x18/+0x30/+0x48`；当前显示外观
//! `+0x60/+0x78/+0x90`；计数 `+0xa8`；选择提交开关 `+0xac`；静音 `+0xad`。
//! 原字段名未恢复；`saved_*` / `selection_unlocked` 为按行为命名，字段作用为观测。
//! 此处不是按项维护的“解锁列表”。原版 lock/unlock 不接收外观名。
//!
//! 构造、读盘、OS 名字回退、状态转换与保存字节真值来自 `tools/player_config_oracle.py`，
//! 原版机器码运行时只替换分配器和 Godot FileAccess / OS 接缝，见 `fixtures/player_config_truth.jsonl`。
//! `GraphwarRootNode::init` 读盘后把同一份档案交给后端。读盘前的分平台默认值见
//! `tools/profile_platforms.py`，根节点及后端的引用关系见 `tools/root_init_oracle.py`。

pub const CHANGE_COUNTER_OFFSET: usize = 0xa8;
pub const NAME_OFFSET: usize = 0x00;
pub const SKIN_OFFSET: usize = 0x60;
pub const FACE_OFFSET: usize = 0x78;
pub const HAT_OFFSET: usize = 0x90;
pub const PLAYER_CONFIG_PATH: &str = "user://player.config";

use crate::_scaffold::player_config_file::{
    PlayerConfigEnv, PlayerConfigFile, PlayerConfigReadFile,
};

/// 字段顺序按 Linux 观测布局排列；String 内部布局仍由 Rust 工具链决定。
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
    /// Android 0x391678 写零。Linux、Windows 与 macOS 两种架构在调用 load 之前
    /// 写入的两个标志为 1、0。iOS 尚无样本，暂沿用桌面初值。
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

    /// 原版 `GraphwarPlayerConfig::new`（按平台初始化后立即调用 `load`）。
    ///
    /// 状态与 FileAccess / OS 接缝调用序经 `tools/player_config_oracle.py` 逐位验收，
    /// 见 `fixtures/player_config_truth.jsonl`。
    pub fn new<F: PlayerConfigReadFile + ?Sized, E: PlayerConfigEnv + ?Sized>(
        file: &mut F,
        env: &mut E,
    ) -> Self {
        let mut config = Self::default();
        config.load(file, env);
        config
    }

    /// 原版 `GraphwarPlayerConfig::load`：以 READ 打开 `user://player.config`，按行以 `:` 拆分
    /// 并取前两段 Unicode `trim()` 更新 `name`/当前外观/`muted`；成功打开且 `selection_unlocked`
    /// 为真时把当前三项外观复制到 `saved_*`。成功打开的文件都会关闭。若 `name` 仍为空，按
    /// `USERNAME` → `USER` → `"player"` 顺序经 OS 环境变量回退（环境变量值不做 trim，也不二次判空）。
    /// 不调用 `save()`，也不递增 `change_counter`。
    ///
    /// 行为与接缝调用序经 `tools/player_config_oracle.py` 逐位验收，见 `fixtures/player_config_truth.jsonl`。
    pub fn load<F: PlayerConfigReadFile + ?Sized, E: PlayerConfigEnv + ?Sized>(
        &mut self,
        file: &mut F,
        env: &mut E,
    ) {
        if file.open_read(PLAYER_CONFIG_PATH) {
            let content = file.get_as_text();
            for line in content.lines() {
                let parts: Vec<&str> = line.split(':').collect();
                if parts.len() >= 2 {
                    let key = parts[0].trim();
                    let value = parts[1].trim().to_string();
                    match key {
                        "name" => self.name = value,
                        "skin" => self.skin = value,
                        "face" => self.face = value,
                        "hat" => self.hat = value,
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
            file.close();
        }

        if self.name.is_empty() {
            if env.has_environment("USERNAME") {
                self.name = env.get_environment("USERNAME");
            } else if env.has_environment("USER") {
                self.name = env.get_environment("USER");
            } else {
                self.name = "player".to_string();
            }
        }
    }

    /// 原版 `GraphwarPlayerConfig::set_name`（Linux 经 `PlayerShowcase::on_text_change` 内联调用，
    /// 行为与写盘字节经 `tools/player_config_oracle.py` 逐位验收；Windows 2.0.60 保留同名独立符号）：
    /// 替换 `name`，立即调用 `save`，再回绕递增 `change_counter`；不受 `selection_unlocked` 限制。
    pub fn set_name<F: PlayerConfigFile + ?Sized>(
        &mut self,
        name: impl Into<String>,
        file: &mut F,
    ) {
        self.name = name.into();
        self.save(file);
        self.change_counter = self.change_counter.wrapping_add(1);
    }

    /// 原版 `GraphwarPlayerConfig::set_muted`（Linux 经 `GraphwarRootNode::process_button_pressed`
    /// `"toggle_mute"` 分支内联调用，行为与写盘字节经 `tools/player_config_oracle.py` 逐位验收；
    /// Windows 2.0.60 保留同名独立符号）：写 `muted`，立即调用 `save`，再回绕递增 `change_counter`；
    /// 不受 `selection_unlocked` 限制。
    pub fn set_muted<F: PlayerConfigFile + ?Sized>(&mut self, muted: bool, file: &mut F) {
        self.muted = muted;
        self.save(file);
        self.change_counter = self.change_counter.wrapping_add(1);
    }

    /// Linux `0x417e20`：允许提交时先保存，再改当前皮肤并递增计数。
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

    /// Linux `0x417d50`：文件打开失败也继续更新当前脸与计数。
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

    /// Linux `0x417c70`：`+0xac` 为真时更新 `+0x48` 并保存，之后才更新 `+0x90`。
    pub fn set_hat<F: PlayerConfigFile + ?Sized>(&mut self, hat: impl Into<String>, file: &mut F) {
        let hat = hat.into();
        if self.selection_unlocked {
            self.saved_hat = hat.clone();
            self.save(file);
        }
        self.hat = hat;
        self.change_counter = self.change_counter.wrapping_add(1);
    }

    /// Linux `0x4173f0`：禁止提交，保存用三项重置为默认；当前显示三项不变。
    /// 不写文件；每次调用均递增计数，故不是旧模型中的幂等集合删除。
    pub fn lock(&mut self) {
        self.selection_unlocked = false;
        self.saved_skin = "yellow".into();
        self.saved_face = "regular_eyes".into();
        self.saved_hat = "soldier_helmet".into();
        self.change_counter = self.change_counter.wrapping_add(1);
    }

    /// Linux `0x417ba0`：允许提交，当前三项复制到保存用三项；不写文件。
    pub fn unlock(&mut self) {
        self.selection_unlocked = true;
        self.saved_skin = self.skin.clone();
        self.saved_face = self.face.clone();
        self.saved_hat = self.hat.clone();
        self.change_counter = self.change_counter.wrapping_add(1);
    }

    /// Linux `0x417560`：按固定次序写 name、保存用外观和小写布尔，含最后换行。
    /// FileAccess 引擎侧及异常展开不在机器码字节验收范围内。
    pub fn save<F: PlayerConfigFile + ?Sized>(&self, file: &mut F) {
        if !file.open_write(PLAYER_CONFIG_PATH) {
            return;
        }
        let text = format!(
            "name: {}\nskin: {}\nface: {}\nhat: {}\nmuted: {}\n",
            self.name, self.saved_skin, self.saved_face, self.saved_hat, self.muted
        );
        file.store_string(&text);
        file.close();
    }
}

#[cfg(test)]
mod tests {
    use super::GraphwarPlayerConfig;

    #[test]
    fn profile_defaults_before_load_follow_the_target() {
        // tools/profile_platforms.py 执行五个发行库的 new，在第一次 load 取样。
        let desktop = GraphwarPlayerConfig::before_load(false);
        let android = GraphwarPlayerConfig::before_load(true);
        assert!(desktop.selection_unlocked);
        assert!(!android.selection_unlocked);
        assert!(!android.muted);
        assert_eq!(
            GraphwarPlayerConfig { selection_unlocked: true, ..android.clone() },
            desktop,
        );
        let expected = if cfg!(target_os = "android") { android } else { desktop };
        assert_eq!(GraphwarPlayerConfig::default(), expected);
    }
}

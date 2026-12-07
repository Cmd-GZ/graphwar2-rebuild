//! 原版玩家档案：七个 String、变更计数与两个 bool（Linux 对象大小 0xb0）。
//!
//! `name +0x00`；保存用外观 `+0x18/+0x30/+0x48`；当前显示外观
//! `+0x60/+0x78/+0x90`；计数 `+0xa8`；选择提交开关 `+0xac`；静音 `+0xad`。
//! 原字段名未恢复；`saved_*` / `selection_unlocked` 为按行为命名，字段作用为观测。
//! 此处不是按项维护的“解锁列表”。原版 lock/unlock 不接收外观名。
//!
//! 状态与保存字节真值来自 `tools/player_config_oracle.py`，原版机器码运行时只替换
//! 分配器和 Godot FileAccess 接缝，见 `fixtures/player_config_truth.jsonl`。
//! 尚未替换 GDScript：原版载入的 OS 名字回退、Godot 对象图仍待复原。

pub const CHANGE_COUNTER_OFFSET: usize = 0xa8;
pub const NAME_OFFSET: usize = 0x00;
pub const SKIN_OFFSET: usize = 0x60;
pub const FACE_OFFSET: usize = 0x78;
pub const HAT_OFFSET: usize = 0x90;
pub const PLAYER_CONFIG_PATH: &str = "user://player.config";

use crate::_scaffold::player_config_file::PlayerConfigFile;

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
    /// 原版 new 的读盘前初值（Linux 构造器，arm64 同名字面量交叉观测）。
    fn default() -> Self {
        Self {
            name: String::new(),
            saved_skin: "yellow".into(),
            saved_face: "regular_eyes".into(),
            saved_hat: "soldier_helmet".into(),
            skin: "yellow".into(),
            face: "regular_eyes".into(),
            hat: "soldier_helmet".into(),
            change_counter: 0,
            selection_unlocked: true,
            muted: false,
        }
    }
}

impl GraphwarPlayerConfig {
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

    // 原版 new (0x416350) / load (0x4166b0) 的 Godot/OS 路径待还原。
    // 已删除不符合原版协议、且没有调用者的旧 `=` 解析器及装配用 new。
}

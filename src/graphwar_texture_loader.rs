//! 贴图加载器。Linux 0x4c9190 和 Android 0x40c2f4 在构造时发出相同的
//! 119 次 load。12 张 HashMap 持有 113 个结果，另 6 个直接保存。
//! `tools/resource_oracle.py` 在两个原版上以不同种子执行插入和扩容，
//! 按实际返回对象的桶读出 `fixtures/resource_truth.jsonl`（逐位，限载入
//! 路径、键和返回句柄的归属，Godot load 使用替身）。
//!
//! | 偏移 | 键或直接字段 | 条数 |
//! |---|---|---|
//! | +0x000 / +0x030 / +0x060 / +0x090 | AxisMode / FunctionMode / TurnMode / TimeMode | 4 / 2 / 2 / 6 |
//! | +0x0c0 / +0x0f0 / +0x120 | ViewFunctionMode / bool 显名 / bool 静音 | 2 / 2 / 2 |
//! | +0x150 / +0x180 / +0x1b0 | String 外观名 | 23 / 17 / 28 |
//! | +0x1e0 / +0x210 | u32 段位 / ChatTextures | 22 / 3 |
//! | +0x240 至 +0x290 | 播放、暂停、锁定、解锁、空段位、平局 | 各 1 |
//!
//! 键类型另见 macOS 双架构 RawTable 符号（观测）。上述偏移属于发行版，
//! 无资产构建需要允许空槽。双斜杠空段位与帽子表 no_hat 在 Godot 4.7.2
//! 命中同一资源，分别持有引用。原版失败路径未在缺资源环境运行。
//!
//! 〔观测〕Android `GraphwarRootNode::init` 的 0x39a328 调 `new`，
//! 0x39a338 将 0x2a0 字节的加载器放在共享分配的 +0x18，0x39a44c
//! 将该分配指针写到根节点 +0x16a0。外观桶步长 0x28，24 字节的 String
//! 后跟 16 字节句柄，控制字节在桶外。见 0x40c0f4、0x40c198..0x40c1a4。
//!
//! Windows COFF 保留构造及 17 个查询方法。调用边界由
//! `tools/windows_resource_check.py` 在真实表上核对。
//! Android 三个查询方法均为 296 字节，依次为 0x40c1cc、0x40c0a4、
//! 0x40bf7c。命中时克隆句柄，缺名返回 None（观测，克隆为替身）。

use std::collections::HashMap;

use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_play_screen_control::ViewFunctionMode;
use crate::graphwar_turn_manager::TurnMode;

/// 一条贴图登记：名字（HashMap 的键）与资源路径。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TextureEntry {
    pub name: &'static str,
    pub path: &'static str,
}

/// 三张表的分工。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TextureKind {
    /// `+0x150`
    Skin,
    /// `+0x180`
    Face,
    /// `+0x1b0`
    Hat,
}

/// 外观三表的偏移（逐位）。
pub const SKIN_MAP_OFFSET: usize = 0x150;
pub const FACE_MAP_OFFSET: usize = 0x180;
pub const HAT_MAP_OFFSET: usize = 0x1b0;

/// `get_*_texture` 的字节数（三个都是 296）。
pub const GETTER_SIZE: usize = 296;

/// `new` 的字节数（arm64）。
pub const NEW_SIZE: usize = 21212;

/// 皮肤（23）。
pub const SKINS: [&str; 23] = [
    "blue", "gray", "pink", "purple", "red", "target", "white_skin", "yellow", "green",
    "light_green", "true_purple", "brown", "calico", "wargod", "arrow", "face_paint_1",
    "face_paint_2", "bot_0", "bot_1", "bot_2", "bot_3", "bot_4", "bot_5",
];

/// 脸（17）。
pub const FACES: [&str; 17] = [
    "no_face", "anime_eyes", "bot_0", "regular_eyes", "blue_eyes", "green_eyes", "purple_eyes",
    "aviator_glare", "cute_eyes", "nerd_glasses", "mustache", "baggy_eyes", "asian", "cat_eyes",
    "eye_patch", "baby_eyes", "alien_eyes",
];

/// 帽子（28 个互不相同的名字。空段位另用带双斜线的路径，见
/// [`NO_HAT_TYPO_PATH`]）。
pub const HATS: [&str; 28] = [
    "no_hat", "soldier_helmet", "blonde_boy", "blonde_girl", "brunette_girl", "brown_boy",
    "anime_hair", "mohawk", "mohawk_red", "cowboy", "straw_hat", "powdered_wig", "ponytail",
    "witch_hat", "hood", "horned_helmet", "hair_band", "cat_ears", "unicorn", "roman_helmet",
    "chef_hat", "top_hat", "tricone", "asian_hat", "mad_hair", "baseball_cap", "crown", "antenna_0",
];

/// 段位纹理，用数字键 0 至 21 查找。
pub const RANKS: [&str; 22] = [
    "rank_0", "rank_1", "rank_2", "rank_3", "rank_4", "rank_5", "rank_6", "rank_7", "rank_8",
    "rank_9", "rank_10", "rank_11", "rank_12", "rank_13", "rank_14", "rank_15", "rank_16",
    "rank_17", "rank_18", "rank_19", "rank_20", "rank_21",
];

/// UI 图标（28）。
pub const UI_ICONS: [&str; 28] = [
    "axis_option_0", "axis_option_1", "axis_option_2", "axis_option_3", "fx_option",
    "dx_dy_option", "empty_set", "mute", "unmute", "play_option", "pause_option", "lock",
    "unlock", "turn_30s", "turn_1m", "turn_2m", "turn_3m", "turn_5m", "turn_inf",
    "turns_sequential", "turns_simultaneous", "no_chat", "view_chat", "no_chat_new_chat",
    "view_names", "hide_names", "view_recent_functions", "view_all_functions",
];

/// 名字 → 路径（`res://<dir>/<name>.svg`）。
pub fn path_of(kind: TextureKind, name: &str) -> String {
    let dir = match kind {
        TextureKind::Skin => "skins",
        TextureKind::Face => "faces",
        TextureKind::Hat => "hats",
    };
    format!("res://{}/{}.svg", dir, name)
}

/// 原版 `.rodata` 里确实出现过的**第二条** `no_hat` 路径（双斜杠笔误）。
pub const NO_HAT_TYPO_PATH: &str = "res://hats//no_hat.svg";

/// 两个 macOS 架构的 HashMap 单态名都指向本模块。变体拼写为推断。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default)]
#[repr(u8)]
pub enum ChatTextures {
    #[default]
    ClosedNoUnread = 0,
    Open = 1,
    ClosedUnread = 2,
}

impl ChatTextures {
    pub const ALL: [Self; 3] = [Self::ClosedNoUnread, Self::Open, Self::ClosedUnread];
}

/// Linux 0x4c9190 / Android 0x40c2f4。按返回对象中的顺序排列。
/// 泛型用于让离线路径和引擎句柄共用一次建表逻辑。六个直接字段的
/// Option 允许本仓库无资产检查，原版直接存各 16 字节的 Gd。
#[derive(Debug)]
pub struct GraphwarTextureLoader<T = String> {
    pub axis: HashMap<AxisMode, T>,
    pub function: HashMap<FunctionMode, T>,
    pub turns: HashMap<TurnMode, T>,
    pub time: HashMap<TimeMode, T>,
    pub view: HashMap<ViewFunctionMode, T>,
    pub names: HashMap<bool, T>,
    pub mute: HashMap<bool, T>,
    pub skin: HashMap<String, T>,
    pub face: HashMap<String, T>,
    pub hat: HashMap<String, T>,
    pub ranks: HashMap<u32, T>,
    pub chat: HashMap<ChatTextures, T>,
    pub play: Option<T>,
    pub pause: Option<T>,
    pub lock: Option<T>,
    pub unlock: Option<T>,
    pub empty: Option<T>,
    pub empty_set: Option<T>,
}

impl GraphwarTextureLoader {
    /// 离线保留传给 load 的原始路径。
    pub fn new() -> Self {
        Self::load_with(|path| Some(path.to_owned()))
    }
}

impl<T> Default for GraphwarTextureLoader<T> {
    fn default() -> Self {
        Self::load_with(|_| None)
    }
}

impl<T> GraphwarTextureLoader<T> {
    pub fn load_with(mut load: impl FnMut(&str) -> Option<T>) -> Self {
        fn table<K: Eq + std::hash::Hash, T>(
            keys: impl IntoIterator<Item = K>,
            mut get: impl FnMut(&K) -> Option<T>,
        ) -> HashMap<K, T> {
            let mut result = HashMap::new();
            for key in keys {
                if let Some(texture) = get(&key) {
                    result.insert(key, texture);
                }
            }
            result
        }

        let axis = table(AxisMode::ALL, |mode| load(mode.icon_path()));
        let function = table(FunctionMode::ALL, |mode| load(mode.icon_path()));
        let turns = table(TurnMode::ALL, |mode| load(mode.icon_path()));
        let time = table(TimeMode::ALL, |mode| load(mode.icon_path()));
        let view = table([ViewFunctionMode::Recent, ViewFunctionMode::All], |mode| {
            load(&ui_icon_path(view_functions_button_icon_name(*mode == ViewFunctionMode::All)))
        });
        let names = table([true, false], |show| load(&ui_icon_path(names_button_icon_name(*show))));
        let mute = table([true, false], |muted| load(&ui_icon_path(mute_button_icon_name(*muted))));
        let skin = table(SKINS.into_iter().map(str::to_owned), |name| load(&path_of(TextureKind::Skin, name)));
        let face = table(FACES.into_iter().map(str::to_owned), |name| load(&path_of(TextureKind::Face, name)));
        let hat = table(HATS.into_iter().map(str::to_owned), |name| load(&path_of(TextureKind::Hat, name)));
        let ranks = table(0..RANKS.len() as u32, |rank| load(&rank_icon_path(RANKS[*rank as usize])));
        let play = load("res://play_option.svg");
        let pause = load("res://pause_option.svg");
        let lock = load("res://lock.svg");
        let unlock = load("res://unlock.svg");
        let empty = load(NO_HAT_TYPO_PATH);
        let empty_set = load("res://empty_set.svg");
        let chat = table(ChatTextures::ALL, |state| load(state.icon_path()));
        Self {
            axis, function, turns, time, view, names, mute, skin, face, hat, ranks,
            chat, play, pause, lock, unlock, empty, empty_set,
        }
    }

}

impl<T: Clone> GraphwarTextureLoader<T> {
    /// Android 0x40c1cc，Windows 0x180178950。
    pub fn get_skin_texture(&self, name: &str) -> Option<T> {
        self.skin.get(name).cloned()
    }

    /// Android 0x40c0a4，Windows 0x1801786f0。
    pub fn get_face_texture(&self, name: &str) -> Option<T> {
        self.face.get(name).cloned()
    }

    /// Android 0x40bf7c，Windows 0x1801784b0。
    pub fn get_hat_texture(&self, name: &str) -> Option<T> {
        self.hat.get(name).cloned()
    }

    /// Windows 0x180178850。rank 是值，以下七个模式或开关键传地址。
    pub fn get_rank_texture(&self, rank: u32) -> Option<T> {
        self.ranks.get(&rank).cloned()
    }

    pub fn get_axis_mode_texture(&self, mode: &AxisMode) -> Option<T> {
        self.axis.get(mode).cloned()
    }

    pub fn get_function_mode_texture(&self, mode: &FunctionMode) -> Option<T> {
        self.function.get(mode).cloned()
    }

    pub fn get_turn_mode_texture(&self, mode: &TurnMode) -> Option<T> {
        self.turns.get(mode).cloned()
    }

    pub fn get_time_mode_texture(&self, mode: &TimeMode) -> Option<T> {
        self.time.get(mode).cloned()
    }

    pub fn get_view_function_texture(&self, mode: &ViewFunctionMode) -> Option<T> {
        self.view.get(mode).cloned()
    }

    pub fn get_names_button_texture(&self, show: &bool) -> Option<T> {
        self.names.get(show).cloned()
    }

    pub fn get_mute_button_texture(&self, muted: &bool) -> Option<T> {
        self.mute.get(muted).cloned()
    }

    /// Windows 0x180178610。键按值传递，缺键在 0x1801786e5 进入 unwrap_failed。
    pub fn get_chat_texture(&self, state: ChatTextures) -> T {
        self.chat.get(&state).unwrap().clone()
    }

    /// 以下直接字段在发行版无空值分支。这里保留无素材构建的 None。
    pub fn get_play_option_texture(&self) -> Option<T> {
        self.play.clone()
    }

    pub fn get_pause_option_texture(&self) -> Option<T> {
        self.pause.clone()
    }

    pub fn get_lock_option_texture(&self, locked: bool) -> Option<T> {
        if locked { self.lock.clone() } else { self.unlock.clone() }
    }

    pub fn get_empty_texture(&self) -> Option<T> {
        self.empty.clone()
    }

    pub fn get_empty_set_texture(&self) -> Option<T> {
        self.empty_set.clone()
    }

    /// 按原版 UI 图标名解析已加载的槽，供房间适配层使用。
    pub fn ui_by_name(&self, name: &str) -> Option<T> {
        fn key<K: Copy>(keys: &[K], path: fn(K) -> &'static str, name: &str) -> Option<K> {
            keys.iter().copied().find(|&k| {
                path(k).strip_prefix("res://").and_then(|s| s.strip_suffix(".svg")) == Some(name)
            })
        }
        match name {
            "play_option" => self.get_play_option_texture(),
            "pause_option" => self.get_pause_option_texture(),
            "lock" | "unlock" => self.get_lock_option_texture(name == "lock"),
            EMPTY_SET_ICON => self.get_empty_set_texture(),
            "view_names" | "hide_names" => self.get_names_button_texture(&(name == "view_names")),
            "mute" | "unmute" => self.get_mute_button_texture(&(name == "mute")),
            "view_recent_functions" => self.get_view_function_texture(&ViewFunctionMode::Recent),
            "view_all_functions" => self.get_view_function_texture(&ViewFunctionMode::All),
            _ => {
                if let Some(mode) = key(&AxisMode::ALL, AxisMode::icon_path, name) {
                    return self.get_axis_mode_texture(&mode);
                }
                if let Some(mode) = key(&FunctionMode::ALL, FunctionMode::icon_path, name) {
                    return self.get_function_mode_texture(&mode);
                }
                if let Some(mode) = key(&TurnMode::ALL, TurnMode::icon_path, name) {
                    return self.get_turn_mode_texture(&mode);
                }
                if let Some(mode) = key(&TimeMode::ALL, TimeMode::icon_path, name) {
                    return self.get_time_mode_texture(&mode);
                }
                let state = key(&ChatTextures::ALL, ChatTextures::icon_path, name)?;
                self.chat.contains_key(&state).then(|| self.get_chat_texture(state))
            }
        }
    }
}

impl<T> GraphwarTextureLoader<T> {
    /// 保留外观三表计数的现有接口。
    pub fn len(&self) -> usize {
        self.skin.len() + self.face.len() + self.hat.len()
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// 每个持有位置计一次。两条 no_hat 各占一处。
    pub fn loaded_count(&self) -> usize {
        let direct = [&self.play, &self.pause, &self.lock, &self.unlock, &self.empty, &self.empty_set];
        self.axis.len() + self.function.len() + self.turns.len() + self.time.len()
            + self.view.len() + self.names.len() + self.mute.len() + self.len()
            + self.ranks.len() + self.chat.len() + direct.iter().filter(|slot| slot.is_some()).count()
    }
}

// ---------------------------------------------------------------------------
// UI 图标名称映射（纯逻辑，供 GodotTextureLoader 与单测共用）
// ---------------------------------------------------------------------------

/// `empty_set` 图标键（平局结算框 `add_tie_icon` 使用）。
pub const EMPTY_SET_ICON: &str = "empty_set";

/// 静音按钮图标键（观测：`muted=true` -> `mute.svg`，`muted=false` -> `unmute.svg`）。
pub const fn mute_button_icon_name(muted: bool) -> &'static str {
    if muted { "mute" } else { "unmute" }
}

/// 名字显示按钮图标键（观测：`show_names=true` -> `view_names.svg`，`false` -> `hide_names.svg`）。
pub const fn names_button_icon_name(show_names: bool) -> &'static str {
    if show_names { "view_names" } else { "hide_names" }
}

/// 函数历史按钮图标键（观测：`view_all=true` -> `view_all_functions.svg`，`false` -> `view_recent_functions.svg`）。
pub const fn view_functions_button_icon_name(view_all: bool) -> &'static str {
    if view_all {
        "view_all_functions"
    } else {
        "view_recent_functions"
    }
}

/// 回放播放/暂停按钮图标键（观测：`paused=true` -> `play_option.svg`，`false` -> `pause_option.svg`）。
pub const fn play_pause_icon_name(paused: bool) -> &'static str {
    if paused { "play_option" } else { "pause_option" }
}

/// 房间锁按钮图标键（观测：`locked=true` -> `lock.svg`，`false` -> `unlock.svg`）。
pub const fn lock_button_icon_name(locked: bool) -> &'static str {
    if locked { "lock" } else { "unlock" }
}

/// 聊天按钮三态图标键（观测：`0=no_chat`、`1=view_chat`、`2=no_chat_new_chat`）。
pub const fn chat_button_icon_name(state: u8) -> Option<&'static str> {
    match state {
        0 => Some("no_chat"),
        1 => Some("view_chat"),
        2 => Some("no_chat_new_chat"),
        _ => None,
    }
}

/// 坐标轴模式图标键（观测：`0..=3` -> `axis_option_0..3`）。
pub const fn axis_mode_icon_name(mode: u8) -> Option<&'static str> {
    match mode {
        0 => Some("axis_option_0"),
        1 => Some("axis_option_1"),
        2 => Some("axis_option_2"),
        3 => Some("axis_option_3"),
        _ => None,
    }
}

/// 函数模式图标键（观测：`0=fx_option`、`1=dx_dy_option`）。
pub const fn function_mode_icon_name(mode: u8) -> Option<&'static str> {
    match mode {
        0 => Some("fx_option"),
        1 => Some("dx_dy_option"),
        _ => None,
    }
}

/// 回合模式图标键（观测：`0=turns_sequential`、`1=turns_simultaneous`）。
pub const fn turn_mode_icon_name(mode: u8) -> Option<&'static str> {
    match mode {
        0 => Some("turns_sequential"),
        1 => Some("turns_simultaneous"),
        _ => None,
    }
}

/// 回合时长图标键（观测：`0..=5` -> `turn_30s..turn_inf`）。
pub const fn time_mode_icon_name(mode: u8) -> Option<&'static str> {
    match mode {
        0 => Some("turn_30s"),
        1 => Some("turn_1m"),
        2 => Some("turn_2m"),
        3 => Some("turn_3m"),
        4 => Some("turn_5m"),
        5 => Some("turn_inf"),
        _ => None,
    }
}

/// UI 图标资源路径（`res://<name>.svg`）。
pub fn ui_icon_path(name: &str) -> String {
    format!("res://{name}.svg")
}

/// 段位图标资源路径（`res://ranks/<name>.svg`）。
pub fn rank_icon_path(name: &str) -> String {
    format!("res://ranks/{name}.svg")
}

// ---------------------------------------------------------------------------
// 真 Godot 贴图加载器（`#[cfg(feature = "gdext-bindings")]`）
// ---------------------------------------------------------------------------

#[cfg(feature = "gdext-bindings")]
mod godot_loader {
    use godot::classes::{FileAccess, ResourceLoader, Texture2D};
    use godot::prelude::*;

    use super::{
        AxisMode, ChatTextures, FunctionMode, GraphwarTextureLoader, TimeMode, TurnMode,
        ViewFunctionMode, RANKS,
    };

    /// 默认本地解包资产根目录（`.ctex`/`.png`/`.webp`/`.svg`）。
    pub const DEFAULT_ASSETS_ROOT: &str = "res://assets";

    /// 按原版路径优先检查 `FileAccess::file_exists(res_path)` + `ResourceLoader::exists(res_path)`，
    /// 再回退到 `crate::entity_drawer::asset_candidates(assets_root, res_path)`（同样先检查
    /// `FileAccess::file_exists`，避免悬空 `.svg.import` 指向未解包的 `res://assets/*.ctex` 时
    /// 刷出引擎红字错误；缺失资产静默返回 `None`，兼容无资产目录的 headless 测试）。
    pub fn load_texture_resource(assets_root: &str, res_path: &str) -> Option<Gd<Texture2D>> {
        let mut loader = ResourceLoader::singleton();
        let orig = GString::from(res_path);
        if FileAccess::file_exists(&orig) && loader.exists(&orig) {
            if let Some(res) = loader.load(&orig) {
                if let Ok(tex) = res.try_cast::<Texture2D>() {
                    return Some(tex);
                }
            }
        }
        if assets_root.is_empty() {
            return None;
        }
        for candidate in crate::entity_drawer::asset_candidates(assets_root, res_path) {
            let path = GString::from(candidate.as_str());
            if !FileAccess::file_exists(&path) {
                continue;
            }
            let Some(res) = loader.load(&path) else {
                continue;
            };
            if let Ok(tex) = res.try_cast::<Texture2D>() {
                return Some(tex);
            }
        }
        None
    }

    /// 实机场景使用同一结构，查询返回由调用方持有的引擎引用。
    #[derive(Debug, Default)]
    pub struct GodotTextureLoader(GraphwarTextureLoader<Gd<Texture2D>>);

    impl std::ops::Deref for GodotTextureLoader {
        type Target = GraphwarTextureLoader<Gd<Texture2D>>;

        fn deref(&self) -> &Self::Target {
            &self.0
        }
    }

    impl GodotTextureLoader {
        pub fn new_empty() -> Self {
            Self::default()
        }

        pub fn new() -> Self {
            Self::with_assets_root(DEFAULT_ASSETS_ROOT)
        }

        pub fn with_assets_root(assets_root: &str) -> Self {
            Self(GraphwarTextureLoader::load_with(|path| load_texture_resource(assets_root, path)))
        }

        pub fn get_rank_texture_by_name(&self, name: &str) -> Option<Gd<Texture2D>> {
            self.get_rank_texture(RANKS.iter().position(|k| *k == name)? as u32)
        }

        /// 为仍按资源路径传参的宿主提供反查，不再维护另一份字符串键表。
        pub fn get_ui_texture(&self, name: &str) -> Option<Gd<Texture2D>> {
            self.0.ui_by_name(name)
        }

        pub fn get_mute_button_texture(&self, muted: bool) -> Option<Gd<Texture2D>> {
            self.0.get_mute_button_texture(&muted)
        }

        pub fn get_names_button_texture(&self, show_names: bool) -> Option<Gd<Texture2D>> {
            self.0.get_names_button_texture(&show_names)
        }

        pub fn get_view_functions_button_texture(&self, view_all: bool) -> Option<Gd<Texture2D>> {
            let mode = if view_all { ViewFunctionMode::All } else { ViewFunctionMode::Recent };
            self.0.get_view_function_texture(&mode)
        }

        pub fn get_play_pause_texture(&self, paused: bool) -> Option<Gd<Texture2D>> {
            if paused { self.get_play_option_texture() } else { self.get_pause_option_texture() }
        }

        pub fn get_axis_mode_texture(&self, mode: u8) -> Option<Gd<Texture2D>> {
            self.0.get_axis_mode_texture(AxisMode::ALL.get(mode as usize)?)
        }

        pub fn get_function_mode_texture(&self, mode: u8) -> Option<Gd<Texture2D>> {
            self.0.get_function_mode_texture(FunctionMode::ALL.get(mode as usize)?)
        }

        pub fn get_turn_mode_texture(&self, mode: u8) -> Option<Gd<Texture2D>> {
            self.0.get_turn_mode_texture(TurnMode::ALL.get(mode as usize)?)
        }

        pub fn get_time_mode_texture(&self, mode: u8) -> Option<Gd<Texture2D>> {
            self.0.get_time_mode_texture(TimeMode::ALL.get(mode as usize)?)
        }

        pub fn get_lock_button_texture(&self, locked: bool) -> Option<Gd<Texture2D>> {
            self.get_lock_option_texture(locked)
        }

        pub fn get_chat_button_texture(&self, state: u8) -> Option<Gd<Texture2D>> {
            let key = *ChatTextures::ALL.get(state as usize)?;
            self.0.chat.contains_key(&key).then(|| self.0.get_chat_texture(key))
        }

    }
}

#[cfg(feature = "gdext-bindings")]
pub use godot_loader::{load_texture_resource, GodotTextureLoader, DEFAULT_ASSETS_ROOT};

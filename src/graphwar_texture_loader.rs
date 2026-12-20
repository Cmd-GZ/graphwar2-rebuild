//! Preloads and indexes cosmetic, rank, and UI icon SVG textures by mode or asset name.

use std::collections::HashMap;

use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_play_screen_control::ViewFunctionMode;
use crate::graphwar_turn_manager::TurnMode;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_texture_loader::*;

/// Registered texture entry pairing a lookup key with its resource path.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TextureEntry {
    pub name: &'static str,
    pub path: &'static str,
}

/// Cosmetic sprite layer table selector.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TextureKind {
    Skin,
    Face,
    Hat,
}

/// Registered skin names (23).
pub const SKINS: [&str; 23] = [
    "blue", "gray", "pink", "purple", "red", "target", "white_skin", "yellow", "green",
    "light_green", "true_purple", "brown", "calico", "wargod", "arrow", "face_paint_1",
    "face_paint_2", "bot_0", "bot_1", "bot_2", "bot_3", "bot_4", "bot_5",
];

/// Registered face names (17).
pub const FACES: [&str; 17] = [
    "no_face", "anime_eyes", "bot_0", "regular_eyes", "blue_eyes", "green_eyes", "purple_eyes",
    "aviator_glare", "cute_eyes", "nerd_glasses", "mustache", "baggy_eyes", "asian", "cat_eyes",
    "eye_patch", "baby_eyes", "alien_eyes",
];

/// Registered hat names (28 distinct keys; the empty-rank fallback slot loads [`NO_HAT_TYPO_PATH`] separately).
pub const HATS: [&str; 28] = [
    "no_hat", "soldier_helmet", "blonde_boy", "blonde_girl", "brunette_girl", "brown_boy",
    "anime_hair", "mohawk", "mohawk_red", "cowboy", "straw_hat", "powdered_wig", "ponytail",
    "witch_hat", "hood", "horned_helmet", "hair_band", "cat_ears", "unicorn", "roman_helmet",
    "chef_hat", "top_hat", "tricone", "asian_hat", "mad_hair", "baseball_cap", "crown", "antenna_0",
];

/// Rank icon names indexed by numeric rank `0..=21`.
pub const RANKS: [&str; 22] = [
    "rank_0", "rank_1", "rank_2", "rank_3", "rank_4", "rank_5", "rank_6", "rank_7", "rank_8",
    "rank_9", "rank_10", "rank_11", "rank_12", "rank_13", "rank_14", "rank_15", "rank_16",
    "rank_17", "rank_18", "rank_19", "rank_20", "rank_21",
];

/// UI icon names (28).
pub const UI_ICONS: [&str; 28] = [
    "axis_option_0", "axis_option_1", "axis_option_2", "axis_option_3", "fx_option",
    "dx_dy_option", "empty_set", "mute", "unmute", "play_option", "pause_option", "lock",
    "unlock", "turn_30s", "turn_1m", "turn_2m", "turn_3m", "turn_5m", "turn_inf",
    "turns_sequential", "turns_simultaneous", "no_chat", "view_chat", "no_chat_new_chat",
    "view_names", "hide_names", "view_recent_functions", "view_all_functions",
];

/// Formats the canonical `res://<dir>/<name>.svg` resource path for a cosmetic layer.
pub fn path_of(kind: TextureKind, name: &str) -> String {
    let dir = match kind {
        TextureKind::Skin => "skins",
        TextureKind::Face => "faces",
        TextureKind::Hat => "hats",
    };
    format!("res://{}/{}.svg", dir, name)
}

/// Secondary double-slash `no_hat` path used for the standalone `empty` texture slot.
pub const NO_HAT_TYPO_PATH: &str = "res://hats//no_hat.svg";

/// Chat button visual state keys.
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

/// Storage slot abstraction for the six direct icon fields on [`GraphwarTextureLoader`].
/// Allows headless string loaders to keep `Option<String>` while Godot builds store a
/// nullable raw handle matching the original 16-byte `Gd<Texture2D>` layout.
pub trait TextureSlot<T>: Sized {
    fn from_opt(value: Option<T>) -> Self;
    fn to_opt(&self) -> Option<T>;
    fn is_present(&self) -> bool;
}

impl<T: Clone> TextureSlot<T> for Option<T> {
    fn from_opt(value: Option<T>) -> Self {
        value
    }

    fn to_opt(&self) -> Option<T> {
        self.clone()
    }

    fn is_present(&self) -> bool {
        self.is_some()
    }
}

/// Holds the 12 texture lookup maps and 6 direct icon slots in field layout order.
/// Generic over `T` (and direct slot representation `S`) so offline path inspection
/// and live Godot `Gd<Texture2D>` handles share construction logic.
#[repr(C)]
#[derive(Debug)]
pub struct GraphwarTextureLoader<T = String, S = Option<T>> {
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
    pub play: S,
    pub pause: S,
    pub lock: S,
    pub unlock: S,
    pub empty: S,
    pub empty_set: S,
}

impl GraphwarTextureLoader {
    /// Constructs an offline loader storing the requested resource paths directly.
    pub fn new() -> Self {
        Self::load_with(|path| Some(path.to_owned()))
    }
}

impl<T: Clone> GraphwarTextureLoader<T> {
    pub fn load_with(load: impl FnMut(&str) -> Option<T>) -> Self {
        Self::load_with_slot(load)
    }
}

impl<T, S: TextureSlot<T>> Default for GraphwarTextureLoader<T, S> {
    fn default() -> Self {
        Self::load_with_slot(|_| None)
    }
}

impl<T, S: TextureSlot<T>> GraphwarTextureLoader<T, S> {
    pub fn load_with_slot(mut load: impl FnMut(&str) -> Option<T>) -> Self {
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
            load(&ui_icon_path(view_functions_button_icon_name(
                *mode == ViewFunctionMode::All,
            )))
        });
        let names = table([true, false], |show| {
            load(&ui_icon_path(names_button_icon_name(*show)))
        });
        let mute = table([true, false], |muted| {
            load(&ui_icon_path(mute_button_icon_name(*muted)))
        });
        let skin = table(SKINS.into_iter().map(str::to_owned), |name| {
            load(&path_of(TextureKind::Skin, name))
        });
        let face = table(FACES.into_iter().map(str::to_owned), |name| {
            load(&path_of(TextureKind::Face, name))
        });
        let hat = table(HATS.into_iter().map(str::to_owned), |name| {
            load(&path_of(TextureKind::Hat, name))
        });
        let ranks = table(0..RANKS.len() as u32, |rank| {
            load(&rank_icon_path(RANKS[*rank as usize]))
        });
        let play = S::from_opt(load("res://play_option.svg"));
        let pause = S::from_opt(load("res://pause_option.svg"));
        let lock = S::from_opt(load("res://lock.svg"));
        let unlock = S::from_opt(load("res://unlock.svg"));
        let empty = S::from_opt(load(NO_HAT_TYPO_PATH));
        let empty_set = S::from_opt(load("res://empty_set.svg"));
        let chat = table(ChatTextures::ALL, |state| load(state.icon_path()));
        Self {
            axis,
            function,
            turns,
            time,
            view,
            names,
            mute,
            skin,
            face,
            hat,
            ranks,
            chat,
            play,
            pause,
            lock,
            unlock,
            empty,
            empty_set,
        }
    }
}

impl<T: Clone, S: TextureSlot<T>> GraphwarTextureLoader<T, S> {
    pub fn get_skin_texture(&self, name: &str) -> Option<T> {
        self.skin.get(name).cloned()
    }

    pub fn get_face_texture(&self, name: &str) -> Option<T> {
        self.face.get(name).cloned()
    }

    pub fn get_hat_texture(&self, name: &str) -> Option<T> {
        self.hat.get(name).cloned()
    }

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

    /// Looks up a chat button texture by value, panicking if the state key is absent.
    pub fn get_chat_texture(&self, state: ChatTextures) -> T {
        self.chat.get(&state).unwrap().clone()
    }

    pub fn get_play_option_texture(&self) -> Option<T> {
        self.play.to_opt()
    }

    pub fn get_pause_option_texture(&self) -> Option<T> {
        self.pause.to_opt()
    }

    pub fn get_lock_option_texture(&self, locked: bool) -> Option<T> {
        if locked {
            self.lock.to_opt()
        } else {
            self.unlock.to_opt()
        }
    }

    pub fn get_empty_texture(&self) -> Option<T> {
        self.empty.to_opt()
    }

    pub fn get_empty_set_texture(&self) -> Option<T> {
        self.empty_set.to_opt()
    }

    /// Resolves a UI icon slot by stem name without maintaining a separate string table.
    pub fn ui_by_name(&self, name: &str) -> Option<T> {
        fn key<K: Copy>(keys: &[K], path: fn(K) -> &'static str, name: &str) -> Option<K> {
            keys.iter().copied().find(|&k| {
                path(k)
                    .strip_prefix("res://")
                    .and_then(|s| s.strip_suffix(".svg"))
                    == Some(name)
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
                self.chat
                    .contains_key(&state)
                    .then(|| self.get_chat_texture(state))
            }
        }
    }
}

impl<T, S: TextureSlot<T>> GraphwarTextureLoader<T, S> {
    /// Total count of entries across the three cosmetic tables (`skin`, `face`, `hat`).
    pub fn len(&self) -> usize {
        self.skin.len() + self.face.len() + self.hat.len()
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// Total count of populated slots across all 12 maps and 6 direct icon fields.
    pub fn loaded_count(&self) -> usize {
        let direct = [
            &self.play,
            &self.pause,
            &self.lock,
            &self.unlock,
            &self.empty,
            &self.empty_set,
        ];
        self.axis.len()
            + self.function.len()
            + self.turns.len()
            + self.time.len()
            + self.view.len()
            + self.names.len()
            + self.mute.len()
            + self.len()
            + self.ranks.len()
            + self.chat.len()
            + direct.iter().filter(|slot| slot.is_present()).count()
    }
}

/// Icon stem used for tie endgame popups (`add_tie_icon`).
pub const EMPTY_SET_ICON: &str = "empty_set";

pub const fn mute_button_icon_name(muted: bool) -> &'static str {
    if muted { "mute" } else { "unmute" }
}

pub const fn names_button_icon_name(show_names: bool) -> &'static str {
    if show_names { "view_names" } else { "hide_names" }
}

pub const fn view_functions_button_icon_name(view_all: bool) -> &'static str {
    if view_all {
        "view_all_functions"
    } else {
        "view_recent_functions"
    }
}

pub const fn play_pause_icon_name(paused: bool) -> &'static str {
    if paused { "play_option" } else { "pause_option" }
}

pub const fn lock_button_icon_name(locked: bool) -> &'static str {
    if locked { "lock" } else { "unlock" }
}

pub const fn chat_button_icon_name(state: u8) -> Option<&'static str> {
    match state {
        0 => Some("no_chat"),
        1 => Some("view_chat"),
        2 => Some("no_chat_new_chat"),
        _ => None,
    }
}

pub const fn axis_mode_icon_name(mode: u8) -> Option<&'static str> {
    match mode {
        0 => Some("axis_option_0"),
        1 => Some("axis_option_1"),
        2 => Some("axis_option_2"),
        3 => Some("axis_option_3"),
        _ => None,
    }
}

pub const fn function_mode_icon_name(mode: u8) -> Option<&'static str> {
    match mode {
        0 => Some("fx_option"),
        1 => Some("dx_dy_option"),
        _ => None,
    }
}

pub const fn turn_mode_icon_name(mode: u8) -> Option<&'static str> {
    match mode {
        0 => Some("turns_sequential"),
        1 => Some("turns_simultaneous"),
        _ => None,
    }
}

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

pub fn ui_icon_path(name: &str) -> String {
    format!("res://{name}.svg")
}

pub fn rank_icon_path(name: &str) -> String {
    format!("res://ranks/{name}.svg")
}

#[cfg(feature = "gdext-bindings")]
mod godot_loader {
    use godot::classes::{Engine, FileAccess, ResourceLoader, Texture2D};
    use godot::meta::GodotType;
    use godot::prelude::*;

    use super::{
        AxisMode, ChatTextures, FunctionMode, GraphwarTextureLoader, TextureSlot, TimeMode,
        TurnMode, ViewFunctionMode, RANKS,
    };

    type RawTexture = <Option<Gd<Texture2D>> as GodotType>::Ffi;

    /// Nullable raw Godot texture handle occupying the exact same size as `Gd<Texture2D>`.
    #[repr(transparent)]
    #[derive(Debug, Clone)]
    pub struct TextureHandle(RawTexture);

    impl Default for TextureHandle {
        fn default() -> Self {
            Self(Option::<Gd<Texture2D>>::None.into_ffi())
        }
    }

    impl TextureSlot<Gd<Texture2D>> for TextureHandle {
        fn from_opt(value: Option<Gd<Texture2D>>) -> Self {
            Self(value.into_ffi())
        }

        fn to_opt(&self) -> Option<Gd<Texture2D>> {
            Option::<Gd<Texture2D>>::from_ffi(self.0.clone())
        }

        fn is_present(&self) -> bool {
            self.to_opt().is_some()
        }
    }

    /// Default root directory for locally extracted texture assets.
    pub const DEFAULT_ASSETS_ROOT: &str = "res://assets";

    /// Imported textures can exist without a source SVG on disk.
    pub fn load_texture_resource(assets_root: &str, res_path: &str) -> Option<Gd<Texture2D>> {
        let mut loader = ResourceLoader::singleton();
        let orig = GString::from(res_path);
        // The editor checks for a source file before reading import metadata on startup.
        let can_import = !Engine::singleton().is_editor_hint() || FileAccess::file_exists(&orig);
        if loader.has_cached(&orig) || (can_import && loader.exists(&orig)) {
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

    /// Godot runtime texture loader holding cloned `Gd<Texture2D>` references.
    #[repr(transparent)]
    #[derive(Debug, Default)]
    pub struct GodotTextureLoader(GraphwarTextureLoader<Gd<Texture2D>, TextureHandle>);

    #[cfg(target_pointer_width = "64")]
    const _: () = {
        use std::mem::{offset_of, size_of};
        type Inner = GraphwarTextureLoader<Gd<Texture2D>, TextureHandle>;
        let handle = size_of::<Gd<Texture2D>>();
        assert!(size_of::<TextureHandle>() == handle);
        assert!(size_of::<GodotTextureLoader>() == 576 + 6 * handle);
        assert!(offset_of!(Inner, chat) == 528);
        assert!(offset_of!(Inner, play) == 576);
        assert!(offset_of!(Inner, empty_set) == 576 + 5 * handle);
        if !cfg!(debug_assertions) {
            assert!(handle == 16);
            assert!(size_of::<GodotTextureLoader>() == 672);
            assert!(size_of::<std::cell::RefCell<GodotTextureLoader>>() + 16 == 696);
        }
    };

    impl std::ops::Deref for GodotTextureLoader {
        type Target = GraphwarTextureLoader<Gd<Texture2D>, TextureHandle>;

        fn deref(&self) -> &Self::Target {
            &self.0
        }
    }

    impl GodotTextureLoader {
        /// Returns `(field_name, byte_offset, byte_size)` for all 18 loader fields.
        pub const fn field_layout() -> [(&'static str, usize, usize); 18] {
            use std::collections::HashMap;
            use std::mem::{offset_of, size_of};
            type Inner = GraphwarTextureLoader<Gd<Texture2D>, TextureHandle>;
            let map_sz = size_of::<HashMap<u32, Gd<Texture2D>>>();
            let slot_sz = size_of::<TextureHandle>();
            [
                ("axis", offset_of!(Inner, axis), map_sz),
                ("function", offset_of!(Inner, function), map_sz),
                ("turns", offset_of!(Inner, turns), map_sz),
                ("time", offset_of!(Inner, time), map_sz),
                ("view", offset_of!(Inner, view), map_sz),
                ("names", offset_of!(Inner, names), map_sz),
                ("mute", offset_of!(Inner, mute), map_sz),
                ("skin", offset_of!(Inner, skin), map_sz),
                ("face", offset_of!(Inner, face), map_sz),
                ("hat", offset_of!(Inner, hat), map_sz),
                ("ranks", offset_of!(Inner, ranks), map_sz),
                ("chat", offset_of!(Inner, chat), map_sz),
                ("play", offset_of!(Inner, play), slot_sz),
                ("pause", offset_of!(Inner, pause), slot_sz),
                ("lock", offset_of!(Inner, lock), slot_sz),
                ("unlock", offset_of!(Inner, unlock), slot_sz),
                ("empty", offset_of!(Inner, empty), slot_sz),
                ("empty_set", offset_of!(Inner, empty_set), slot_sz),
            ]
        }
        pub fn new_empty() -> Self {
            Self::default()
        }

        pub fn new() -> Self {
            Self::with_assets_root(DEFAULT_ASSETS_ROOT)
        }

        pub fn with_assets_root(assets_root: &str) -> Self {
            Self(GraphwarTextureLoader::load_with_slot(|path| {
                load_texture_resource(assets_root, path)
            }))
        }

        pub fn get_rank_texture_by_name(&self, name: &str) -> Option<Gd<Texture2D>> {
            self.get_rank_texture(RANKS.iter().position(|k| *k == name)? as u32)
        }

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
            let mode = if view_all {
                ViewFunctionMode::All
            } else {
                ViewFunctionMode::Recent
            };
            self.0.get_view_function_texture(&mode)
        }

        pub fn get_play_pause_texture(&self, paused: bool) -> Option<Gd<Texture2D>> {
            if paused {
                self.get_play_option_texture()
            } else {
                self.get_pause_option_texture()
            }
        }

        pub fn get_axis_mode_texture(&self, mode: u8) -> Option<Gd<Texture2D>> {
            self.0.get_axis_mode_texture(AxisMode::ALL.get(mode as usize)?)
        }

        pub fn get_function_mode_texture(&self, mode: u8) -> Option<Gd<Texture2D>> {
            self.0
                .get_function_mode_texture(FunctionMode::ALL.get(mode as usize)?)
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
            self.0
                .chat
                .contains_key(&key)
                .then(|| self.0.get_chat_texture(key))
        }
    }
}

#[cfg(feature = "gdext-bindings")]
pub use godot_loader::{load_texture_resource, GodotTextureLoader, DEFAULT_ASSETS_ROOT};

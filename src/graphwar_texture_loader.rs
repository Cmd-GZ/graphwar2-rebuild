//! Preloads and indexes cosmetic, rank, and UI icon SVG textures by mode or asset name.

use std::collections::HashMap;

#[cfg(feature = "gdext-bindings")]
use godot::{
    classes::{CompressedTexture2D, Engine, FileAccess, ResourceLoader, Texture2D},
    prelude::*,
};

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
    "blue",
    "gray",
    "pink",
    "purple",
    "red",
    "target",
    "white_skin",
    "yellow",
    "green",
    "light_green",
    "true_purple",
    "brown",
    "calico",
    "wargod",
    "arrow",
    "face_paint_1",
    "face_paint_2",
    "bot_0",
    "bot_1",
    "bot_2",
    "bot_3",
    "bot_4",
    "bot_5",
];

/// Registered face names (17).
pub const FACES: [&str; 17] = [
    "no_face",
    "anime_eyes",
    "bot_0",
    "regular_eyes",
    "blue_eyes",
    "green_eyes",
    "purple_eyes",
    "aviator_glare",
    "cute_eyes",
    "nerd_glasses",
    "mustache",
    "baggy_eyes",
    "asian",
    "cat_eyes",
    "eye_patch",
    "baby_eyes",
    "alien_eyes",
];

/// Registered hat names (28 distinct keys; the empty-rank fallback slot loads [`NO_HAT_TYPO_PATH`] separately).
pub const HATS: [&str; 28] = [
    "no_hat",
    "soldier_helmet",
    "blonde_boy",
    "blonde_girl",
    "brunette_girl",
    "brown_boy",
    "anime_hair",
    "mohawk",
    "mohawk_red",
    "cowboy",
    "straw_hat",
    "powdered_wig",
    "ponytail",
    "witch_hat",
    "hood",
    "horned_helmet",
    "hair_band",
    "cat_ears",
    "unicorn",
    "roman_helmet",
    "chef_hat",
    "top_hat",
    "tricone",
    "asian_hat",
    "mad_hair",
    "baseball_cap",
    "crown",
    "antenna_0",
];

/// Rank icon names indexed by numeric rank `0..=21`.
pub const RANKS: [&str; 22] = [
    "rank_0", "rank_1", "rank_2", "rank_3", "rank_4", "rank_5", "rank_6", "rank_7", "rank_8",
    "rank_9", "rank_10", "rank_11", "rank_12", "rank_13", "rank_14", "rank_15", "rank_16",
    "rank_17", "rank_18", "rank_19", "rank_20", "rank_21",
];

/// UI icon names (28).
pub const UI_ICONS: [&str; 28] = [
    "axis_option_0",
    "axis_option_1",
    "axis_option_2",
    "axis_option_3",
    "fx_option",
    "dx_dy_option",
    "empty_set",
    "mute",
    "unmute",
    "play_option",
    "pause_option",
    "lock",
    "unlock",
    "turn_30s",
    "turn_1m",
    "turn_2m",
    "turn_3m",
    "turn_5m",
    "turn_inf",
    "turns_sequential",
    "turns_simultaneous",
    "no_chat",
    "view_chat",
    "no_chat_new_chat",
    "view_names",
    "hide_names",
    "view_recent_functions",
    "view_all_functions",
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
pub enum ChatTextures {
    #[default]
    ClosedNoUnread = 0,
    Open = 1,
    ClosedUnread = 2,
}

impl ChatTextures {
    pub const ALL: [Self; 3] = [Self::ClosedNoUnread, Self::Open, Self::ClosedUnread];
}

#[cfg(feature = "gdext-bindings")]
/// Owns twelve texture maps and six directly loaded icons.
#[derive(Debug)]
pub struct GraphwarTextureLoader {
    pub axis: HashMap<AxisMode, Gd<Texture2D>>,
    pub function: HashMap<FunctionMode, Gd<Texture2D>>,
    pub turns: HashMap<TurnMode, Gd<Texture2D>>,
    pub time: HashMap<TimeMode, Gd<Texture2D>>,
    pub view: HashMap<ViewFunctionMode, Gd<Texture2D>>,
    pub names: HashMap<bool, Gd<Texture2D>>,
    pub mute: HashMap<bool, Gd<Texture2D>>,
    pub skin: HashMap<String, Gd<Texture2D>>,
    pub face: HashMap<String, Gd<Texture2D>>,
    pub hat: HashMap<String, Gd<Texture2D>>,
    pub ranks: HashMap<u32, Gd<Texture2D>>,
    pub play: Gd<Texture2D>,
    pub pause: Gd<Texture2D>,
    pub lock: Gd<Texture2D>,
    pub unlock: Gd<Texture2D>,
    pub empty: Gd<Texture2D>,
    pub empty_set: Gd<Texture2D>,
    pub chat: HashMap<ChatTextures, Gd<Texture2D>>,
}

#[cfg(feature = "gdext-bindings")]
impl GraphwarTextureLoader {
    pub fn new() -> Self {
        use self::load_texture_resource as texture;
        fn table<K: Eq + std::hash::Hash>(
            keys: impl IntoIterator<Item = K>,
            mut get: impl FnMut(&K) -> Gd<Texture2D>,
        ) -> HashMap<K, Gd<Texture2D>> {
            let mut result = HashMap::new();
            for key in keys {
                let value = get(&key);
                result.insert(key, value);
            }
            result
        }

        let axis = table(AxisMode::ALL, |mode| texture(mode.icon_path()));
        let function = table(FunctionMode::ALL, |mode| texture(mode.icon_path()));
        let turns = table(TurnMode::ALL, |mode| texture(mode.icon_path()));
        let time = table(TimeMode::ALL, |mode| texture(mode.icon_path()));
        let view = table([ViewFunctionMode::Recent, ViewFunctionMode::All], |mode| {
            texture(&ui_icon_path(view_functions_button_icon_name(
                *mode == ViewFunctionMode::All,
            )))
        });
        let names = table([true, false], |show| {
            texture(&ui_icon_path(names_button_icon_name(*show)))
        });
        let mute = table([true, false], |muted| {
            texture(&ui_icon_path(mute_button_icon_name(*muted)))
        });
        let skin = table(SKINS.into_iter().map(str::to_owned), |name| {
            texture(&path_of(TextureKind::Skin, name))
        });
        let face = table(FACES.into_iter().map(str::to_owned), |name| {
            texture(&path_of(TextureKind::Face, name))
        });
        let hat = table(HATS.into_iter().map(str::to_owned), |name| {
            texture(&path_of(TextureKind::Hat, name))
        });
        let ranks = table(0..RANKS.len() as u32, |rank| {
            texture(&rank_icon_path(RANKS[*rank as usize]))
        });
        let play = texture("res://play_option.svg");
        let pause = texture("res://pause_option.svg");
        let lock = texture("res://lock.svg");
        let unlock = texture("res://unlock.svg");
        let empty = texture(NO_HAT_TYPO_PATH);
        let empty_set = texture("res://empty_set.svg");
        let chat = table(ChatTextures::ALL, |state| texture(state.icon_path()));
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
            play,
            pause,
            lock,
            unlock,
            empty,
            empty_set,
            chat,
        }
    }

    pub fn get_skin_texture(&self, name: &str) -> Option<Gd<Texture2D>> {
        self.skin.get(name).cloned()
    }

    pub fn get_face_texture(&self, name: &str) -> Option<Gd<Texture2D>> {
        self.face.get(name).cloned()
    }

    pub fn get_hat_texture(&self, name: &str) -> Option<Gd<Texture2D>> {
        self.hat.get(name).cloned()
    }

    pub fn get_rank_texture(&self, rank: u32) -> Option<Gd<Texture2D>> {
        self.ranks.get(&rank).cloned()
    }

    pub fn get_axis_mode_texture(&self, mode: &AxisMode) -> Option<Gd<Texture2D>> {
        self.axis.get(mode).cloned()
    }

    pub fn get_function_mode_texture(&self, mode: &FunctionMode) -> Option<Gd<Texture2D>> {
        self.function.get(mode).cloned()
    }

    pub fn get_turn_mode_texture(&self, mode: &TurnMode) -> Option<Gd<Texture2D>> {
        self.turns.get(mode).cloned()
    }

    pub fn get_time_mode_texture(&self, mode: &TimeMode) -> Option<Gd<Texture2D>> {
        self.time.get(mode).cloned()
    }

    pub fn get_view_function_texture(&self, mode: &ViewFunctionMode) -> Option<Gd<Texture2D>> {
        self.view.get(mode).cloned()
    }

    pub fn get_names_button_texture(&self, show: &bool) -> Option<Gd<Texture2D>> {
        self.names.get(show).cloned()
    }

    pub fn get_mute_button_texture(&self, muted: &bool) -> Option<Gd<Texture2D>> {
        self.mute.get(muted).cloned()
    }

    /// Looks up a chat button texture by value, panicking if the state key is absent.
    pub fn get_chat_texture(&self, state: ChatTextures) -> Gd<Texture2D> {
        self.chat.get(&state).unwrap().clone()
    }

    pub fn get_play_option_texture(&self) -> Gd<Texture2D> {
        self.play.clone()
    }

    pub fn get_pause_option_texture(&self) -> Gd<Texture2D> {
        self.pause.clone()
    }

    pub fn get_lock_option_texture(&self, locked: bool) -> Gd<Texture2D> {
        if locked {
            self.lock.clone()
        } else {
            self.unlock.clone()
        }
    }

    pub fn get_empty_texture(&self) -> Gd<Texture2D> {
        self.empty.clone()
    }

    pub fn get_empty_set_texture(&self) -> Gd<Texture2D> {
        self.empty_set.clone()
    }
}

/// Icon stem used for tie endgame popups (`add_tie_icon`).
pub const EMPTY_SET_ICON: &str = "empty_set";

pub const fn mute_button_icon_name(muted: bool) -> &'static str {
    if muted {
        "mute"
    } else {
        "unmute"
    }
}

pub const fn names_button_icon_name(show_names: bool) -> &'static str {
    if show_names {
        "view_names"
    } else {
        "hide_names"
    }
}

pub const fn view_functions_button_icon_name(view_all: bool) -> &'static str {
    if view_all {
        "view_all_functions"
    } else {
        "view_recent_functions"
    }
}

pub const fn play_pause_icon_name(paused: bool) -> &'static str {
    if paused {
        "play_option"
    } else {
        "pause_option"
    }
}

pub const fn lock_button_icon_name(locked: bool) -> &'static str {
    if locked {
        "lock"
    } else {
        "unlock"
    }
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
pub const DEFAULT_ASSETS_ROOT: &str = "res://assets";

#[cfg(feature = "gdext-bindings")]
fn load_texture_resource(path: &str) -> Gd<Texture2D> {
    let mut loader = ResourceLoader::singleton();
    let original = GString::from(path);
    // Import metadata may outlive the source SVG while the editor is scanning.
    let ready = !Engine::singleton().is_editor_hint() || FileAccess::file_exists(&original);
    if loader.has_cached(&original) || (ready && loader.exists(&original)) {
        if let Ok(texture) = try_load::<Texture2D>(path) {
            return texture;
        }
    }
    for candidate in crate::entity_drawer::asset_candidates(DEFAULT_ASSETS_ROOT, path) {
        if !FileAccess::file_exists(candidate.as_str()) {
            continue;
        }
        // Direct CTEX files need the concrete type hint during editor import.
        if candidate.ends_with(".ctex") {
            if let Ok(texture) = try_load::<CompressedTexture2D>(candidate.as_str()) {
                return texture.upcast();
            }
        } else if let Ok(texture) = try_load::<Texture2D>(candidate.as_str()) {
            return texture;
        }
    }
    panic!("failed to load resource at '{path}'")
}

#[cfg(feature = "gdext-bindings")]
#[cfg(target_pointer_width = "64")]
const _: () = {
    use std::mem::{offset_of, size_of};
    let handle = size_of::<Gd<Texture2D>>();
    assert!(size_of::<GraphwarTextureLoader>() == 576 + 6 * handle);
    assert!(offset_of!(GraphwarTextureLoader, chat) == 528);
    assert!(offset_of!(GraphwarTextureLoader, play) == 576);
    assert!(offset_of!(GraphwarTextureLoader, empty_set) == 576 + 5 * handle);
    if !cfg!(debug_assertions) {
        assert!(handle == 16);
        assert!(size_of::<GraphwarTextureLoader>() == 672);
        assert!(size_of::<std::cell::RefCell<GraphwarTextureLoader>>() + 16 == 696);
    }
};

#[cfg(feature = "gdext-bindings")]
impl GraphwarTextureLoader {
    /// Returns `(field_name, byte_offset, byte_size)` for all 18 loader fields.
    pub const fn field_layout() -> [(&'static str, usize, usize); 18] {
        use std::collections::HashMap;
        use std::mem::{offset_of, size_of};
        let map_sz = size_of::<HashMap<u32, Gd<Texture2D>>>();
        let slot_sz = size_of::<Gd<Texture2D>>();
        [
            ("axis", offset_of!(Self, axis), map_sz),
            ("function", offset_of!(Self, function), map_sz),
            ("turns", offset_of!(Self, turns), map_sz),
            ("time", offset_of!(Self, time), map_sz),
            ("view", offset_of!(Self, view), map_sz),
            ("names", offset_of!(Self, names), map_sz),
            ("mute", offset_of!(Self, mute), map_sz),
            ("skin", offset_of!(Self, skin), map_sz),
            ("face", offset_of!(Self, face), map_sz),
            ("hat", offset_of!(Self, hat), map_sz),
            ("ranks", offset_of!(Self, ranks), map_sz),
            ("chat", offset_of!(Self, chat), map_sz),
            ("play", offset_of!(Self, play), slot_sz),
            ("pause", offset_of!(Self, pause), slot_sz),
            ("lock", offset_of!(Self, lock), slot_sz),
            ("unlock", offset_of!(Self, unlock), slot_sz),
            ("empty", offset_of!(Self, empty), slot_sz),
            ("empty_set", offset_of!(Self, empty_set), slot_sz),
        ]
    }
}

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/texture_catalog.rs");

//! Reverse-engineering audit metadata for `graphwar_player_screen_control`.

use crate::graphwar_player_screen_control::{BlockState, ConfigField};

pub const MODULE_PATH: &str = "src/graphwar_player_screen_control.rs";

pub const FN_LOAD_ITEMS: u64 = 0x4f_57d0;
pub const FN_HAT_BUTTON_PRESSED: u64 = 0x4f_77a0;
pub const FN_FACE_BUTTON_PRESSED: u64 = 0x4f_7870;
pub const FN_SKIN_BUTTON_PRESSED: u64 = 0x4f_7940;
pub const FN_UPDATE_BUTTONS_BACKGROUND: u64 = 0x4f_8050;
pub const FN_LOCK: u64 = 0x4f_8850;
pub const FN_UNLOCK: u64 = 0x4f_8990;
pub const FN_PENDING: u64 = 0x4f_8ad0;

pub const ATTRIBUTED: [(&str, u64, u32); 8] = [
    ("load_items", FN_LOAD_ITEMS, 0x1fa0),
    ("hat_button_pressed", FN_HAT_BUTTON_PRESSED, 0xd0),
    ("face_button_pressed", FN_FACE_BUTTON_PRESSED, 0xd0),
    ("skin_button_pressed", FN_SKIN_BUTTON_PRESSED, 0x270),
    ("update_buttons_background", FN_UPDATE_BUTTONS_BACKGROUND, 0x2e0),
    ("lock", FN_LOCK, 0x140),
    ("unlock", FN_UNLOCK, 0x140),
    ("pending", FN_PENDING, 0x140),
];

pub const ATTRIBUTED_FUNCS: usize = 8;

pub const ANCHOR_LINES: [(u32, u32); 22] = [
    (113, 39),
    (118, 28),
    (120, 118),
    (123, 68),
    (127, 28),
    (131, 28),
    (135, 103),
    (139, 74),
    (156, 103),
    (159, 74),
    (165, 64),
    (183, 102),
    (186, 73),
    (192, 64),
    (230, 113),
    (233, 111),
    (252, 107),
    (255, 113),
    (260, 107),
    (263, 113),
    (268, 107),
    (271, 113),
];

pub fn lines_of(col: u32) -> Vec<u32> {
    ANCHOR_LINES
        .iter()
        .filter(|(_, c)| *c == col)
        .map(|(l, _)| *l)
        .collect()
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ButtonAction {
    pub callback: &'static str,
    pub fn_addr: u64,
    pub field: ConfigField,
    pub setter_addr: u64,
    pub setter_slot: u64,
}

pub const BUTTON_ACTIONS: [ButtonAction; 3] = [
    ButtonAction {
        callback: "skin_button_pressed",
        fn_addr: FN_SKIN_BUTTON_PRESSED,
        field: ConfigField::Skin,
        setter_addr: 0x41_7e20,
        setter_slot: 0x9b_b6f0,
    },
    ButtonAction {
        callback: "face_button_pressed",
        fn_addr: FN_FACE_BUTTON_PRESSED,
        field: ConfigField::Face,
        setter_addr: 0x41_7d50,
        setter_slot: 0x9b_b6e8,
    },
    ButtonAction {
        callback: "hat_button_pressed",
        fn_addr: FN_HAT_BUTTON_PRESSED,
        field: ConfigField::Hat,
        setter_addr: 0x41_7c70,
        setter_slot: 0x9b_b6e0,
    },
];

pub fn field_of_callback(fn_addr: u64) -> Option<ConfigField> {
    BUTTON_ACTIONS
        .iter()
        .find(|a| a.fn_addr == fn_addr)
        .map(|a| a.field)
}

pub fn field_of_setter(setter_addr: u64) -> Option<ConfigField> {
    BUTTON_ACTIONS
        .iter()
        .find(|a| a.setter_addr == setter_addr)
        .map(|a| a.field)
}

impl BlockState {
    pub fn fn_addr(self) -> u64 {
        match self {
            BlockState::Locked => FN_LOCK,
            BlockState::Pending => FN_PENDING,
            BlockState::Unlocked => FN_UNLOCK,
        }
    }

    pub fn from_fn_addr(addr: u64) -> Option<BlockState> {
        [BlockState::Locked, BlockState::Pending, BlockState::Unlocked]
            .iter()
            .copied()
            .find(|s| s.fn_addr() == addr)
    }
}

pub const SET_VISIBLE_SLOT: u64 = 0x9b_a978;
pub const SET_VISIBLE_WRAPPER: u64 = 0x8a_b200;

pub const NODE_NAMES: [(&str, usize); 6] = [
    ("SkinsVbox", 9),
    ("FacesVbox", 9),
    ("HatsVbox", 8),
    ("GraphwarRootNode", 16),
    ("SkinBlock", 9),
    ("PendingBlock", 12),
];

pub const NODES_BY_FUNC: [(&str, &[&str]); 6] = [
    ("load_items", &["SkinsVbox", "FacesVbox", "HatsVbox"]),
    ("update_buttons_background", &["FacesVbox", "HatsVbox"]),
    ("skin_button_pressed", &["GraphwarRootNode"]),
    ("face_button_pressed", &[]),
    ("hat_button_pressed", &[]),
    ("lock_/unlock_/pending", &["SkinBlock", "PendingBlock"]),
];

pub const NODE_ACCESSORS_USED: [u64; 3] = [0x3a_afa0, 0x3a_b190, 0x3a_b590];

pub const INLINED_LOADERS: [(&str, u64, u32); 3] = [
    ("load_skins::{{closure}}", 0x0044_f5c8, 52),
    ("load_faces::{{closure}}", 0x0044_de9c, 52),
    ("load_hats::{{closure}}", 0x0045_0888, 52),
];

pub const LOADER_LINES: [(&str, u32); 3] = [
    ("load_skins", 135),
    ("load_faces", 156),
    ("load_hats", 183),
];

pub const UNANCHORED_ARM64: [(&str, u64, u32); 3] = [
    ("insert_button_in_vbox", 0x0044_fa48, 1012),
    ("update_buttons_background_in_vbox", 0x0045_0020, 1180),
    ("load_items", 0x0044_ded0, 5880),
];

pub const GAME_CALLEES: [(&str, &[&str]); 6] = [
    (
        "load_items",
        &[
            "GraphwarNodes::get_node_by_name",
            "GraphwarNodes::get_node_by_name_rec",
            "GraphwarPlayerScreenControl::insert_button_in_vbox",
            "GraphwarTextureLoader::get_skin_texture",
        ],
    ),
    (
        "skin_button_pressed",
        &[
            "GraphwarNodes::get_node_by_name",
            "GraphwarPlayerConfig::set_skin",
            "GraphwarPlayerScreenControl::update_buttons_background",
        ],
    ),
    ("face_button_pressed", &["GraphwarPlayerConfig::set_face"]),
    ("hat_button_pressed", &["GraphwarPlayerConfig::set_hat"]),
    (
        "update_buttons_background",
        &[
            "GraphwarNodes::get_node_by_name",
            "GraphwarPlayerScreenControl::update_buttons_background_in_vbox",
            "GraphwarTextureLoader::get_skin_texture",
        ],
    ),
    (
        "lock / unlock / pending",
        &[
            "GraphwarNodes::get_node_by_name",
            "CanvasItem::set_visible",
        ],
    ),
];

pub const LOAD_ITEMS_GODOT_CALLS: [&str; 8] = [
    "PackedScene::instantiate_as",
    "godot_core::tools::save_load::load",
    "Button::set_button_icon",
    "Button::set_expand_icon",
    "Control::set_mouse_filter",
    "Control::set_force_pass_scroll_events",
    "GString::from(&str)",
    "Node::add_child_full",
];

pub fn unknowns() -> &'static [&'static str] {
    &["三个 setter 为什么走间接调用（语义不受影响）"]
}

pub const NAME_ROWS: usize = 13;

pub const INSERT_ADD_CHILD_SITES: [u64; 3] = [0x44_fbf4, 0x44_fcd0, 0x44_fd48];
pub const INSERT_ADD_CHILD_FLAGS: (bool, u8) = (false, 0);

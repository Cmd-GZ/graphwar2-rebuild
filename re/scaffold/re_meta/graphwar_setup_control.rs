//! Reverse-engineering audit metadata for `graphwar_setup_control`.

pub const MODULE_FUNCS: [u64; 37] = [
    0x4b_88d0, 0x4b_8a50, 0x4b_cc60, 0x4b_ce80, 0x4b_d030, 0x4b_d280,
    0x4c_1e40, 0x4c_2140, 0x4c_27f0, 0x4c_2b90, 0x4c_2ef0, 0x4c_44b0, 0x4c_4850, 0x4c_4c20,
    0x4c_5b50, 0x4c_5c00, 0x4c_5cb0, 0x4c_5d60,
    0x4c_f670, 0x4d_1ca0, 0x4d_1d50, 0x4d_1e00, 0x4d_1e60, 0x4d_1f10, 0x4d_2550, 0x4d_2600,
    0x4d_2f70, 0x4d_3180, 0x4d_88b0, 0x4d_8a00, 0x4d_8d30, 0x4d_8ff0, 0x4d_9270, 0x4d_9370,
    0x4d_9500, 0x4d_95f0, 0x4d_96e0,
];

pub const LOCATION_ANCHOR_COUNT: usize = 70;
pub const ATTRIBUTED_FUNCS_AFTER_FLATTENING: usize = 21;

pub const FN_SETUP_WIRING: u64 = 0x4c_f670;
pub const FN_TEAM_LIST_REBUILD: u64 = 0x4d_3180;
pub const FN_PLAYER_ROW: u64 = 0x4c_4c20;
pub const FN_SOLDIER_ICONS: u64 = 0x4c_2ef0;
pub const FN_PLAYER_NAME: u64 = 0x4c_1e40;
pub const FN_RANK_ICON: u64 = 0x4c_2140;
pub const FN_MODE_PANEL_SYNC: u64 = FN_IS_LEADER_LOCAL;
pub const FN_EVENT_CALLBACKS: [u64; 3] = [0x4c_27f0, 0x4c_44b0, 0x4c_4850];
pub const FN_ICON_PATH_TABLE: u64 = 0x4c_9190;

pub const FN_UPDATE_NAME: u64 = 0x4c_1e40;
pub const FN_UPDATE_RANK: u64 = 0x4c_2140;
pub const FN_IS_LEADER_LOCAL: u64 = 0x4c_2b90;
pub const FN_UPDATE_SOLDIERS: u64 = 0x4c_2ef0;
pub const FN_CONNECT_ENTRY_BUTTONS: u64 = 0x4c_4c20;

pub const FN_CLEAR_STATE_ARM64: u64 = 0x4c_6878;
pub const FN_CLEAR_STATE_ARM64_SIZE: u32 = 804;

pub const FN_ENABLE_PLAY_CHAT_BUTTON_ARM64: u64 = 0x4c_a2f4;
pub const FN_ENABLE_PLAY_CHAT_BUTTON_ARM64_SIZE: u32 = 76;

pub const FN_ON_VISIBILITY_CHANGE_ARM64: u64 = 0x4c_91e4;
pub const FN_ON_VISIBILITY_CHANGE_ARM64_SIZE: u32 = 140;

pub const FN_SETUP_TRAIT_IMPL: u64 = 0x4b_d030;
pub const FN_SETUP_INHERENT_IMPL: u64 = 0x4b_d280;
pub const FN_SETUP_CALLBACK_WRITER: u64 = 0x4b_ce80;
pub const FN_SETUP_REGISTER_CONSTANTS: u64 = 0x4b_8a50;
pub const MSG_UPCAST_FAILED: &str = "Upcast failed. This is a bug; please report it.";
pub const FN_SETUP_LOCK_ONCE: u64 = 0x4d_88b0;

pub const F3_ANCHORS: &[(u64, u64, u64, u32, &str, Evidence)] = &[
    (0x4c_1e40, 0x4c_1e40, 0x4c_213e, 0x2fe, "GraphwarSetupControl::update_name", Evidence::Observed),
    (0x4c_2140, 0x4c_2140, 0x4c_27e7, 0x6a7, "GraphwarSetupControl::update_rank", Evidence::Observed),
    (0x4c_2b90, 0x4c_2b90, 0x4c_2ee2, 0x352, "GraphwarSetupControl::is_leader_local", Evidence::Observed),
    (0x4c_2ef0, 0x4c_2ef0, 0x4c_44a3, 0x15b3, "GraphwarSetupControl::update_soldiers", Evidence::Observed),
    (0x4c_4c20, 0x4c_4c20, 0x4c_5b43, 0xf23, "GraphwarSetupControl::connect_entry_buttons", Evidence::Observed),
    (0x4b_d030, 0x4b_d030, 0x4b_d27f, 0x24f, "_::__init::__inner_init (ITraitImpl)", Evidence::Observed),
    (0x4b_d280, 0x4b_d280, 0x4b_d426, 0x1a6, "_::__init::__inner_init (InherentImpl)", Evidence::Observed),
    (0x4b_ce80, 0x4b_ce80, 0x4b_d028, 0x1a8, "_::__init::__inner_init (callback writer)", Evidence::Observed),
    (0x4d_88b0, 0x4d_88b0, 0x4d_8957, 0xa7, "GraphwarSetupControl::ready::{closure#4} FnOnce", Evidence::Observed),
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Evidence {
    BitExact,
    Observed,
    Inferred,
    Unknown,
}

pub const NODE_NAME_LITERALS: &[(&str, u64, usize)] = &[
    ("PlayerNameLabel", 0x1c_2d52, 15),
    ("RankIcon", 0x19_fb70, 8),
    ("SoldierIconContainer", 0x1c_2da6, 20),
    ("SkinIcon", 0x19_f3d0, 8),
    ("FaceIcon", 0x19_f180, 8),
    ("HatIcon", 0x1c_2dba, 7),
    ("EmptyIcon", 0x1c_2dc1, 9),
    ("GraphwarRootNode", 0x19_e490, 16),
    ("ChangeTeamButton", 0x19_e030, 16),
    ("RemovePlayerButton", 0x1c_2de5, 18),
    ("AddSoldierButton", 0x19_e740, 16),
    ("RemoveSoldierButton", 0x1c_2df7, 19),
];

pub const GD_OP_LITERALS: &[(&str, u64, usize)] = &[
    ("clone", 0x1b_fe73, 5),
    ("upcast_ref", 0x1c_2a84, 10),
    ("to_godot", 0x19_f850, 8),
    ("set_texture", 0x1c_2d61, 11),
];

pub const INNER_INIT_SEQUENCE: &[(u64, u64, &str)] = &[
    (0x4b_d0a2, 0x9c_0dc0, "读登记存储（dword）"),
    (0x4b_d0b0, 0x9c_0dc4, "读登记存储（word）"),
    (0x4b_d25e, 0x4d_a1e0, "gdext 胶水 A"),
    (0x4b_d26e, 0x4d_a440, "gdext 胶水 B"),
];

pub const INNER_INIT_V1_PTRS: (u64, u64) = (0x40_d3a0, 0x41_5560);
pub const INNER_INIT_V2_PTRS: (u64, u64) = (0x40_dac0, 0x40_e6c0);
pub const SETUP_CALLBACKS: (u64, u64) = (0x4d_98d0, 0x4d_9820);
pub const LOCK_BUTTON_CLIENT_QUEUE_OFFSET: u64 = 0x1f8;
pub const FN_REQUEST_LOCK_CHANGE: u64 = 0x51_7490;

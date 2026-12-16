//! Reverse-engineering audit metadata for `graphwar_play_screen_control`.

pub const FN_SET_WIDGETS_A: u64 = 0x3d9b_50;
pub const FN_SET_WIDGETS_B: u64 = 0x3d9e_40;
pub const FN_CONNECT: u64 = 0x3d_c7f0;
pub const PANIC_LOCATION: (&str, u32) = ("src/graphwar_play_screen_control.rs", 561);
pub const FN_SHOW_VICTORY: u64 = 0x3da_130;
pub const FN_READY_LABELS: u64 = 0x3d_9000;
pub const FN_ADD_TIE_ICON: u64 = FN_READY_LABELS;

pub const OTHER_NODES: [(&str, u64); 8] = [
    ("VictoryPlayerContainer1", FN_READY_LABELS),
    ("VictoryPlayerContainer", FN_SHOW_VICTORY),
    ("SkinIcon", FN_READY_LABELS),
    ("FaceIcon", FN_SHOW_VICTORY),
    ("HatIcon", FN_SHOW_VICTORY),
    ("TeamVictoryLabel", FN_SHOW_VICTORY),
    ("SelfVictoryLabel", FN_SHOW_VICTORY),
    ("ViewFunctionsLabel", FN_CONNECT),
];

pub const STRUCT_SIZE: usize = 0x90;
pub const RCBOX_SIZE: usize = 0xa8;
pub const REFRESH_TICK_OFFSET: usize = 0x00;
pub const VIEW_FUNCTIONS_OFFSET: usize = 0x88;
pub const SHOW_NAMES_OFFSET: usize = 0x89;
pub const VIEW_FUNCTIONS_TOGGLE_DIRTY_OFFSET: usize = 0x8a;
pub const FUNCTION_EVENT_DIRTY_OFFSET: usize = 0x8b;
pub const LAST_GAME_STATE_OFFSET: usize = 0x8c;

pub const DEBUG_TEXT_OFFSET: usize = 0x38;
pub const CLEAR_STATE_RTTI_TAG: &str = "upcast_ref";
pub const RICH_TEXT_LABEL_CLEAR: u32 = 0x7b_5858;
pub const PREFIX_SELECTION_SITES: [u64; 3] = [0x3d_f208, 0x3d_f220, 0x3d_f228];

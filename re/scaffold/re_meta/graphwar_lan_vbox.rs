//! Reverse-engineering audit metadata for `graphwar_lan_vbox`.

/// Registered Godot class name.
pub const CLASS: &str = "GraphwarLanVBox";

/// Godot base class name.
pub const BASE_CLASS: &str = "VBoxContainer";

/// Number of ASCII spaces padded on each side of the formatted player count label.
pub const PLAYER_COUNT_PAD: usize = 2;

/// Byte offset of `Sender<SocketAddr>` inside `GraphwarLanVBox`.
pub const SENDER_OFFSET: usize = 0x00;

/// Byte offset of `Receiver<SocketAddr>` inside `GraphwarLanVBox`.
pub const RECEIVER_OFFSET: usize = 0x10;

/// Byte offset of `Base<VBoxContainer>` inside `GraphwarLanVBox`.
pub const BASE_OFFSET: usize = 0x20;

/// Byte offset of the cached row `HashMap<SocketAddr, Gd<Control>>` inside `GraphwarLanVBox`.
pub const ROWS_OFFSET: usize = 0x38;

/// Byte offset of `show_global` inside `GraphwarLanVBox`.
pub const SHOW_GLOBAL_OFFSET: usize = 0x68;

/// Total size in bytes of `GraphwarLanVBox` on 64-bit release builds.
pub const INSTANCE_SIZE: usize = 0x70;

/// Initial value of `show_global` (`false` selects the local LAN tab).
pub const DEFAULT_SHOW_GLOBAL: bool = false;

/// Byte stride of each `(SocketAddr, Gd<Control>)` bucket in the row cache.
pub const ROW_BUCKET_BYTES: usize = 48;

/// Byte stride of each bucket in the LAN broadcaster room table.
pub const LAN_BUCKET_BYTES: usize = 0x78;

/// Byte offset of the module/backend container field on `GraphwarRootNode`.
pub const ROOT_MODULE_CONTAINER_OFFSET: usize = 0x1668;

/// Byte offset of `GraphwarTextureLoader` on `GraphwarRootNode`.
pub const ROOT_TEXTURE_LOADER_OFFSET: usize = 0x16a0;

/// Byte offset of the LAN broadcaster slot inside the backend container.
pub const CONTAINER_LAN_SLOT: usize = 0x128;

/// Byte offset of the LAN room table relative to the backend container.
pub const LAN_TABLE_OFFSET: usize = 0x1a0;

/// Byte offset of the broker handler slot inside the backend container.
pub const CONTAINER_BROKER_SLOT: usize = 0x240;

/// Byte offset of the broker room table relative to the backend container.
pub const BROKER_TABLE_OFFSET: usize = 0x248;

/// Number of `GameInfo` fields rendered into a room row (name, player count, locked, and 4 modes).
pub const CONSUMED_FIELDS: usize = 7;

pub const SOURCE_FILE: &str = "src/graphwar_lan_vbox.rs";
pub const ROW_SCENE_LEN: u32 = 26;
pub const ROW_SCENE_X86_REFS: [u64; 2] = [0x4f97_ed, 0x4fac_67];
pub const JOIN_BUTTON_X86_REFS: [u64; 4] = [0x4f99_42, 0x4f9c_ef, 0x4fad_c1, 0x4fb1_83];

#[derive(Debug, Clone, Copy)]
pub struct FunctionEntry {
    pub arm64: u64,
    pub size: u32,
    pub name: &'static str,
    pub anchor: Option<(u32, u32)>,
    pub x86: Option<u64>,
    pub link: Link,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Link {
    UniqueAnchor,
    Observed,
    Ambiguous,
    Unknown,
}

pub const FUNCTIONS: [FunctionEntry; 13] = [
    FunctionEntry {
        arm64: 0x4380_c0,
        size: 156,
        name: "__default_virtual_call",
        anchor: None,
        x86: None,
        link: Link::Unknown,
    },
    FunctionEntry {
        arm64: 0x4381_5c,
        size: 56,
        name: "class_id",
        anchor: None,
        x86: None,
        link: Link::Unknown,
    },
    FunctionEntry {
        arm64: 0x43e7_e8,
        size: 400,
        name: "__register_methods",
        anchor: Some((54, 1)),
        x86: None,
        link: Link::Ambiguous,
    },
    FunctionEntry {
        arm64: 0x43e9_78,
        size: 400,
        name: "__register_constants",
        anchor: Some((54, 1)),
        x86: None,
        link: Link::Ambiguous,
    },
    FunctionEntry {
        arm64: 0x440f_bc,
        size: 156,
        name: "__virtual_call",
        anchor: None,
        x86: None,
        link: Link::Unknown,
    },
    FunctionEntry {
        arm64: 0x4410_58,
        size: 156,
        name: "__virtual_call",
        anchor: None,
        x86: None,
        link: Link::Unknown,
    },
    FunctionEntry {
        arm64: 0x4432_40,
        size: 512,
        name: "__inner_init",
        anchor: Some((145, 1)),
        x86: Some(0x4e8f_80),
        link: Link::UniqueAnchor,
    },
    FunctionEntry {
        arm64: 0x4434_40,
        size: 504,
        name: "__inner_init",
        anchor: Some((30, 10)),
        x86: Some(0x4e93_80),
        link: Link::UniqueAnchor,
    },
    FunctionEntry {
        arm64: 0x4436_38,
        size: 448,
        name: "__inner_init",
        anchor: Some((54, 1)),
        x86: None,
        link: Link::Ambiguous,
    },
    FunctionEntry {
        arm64: 0x4437_f8,
        size: 428,
        name: "__inner_init",
        anchor: Some((54, 1)),
        x86: None,
        link: Link::Ambiguous,
    },
    FunctionEntry {
        arm64: 0x4491_24,
        size: 264,
        name: "update_game_list::{{closure}}::{{closure}}",
        anchor: Some((59, 40)),
        x86: Some(0x4f01_c0),
        link: Link::Observed,
    },
    FunctionEntry {
        arm64: 0x450a_90,
        size: 400,
        name: "<GraphwarLanVBox as IVBoxContainer>::init",
        anchor: None,
        x86: Some(0x4f8e_80),
        link: Link::Observed,
    },
    FunctionEntry {
        arm64: 0x450c_20,
        size: 14524,
        name: "<GraphwarLanVBox as IVBoxContainer>::process",
        anchor: Some((90, 140)),
        x86: Some(0x4f90_b0),
        link: Link::UniqueAnchor,
    },
];

pub fn function_at(arm64: u64) -> Option<&'static FunctionEntry> {
    FUNCTIONS.iter().find(|f| f.arm64 == arm64)
}

pub fn function_named(name: &str) -> Option<&'static FunctionEntry> {
    FUNCTIONS.iter().find(|f| f.name == name)
}

pub const fn ghidra(x86_vaddr: u64) -> u64 {
    x86_vaddr + 0x10_0000
}

pub const PROCESS_X86: u64 = 0x4f90_b0;
pub const PROCESS_X86_SPAN: u32 = 0x4100;
pub const PROCESS_ARM64_SIZE: u32 = 14524;

pub const PROCESS_ANCHORS: [(u32, u32); 15] = [
    (90, 140),
    (110, 136),
    (113, 124),
    (116, 135),
    (122, 135),
    (123, 56),
    (127, 143),
    (128, 60),
    (132, 135),
    (133, 56),
    (137, 135),
    (138, 56),
    (167, 141),
    (172, 137),
    (174, 62),
];

pub const MODE_BUTTON_ANCHOR_PAIRS: [(u32, u32); 4] =
    [(122, 123), (127, 128), (132, 133), (137, 138)];
pub const ROW_FIELD_ANCHOR_LINES: [u32; 3] = [110, 113, 116];
pub const SOURCE_LAST_ANCHOR_LINE: u32 = 174;

pub const UNKNOWNS: [&str; 2] = [
    "2024 版有 `get_join_address` 符号，2.0.60 arm64 没有同名符号。删去还是内联仍未知。",
    "两端有缺行时创建的嵌套闭包。`entry().or_insert_with(..)` 的具体源码拼写未定。",
];

pub const CLIENT_DIFF_COUNT: usize = 6;
pub const ORDER_IS_HASH_ORDER: bool = true;

//! Reverse-engineering audit metadata for `src/graphwar_nodes.rs`.

/// Source path recorded in the binary's `panic::Location` entry.
pub const MODULE_PATH: &str = "src/graphwar_nodes.rs";

/// Unique `panic::Location` `(file, line, col)` for `src/graphwar_nodes.rs`.
pub const PANIC_ANCHOR: (&str, u32, u32) = ("src/graphwar_nodes.rs", 8, 62);

/// `.data.rel.ro` virtual address of [`PANIC_ANCHOR`].
pub const PANIC_LOCATION_SLOT: u64 = 0x95_1678;

/// Number of functions referencing [`PANIC_ANCHOR`] (including the contested `GraphwarRootNode::ready`).
pub const ANCHOR_REFERRING_FUNCS: usize = 12;

/// Number of functions attributed exclusively to `graphwar_nodes.rs`.
pub const ATTRIBUTED_FUNCS: usize = 11;

/// Entry virtual address of `GraphwarRootNode::ready`, excluded by the contested-anchor rule.
pub const CONTESTED_FN: u64 = 0x3a_2e10;

/// Sorted x86-64 virtual addresses of the 11 `get_node_by_name::<T>` monomorphizations.
pub const GET_NODE_BY_NAME: [u64; 11] = [
    0x3a_aea0,
    0x3a_afa0,
    0x3a_b0a0,
    0x3a_b190,
    0x3a_b290,
    0x3a_b390,
    0x3a_b490,
    0x3a_b590,
    0x3a_b690,
    0x3a_b790,
    0x3a_b890,
];

/// Recursive `get_node_by_name_rec::<T>` targets called by each entry in [`GET_NODE_BY_NAME`].
pub const TYPE_TAILS: [u64; 11] = [
    0x3a_d570,
    0x3a_b990,
    0x3a_d220,
    0x3a_cb00,
    0x3a_c770,
    0x3a_f0a0,
    0x3a_c3e0,
    0x3a_e650,
    0x3a_ce90,
    0x3a_c050,
    0x3a_dc50,
];

/// Pairing of a `get_node_by_name::<T>` entry address and its recursive tail target.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Accessor {
    pub fn_addr: u64,
    pub tail: u64,
}

/// Element-wise pairing of [`GET_NODE_BY_NAME`] and [`TYPE_TAILS`].
pub const ACCESSORS: [Accessor; 11] = [
    Accessor { fn_addr: 0x3a_aea0, tail: 0x3a_d570 },
    Accessor { fn_addr: 0x3a_afa0, tail: 0x3a_b990 },
    Accessor { fn_addr: 0x3a_b0a0, tail: 0x3a_d220 },
    Accessor { fn_addr: 0x3a_b190, tail: 0x3a_cb00 },
    Accessor { fn_addr: 0x3a_b290, tail: 0x3a_c770 },
    Accessor { fn_addr: 0x3a_b390, tail: 0x3a_f0a0 },
    Accessor { fn_addr: 0x3a_b490, tail: 0x3a_c3e0 },
    Accessor { fn_addr: 0x3a_b590, tail: 0x3a_e650 },
    Accessor { fn_addr: 0x3a_b690, tail: 0x3a_ce90 },
    Accessor { fn_addr: 0x3a_b790, tail: 0x3a_c050 },
    Accessor { fn_addr: 0x3a_b890, tail: 0x3a_dc50 },
];

/// Looks up an [`Accessor`] by its entry virtual address.
pub fn accessor(fn_addr: u64) -> Option<Accessor> {
    ACCESSORS.iter().copied().find(|a| a.fn_addr == fn_addr)
}

/// Looks up an [`Accessor`] by its recursive tail virtual address.
pub fn accessor_by_tail(tail: u64) -> Option<Accessor> {
    ACCESSORS.iter().copied().find(|a| a.tail == tail)
}

/// Built-in `Gd<T>` handle operations observed across gdext wrapper call sites.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum GdOp {
    Clone,
    UpcastRef,
    Cast,
    TryWithRefCounted,
}

impl GdOp {
    pub fn as_str(self) -> &'static str {
        match self {
            GdOp::Clone => "clone",
            GdOp::UpcastRef => "upcast_ref",
            GdOp::Cast => "cast",
            GdOp::TryWithRefCounted => "try_with_ref_counted",
        }
    }

    pub fn from_str(s: &str) -> Option<GdOp> {
        match s {
            "clone" => Some(GdOp::Clone),
            "upcast_ref" => Some(GdOp::UpcastRef),
            "cast" => Some(GdOp::Cast),
            "try_with_ref_counted" => Some(GdOp::TryWithRefCounted),
            _ => None,
        }
    }

    pub const ALL: [GdOp; 4] =
        [GdOp::Cast, GdOp::Clone, GdOp::UpcastRef, GdOp::TryWithRefCounted];
}

/// Virtual address of `Gd` operation wrapper A.
pub const GD_OP_WRAPPER_A: u64 = 0x40_68f0;

/// Virtual address of `Gd` operation wrapper B.
pub const GD_OP_WRAPPER_B: u64 = 0x40_66c0;

/// `Gd` operation used inside `get_node_by_name::<T>` when upcasting the root window to `Node`.
pub const NODE_ACCESSOR_GD_OP: GdOp = GdOp::UpcastRef;

/// Statically determined scene node names and their byte lengths across direct call sites.
pub const NODE_NAMES: [(&str, usize); 42] = [
    ("AxisModeButton", 14),
    ("ChatBox", 7),
    ("ChatButtonPlay", 14),
    ("ChatButtonSetup", 15),
    ("ChatLineEdit", 12),
    ("ChatPopUp", 9),
    ("DisconnectedLabel", 17),
    ("FacesVbox", 9),
    ("FireContainer", 13),
    ("FunctionModeButton", 18),
    ("FxTextureButton", 15),
    ("GameIpLabel", 11),
    ("GraphwarLanVBox", 15),
    ("GraphwarRootNode", 16),
    ("GraphwarSetupControl", 20),
    ("HatsVbox", 8),
    ("JoinIpIpLineEdit", 16),
    ("LeftButtonGrid", 14),
    ("LeftReplaysButtonsGrid", 22),
    ("LockButton", 10),
    ("MuteButton", 10),
    ("OffsetLabel", 11),
    ("PendingBlock", 12),
    ("PlayPauseButton", 15),
    ("PlayerListContainer", 19),
    ("PlayerNameLineEdit", 18),
    ("RightButtonGrid", 15),
    ("RightReplaysButtonsGrid", 23),
    ("RoomNameLineEdit", 16),
    ("ShowGlobalButton", 16),
    ("ShowLocalButton", 15),
    ("ShowNames", 9),
    ("SkinBlock", 9),
    ("SkinsVbox", 9),
    ("Team1Container", 14),
    ("Team2Container", 14),
    ("TimerLabel", 10),
    ("TurnModeButton", 14),
    ("TurnTimeButton", 14),
    ("ViewFunctionButton", 18),
    ("ViewFunctionsLabel", 18),
    ("YButton", 7),
];

/// Deduplicated, sorted caller function addresses for each `get_node_by_name::<T>` entry.
pub const CALLERS: [(u64, &[u64]); 11] = [
    (0x3a_aea0, &[0x3e_f990, 0x4c_f670]),
    (0x3a_afa0, &[0x4d_3180, 0x4f_57d0, 0x4f_8050]),
    (0x3a_b0a0, &[0x3b_0830]),
    (
        0x3a_b190,
        &[0x3d_9b50, 0x3d_9e40, 0x4c_f670, 0x4f_8850, 0x4f_8990, 0x4f_8ad0],
    ),
    (0x3a_b290, &[0x3a_5760, 0x4d_3180, 0x4f_2200, 0x52_2070]),
    (0x3a_b390, &[0x41_8820, 0x4f_2200, 0x52_2070, 0x52_38c0]),
    (0x3a_b490, &[0x3b_0830, 0x4c_f670, 0x4e_6480]),
    (
        0x3a_b590,
        &[
            0x4b_2890, 0x4b_4130, 0x4b_4b60, 0x4b_5df0, 0x4b_7a70, 0x4b_83f0, 0x4c_27f0,
            0x4c_44b0, 0x4c_4850, 0x4c_4c20, 0x4c_f670, 0x4d_3180, 0x4e_1520, 0x4e_25b0,
            0x4e_2f80, 0x4e_5400, 0x4e_6480, 0x4e_68f0, 0x4e_fd70, 0x4f_2200, 0x4f_7940,
            0x4f_90b0, 0x4f_d4a0,
        ],
    ),
    (0x3a_b690, &[0x3e_f990]),
    (0x3a_b790, &[0x3d_c7f0, 0x4c_f670]),
    (0x3a_b890, &[0x4d_3180]),
];

/// Fixed node names passed to each `get_node_by_name::<T>` entry in call-site order.
pub const NAMES_BY_ACCESSOR: [(u64, &[&str]); 11] = [
    (
        0x3a_aea0,
        &[
            "ShowLocalButton",
            "ShowGlobalButton",
            "AxisModeButton",
            "FunctionModeButton",
            "TurnModeButton",
            "TurnTimeButton",
            "LockButton",
            "ChatButtonSetup",
            "ChatButtonPlay",
        ],
    ),
    (0x3a_afa0, &["Team1Container", "Team2Container", "SkinsVbox", "FacesVbox", "HatsVbox"]),
    (0x3a_b0a0, &["GraphwarSetupControl"]),
    (
        0x3a_b190,
        &[
            "LeftButtonGrid",
            "RightButtonGrid",
            "FireContainer",
            "LeftReplaysButtonsGrid",
            "RightReplaysButtonsGrid",
            "ChatPopUp",
            "SkinBlock",
            "PendingBlock",
        ],
    ),
    (0x3a_b290, &["DisconnectedLabel", "GameIpLabel", "OffsetLabel", "TimerLabel"]),
    (
        0x3a_b390,
        &[
            "FxTextureButton",
            "ViewFunctionButton",
            "ShowNames",
            "PlayPauseButton",
            "YButton",
            "MuteButton",
        ],
    ),
    (0x3a_b490, &["JoinIpIpLineEdit", "RoomNameLineEdit", "ChatLineEdit", "PlayerNameLineEdit"]),
    (0x3a_b590, &["GraphwarRootNode"]),
    (0x3a_b690, &["GraphwarLanVBox"]),
    (0x3a_b790, &["ViewFunctionsLabel", "ChatBox"]),
    (0x3a_b890, &["PlayerListContainer"]),
];

/// Returns the recorded byte length of `name` if it appears in [`NODE_NAMES`].
pub fn name_len(name: &str) -> Option<usize> {
    NODE_NAMES.iter().find(|(n, _)| *n == name).map(|(_, l)| *l)
}

/// Returns the node names queried through `fn_addr`.
pub fn names_of(fn_addr: u64) -> Vec<&'static str> {
    NAMES_BY_ACCESSOR
        .iter()
        .find(|(f, _)| *f == fn_addr)
        .map(|(_, ns)| ns.to_vec())
        .unwrap_or_default()
}

/// Returns the number of accessors with at least one direct call site.
pub fn accessors_with_callers() -> usize {
    CALLERS.iter().filter(|(_, cs)| !cs.is_empty()).count()
}

/// Symbol table source used to recover method names.
pub const NAME_SOURCE: &str = "android-2.0.60-arm64 .symtab";

/// Total `GraphwarNodes` symbol count in the Android arm64 `.symtab` (11 + 17 + 1).
pub const ARM64_SYMBOLS: usize = 29;

/// Android arm64 `(vaddr, size)` pairs for the 11 `get_node_by_name::<T>` monomorphizations.
pub const ARM64_GET_NODE_BY_NAME: [(u64, u32); 11] = [
    (0x003a_1c84, 228),
    (0x003a_1d68, 228),
    (0x003a_1e4c, 228),
    (0x003a_1f30, 228),
    (0x003a_2014, 228),
    (0x003a_20f8, 228),
    (0x003a_21dc, 228),
    (0x003a_22c0, 204),
    (0x003a_238c, 228),
    (0x003a_2470, 228),
    (0x003a_2554, 228),
];

/// Android arm64 virtual addresses for the 17 `get_node_by_name_rec::<T>` monomorphizations.
pub const ARM64_GET_NODE_BY_NAME_REC: [u64; 17] = [
    0x003a_2638,
    0x003a_2958,
    0x003a_2c6c,
    0x003a_2f9c,
    0x003a_32c4,
    0x003a_35e0,
    0x003a_38fc,
    0x003a_3c00,
    0x003a_3f14,
    0x003a_4234,
    0x003a_4554,
    0x003a_4868,
    0x003a_4b7c,
    0x003a_4e90,
    0x003a_51a8,
    0x003a_54bc,
    0x003a_57d0,
];

/// Android arm64 `(vaddr, size)` for the single `get_node_by_type_rec::<T>` monomorphization.
pub const ARM64_GET_NODE_BY_TYPE_REC: (u64, u32) = (0x003a_5ae4, 636);

/// Remaining source-level details without direct binary evidence.
pub fn unknowns() -> &'static [&'static str] {
    &[
        "Whether StringName Display formatting uses to_string() or format! in source is unknown",
        "Runtime ClassId integers depend on Godot registration order; fixtures verify class names",
        "Individual pairing of the 17 Linux recursive entries to arm64 symbol hashes is unverified",
    ]
}

/// Total number of direct `call rel32` sites targeting the 11 `get_node_by_name::<T>` entries.
pub const DIRECT_CALL_SITES: usize = 80;

/// Entry and tail target pair for a `get_node_by_name::<T>` monomorphization.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct GetNodeByNameInstance {
    pub vaddr: u64,
    pub tail: u64,
}

/// All 11 `get_node_by_name::<T>` monomorphization instances on Linux x86-64.
pub const GET_NODE_BY_NAME_INSTANCES: [GetNodeByNameInstance; 11] = [
    GetNodeByNameInstance { vaddr: 0x3aaea0, tail: 0x3ad570 },
    GetNodeByNameInstance { vaddr: 0x3aafa0, tail: 0x3ab990 },
    GetNodeByNameInstance { vaddr: 0x3ab0a0, tail: 0x3ad220 },
    GetNodeByNameInstance { vaddr: 0x3ab190, tail: 0x3acb00 },
    GetNodeByNameInstance { vaddr: 0x3ab290, tail: 0x3ac770 },
    GetNodeByNameInstance { vaddr: 0x3ab390, tail: 0x3af0a0 },
    GetNodeByNameInstance { vaddr: 0x3ab490, tail: 0x3ac3e0 },
    GetNodeByNameInstance { vaddr: 0x3ab590, tail: 0x3ae650 },
    GetNodeByNameInstance { vaddr: 0x3ab690, tail: 0x3ace90 },
    GetNodeByNameInstance { vaddr: 0x3ab790, tail: 0x3ac050 },
    GetNodeByNameInstance { vaddr: 0x3ab890, tail: 0x3adc50 },
];

/// Looks up a [`GetNodeByNameInstance`] by entry virtual address.
pub fn get_node_by_name_instance(vaddr: u64) -> Option<GetNodeByNameInstance> {
    GET_NODE_BY_NAME_INSTANCES
        .iter()
        .copied()
        .find(|i| i.vaddr == vaddr)
}

/// Sorted Linux x86-64 virtual addresses of the 17 `get_node_by_name_rec::<T>` monomorphizations.
pub const GET_NODE_BY_NAME_REC: [u64; 17] = [
    0x3a_b990,
    0x3a_bd20,
    0x3a_c050,
    0x3a_c3e0,
    0x3a_c770,
    0x3a_cb00,
    0x3a_ce90,
    0x3a_d220,
    0x3a_d570,
    0x3a_d900,
    0x3a_dc50,
    0x3a_dfe0,
    0x3a_e320,
    0x3a_e650,
    0x3a_e9e0,
    0x3a_ed10,
    0x3a_f0a0,
];

/// Linux x86-64 virtual address of the single `get_node_by_type_rec::<T>` monomorphization.
pub const GET_NODE_BY_TYPE_REC: u64 = 0x3a_f430;

/// Callee symbols observed inside the arm64 recursive search functions.
pub const REC_CALLEES: [&str; 8] = [
    "Node::get_children_full",
    "AnyArray::len",
    "Node::get_name",
    "<StringName as core::fmt::Display>::fmt",
    "memcmp@plt",
    "RawGd<T>::check_rtti",
    "Gd<T>::owned_cast",
    "alloc::raw_vec::RawVec<T,A>::grow_one",
];

/// Target Godot class names corresponding to each entry in [`GET_NODE_BY_NAME_REC`].
pub const REC_CLASSES: [&str; 17] = [
    "VBoxContainer",
    "Node",
    "RichTextLabel",
    "LineEdit",
    "Label",
    "Control",
    "GraphwarLanVBox",
    "GraphwarSetupControl",
    "GraphwarButton",
    "GraphwarFunctionInput",
    "HBoxContainer",
    "GraphwarPlane",
    "GraphwarAdSwitch",
    "GraphwarRootNode",
    "TextEdit",
    "ColorRect",
    "Button",
];

/// Symbol size range `(min, max)` in bytes for arm64 `get_node_by_name_rec::<T>` instances.
pub const REC_ARM64_SIZE_RANGE: (u32, u32) = (1906, 2070);

/// FDE size range `(min, max)` in bytes for Linux x86-64 `get_node_by_name_rec::<T>` instances.
pub const REC_X86_SIZE_RANGE: (u32, u32) = (0x328, 0x390);

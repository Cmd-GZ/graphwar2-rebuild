//! Reverse-engineering audit metadata for `player_showcase`.

use crate::player_showcase::{
    METHOD_ON_TEXT_CHANGE, NODE_NAME_EDIT, NODE_ROOT, SIGNAL_TEXT_CHANGED,
};

/// Default skin identifier in a newly initialized player profile.
pub const DEFAULT_SKIN: &str = "yellow";

/// Default face identifier in a newly initialized player profile.
pub const DEFAULT_FACE: &str = "regular_eyes";

/// Default hat identifier in a newly initialized player profile.
pub const DEFAULT_HAT: &str = "soldier_helmet";

/// Avatar texture layer category.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TextureKind {
    Skin,
    Face,
    Hat,
}

pub const SOURCE_FILE: &str = "src/player_showcase.rs";
pub const CLASS_NAME: &str = "PlayerShowcase";
pub const X86_TARGET: &str = ".reference/steam/2026-08-28/libgraphwarrust.so";
pub const ARM64_TARGET: &str = ".rea-work/apk/arm64/lib/arm64-v8a/libgraphwarrust.so";
pub const GHIDRA_BIAS: u64 = 0x10_0000;

pub const fn ghidra(vaddr: u64) -> u64 {
    vaddr + GHIDRA_BIAS
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Role {
    Draw,
    Ready,
    Process,
    OnTextChange,
    DeriveInit,
    RegisterFns,
    InnerInit,
}

impl Role {
    pub const fn label(self) -> &'static str {
        match self {
            Role::Draw => "draw",
            Role::Ready => "ready",
            Role::Process => "process",
            Role::OnTextChange => "on_text_change",
            Role::DeriveInit => "derive-init",
            Role::RegisterFns => "register-fns",
            Role::InnerInit => "inner-init",
        }
    }

    pub const fn is_game_logic(self) -> bool {
        matches!(
            self,
            Role::Draw | Role::Ready | Role::Process | Role::OnTextChange
        )
    }
}

#[derive(Debug, Clone, Copy)]
pub struct OrigFn {
    pub name: &'static str,
    pub x86: u64,
    pub span: u32,
    pub body: Option<u32>,
    pub arm64: u64,
    pub arm_size: u32,
    pub role: Role,
    pub anchors: &'static [(u32, u32)],
}

impl OrigFn {
    pub const fn effective_len(&self) -> u32 {
        match self.body {
            Some(b) => b,
            None => self.span,
        }
    }

    pub const fn anchor_count(&self) -> usize {
        self.anchors.len()
    }

    pub fn size_ratio(&self) -> f64 {
        f64::from(self.span) / f64::from(self.arm_size)
    }
}

pub const FUNCTIONS: [OrigFn; 10] = [
    OrigFn {
        name: "_::register_methods",
        x86: 0x4e1160,
        span: 384,
        body: None,
        arm64: 0x43c1bc,
        arm_size: 400,
        role: Role::RegisterFns,
        anchors: &[(27, 1)],
    },
    OrigFn {
        name: "_::register_constants",
        x86: 0x4e12e0,
        span: 384,
        body: None,
        arm64: 0x43c34c,
        arm_size: 400,
        role: Role::RegisterFns,
        anchors: &[(27, 1)],
    },
    OrigFn {
        name: "IControl::draw",
        x86: 0x4e5400,
        span: 4224,
        body: Some(0xcc0),
        arm64: 0x43fe7c,
        arm_size: 2652,
        role: Role::Draw,
        anchors: &[
            (72, 129),
            (76, 38),
            (77, 38),
            (78, 37),
            (80, 39),
            (81, 39),
            (82, 38),
        ],
    },
    OrigFn {
        name: "IControl::ready",
        x86: 0x4e6480,
        span: 1136,
        body: None,
        arm64: 0x4408d8,
        arm_size: 1108,
        role: Role::Ready,
        anchors: &[(18, 129), (21, 132), (22, 47), (52, 132)],
    },
    OrigFn {
        name: "IControl::process",
        x86: 0x4e68f0,
        span: 656,
        body: None,
        arm64: 0x440d2c,
        arm_size: 656,
        role: Role::Process,
        anchors: &[(59, 133), (62, 41)],
    },
    OrigFn {
        name: "_::inner_init",
        x86: 0x4e87d0,
        span: 416,
        body: None,
        arm64: 0x442adc,
        arm_size: 428,
        role: Role::InnerInit,
        anchors: &[(27, 1)],
    },
    OrigFn {
        name: "_::inner_init",
        x86: 0x4e8970,
        span: 432,
        body: None,
        arm64: 0x442e80,
        arm_size: 448,
        role: Role::InnerInit,
        anchors: &[(27, 1)],
    },
    OrigFn {
        name: "_::inner_init",
        x86: 0x4e8b20,
        span: 592,
        body: None,
        arm64: 0x443040,
        arm_size: 512,
        role: Role::InnerInit,
        anchors: &[(37, 1)],
    },
    OrigFn {
        name: "_::init",
        x86: 0x4e8d70,
        span: 528,
        body: None,
        arm64: 0x442c88,
        arm_size: 504,
        role: Role::DeriveInit,
        anchors: &[(9, 10)],
    },
    OrigFn {
        name: "on_text_change",
        x86: 0x4efd70,
        span: 672,
        body: None,
        arm64: 0x448d10,
        arm_size: 704,
        role: Role::OnTextChange,
        anchors: &[(31, 129), (33, 23)],
    },
];

pub fn function_at(vaddr: u64) -> Option<&'static OrigFn> {
    FUNCTIONS.iter().find(|f| f.x86 == vaddr)
}

pub fn by_role(role: Role) -> Option<&'static OrigFn> {
    FUNCTIONS.iter().find(|f| f.role == role)
}

pub fn method_bodies() -> impl Iterator<Item = &'static OrigFn> {
    FUNCTIONS.iter().filter(|f| f.role.is_game_logic())
}

pub const fn total_anchor_sites() -> usize {
    let mut n = 0;
    let mut i = 0;
    while i < FUNCTIONS.len() {
        n += FUNCTIONS[i].anchors.len();
        i += 1;
    }
    n
}

pub const ARM64_SYMS: [(u64, &str); 12] = [
    (
        0x43c1bc,
        "<PlayerShowcase as ImplementsGodotApi>::__register_methods",
    ),
    (
        0x43c34c,
        "<PlayerShowcase as ImplementsGodotApi>::__register_constants",
    ),
    (
        0x43f988,
        "<PlayerShowcase as ImplementsGodotVirtual>::__virtual_call::virtual_fn",
    ),
    (
        0x43fa24,
        "<PlayerShowcase as ImplementsGodotVirtual>::__virtual_call::virtual_fn",
    ),
    (
        0x43fac0,
        "<PlayerShowcase as ImplementsGodotVirtual>::__virtual_call::virtual_fn",
    ),
    (0x43fe7c, "<PlayerShowcase as IControl>::draw"),
    (0x4408d8, "<PlayerShowcase as IControl>::ready"),
    (0x440d2c, "<PlayerShowcase as IControl>::process"),
    (0x442adc, "player_showcase::_::__init::__inner_init"),
    (0x442e80, "player_showcase::_::__init::__inner_init"),
    (0x443040, "player_showcase::_::__init::__inner_init"),
    (0x448d10, "PlayerShowcase::on_text_change"),
];

pub const ARM64_CLASS_ID: u64 = 0x438088;
pub const ARM64_CLASS_ID_SLOT: u64 = 0x8b40b0;
pub const ARM64_REGISTRATION_STORAGE: u64 = 0x8b4178;

pub fn arm_sym(addr: u64) -> Option<&'static str> {
    ARM64_SYMS
        .iter()
        .find(|(a, _)| *a == addr)
        .map(|(_, n)| *n)
}

pub fn arm_size_of(addr: u64) -> Option<u32> {
    FUNCTIONS
        .iter()
        .find(|f| f.arm64 == addr)
        .map(|f| f.arm_size)
}

pub fn arm_of(x86: u64) -> Option<u64> {
    function_at(x86).map(|f| f.arm64)
}

pub const ARM64_VIRTUAL_FN: [u64; 3] = [0x43f988, 0x43fa24, 0x43fac0];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PanicKind {
    OptionUnwrap,
    ResultUnwrapUpcast,
    SharedBorrowConflict,
    MutBorrowConflict,
    BoilerplateUnwrap,
}

impl PanicKind {
    pub const fn label(self) -> &'static str {
        match self {
            PanicKind::OptionUnwrap => "Option::unwrap",
            PanicKind::ResultUnwrapUpcast => "Result::unwrap (Upcast failed)",
            PanicKind::SharedBorrowConflict => "shared-borrow conflict",
            PanicKind::MutBorrowConflict => "mut-borrow conflict",
            PanicKind::BoilerplateUnwrap => "boilerplate unwrap",
        }
    }

    pub const fn is_borrow(self) -> bool {
        matches!(
            self,
            PanicKind::SharedBorrowConflict | PanicKind::MutBorrowConflict
        )
    }
}

#[derive(Debug, Clone, Copy)]
pub struct LocAnchor {
    pub line: u32,
    pub col: u32,
    pub x86_insn: u64,
    pub owner: u64,
    pub kind: PanicKind,
}

pub const LOCATIONS: [LocAnchor; 21] = [
    LocAnchor {
        line: 9,
        col: 10,
        x86_insn: 0x4e8f00,
        owner: 0x4e8d70,
        kind: PanicKind::BoilerplateUnwrap,
    },
    LocAnchor {
        line: 18,
        col: 129,
        x86_insn: 0x4e67d7,
        owner: 0x4e6480,
        kind: PanicKind::OptionUnwrap,
    },
    LocAnchor {
        line: 21,
        col: 132,
        x86_insn: 0x4e684d,
        owner: 0x4e6480,
        kind: PanicKind::OptionUnwrap,
    },
    LocAnchor {
        line: 22,
        col: 47,
        x86_insn: 0x4e685c,
        owner: 0x4e6480,
        kind: PanicKind::SharedBorrowConflict,
    },
    LocAnchor {
        line: 27,
        col: 1,
        x86_insn: 0x4e125b,
        owner: 0x4e1160,
        kind: PanicKind::BoilerplateUnwrap,
    },
    LocAnchor {
        line: 27,
        col: 1,
        x86_insn: 0x4e13db,
        owner: 0x4e12e0,
        kind: PanicKind::BoilerplateUnwrap,
    },
    LocAnchor {
        line: 27,
        col: 1,
        x86_insn: 0x4e88ed,
        owner: 0x4e87d0,
        kind: PanicKind::BoilerplateUnwrap,
    },
    LocAnchor {
        line: 27,
        col: 1,
        x86_insn: 0x4e8aa1,
        owner: 0x4e8970,
        kind: PanicKind::BoilerplateUnwrap,
    },
    LocAnchor {
        line: 31,
        col: 129,
        x86_insn: 0x4eff14,
        owner: 0x4efd70,
        kind: PanicKind::OptionUnwrap,
    },
    LocAnchor {
        line: 33,
        col: 23,
        x86_insn: 0x4eff61,
        owner: 0x4efd70,
        kind: PanicKind::MutBorrowConflict,
    },
    LocAnchor {
        line: 37,
        col: 1,
        x86_insn: 0x4e8ce6,
        owner: 0x4e8b20,
        kind: PanicKind::BoilerplateUnwrap,
    },
    LocAnchor {
        line: 52,
        col: 132,
        x86_insn: 0x4e686b,
        owner: 0x4e6480,
        kind: PanicKind::OptionUnwrap,
    },
    LocAnchor {
        line: 59,
        col: 133,
        x86_insn: 0x4e6ad8,
        owner: 0x4e68f0,
        kind: PanicKind::OptionUnwrap,
    },
    LocAnchor {
        line: 62,
        col: 41,
        x86_insn: 0x4e6b1d,
        owner: 0x4e68f0,
        kind: PanicKind::SharedBorrowConflict,
    },
    LocAnchor {
        line: 72,
        col: 129,
        x86_insn: 0x4e60f4,
        owner: 0x4e5400,
        kind: PanicKind::OptionUnwrap,
    },
    LocAnchor {
        line: 76,
        col: 38,
        x86_insn: 0x4e618e,
        owner: 0x4e5400,
        kind: PanicKind::SharedBorrowConflict,
    },
    LocAnchor {
        line: 77,
        col: 38,
        x86_insn: 0x4e55f0,
        owner: 0x4e5400,
        kind: PanicKind::SharedBorrowConflict,
    },
    LocAnchor {
        line: 78,
        col: 37,
        x86_insn: 0x4e619d,
        owner: 0x4e5400,
        kind: PanicKind::SharedBorrowConflict,
    },
    LocAnchor {
        line: 80,
        col: 39,
        x86_insn: 0x4e61ac,
        owner: 0x4e5400,
        kind: PanicKind::SharedBorrowConflict,
    },
    LocAnchor {
        line: 81,
        col: 39,
        x86_insn: 0x4e61bb,
        owner: 0x4e5400,
        kind: PanicKind::SharedBorrowConflict,
    },
    LocAnchor {
        line: 82,
        col: 38,
        x86_insn: 0x4e61ca,
        owner: 0x4e5400,
        kind: PanicKind::SharedBorrowConflict,
    },
];

pub fn locations_of(owner: u64) -> impl Iterator<Item = &'static LocAnchor> {
    LOCATIONS.iter().filter(move |a| a.owner == owner)
}

pub fn distinct_location_count() -> usize {
    let mut seen: [Option<(u32, u32)>; 21] = [None; 21];
    let mut n = 0;
    for a in LOCATIONS.iter() {
        let key = (a.line, a.col);
        if !seen[..n].iter().any(|s| *s == Some(key)) {
            seen[n] = Some(key);
            n += 1;
        }
    }
    n
}

pub fn borrow_sites_of(owner: u64) -> impl Iterator<Item = &'static LocAnchor> {
    locations_of(owner).filter(|a| a.kind.is_borrow())
}

pub const fn borrow_column_signature() -> [(u32, u32); 6] {
    [(76, 38), (77, 38), (78, 37), (80, 39), (81, 39), (82, 38)]
}

pub fn group_column_shortfall() -> (u32, u32) {
    let s = borrow_column_signature();
    (s[0].1 - s[2].1, s[3].1 - s[5].1)
}

pub const NODE_ROOT_LEN: u32 = 16;
pub const NODE_NAME_EDIT_LEN: u32 = 18;
pub const METHOD_ON_TEXT_CHANGE_LEN: u32 = 14;
pub const SIGNAL_TEXT_CHANGED_LEN: u32 = 12;

pub const LITERAL_RUN: [(u64, &str); 3] = [
    (0x1c42ed, NODE_NAME_EDIT),
    (0x1c42ff, METHOD_ON_TEXT_CHANGE),
    (0x1c430d, SIGNAL_TEXT_CHANGED),
];

pub const fn str_len(s: &str) -> u32 {
    s.len() as u32
}

pub fn literal_pair_ok(addr: u64, len: u32, s: &str) -> bool {
    str_len(s) == len && LITERAL_RUN.iter().all(|(a, t)| *a != addr || *t == s)
}

pub fn node_name_ok() -> bool {
    literal_pair_ok(0x19e490, NODE_ROOT_LEN, NODE_ROOT)
        && literal_pair_ok(0x1c42ed, NODE_NAME_EDIT_LEN, NODE_NAME_EDIT)
        && literal_pair_ok(0x1c42ff, METHOD_ON_TEXT_CHANGE_LEN, METHOD_ON_TEXT_CHANGE)
        && literal_pair_ok(0x1c430d, SIGNAL_TEXT_CHANGED_LEN, SIGNAL_TEXT_CHANGED)
}

pub const ROOT_PLAYER_CONFIG: usize = 0x16a8;
pub const ROOT_TEXTURE_LOADER: usize = 0x16a0;

pub const ROOT_UNIT_WRITERS: [(u64, &str, u64); 2] = [
    (
        ROOT_TEXTURE_LOADER as u64,
        "<GraphwarRootNode as INode>::init",
        0x39a44c,
    ),
    (
        ROOT_PLAYER_CONFIG as u64,
        "<GraphwarRootNode as INode>::init",
        0x39a450,
    ),
];

pub fn root_unit_writer(off: usize) -> Option<&'static str> {
    ROOT_UNIT_WRITERS
        .iter()
        .find(|(o, _, _)| *o == off as u64)
        .map(|(_, name, _)| *name)
}

pub const CFG_NAME: usize = 0x00;
pub const CFG_SKIN: usize = 0x60;
pub const CFG_FACE: usize = 0x78;
pub const CFG_HAT: usize = 0x90;
pub const CFG_CHANGE_COUNTER: usize = 0xa8;
pub const CFG_LOCK_FLAG: usize = 0xac;

pub const UNIT_PAYLOAD: usize = 0x18;
pub const UNIT_BORROW: usize = 0x10;
pub const EXCLUSIVE_BORROW_MARK: i64 = -1;

pub const DEFAULT_LENS: (u32, u32, u32) = (
    str_len(DEFAULT_SKIN),
    str_len(DEFAULT_FACE),
    str_len(DEFAULT_HAT),
);

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StringLayout;

impl StringLayout {
    pub const CAP: usize = 0x00;
    pub const PTR: usize = 0x08;
    pub const LEN: usize = 0x10;
    pub const SIZE: usize = 0x18;

    pub const fn slots(base: usize) -> (usize, usize, usize) {
        (base + Self::CAP, base + Self::PTR, base + Self::LEN)
    }

    pub const fn ptr_len(base: usize) -> (usize, usize) {
        (base + Self::PTR, base + Self::LEN)
    }
}

impl TextureKind {
    pub const fn getter(self) -> &'static str {
        match self {
            TextureKind::Skin => "get_skin_texture",
            TextureKind::Face => "get_face_texture",
            TextureKind::Hat => "get_hat_texture",
        }
    }

    pub const fn arm_getter(self) -> u64 {
        match self {
            TextureKind::Skin => 0x40c1cc,
            TextureKind::Face => 0x40c0a4,
            TextureKind::Hat => 0x40bf7c,
        }
    }

    pub const fn map_ctrl(self) -> usize {
        match self {
            TextureKind::Skin => 0x168,
            TextureKind::Face => 0x198,
            TextureKind::Hat => 0x1c8,
        }
    }

    pub const fn map_hasher(self) -> usize {
        match self {
            TextureKind::Skin => 0x170,
            TextureKind::Face => 0x1a0,
            TextureKind::Hat => 0x1d0,
        }
    }

    pub const fn map_buckets(self) -> usize {
        match self {
            TextureKind::Skin => 0x150,
            TextureKind::Face => 0x180,
            TextureKind::Hat => 0x1b0,
        }
    }

    pub const fn label(self) -> &'static str {
        match self {
            TextureKind::Skin => "皮肤",
            TextureKind::Face => "脸",
            TextureKind::Hat => "帽子",
        }
    }
}

pub const TEXTURE_KINDS: [TextureKind; 3] = [
    TextureKind::Skin,
    TextureKind::Face,
    TextureKind::Hat,
];

pub fn texture_kind_of_map(off: usize) -> Option<TextureKind> {
    TEXTURE_KINDS
        .iter()
        .copied()
        .find(|k| k.map_ctrl() == off)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReadyStep {
    LookupRoot,
    ReadName,
    LookupNameEdit,
    SetEditText,
    LookupNameEditAgain,
    ConnectTextChanged,
}

pub const READY_PLAN: [ReadyStep; 6] = [
    ReadyStep::LookupRoot,
    ReadyStep::ReadName,
    ReadyStep::LookupNameEdit,
    ReadyStep::SetEditText,
    ReadyStep::LookupNameEditAgain,
    ReadyStep::ConnectTextChanged,
];

pub const fn ready_step_label(step: ReadyStep) -> &'static str {
    match step {
        ReadyStep::LookupRoot => "取 GraphwarRootNode",
        ReadyStep::ReadName => "从档案读名字（共享借用）",
        ReadyStep::LookupNameEdit => "取 PlayerNameLineEdit",
        ReadyStep::SetEditText => "LineEdit::set_text(名字)",
        ReadyStep::LookupNameEditAgain => "再取 PlayerNameLineEdit",
        ReadyStep::ConnectTextChanged => "text_changed → on_text_change",
    }
}

pub const DRAW_COLOR_RODATA: u64 = 0x19ed00;

pub const fn touches_color_manager() -> bool {
    false
}

pub const CALLEES: [&str; 12] = [
    "GraphwarNodes::get_node_by_name",
    "RawGd::bind",
    "RawGd::bind_mut",
    "Gd::from_obj_sys_weak",
    "Gd::owned_cast",
    "RawGd::check_rtti",
    "Control::get_size",
    "CanvasItem::draw_texture_rect_full",
    "CanvasItem::is_visible_in_tree",
    "CanvasItem::queue_redraw",
    "GraphwarTextureLoader::get_skin_texture",
    "GraphwarPlayerConfig::save",
];

pub const TEXTURE_GETTERS_USED: [&str; 3] = [
    "get_skin_texture",
    "get_face_texture",
    "get_hat_texture",
];

pub const NAME_BRIDGE_CONFLICTS: [(&str, &str, &str); 3] = [
    (
        "__default_virtual_call",
        "未知",
        "该函数不引用任何 panic::Location ⇒ 无锚。arm64 侧有真名 \
         (`<PlayerShowcase as UserClass>::__default_virtual_call::virtual_fn`，156 B)，\
         x86 地址未定（疑似被内联进派生初始化）⇒ 不落地。",
    ),
    (
        "class_id",
        "未知",
        "同样无 Location。arm64 有真名（56 B `0x438088`）+ 8 字节 `CLASS_ID` 槽 \
         (`0x8b40b0`)；x86 侧应是同形状的 56 字节函数，但**没有**任何锚能指认\
         是哪一个 ⇒ 不落地。",
    ),
    (
        "__register_constants",
        "歧义",
        "4 个候选 0x4e1160 / 0x4e12e0 / 0x4e87d0 / 0x4e8970 **全部真实**：它们是一个 \
         `#[godot_api]` 块的 4 个生成物（arm64: __register_methods 400 B、\
         __register_constants 400 B、__inner_init 428/448 B）。\
         本节把 __register_constants 记为 0x4e12e0：按 arm64 符号表 + 两侧地址序对应。\
         两个 __register_* 的 x86 跨度都是 384、arm64 都是 400 ⇒ **大小区分不开**，\
         所以这一条只能算推断（缺：能区分这两个闭包的独立指纹）。",
    ),
];

pub fn conflict(name: &str) -> Option<&'static (&'static str, &'static str, &'static str)> {
    NAME_BRIDGE_CONFLICTS.iter().find(|(n, _, _)| *n == name)
}

pub const UNKNOWNS: [&str; 6] = [
    "`__default_virtual_call` / `class_id` 的 x86 地址：两条都没有 panic::Location，\
     只能靠跨架构指纹落；`class_id` 的 `CLASS_ID` 静态槽（arm64 `0x8b40b0`）在 x86 的地址未解。",
    "两个 `#[godot_api]` 块（行 27 / 行 37）各注册了什么：块 27 有 4 个生成物\
     （2 个 __register_* + 2 个 __inner_init），块 37 只有 1 个 __inner_init；\
     哪一个是 `#[func]`、哪一个是 `#[signal]`/属性，静态分不出\
     （缺：注册闭包写进 `.data.rel.ro` 的 `(名字,长度)` 表项）。",
    "`ready` 为什么**取两次** `PlayerNameLineEdit`（21:132 与 52:132 两个不同的 unwrap）：\
     可能是「先取来 set_text、再取来 connect」，也可能第一次的守卫在第二次之前已释放。\
     缺：两次取节点之间那 30 行源码（行 23–51）里到底是什么。",
    "`draw` 里 6 个借用点与源码行的**一一对应**：能证明 76/77/78 与 80/81/82 两组各三次借用、\
     且每组第三行是帽子（列号少 1），但「哪一次借用配哪一行」缺：\
     x86 侧 `RawGd::bind` 被内联后没有独立调用点。",
    "类名字面量 `PlayerShowcase` 在 `.rodata` 的地址与长度：注册闭包里没有可自校验的\
     `(类名ptr, 类名len)` 立即数对（`check_rtti` 拿到的 10 字节串是 gdext 固定的\
     `\"upcast_ref\"`，不是类名）。",
    "`CFG_NAME`/`CFG_SKIN`/`CFG_FACE`/`CFG_HAT` 四个字段的**源码标识符**：\
     偏移与读写指令都钉住了，名字是按 `set_skin/set_face/set_hat` 与默认字面量推的。\
     另外 `+0x18`/`+0x30`/`+0x48` 三槽（`lock()` 会写默认值）的语义未定。",
];

pub const DOC_SECTIONS: [&str; 3] = [
    "docs/16-client.md §22（本模块逐函数规格；本节）",
    "docs/02-module-map.md §18（模块权威清单 / GDExtension 类表）",
    "docs/16-client.md §19.7（`0x19ed00` = Color{1,1,1,1}，与长按动画共用）",
];

pub const REPRO: &str = "readelf -sW $ARM | c++filt | grep player_showcase; \
                         ../.venv/bin/python tools/name_bridge.py module player_showcase; \
                         objdump -d -M intel --start-address=0x4e5400 --stop-address=0x4e60bf $SO";

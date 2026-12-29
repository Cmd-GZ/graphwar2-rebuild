//! Reverse-engineering audit metadata for `graphwar_button`.

/// Address-table entry for an original `GraphwarButton` method.
#[derive(Debug, Clone, Copy)]
pub struct OrigFn {
    pub name: &'static str,
    pub vaddr: u32,
    pub size: u32,
    pub anchors: &'static [(u32, u32)],
    pub evidence: &'static str,
}

/// The 6 `GraphwarButton` methods on Linux x86-64.
pub const ORIG_FUNCS: &[OrigFn] = &[
    OrigFn {
        name: "GraphwarButton::init",
        vaddr: 0x4e3e00,
        size: 288,
        anchors: &[],
        evidence: "writes [self+0x68]=0x3b9aca00 / [self+0x58]=0x1dcd6500; 288 B vs arm64 280 B",
    },
    OrigFn {
        name: "GraphwarButton::ready",
        vaddr: 0x4e3f20,
        size: 896,
        anchors: &[],
        evidence: "lea \"pressed\"/\"button_up\"/\"button_down\"/\"AnimationRect\"; 896 B vs arm64 868 B",
    },
    OrigFn {
        name: "GraphwarButton::process",
        vaddr: 0x4e42a0,
        size: 352,
        anchors: &[],
        evidence: "cmp/mov [self+0x68],0x3b9aca00 + GString::is_empty(self+0x90); 352 B vs arm64 336 B",
    },
    OrigFn {
        name: "GraphwarButton::button_down",
        vaddr: 0x4ef390,
        size: 464,
        anchors: &[],
        evidence: "references type_name::<GraphwarLongPressAnimation>(); writes Instant::now to self+0x60",
    },
    OrigFn {
        name: "GraphwarButton::pressed",
        vaddr: 0x4ef560,
        size: 320,
        anchors: &[],
        evidence: "iterates [self+0x40..+0x48] with stride 0x10 + GString::fmt(self+0x88)",
    },
    OrigFn {
        name: "GraphwarButton::button_up",
        vaddr: 0x4ef6a0,
        size: 448,
        anchors: &[],
        evidence: "mov dword [r+0x68],0x3b9aca00; symmetric with button_down; 448 B vs arm64 428 B",
    },
];

/// Looks up an [`OrigFn`] by Linux x86-64 virtual address.
pub fn orig_fn(vaddr: u32) -> Option<&'static OrigFn> {
    ORIG_FUNCS.iter().find(|f| f.vaddr == vaddr)
}

/// Symbol entry from the unstripped Android arm64 2.0.60 `.symtab`.
#[derive(Debug, Clone, Copy)]
pub struct ArmSym {
    pub name: &'static str,
    pub addr: u32,
    pub size: u32,
}

pub const ARM64_SYMS: &[ArmSym] = &[
    ArmSym {
        name: "graphwarrust::graphwar_button::GraphwarButton::button_down",
        addr: 0x448470,
        size: 436,
    },
    ArmSym {
        name: "graphwarrust::graphwar_button::GraphwarButton::pressed",
        addr: 0x448624,
        size: 300,
    },
    ArmSym {
        name: "graphwarrust::graphwar_button::GraphwarButton::button_up",
        addr: 0x448750,
        size: 428,
    },
    ArmSym {
        name: "<GraphwarButton as IButton>::init",
        addr: 0x43eb08,
        size: 280,
    },
    ArmSym {
        name: "<GraphwarButton as IButton>::ready",
        addr: 0x43ec20,
        size: 868,
    },
    ArmSym {
        name: "<GraphwarButton as IButton>::process",
        addr: 0x43ef84,
        size: 336,
    },
    ArmSym {
        name: "<GraphwarButton as GodotClass>::class_id",
        addr: 0x438050,
        size: 56,
    },
    ArmSym {
        name: "GraphwarButton::__registration_storage::STORAGE",
        addr: 0x8b4140,
        size: 56,
    },
];

/// Looks up an [`ArmSym`] by suffix match.
pub fn arm_sym(name: &str) -> Option<&'static ArmSym> {
    ARM64_SYMS.iter().find(|s| s.name.ends_with(name))
}

pub const TRAIT_IMPLS: &[&str] = &[
    "IButton",
    "GodotClass",
    "ImplementsGodotApi",
    "ImplementsGodotExports",
    "ImplementsGodotVirtual",
];

pub const CLASS: &str = "GraphwarButton";
pub const CLASS_NAME_VADDR: u32 = 0x1c40dc;
pub const CLASS_NAME_FNS: &[u32] = &[0x4ff890, 0x500430];

pub const SRC_ANCHORS: &[(&str, u32, u32, &[u32])] = &[
    ("src/graphwar_button.rs:14:10", 14, 10, &[0x4e8020]),
    (
        "src/graphwar_button.rs:83:1",
        83,
        1,
        &[0x4e0e60, 0x4e0fe0, 0x4e8230, 0x4e83d0],
    ),
    ("src/graphwar_button.rs:111:1", 111, 1, &[0x4e8580]),
];

pub const NAME_BRIDGE_CONFLICTS: &[(&str, u32, &str)] = &[
    (
        "GraphwarButton::button_down",
        0x3afb00,
        "references src/graphwar_root_node.rs:892:35 and 894:28",
    ),
    (
        "GraphwarButton::button_down",
        0x3afe90,
        "references src/graphwar_root_node.rs:868:35 and 870:28",
    ),
    (
        "GraphwarButton::button_up",
        0x3afb00,
        "frame callback in graphwar_root_node",
    ),
    (
        "GraphwarButton::ready",
        0x3a2e10,
        "GraphwarRootNode::ready",
    ),
    (
        "GraphwarButton::process",
        0x3a5760,
        "GraphwarRootNode::process",
    ),
    (
        "GraphwarButton::init",
        0x920850,
        "generic gdext initialization glue",
    ),
];

/// Signal connection metadata from `GraphwarButton::ready`.
#[derive(Debug, Clone, Copy)]
pub struct SignalLink {
    pub name: &'static str,
    pub vaddr: u32,
    pub len: u8,
}

pub const SIGNAL_LINKS: &[SignalLink] = &[
    SignalLink {
        name: "pressed",
        vaddr: 0x1c4258,
        len: 7,
    },
    SignalLink {
        name: "button_up",
        vaddr: 0x1c425f,
        len: 9,
    },
    SignalLink {
        name: "button_down",
        vaddr: 0x1c4268,
        len: 11,
    },
];

pub const NODE_ANIMATION_RECT_VADDR: u32 = 0x1c4273;

#[derive(Debug, Clone, Copy)]
pub struct Property {
    pub name: &'static str,
    pub name_vaddr: u32,
    pub getter: &'static str,
    pub setter: &'static str,
    pub getter_vcall: (u32, u32),
    pub setter_vcall: (u32, u32),
}

pub const PROPERTIES: &[Property] = &[
    Property {
        name: "input_text",
        name_vaddr: 0x1c42ce,
        getter: "get_input_text",
        setter: "set_input_text",
        getter_vcall: (0x4e4400, 0x4e47f0),
        setter_vcall: (0x4e4580, 0x4e49d0),
    },
    Property {
        name: "long_press_input_text",
        name_vaddr: 0x1c42d8,
        getter: "get_long_press_input_text",
        setter: "set_long_press_input_text",
        getter_vcall: (0x4e4640, 0x4e48e0),
        setter_vcall: (0x4e44c0, 0x4e4700),
    },
];

pub fn property(name: &str) -> Option<&'static Property> {
    PROPERTIES.iter().find(|p| p.name == name)
}

pub const FN_REGISTER_EXPORTS: u32 = 0x4e4ac0;
pub const FN_NAME_DISPATCH: u32 = 0x5009f0;

pub const OFF_LONG_PRESS_TEXT: u32 = 0x90;
pub const OFF_INPUT_TEXT: u32 = 0x88;
pub const OFF_SUBSCRIBERS: (u32, u32) = (0x40, 0x48);
pub const OFF_ANIMATION_RECT_TAG: u32 = 0x00;
pub const OFF_ANIMATION_TAG: u32 = 0x18;
pub const OFF_PRESS_STAMP: u32 = 0x60;
pub const OFF_HOLD_DURATION: u32 = 0x50;

impl crate::_scaffold::graphwar_button_model::ButtonState {
    pub fn ready_plan() -> (&'static [SignalLink], &'static str) {
        (SIGNAL_LINKS, crate::graphwar_button::NODE_ANIMATION_RECT)
    }
}

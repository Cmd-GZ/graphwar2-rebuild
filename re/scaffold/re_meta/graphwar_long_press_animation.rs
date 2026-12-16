//! Reverse-engineering audit metadata for `graphwar_long_press_animation`.

#[derive(Debug, Clone, Copy)]
pub struct OrigFn {
    pub name: &'static str,
    pub vaddr: u32,
    pub size: u32,
    pub anchors: &'static [(u32, u32)],
    pub evidence: &'static str,
}

pub const DRAW: OrigFn = OrigFn {
    name: "<GraphwarLongPressAnimation as IControl>::draw",
    vaddr: 0x4d8100,
    size: 1232,
    anchors: &[(52, 55), (52, 86), (53, 56), (53, 87)],
    evidence: "name_to_addr.tsv 唯一锚 + 本仓库 Location 复算；arm64 同名符号 980 B",
};

pub const ORIG_FUNCS: &[OrigFn] = &[
    DRAW,
    OrigFn {
        name: "样板：Struct",
        vaddr: 0x4bd430,
        size: 544,
        anchors: &[(10, 10)],
        evidence: "观测：fixtures/gdext_registration.tsv，两个回调都进入 0x4d9820",
    },
    OrigFn {
        name: "样板：InherentImpl",
        vaddr: 0x4bd650,
        size: 432,
        anchors: &[(17, 1)],
        evidence: "观测：fixtures/gdext_registration.tsv，两个回调都进入 0x4d9820",
    },
    OrigFn {
        name: "样板：ITraitImpl",
        vaddr: 0x4bd800,
        size: 592,
        anchors: &[(31, 1)],
        evidence: "观测：fixtures/gdext_registration.tsv，两个回调都进入 0x4d9820",
    },
    OrigFn {
        name: "样板：写入方法、常量两张回调表",
        vaddr: 0x4bda50,
        size: 432,
        anchors: &[(17, 1)],
        evidence: "观测：fixtures/gdext_registration.tsv，两个回调都进入 0x4d9820",
    },
    OrigFn {
        name: "样板：__register_methods",
        vaddr: 0x4d7bc0,
        size: 384,
        anchors: &[(17, 1)],
        evidence: "观测：fixtures/gdext_registration.tsv，两个回调都进入 0x4d9820",
    },
    OrigFn {
        name: "样板：__register_constants",
        vaddr: 0x4d7d40,
        size: 384,
        anchors: &[(17, 1)],
        evidence: "观测：fixtures/gdext_registration.tsv，两个回调都进入 0x4d9820",
    },
];

pub fn orig_fn(vaddr: u32) -> Option<&'static OrigFn> {
    ORIG_FUNCS.iter().find(|f| f.vaddr == vaddr)
}

#[derive(Debug, Clone, Copy)]
pub struct ArmSym {
    pub name: &'static str,
    pub addr: u32,
    pub size: u32,
}

pub const ARM64_SYMS: &[ArmSym] = &[
    ArmSym {
        name: "<GraphwarLongPressAnimation as IControl>::draw",
        addr: 0x4d44f4,
        size: 980,
    },
    ArmSym {
        name: "<GraphwarLongPressAnimation as GodotClass>::class_id",
        addr: 0x4be98c,
        size: 64,
    },
    ArmSym {
        name: "<GraphwarLongPressAnimation as UserClass>::__default_virtual_call::virtual_fn",
        addr: 0x4be8f0,
        size: 156,
    },
    ArmSym {
        name: "<GraphwarLongPressAnimation as ImplementsGodotApi>::__register_methods",
        addr: 0x4d4000,
        size: 400,
    },
    ArmSym {
        name: "<GraphwarLongPressAnimation as ImplementsGodotApi>::__register_constants",
        addr: 0x4d4190,
        size: 400,
    },
    ArmSym {
        name: "GraphwarLongPressAnimation::__registration_storage::STORAGE",
        addr: 0x8b4330,
        size: 56,
    },
];

pub fn arm_sym(name: &str) -> Option<&'static ArmSym> {
    ARM64_SYMS.iter().find(|s| s.name.ends_with(name))
}

pub const TRAIT_IMPLS: &[&str] = &["IControl", "GodotClass", "ImplementsGodotVirtual"];

pub const CLASS_NAME_VADDR: u32 = 0x1c4319;
pub const CLASS_NAME_LEN: u8 = 26;
pub const CLASS_NAME_FNS: &[u32] = &[0x4ff520, 0x4ffeb0];

pub const SRC_ANCHORS: &[(&str, u32, u32, &[u32])] = &[
    ("src/graphwar_long_press_animation.rs:10:10", 10, 10, &[0x4bd430]),
    (
        "src/graphwar_long_press_animation.rs:17:1",
        17,
        1,
        &[0x4bd650, 0x4bda50, 0x4d7bc0, 0x4d7d40],
    ),
    ("src/graphwar_long_press_animation.rs:31:1", 31, 1, &[0x4bd800]),
    ("src/graphwar_long_press_animation.rs:52:55", 52, 55, &[0x4d8100]),
    ("src/graphwar_long_press_animation.rs:52:86", 52, 86, &[0x4d8100]),
    ("src/graphwar_long_press_animation.rs:53:56", 53, 56, &[0x4d8100]),
    ("src/graphwar_long_press_animation.rs:53:87", 53, 87, &[0x4d8100]),
];

pub const DRAW_CONSTS: &[(f64, u32, &str)] = &[
    (3.0, 0x1bb2b8, "0x4d82b2 `divss`：s1 / 3.0"),
    (10.0, 0x1b9530, "0x4d82c0 `divss`：s0 / 10.0"),
    (0.5, 0x1ba128, "0x4d82d6 `mulss`：s1 * 0.5"),
    (0.200_000_002_980_232_24, 0x1ba598, "0x4d8423 `movss`：0.2f32（相位差）"),
    (1e9, 0x19eff8, "0x4d83fb `divsd`：nanos → 秒"),
    (std::f64::consts::PI, 0x19fdc8, "0x4d840f `mulsd`"),
    (std::f64::consts::TAU, 0x19fab8, "0x4d8503 `ucomisd`：结束判定"),
];

pub const COLOR_BLACK_VADDR: u32 = 0x19cf70;
pub const COLOR_WHITE_VADDR: u32 = 0x19ed00;

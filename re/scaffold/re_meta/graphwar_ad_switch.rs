//! Reverse-engineering audit metadata for `graphwar_ad_switch`.

pub const SOURCE_FILE: &str = "src/graphwar_ad_switch.rs";
pub const CLASS_LITERAL: u64 = 0x19e6_a0;
pub const CLASS_LEN: u32 = 16;

pub const AD_UNIT_ID_LITERAL: u64 = 0x1c43_ff;
pub const AD_UNIT_ID_LEN: u32 = 38;
pub const AD_UNIT_ID_REFS: [u64; 2] = [0x42e5_00, 0x42e9_20];

pub const FUNCTIONS: [FunctionEntry; 6] = [
    FunctionEntry { vaddr: 0x4e51_00, span: 0x180, anchor: Some((14, 1)) },
    FunctionEntry { vaddr: 0x4e52_80, span: 0x180, anchor: Some((14, 1)) },
    FunctionEntry { vaddr: 0x4e97_30, span: 0x1b0, anchor: Some((14, 1)) },
    FunctionEntry { vaddr: 0x4e98_e0, span: 0x210, anchor: Some((7, 10)) },
    FunctionEntry { vaddr: 0x4e9a_f0, span: 0x1a0, anchor: Some((14, 1)) },
    FunctionEntry { vaddr: 0x4e9c_90, span: 0x250, anchor: Some((45, 1)) },
];

#[derive(Debug, Clone, Copy)]
pub struct FunctionEntry {
    pub vaddr: u64,
    pub span: u32,
    pub anchor: Option<(u32, u32)>,
}

pub fn function_at(vaddr: u64) -> Option<&'static FunctionEntry> {
    FUNCTIONS.iter().find(|f| f.vaddr == vaddr)
}

pub const fn ghidra(vaddr: u64) -> u64 {
    vaddr + 0x10_0000
}

pub const ANCHOR_LINES: [(u32, u32); 3] = [(7, 10), (14, 1), (45, 1)];

#[derive(Debug, Clone, Copy)]
pub struct MethodRegistration {
    pub name: &'static str,
    pub name_literal: u64,
    pub name_len: u32,
    pub closure_a: u64,
    pub closure_b: u64,
    pub trampoline_a: u64,
    pub trampoline_b: u64,
}

pub const EXPORTS: [MethodRegistration; 2] = [
    MethodRegistration {
        name: "are_ads_enabled",
        name_literal: 0x1c44_25,
        name_len: 15,
        closure_a: 0x4f02_b0,
        closure_b: 0x4f052_0,
        trampoline_a: 0x422a_b0,
        trampoline_b: 0x42b7_e0,
    },
    MethodRegistration {
        name: "get_ad_unit_id",
        name_literal: 0x1c44_34,
        name_len: 14,
        closure_a: 0x4f03_70,
        closure_b: 0x4f043_0,
        trampoline_a: 0x42e9_20,
        trampoline_b: 0x42e5_00,
    },
];

pub fn export(name: &str) -> Option<&'static MethodRegistration> {
    EXPORTS.iter().find(|e| e.name == name)
}

pub const OWNED_WRITERS: [(&str, bool, u64); 2] = [
    ("GraphwarRootNode::purchase_confirmed", true, 0x3a65_8c),
    ("GraphwarRootNode::purchase_denied", false, 0x3a61_b0),
];

pub const MODULE_HAS_NO_OWNED_WRITER: bool = true;

pub const AD_VIEW_CHAIN: (&str, &str, u64) = ("create_ad_view", "destroy_ad_view", 0x3af_850);

pub const UNKNOWNS: [&str; 2] = [
    "iOS 的开关与广告单元 ID 未获二进制验证。桌面和 Android 的分支已分开。",
    "`owned` 这个**字段名**本身没有符号证据：名字来自 docs/19 §2.10 的语义推断（“已买断 ⇒ 无广告”），\
字段偏移 0x18，已观测到 Android 取反和桌面端固定返回 false。",
];

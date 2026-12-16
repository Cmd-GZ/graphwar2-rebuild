//! Reverse-engineering audit metadata for `graphwar_function_input`.

pub const SOURCE_FILE: &str = "src/graphwar_function_input.rs";

pub const VERIFICATION_NOTE: &str = "\
name_to_addr.tsv 的 7 个唯一锚逐条复核通过（锚集合与地址一一对应，锚数与表一致）。
⚠️ 但仓库自带工具 tools/class_probe.py 对本文件的 Location→函数归属是**错的**：
它把 src/graphwar_function_input.rs:97:63 归给 0x4f57d0（那是商店按钮里引用
'SkinsVbox'/'res://shop_button_entry.tscn' 的函数），而真正引用该 Location 的指令是
0x4f4974，落在 0x4f44c0 体内。REA resolve_containing_procedure 复核：
Ghidra 0x5f4974 ∈ FUN_005f44c0。以反汇编为准。";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Grade {
    Observed,
    Inferred,
}

#[derive(Debug, Clone, Copy)]
pub struct FunctionEntry {
    pub vaddr: u64,
    pub span: u32,
    pub name: Option<&'static str>,
    pub marker: &'static str,
    pub role: &'static str,
    pub grade: Grade,
}

pub const LINEAR_END_CAVEAT: &str = "\
funcstarts_ghidra_va.pkl 把 0x4fedc0 从 0x4fefd5 处分开，线性边界会漏掉
第二张表及两字符插入。ELF FDE 给出 [0x4fedc0,0x4ff3d1)，探针覆盖到 0x4ff255。";

pub const FN_REGISTER_A: u64 = 0x4e6d_c0;
pub const FN_REGISTER_B: u64 = 0x4e6f_40;
pub const FN_REGISTER_C: u64 = 0x4e9e_e0;
pub const FN_REGISTER_D: u64 = 0x4ea2_d0;
pub const FN_REGISTER_E: u64 = 0x4ea0_80;
pub const FN_CLASS_INIT: u64 = 0x4ea4_80;
pub const FN_FORCE_UPDATE_CB: u64 = 0x4f22_00;
pub const FN_MOVE_CARET_LEFT: u64 = 0x4f32_10;
pub const FN_MOVE_CARET_RIGHT: u64 = 0x4f39_10;
pub const FN_DELETE_TOKEN_AT_CARET: u64 = 0x4f44_c0;
pub const FN_DELETE_TOKEN_AFTER_CARET: u64 = 0x4f4a_60;
pub const FN_READY: u64 = 0x4fd1_b0;
pub const FN_PROCESS: u64 = 0x4fd4_a0;
pub const FN_GUI_INPUT: u64 = 0x4fed_c0;
pub const FN_INSERT_TEXT: u64 = 0x4f43_20;
pub const FN_CALL_FIRE: u64 = 0x4f42_50;
pub const FN_DELETE_CHARS_AT_CARET: u64 = 0x4f44_10;

pub const FUNCTIONS: [FunctionEntry; 17] = [
    FunctionEntry {
        vaddr: FN_REGISTER_A,
        span: 0x180,
        name: None,
        marker: "FN_REGISTER_A",
        role: "__register_methods",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_REGISTER_B,
        span: 0x180,
        name: None,
        marker: "FN_REGISTER_B",
        role: "__register_constants",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_REGISTER_C,
        span: 0x1a0,
        name: None,
        marker: "FN_REGISTER_C",
        role: "__inner_init 登记 InherentImpl",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_REGISTER_E,
        span: 0x250,
        name: None,
        marker: "FN_REGISTER_E",
        role: "__inner_init 登记 ITraitImpl",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_REGISTER_D,
        span: 0x1b0,
        name: None,
        marker: "FN_REGISTER_D",
        role: "__inner_init 写入方法和常量回调",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_CLASS_INIT,
        span: 0x210,
        name: None,
        marker: "FN_CLASS_INIT",
        role: "__inner_init 登记 Struct",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_FORCE_UPDATE_CB,
        span: 0xfa0,
        name: Some("force_update_cb"),
        marker: "FN_FORCE_UPDATE_CB",
        role: "刷新：读文本 → 去空格 → 送路径计算 → 与 game_client 对账",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_MOVE_CARET_LEFT,
        span: 0x700,
        name: Some("move_caret_left"),
        marker: "FN_MOVE_CARET_LEFT",
        role: "光标左移一个 token",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_MOVE_CARET_RIGHT,
        span: 0x940,
        name: Some("move_caret_right"),
        marker: "FN_MOVE_CARET_RIGHT",
        role: "光标右移一个 token",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_CALL_FIRE,
        span: 0xd0,
        name: None,
        marker: "FN_CALL_FIRE",
        role: "派发 fire，随后调用 grab_focus",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_INSERT_TEXT,
        span: 0xf0,
        name: None,
        marker: "FN_INSERT_TEXT",
        role: "立即插入文字，延迟刷新",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_DELETE_CHARS_AT_CARET,
        span: 0xb0,
        name: None,
        marker: "FN_DELETE_CHARS_AT_CARET",
        role: "N 次 call(\"delete_char_at_caret\")",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_DELETE_TOKEN_AT_CARET,
        span: 0x5a0,
        name: Some("delete_token_at_caret"),
        marker: "FN_DELETE_TOKEN_AT_CARET",
        role: "删光标前一个 token（N 次退格）",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_DELETE_TOKEN_AFTER_CARET,
        span: 0x970,
        name: Some("delete_token_after_caret"),
        marker: "FN_DELETE_TOKEN_AFTER_CARET",
        role: "删光标后一个 token（N 次退格）",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_READY,
        span: 0x2f0,
        name: Some("ready"),
        marker: "FN_READY",
        role: "虚拟 _ready：接三条信号（见 SIGNAL_WIRING）",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_PROCESS,
        span: 0x1920,
        name: Some("process"),
        marker: "FN_PROCESS",
        role: "虚拟 _process：两次 call(\"force_update_cb\") + 与 game_client 交互",
        grade: Grade::Observed,
    },
    FunctionEntry {
        vaddr: FN_GUI_INPUT,
        span: 0x611,
        name: None,
        marker: "FN_GUI_INPUT",
        role: "虚拟 _gui_input：死键 ^ 与 43 种 ^ 前缀文本",
        grade: Grade::Observed,
    },
];

pub fn function_at(vaddr: u64) -> Option<&'static FunctionEntry> {
    FUNCTIONS.iter().find(|f| f.vaddr == vaddr)
}

pub fn named_functions() -> Vec<&'static FunctionEntry> {
    FUNCTIONS.iter().filter(|f| f.name.is_some()).collect()
}

pub const fn ghidra(vaddr: u64) -> u64 {
    vaddr + 0x10_0000
}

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

pub const EXPORTS: [MethodRegistration; 4] = [
    MethodRegistration {
        name: "on_text_change",
        name_literal: 0x1c42_ff,
        name_len: 14,
        closure_a: 0x4f15_d0,
        closure_b: 0x4f19_60,
        trampoline_a: 0x42bc_20,
        trampoline_b: 0x431c_f0,
    },
    MethodRegistration {
        name: "on_text_submitted",
        name_literal: 0x1c44_5e,
        name_len: 17,
        closure_a: 0x4f14_50,
        closure_b: 0x4f16_90,
        trampoline_a: 0x4270_70,
        trampoline_b: 0x4267_e0,
    },
    MethodRegistration {
        name: "on_size_changed",
        name_literal: 0x1c44_4f,
        name_len: 15,
        closure_a: 0x4f13_90,
        closure_b: 0x4f18_70,
        trampoline_a: 0x42c0_30,
        trampoline_b: 0x4234_90,
    },
    MethodRegistration {
        name: "force_update_cb",
        name_literal: 0x1c44_6f,
        name_len: 15,
        closure_a: 0x4f15_10,
        closure_b: 0x4f17_80,
        trampoline_a: 0x42cb_e0,
        trampoline_b: 0x4340_c0,
    },
];

#[derive(Debug, Clone, Copy)]
pub struct VirtualRegistration {
    pub name: &'static str,
    pub name_literal: u64,
    pub name_len: u32,
    pub info_closure: u64,
    pub trampoline: u64,
    pub implementation: u64,
    pub impl_slot: u64,
}

pub const VIRTUALS: [VirtualRegistration; 3] = [
    VirtualRegistration {
        name: "ready",
        name_literal: 0x1c40_ea,
        name_len: 5,
        info_closure: 0x4f8d_00,
        trampoline: 0x4299_f0,
        implementation: FN_READY,
        impl_slot: 0x9bb8_00,
    },
    VirtualRegistration {
        name: "process",
        name_literal: 0x1c41_b0,
        name_len: 7,
        info_closure: 0x4f8c_40,
        trampoline: 0x4329_a0,
        implementation: FN_PROCESS,
        impl_slot: 0x9bb8_40,
    },
    VirtualRegistration {
        name: "gui_input",
        name_literal: 0x1c46_c9,
        name_len: 9,
        info_closure: 0x4f8d_c0,
        trampoline: 0x425a_20,
        implementation: FN_GUI_INPUT,
        impl_slot: 0x9bb7_c8,
    },
];

pub const UNKNOWNS: [&str; 1] = [
    "process（0x4fd4a0）已有本地新回合和只读同步路径。游戏客户端到输入框的快照传递是桥接，原版逐帧借用时点仍有未核实之处。",
];

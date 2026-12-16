//! Reverse-engineering audit metadata for `button_manager`.

/// Cross-architecture symbol record for a `button_manager` entry.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Func {
    pub name: Option<&'static str>,
    pub arm64: Option<u32>,
    pub arm64_len: u32,
    pub x86: Option<u32>,
    pub x86_len: u32,
    pub how: &'static str,
}

pub const FUNCTIONS: [Func; 3] = [
    Func {
        name: Some("find_buttons"),
        arm64: Some(0x003a_1a6c),
        arm64_len: 440,
        x86: Some(0x003a_aca0),
        x86_len: 448,
        how: "0x3a37be 直调，递归访问与 GraphwarButton 类型检查经 ELF 复核",
    },
    Func {
        name: Some("new"),
        arm64: None,
        arm64_len: 0,
        x86: None,
        x86_len: 0,
        how: "panic::Location 24:12/26:26 均在 GraphwarRootNode::ready 内联段",
    },
    Func {
        name: Some("new::{{closure}}"),
        arm64: Some(0x003a_1c24),
        arm64_len: 96,
        x86: Some(0x003a_ae60),
        x86_len: 64,
        how: "0x951608 + 32 = FnMut，+24 = 0x3b70b0 FnOnce",
    },
];

/// `(line, col, location_slot_vaddr, referencing_fn_vaddr)` entries for `src/button_manager.rs`.
pub const LOCATIONS: [(u32, u32, u32, u32); 3] = [
    (24, 12, 0x0095_1648, 0x003a_2e10),
    (26, 26, 0x0095_1630, 0x003a_2e10),
    (29, 26, 0x0095_1660, 0x003a_ae60),
];

/// Second function sharing the `:29:26` `panic::Location` slot (`FnOnce` shim).
pub const LOCATION_29_SECOND_FUNCTION: u32 = 0x003b_70b0;

/// Caller hosting the inlined `ButtonManager::new` constructor (`GraphwarRootNode::ready`).
pub const NEW_CALLER: u32 = 0x003a_2e10;

/// Companion `FunctionButtonManager::new` constructor called from the same `ready` body.
pub const FUNCTION_BUTTON_MANAGER_NEW: u32 = 0x003f_0270;

/// Number of `find_buttons` monomorphizations across `ButtonManager` and `FunctionButtonManager`.
pub const FIND_BUTTONS_MONOMORPHIZATIONS: usize = 2;

/// ARM64 addresses for the two `find_buttons` monomorphizations.
pub const FIND_BUTTONS_PAIRS: [(u32, &str); 2] = [
    (0x003a_1a6c, "button_manager"),
    (0x0042_4494, "function_button_manager"),
];

pub fn find_buttons_arm64(module: &str) -> Option<u32> {
    FIND_BUTTONS_PAIRS
        .iter()
        .find(|(_, m)| *m == module)
        .map(|(a, _)| *a)
}

pub fn func(name: &str) -> Option<&'static Func> {
    FUNCTIONS.iter().find(|f| f.name == Some(name))
}

pub fn by_x86(addr: u32) -> Option<&'static Func> {
    FUNCTIONS.iter().find(|f| f.x86 == Some(addr))
}

pub fn size_ratio(f: &Func) -> Option<f64> {
    match (f.x86, f.arm64) {
        (Some(_), Some(_)) => Some(f.x86_len as f64 / f.arm64_len as f64),
        _ => None,
    }
}

//! Reverse-engineering audit metadata for `function_button_manager`.

/// Address and size metadata for an original `function_button_manager` function.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Func {
    pub name: &'static str,
    pub arm64: u32,
    pub arm64_len: u32,
    pub x86: Option<u32>,
    pub x86_len: u32,
    pub how: &'static str,
}

pub const FUNCTIONS: [Func; 3] = [
    Func {
        name: "find_buttons",
        arm64: 0x0042_4494,
        arm64_len: 440,
        x86: Some(0x003f_00b0),
        x86_len: 448,
        how: "Called from 0x3f0270; type check and recursion verified in original ELF",
    },
    Func {
        name: "new",
        arm64: 0x0042_464c,
        arm64_len: 924,
        x86: Some(0x003f_0270),
        x86_len: 1088,
        how: "2 panic::Location anchors + callees find_buttons / RawVec::grow_one / Box<dyn FnMut> drop glue; ratio 1.18",
    },
    Func {
        name: "new::{{closure}}",
        arm64: 0x0042_49e8,
        arm64_len: 2040,
        x86: Some(0x003f_06b0),
        x86_len: 1936,
        how: "1 panic::Location anchor + 8 matching GraphwarFunctionInput callees; ratio 0.95",
    },
];

pub const LOCATIONS: [(u32, u32, u32, u32); 3] = [
    (28, 12, 0x0095_4fd8, 0x003f_0270),
    (30, 26, 0x0095_4fc0, 0x003f_0270),
    (33, 26, 0x0095_4ff0, 0x003f_06b0),
];

pub const DISPATCH: [(&str, u32, u32); 8] = [
    ("clear", 0x0044_daec, 140),
    ("insert_text_at_caret", 0x0044_c9d8, 236),
    ("delete_token_at_caret", 0x0044_ccc0, 1368),
    ("delete_token_after_caret", 0x0044_d218, 2260),
    ("move_caret_left", 0x0044_b9c0, 1684),
    ("move_caret_right", 0x0044_c054, 2192),
    ("move_caret_home", 0x0044_b950, 112),
    ("move_caret_end", 0x0044_aa6c, 464),
];

pub const CLOSURE_ASSERTS: usize = 3;

pub const ONLY_CALLER: u32 = 0x003a_2e10;

pub const FIND_BUTTONS_API: [&str; 4] = [
    "Node::get_children_full",
    "AnyArray::len",
    "FromGodot::from_variant",
    "Gd::owned_cast",
];

pub fn func(name: &str) -> Option<&'static Func> {
    FUNCTIONS.iter().find(|f| f.name == name)
}

pub fn dispatch_target(method: &str) -> Option<(&'static str, u32, u32)> {
    DISPATCH.iter().copied().find(|(n, _, _)| *n == method)
}

pub fn size_ratio(f: &Func) -> Option<f64> {
    f.x86.map(|_| f.x86_len as f64 / f.arm64_len as f64)
}

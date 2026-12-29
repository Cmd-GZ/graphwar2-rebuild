//! Reverse-engineering audit metadata for `function_history_recorder`.

/// Encoded FunctionInfo tag compared by the original history callback.
pub const EVENT_FUNCTION_INFO_TAG: u64 = 0x8000_0000_0000_0023;

/// Address and size metadata for an original `function_history_recorder` function.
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
        name: "new",
        arm64: 0x0049_d9a0,
        arm64_len: 312,
        x86: Some(0x003f_10a0),
        x86_len: 0x13c,
        how: "Sole subscriber to `function_info_event` (0x3f115a) + called from 0x517e27; alloc 0x48 = 16+8+48",
    },
    Func {
        name: "handle_function_fire_event",
        arm64: 0x0049_d71c,
        arm64_len: 596,
        x86: Some(0x003f_0e40),
        x86_len: 483,
        how: "3 panic::Location anchors + callees String::clone / RawVec::grow_one / module container; ratio 0.81",
    },
    Func {
        name: "subscribe_to_events_event_handler::{{closure}}",
        arm64: 0x0049_d970,
        arm64_len: 48,
        x86: Some(0x003f_1080),
        x86_len: 0x20,
        how: "Closure vtable slot 0x955050 +0x20 = 0x3f1080; sole lea rsi points to 0x3f0e40",
    },
];

pub const LOCATIONS: [(u32, u32, u32, u32); 3] = [
    (66, 123, 0x0095_5008, 0x003f_0e40),
    (67, 62, 0x0095_5020, 0x003f_0e40),
    (78, 18, 0x0095_5038, 0x003f_0e40),
];

pub const RECORD_SIZE: usize = 32;
pub const TEXT_OFFSET: usize = 0;
pub const PLAYER_ID_OFFSET: usize = 24;
pub const SOLDIER_ID_OFFSET: usize = 28;

/// Legacy alias for [`EVENT_FUNCTION_INFO_TAG`].
pub const EVENT_FIRE_TAG: u64 = EVENT_FUNCTION_INFO_TAG;

pub const SUBSCRIPTION_NAME_LEN: usize = 0x13;
pub const OPTION_NONE: i64 = i64::MIN;
pub const MAX_ENTRIES: Option<usize> = None;
pub const DEDUP: bool = false;

pub fn func(name: &str) -> Option<&'static Func> {
    FUNCTIONS.iter().find(|f| f.name == name)
}

pub fn size_ratio(f: &Func) -> Option<f64> {
    f.x86.map(|_| f.x86_len as f64 / f.arm64_len as f64)
}

pub fn is_function_info_event(tag: u64) -> bool {
    tag == EVENT_FUNCTION_INFO_TAG
}

pub fn is_fire_event(tag: u64) -> bool {
    is_function_info_event(tag)
}

pub fn is_absent(raw: i64) -> bool {
    raw == OPTION_NONE
}

//! Reverse-engineering audit metadata for `graphwar_event`.

pub const TAG_BASE: u64 = 0x8000_0000_0000_0000;
pub const TAG_NEW_CONNECTION_REQUEST: u64 = 0x8000_0000_0000_0004;
/// Failed decode in the 2.0.60 Linux, Android and Windows images.
/// Both macOS images returned u64::MAX. Rust chooses the local representation.
pub const TAG_INVALID: u64 = 0x8000_0000_0000_004a;
pub const EVENT_BYTES: usize = 0x48;
pub const SERIALIZE_VEC_CAPACITY: usize = 128;

pub const MSG_DESERIALIZE_INNER: &str = "Failed to deserialize {}.";
pub const MSG_DESERIALIZE_JSON_FAIL: &str = "[{}] src/graphwar_event.rs:1149 - {}\n";
pub const MSG_DESERIALIZE_UTF8_FAIL: &str = "[{}] src/graphwar_event.rs:1154 - {}\n";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DeserializeFailure {
    InvalidUtf8,
    InvalidJson,
}

impl DeserializeFailure {
    pub const fn message(self) -> &'static str {
        match self {
            DeserializeFailure::InvalidUtf8 => MSG_DESERIALIZE_UTF8_FAIL,
            DeserializeFailure::InvalidJson => MSG_DESERIALIZE_JSON_FAIL,
        }
    }

    pub const fn source_line(self) -> u32 {
        match self {
            DeserializeFailure::InvalidUtf8 => 1154,
            DeserializeFailure::InvalidJson => 1149,
        }
    }
}

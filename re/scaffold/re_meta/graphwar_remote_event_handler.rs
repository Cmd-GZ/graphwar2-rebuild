//! Reverse-engineering audit metadata for `graphwar_remote_event_handler`.

/// Expected soldier requests for either kind of new player in a setup room.
pub const INITIAL_PLAYER_SOLDIERS: usize = 2;

/// Original Rust module name in symbol tables.
pub const MODULE: &str = "graphwar_remote_event_handler";

/// Original Rust source path in `panic::Location` records.
pub const SOURCE_FILE: &str = "src/graphwar_remote_event_handler.rs";

/// Anchor strength for an attributed function.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Link {
    Unique,
    DeducedByElimination,
    NoAnchor,
}

/// Audit record for an attributed function in `graphwar_remote_event_handler`.
#[derive(Debug, Clone, Copy)]
pub struct Func {
    pub name: &'static str,
    pub x86: u64,
    pub loc_first: (u32, u32),
    pub loc_lines: u32,
    pub link: Link,
}

/// Single-module `panic::Location` boundary anchors for `graphwar_remote_event_handler`.
pub const FUNCTIONS: &[Func] = &[
    Func {
        name: "GraphwarRemoteEventHandler::handle_client_remote_event",
        x86: 0x3d_ee00,
        loc_first: (143, 99),
        loc_lines: 80,
        link: Link::Unique,
    },
    Func {
        name: "GraphwarRemoteEventHandler::is_leader",
        x86: 0x3e_5910,
        loc_first: (135, 103),
        loc_lines: 2,
        link: Link::Unique,
    },
];

/// Ascending wire discriminants of the 25 explicit client-to-server request arms.
pub const EXPLICIT_CLIENT_TAGS: [u16; 25] = [
    1, 4, 6, 8, 9, 11, 12, 16, 17, 18, 19, 20, 21, 22, 31, 32, 34, 38, 50, 52, 54, 59, 66, 68, 70,
];

/// Ascending wire discriminants of the 41 explicit server-to-client broadcast arms.
pub const EXPLICIT_SERVER_TAGS: [u16; 41] = [
    2, 5, 6, 10, 13, 14, 15, 23, 24, 25, 26, 27, 28, 29, 30, 33, 35, 36, 37, 39, 40, 41, 42, 43,
    44, 45, 46, 47, 48, 49, 51, 53, 55, 56, 57, 58, 60, 61, 67, 69, 71,
];

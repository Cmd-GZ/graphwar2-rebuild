//! Reverse-engineering audit metadata for `graphwar_remote_event_handler`.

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

//! Reverse-engineering audit metadata for `src/graphwar_server_connection_handler.rs`.

/// Original Rust module name in `graphwarrust`.
pub const MODULE: &str = "graphwar_server_connection_handler";

/// Source file path recorded in `panic::Location` entries.
pub const SOURCE_FILE: &str = "src/graphwar_server_connection_handler.rs";

/// Anchor attribution strength across Linux x86-64 and Android arm64 binaries.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Link {
    Unique,
    DeducedByElimination,
    NoAnchor,
}

/// Cross-architecture function attribution record.
#[derive(Debug, Clone, Copy)]
pub struct Func {
    pub name: &'static str,
    pub x86: u64,
    pub arm64: u64,
    pub loc_first: (u32, u32),
    pub loc_lines: u32,
    pub link: Link,
}

/// Six attributed methods with `panic::Location` anchors in `graphwar_server_connection_handler.rs`.
pub const FUNCTIONS: &[Func] = &[
    Func {
        name: "GraphwarServerConnectionHandler::forward_event",
        x86: 0x45_a560,
        arm64: 0x48_badc,
        loc_first: (350, 38),
        loc_lines: 1,
        link: Link::Unique,
    },
    Func {
        name: "GraphwarServerConnectionHandler::handle_clear_bans_request_event",
        x86: 0x45_a6b0,
        arm64: 0x48_bc28,
        loc_first: (247, 97),
        loc_lines: 2,
        link: Link::Unique,
    },
    Func {
        name: "GraphwarServerConnectionHandler::handle_connection_removed_event",
        x86: 0x45_a7b0,
        arm64: 0x48_bd30,
        loc_first: (224, 97),
        loc_lines: 3,
        link: Link::Unique,
    },
    Func {
        name: "GraphwarServerConnectionHandler::forward_connection_specific_event",
        x86: 0x45_aab0,
        arm64: 0x48_c02c,
        loc_first: (326, 18),
        loc_lines: 2,
        link: Link::Unique,
    },
    Func {
        name: "GraphwarServerConnectionHandler::handle_ban_connection_request_event",
        x86: 0x45_ad30,
        arm64: 0x48_c32c,
        loc_first: (233, 105),
        loc_lines: 4,
        link: Link::Unique,
    },
    Func {
        name: "GraphwarServerConnectionHandler::tick",
        x86: 0x45_b020,
        arm64: 0x48_c644,
        loc_first: (206, 42),
        loc_lines: 8,
        link: Link::Unique,
    },
];

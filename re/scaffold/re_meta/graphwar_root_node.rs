//! Reverse-engineering audit metadata for `graphwar_root_node`.

use crate::graphwar_root_node::{
    decode_optional_game_state, AppMode, Command, GraphwarGameState, Screen,
};

/// The 23 functions attributed to `src/graphwar_root_node.rs` via `panic::Location` anchors.
pub const MODULE_FUNCS: [u64; 23] = [
    0x3a_2e10,
    0x3a_54e0,
    0x3a_55e0,
    0x3a_5620,
    0x3a_5660,
    0x3a_5760,
    0x3a_a6a0,
    0x3a_a820,
    0x3a_fb00,
    0x3a_fcf0,
    0x3a_fe90,
    0x3b_00d0,
    0x3b_0830,
    0x3b_4ec0,
    0x3b_56c0,
    0x3b_5910,
    0x3b_5ac0,
    0x3b_5ce0,
    0x3b_6e00,
    0x3b_6ed0,
    0x3b_7020,
    0x42_6430,
    0x43_3c00,
];

/// Entry vaddr of `<GraphwarRootNode as INode>::init`.
pub const FN_CONSTRUCT: u64 = 0x3a_22f0;

/// Entry vaddr of `<GraphwarRootNode as INode>::ready`.
pub const FN_READY: u64 = 0x3a_2e10;

/// Entry vaddr of `<GraphwarRootNode as INode>::process`.
pub const FN_STATE_MACHINE: u64 = 0x3a_5760;

/// Entry vaddr of `GraphwarRootNode::show_pop_up` (legacy alias `FN_SCREEN_GET`).
pub const FN_SCREEN_GET: u64 = 0x3a_f700;

/// Canonical alias for `GraphwarRootNode::show_pop_up`.
pub const FN_SHOW_POP_UP: u64 = FN_SCREEN_GET;

/// Entry vaddr of `GraphwarRootNode::show_screen`.
pub const FN_SHOW_SCREEN: u64 = 0x3a_f850;

/// Entry vaddr of `GraphwarRootNode::check_save_level`.
pub const FN_CHECK_SAVE_LEVEL: u64 = 0x3a_fcf0;

/// Entry vaddr of `GraphwarRootNode::process_button_pressed`.
pub const FN_COMMAND_BUS: u64 = 0x3b_0830;

/// Screen literal audit table: `(name, rodata_vaddr, byte_len, len_immediate_site)`.
pub const SCREEN_TABLE: [(&str, u64, u32, Option<u64>); 15] = [
    ("MainMenu", 0x19_fc70, 8, Some(0x3b_3f23)),
    ("Campaign", 0x19_fcc0, 8, Some(0x3a_8993)),
    ("LanLobby", 0x19_f380, 8, Some(0x3b_3e7b)),
    ("GameSetup", 0x1b_da32, 9, Some(0x3a_7cc6)),
    ("PlayScreen", 0x1b_d92b, 10, Some(0x3a_57d6)),
    ("ReplayLobby", 0x1b_daec, 11, Some(0x3b_3ef0)),
    ("PlayerScreen", 0x1b_db2f, 12, Some(0x3b_11fd)),
    ("ChatPopUp", 0x1c_39ee, 9, None),
    ("JoinIpPopUp", 0x1b_daf7, 11, Some(0x3b_0a94)),
    ("AddBotPopUp", 0x1b_db02, 11, Some(0x3b_2d6f)),
    ("ConfirmPlayExitPopUp", 0x1b_db0d, 20, Some(0x3b_3783)),
    ("JoinLevelPopUp", 0x1b_db21, 14, Some(0x3b_0df8)),
    ("ConnectingPopUp", 0x1b_da23, 15, Some(0x3a_6c58)),
    ("EndGamePopUp", 0x1b_da3b, 12, Some(0x3a_8122)),
    ("DisconnectedPopUp", 0x1b_da73, 17, Some(0x3a_7555)),
];

/// Returns the `.rodata` vaddr of this screen's string literal.
pub const fn screen_addr(screen: Screen) -> u64 {
    match screen {
        Screen::MainMenu => 0x19_fc70,
        Screen::Campaign => 0x19_fcc0,
        Screen::LanLobby => 0x19_f380,
        Screen::GameSetup => 0x1b_da32,
        Screen::PlayScreen => 0x1b_d92b,
        Screen::ReplayLobby => 0x1b_daec,
        Screen::PlayerScreen => 0x1b_db2f,
        Screen::ChatPopUp => 0x1c_39ee,
        Screen::JoinIpPopUp => 0x1b_daf7,
        Screen::AddBotPopUp => 0x1b_db02,
        Screen::ConfirmPlayExitPopUp => 0x1b_db0d,
        Screen::JoinLevelPopUp => 0x1b_db21,
        Screen::ConnectingPopUp => 0x1b_da23,
        Screen::EndGamePopUp => 0x1b_da3b,
        Screen::DisconnectedPopUp => 0x1b_da73,
    }
}

#[cfg(not(feature = "player-build"))]
impl Screen {
    /// Returns the `.rodata` vaddr of this screen's string literal.
    pub const fn addr(self) -> u64 {
        screen_addr(self)
    }

    /// Returns the instruction vaddr loading the byte-length immediate for this screen name, if any.
    pub const fn len_immediate_site(self) -> Option<u64> {
        match self {
            Screen::MainMenu => Some(0x3b_3f23),
            Screen::Campaign => Some(0x3a_8993),
            Screen::LanLobby => Some(0x3b_3e7b),
            Screen::GameSetup => Some(0x3a_7cc6),
            Screen::PlayScreen => Some(0x3a_57d6),
            Screen::ReplayLobby => Some(0x3b_3ef0),
            Screen::PlayerScreen => Some(0x3b_11fd),
            Screen::ChatPopUp => None,
            Screen::JoinIpPopUp => Some(0x3b_0a94),
            Screen::AddBotPopUp => Some(0x3b_2d6f),
            Screen::ConfirmPlayExitPopUp => Some(0x3b_3783),
            Screen::JoinLevelPopUp => Some(0x3b_0df8),
            Screen::ConnectingPopUp => Some(0x3a_6c58),
            Screen::EndGamePopUp => Some(0x3a_8122),
            Screen::DisconnectedPopUp => Some(0x3a_7555),
        }
    }
}

/// Audit record for a holder node queried during `GraphwarRootNode::ready`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ReadyNode {
    /// Node name passed to `get_node_by_name_rec`.
    pub name: &'static str,
    /// `.rodata` vaddr of the name literal.
    pub addr: u64,
    /// Byte length of `name`.
    pub len: u32,
    /// Instruction vaddr of `lea` loading the literal.
    pub lea_site: u64,
    /// Instruction vaddr loading the length immediate.
    pub len_site: u64,
    /// Instruction vaddr of the lookup call.
    pub call_site: u64,
}

/// Holder nodes looked up in `GraphwarRootNode::ready`.
pub const READY_NODES: [ReadyNode; 3] = [
    ReadyNode {
        name: "ScreensControl",
        addr: 0x1b_d935,
        len: 14,
        lea_site: 0x3a_3b07,
        len_site: 0x3a_3b16,
        call_site: 0x3a_3b1c,
    },
    ReadyNode {
        name: "IAP_holder",
        addr: 0x1b_d943,
        len: 10,
        lea_site: 0x3a_4129,
        len_site: 0x3a_4138,
        call_site: 0x3a_413e,
    },
    ReadyNode {
        name: "Ad_holder",
        addr: 0x1b_d94d,
        len: 9,
        lea_site: 0x3a_41bc,
        len_site: 0x3a_41cb,
        call_site: 0x3a_41d1,
    },
];

/// Byte offset of the `screens` `HashMap` inside `GraphwarRootNode`.
pub const SCREENS_MAP_OFFSET: u64 = 0x1638;

/// Contiguous `.rodata` string literals adjacent to the `ready` holder names.
pub const READY_POOL_LITERALS: [(&str, u64, u32); 8] = [
    ("request_permissions_result", 0x1b_d956, 26),
    ("on_request_permissions_result", 0x1b_d970, 29),
    ("purchase_confirmed", 0x1b_d98d, 18),
    ("purchase_denied", 0x1b_d99f, 15),
    ("VersionLabel", 0x1b_d9ae, 12),
    ("process", 0x1b_d9ba, 7),
    ("create_ad_view", 0x1b_d9c1, 14),
    ("destroy_ad_view", 0x1b_d9cf, 15),
];

/// Instruction addresses of the two overlapping window comparisons matching a command key.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CommandEvidence {
    /// Instruction vaddr loading the leading immediate window.
    pub first_window: u64,
    /// Instruction vaddr loading the trailing immediate window.
    pub second_window: u64,
    /// Byte offset of the trailing window within the command key.
    pub second_offset: u8,
}

impl Command {
    /// Returns the binary window-comparison sites for this command key.
    pub const fn evidence(self) -> CommandEvidence {
        let (first_window, second_window, second_offset) = match self {
            Command::PlayerSettings => (0x3b_0886, 0x3b_0894, 7),
            Command::StartLevel => (0x3b_16b7, 0x3b_16c5, 3),
            Command::Multiplayer => (0x3b_16dd, 0x3b_16eb, 3),
            Command::CreateGame => (0x3b_1703, 0x3b_1711, 3),
            Command::ToggleMute => (0x3b_1729, 0x3b_1737, 3),
            Command::ExitCampaign => (0x3b_1ed4, 0x3b_1ee2, 5),
            Command::AskExitPlay => (0x3b_1efa, 0x3b_1f08, 5),
            Command::CancelAddBot => (0x3b_21d0, 0x3b_21de, 6),
            Command::ExitLanLobby => (0x3b_21f6, 0x3b_2204, 6),
            Command::CancelJoinIp => (0x3b_221c, 0x3b_222a, 6),
            Command::AddBot => (0x3b_0a50, 0x3b_0a59, 3),
            Command::JoinIp => (0x3b_0a6b, 0x3b_0a74, 3),
        };
        CommandEvidence {
            first_window,
            second_window,
            second_offset,
        }
    }
}

/// Verified byte offsets of fields within the binary `GraphwarRootNode` layout.
pub mod field {
    pub const MAIN_SWITCH: usize = 0x15c8;
    pub const COUNTDOWN: usize = 0x15cc;
    pub const NANOS_OR_LEN: usize = 0x15d8;
    pub const SCREENS: usize = super::SCREENS_MAP_OFFSET as usize;
    pub const PLAY_CONTROL: usize = 0x1668;
    pub const OTHER_CONTROL: usize = 0x16c8;
    pub const GATE_A: usize = 0x1702;
    pub const GATE_B: usize = 0x1703;
    pub const CURRENT_SCREEN: usize = 0x1704;
    pub const GAME_STATE: usize = 0x1705;
}

/// Packed 32-bit little-endian initial value written at `+0x1702` during construction.
pub const INIT_WORD_1702: u32 = 0x0801_0000;

/// Unpacked initial field values at `+0x1702..=+0x1705`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct InitFields {
    pub gate_a: bool,
    pub gate_b: bool,
    pub current_screen: u8,
    pub game_state: u8,
}

/// Decodes a 32-bit little-endian initialization word into [`InitFields`].
pub const fn decode_init_word(word: u32) -> InitFields {
    let b = word.to_le_bytes();
    InitFields {
        gate_a: b[0] != 0,
        gate_b: b[1] != 0,
        current_screen: b[2],
        game_state: b[3],
    }
}

impl InitFields {
    /// Decodes `current_screen` (`+0x1704`) as [`AppMode`].
    pub const fn app_mode(self) -> Option<AppMode> {
        AppMode::from_u8(self.current_screen)
    }

    /// Decodes `game_state` (`+0x1705`) as `Option<GraphwarGameState>`.
    pub const fn previous_game_state(self) -> Result<Option<GraphwarGameState>, u8> {
        decode_optional_game_state(self.game_state)
    }
}

/// Returns the unpacked constructor initial values for `+0x1702..=+0x1705`.
pub const fn constructor_init_fields() -> InitFields {
    decode_init_word(INIT_WORD_1702)
}

/// Immediate store sites `(insn_vaddr, field_offset, value)` observed in `FN_CONSTRUCT`.
pub const CONSTRUCTOR_IMM_STORES: [(u64, usize, u64); 8] = [
    (0x3a_2a5b, 0x00, 0),
    (0x3a_2a62, 0x20, 0),
    (0x3a_2a75, 0x90, 3),
    (0x3a_2a80, 0xa0, 3),
    (0x3a_2ab9, 0x40, 0),
    (0x3a_2ac1, 0x58, 0),
    (0x3a_2ac9, 0x70, 0),
    (0x3a_2b30, 0x1702, INIT_WORD_1702 as u64),
];

/// Binary field offsets and immediates audited for `GraphwarRootNode::check_save_level`.
pub mod save_level {
    pub const PLAY_CONTROL: usize = 0x1668;
    pub const PLAY_CONTROL_GATE: usize = 0x1f8;
    pub const MODULE_CONTAINER: usize = 0x238;
    pub const MODULE_FLAG: usize = 0x137;
    pub const CAMPAIGN_CONTROL: usize = 0x16d0;
    pub const LEVEL_KEY: usize = 0xb0;
    pub const REQUIRED_GAME_STATE: u8 = 6;
    pub const LEVEL_KEY_SENTINEL: u64 = (i64::MAX as u64) + 1;
    pub const SAVE_WRITER: u64 = 0x41_83b0;
}

/// Binary field offsets and literals audited for `GraphwarRootNode::request_permissions_result`.
pub mod permissions_result {
    pub const LOG_BUFFER: usize = 0x16b0;
    pub const GATE_B: usize = 0x1703;
    pub const MESSAGE_PREFIX: &str = "Request permissions returned. ";
    pub const GLOBAL_HOOK: u64 = 0x9c_18f0;
}

/// Binary immediates and literals audited for `GraphwarRootNode::get_media_storage_path`.
pub mod media_path {
    pub const LOG_BUFFER: usize = super::permissions_result::LOG_BUFFER;
    pub const SYSTEM_DIR: i32 = 6;
    pub const SHARED_STORAGE: bool = false;
    pub const IOS: &str = "iOS";
    pub const MEDIA_DIR: &str = "user://graphwar_media/";
    pub const DIR_PREFIX: &str = "/Graphwar";
    pub const DIR_PREFIX_RESERVE: usize = 9;
    pub const DISPLAY_ERROR: &str =
        "a Display implementation returned an error unexpectedly";
    pub const LOG_SELF_LINE: u32 = 904;
    pub const LOG_SAVE_PATH_KEY: &str = "save_path = ";
    pub const LOG_ELEM_STRIDE: usize = 24;
}

/// Offset of `RawTable.items` inside the screen lookup `HashMap`.
pub const POPUP_TABLE_ITEMS_OFFSET: usize = 0x18;

/// Bucket stride in bytes for the screen lookup `HashMap`.
pub const POPUP_TABLE_STRIDE: usize = 0x28;

/// Byte offset of `ErrorKind` inside `clap_builder::error::ErrorInner`.
pub const CLAP_ERROR_KIND_OFFSET: usize = 0xdd;

/// Bitmask folded into `clap::error::ErrorKind` when checking for `--help` / `--version`.
pub const CLAP_PRINT_KINDS_MASK: u8 = 0x2;

/// Masked `ErrorKind` value indicating `DisplayHelp` (`0x0c`) or `DisplayVersion` (`0x0e`).
pub const CLAP_PRINT_KINDS_EQ: u8 = 0x0e;

/// Allocation byte size of `clap_builder::error::ErrorInner`.
pub const CLAP_ERROR_INNER_SIZE: usize = 0xe0;

/// Control-flow outcome of `GraphwarRootNode::print_help_and_exit_if_requested`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HelpOutcome {
    Proceed,
    PrintedAndExited,
}

/// Classifies a raw `clap` `ErrorKind` discriminant byte using the binary's `(kind | 0x2) == 0xe` check.
pub fn classify_cli_error(error_kind: Option<u8>) -> HelpOutcome {
    let Some(kind) = error_kind else {
        return HelpOutcome::Proceed;
    };
    if (kind | CLAP_PRINT_KINDS_MASK) == CLAP_PRINT_KINDS_EQ {
        HelpOutcome::PrintedAndExited
    } else {
        HelpOutcome::Proceed
    }
}

/// Audited CLI argument specification and `.rodata` literal slots.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CliArgSpec {
    pub id: &'static str,
    pub long: &'static str,
    pub value_name: &'static str,
    pub help: &'static str,
    pub is_port: bool,
    pub required: bool,
    pub slots: [u64; 4],
}

/// Audited specification table for the 5 `#[derive(clap::Parser)]` fields on `Args`.
pub const CLI_ARG_TABLE: [CliArgSpec; 5] = [
    CliArgSpec {
        id: "broker_address",
        long: "broker-address",
        value_name: "BROKER_ADDRESS",
        help: "Address of the broker server to connect (e.g. 127.0.0.1:42970). If not specified, the address is fetched from https://graphwar.com/graphwar_II_ip.txt",
        is_port: false,
        required: false,
        slots: [0x19_ad2b, 0x19_ad71, 0x19_ad7f, 0x19_ae14],
    },
    CliArgSpec {
        id: "broadcast_port",
        long: "broadcast-port",
        value_name: "BROADCAST_PORT",
        help: "Port used for LAN game discovery broadcasts",
        is_port: true,
        required: true,
        slots: [0x19_ad39, 0x19_ae22, 0x19_ae30, 0x19_ae5b],
    },
    CliArgSpec {
        id: "logger_port",
        long: "logger-port",
        value_name: "LOGGER_PORT",
        help: "Port used for the debug logger",
        is_port: true,
        required: true,
        slots: [0x19_ad47, 0x19_ae69, 0x19_ae74, 0x19_ae92],
    },
    CliArgSpec {
        id: "server_port",
        long: "server-port",
        value_name: "SERVER_PORT",
        help: "Port the game server listens on when hosting a game. If not specified, the OS picks a free port",
        is_port: true,
        required: false,
        slots: [0x19_ad52, 0x19_ae9d, 0x19_aea8, 0x19_af07],
    },
    CliArgSpec {
        id: "crash_report_address",
        long: "crash-report-address",
        value_name: "CRASH_REPORT_ADDRESS",
        help: "Address of the crash report collector server (e.g. 127.0.0.1:42972). If not specified, the game's global server address is reused with CRASH_REPORT_PORT",
        is_port: false,
        required: false,
        slots: [0x19_ad5d, 0x19_af12, 0x19_af26, 0x19_afbe],
    },
];

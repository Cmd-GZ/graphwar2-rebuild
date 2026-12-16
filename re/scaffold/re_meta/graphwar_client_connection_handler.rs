//! Reverse-engineering audit metadata for `graphwar_client_connection_handler`.

use crate::graphwar_client_connection_handler::ConnectionState;

pub const MODULE: &str = "graphwar_client_connection_handler";
pub const SOURCE_FILE: &str = "src/graphwar_client_connection_handler.rs";

/// Cross-architecture attribution strength for a recovered function entry.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Link {
    Unique,
    DeducedByElimination,
    Callback,
    ThreadEntry,
    Observed,
    NoAnchor,
}

/// Attributed function symbol record.
#[derive(Debug, Clone, Copy)]
pub struct Func {
    pub name: &'static str,
    pub arm64: u64,
    pub arm64_size: u32,
    pub x86: Option<u64>,
    pub link: Link,
}

pub const FUNCTIONS: &[Func] = &[
    Func {
        name: "GraphwarClientConnectionHandler::disconnect",
        arm64: 0x48a8a0,
        arm64_size: 948,
        x86: Some(0x4592d0),
        link: Link::Unique,
    },
    Func {
        name: "GraphwarClientConnectionHandler::forward_event",
        arm64: 0x48ac54,
        arm64_size: 464,
        x86: Some(0x459690),
        link: Link::Unique,
    },
    Func {
        name: "GraphwarClientConnectionHandler::get_connection_state",
        arm64: 0x48ae24,
        arm64_size: 344,
        x86: Some(0x459840),
        link: Link::Unique,
    },
    Func {
        name: "GraphwarClientConnectionHandler::handle_connected_to_server",
        arm64: 0x48af7c,
        arm64_size: 64,
        x86: Some(0x459950),
        link: Link::DeducedByElimination,
    },
    Func {
        name: "GraphwarClientConnectionHandler::subscribe_to_events_event_handler::{{closure}}#1",
        arm64: 0x48afbc,
        arm64_size: 48,
        x86: Some(0x4599b0),
        link: Link::Callback,
    },
    Func {
        name: "GraphwarClientConnectionHandler::subscribe_to_events_event_handler::{{closure}}#2",
        arm64: 0x48afec,
        arm64_size: 48,
        x86: Some(0x4599d0),
        link: Link::Callback,
    },
    Func {
        name: "GraphwarClientConnectionHandler::subscribe_to_events_event_handler::{{closure}}#3",
        arm64: 0x48b01c,
        arm64_size: 44,
        x86: Some(0x459990),
        link: Link::Callback,
    },
    Func {
        name: "GraphwarClientConnectionHandler::new",
        arm64: 0x48b048,
        arm64_size: 1056,
        x86: Some(0x4599f0),
        link: Link::Unique,
    },
    Func {
        name: "GraphwarClientConnectionHandler::tick",
        arm64: 0x48b468,
        arm64_size: 1084,
        x86: Some(0x459f20),
        link: Link::Unique,
    },
    Func {
        name: "GraphwarClientConnectionHandler::connect",
        arm64: 0x48b8a4,
        arm64_size: 568,
        x86: Some(0x45a340),
        link: Link::Unique,
    },
    Func {
        name: "GraphwarClientConnectionHandler::connect::{{closure}}（连接线程本体）",
        arm64: 0x48dcac,
        arm64_size: 1156,
        x86: Some(0x438880),
        link: Link::ThreadEntry,
    },
];

/// `(line, col)` pairs for all 16 `panic::Location` entries referencing this source file.
pub const LOCATIONS: &[(u32, u32)] = &[
    (65, 28),
    (124, 39),
    (135, 61),
    (136, 40),
    (137, 46),
    (140, 46),
    (150, 71),
    (156, 33),
    (157, 39),
    (161, 39),
    (190, 34),
    (198, 119),
    (199, 31),
    (206, 32),
    (249, 18),
    (255, 67),
];

/// Decision returned by `tick_action` for the latched connection state machine.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TickAction {
    Idle,
    SendNewConnectionRequest,
    SetGameState(u8),
}

pub const GAME_STATE_ON_CONNECT_FAILED: u8 = 7;

pub const fn tick_action(latched: bool, state: ConnectionState) -> TickAction {
    if latched {
        return TickAction::Idle;
    }
    match state {
        ConnectionState::Disconnected | ConnectionState::Connecting => TickAction::Idle,
        ConnectionState::Connected => TickAction::SendNewConnectionRequest,
        ConnectionState::Failed => TickAction::SetGameState(GAME_STATE_ON_CONNECT_FAILED),
    }
}

pub const CONNECT_API: &str = "std::net::TcpStream::connect_timeout";

pub const fn state_after_connect_attempt(tcp_established: bool) -> ConnectionState {
    if tcp_established {
        ConnectionState::Connected
    } else {
        ConnectionState::Failed
    }
}

pub const EVENT_CONNECTED_TO_SERVER: u64 = 0x8000_0000_0000_0007;
pub const EVENT_CONNECTION_LOST: u64 = 0x8000_0000_0000_0006;
pub const STREAM_READ_NONE: u64 = 0x8000_0000_0000_004a;
pub const STREAM_READ_ERROR: u64 = 0x8000_0000_0000_004b;

pub const fn read_error_dispatches_local_event(word0: u32) -> bool {
    word0 & 1 != 0
}

pub const HEARTBEAT_EVENT_NAME: Option<&str> = None;
pub const MINIMAL_CLIENT_HANDSHAKE: &str = "NewConnectionRequest";

/// Field byte offsets inside `GraphwarClientConnectionHandler`.
pub struct HandlerField;

impl HandlerField {
    pub const CONNECTED: usize = 0x00;
    pub const CONNECTION_ID: usize = 0x04;
    pub const ADDR: usize = 0x08;
    pub const WEAK_SELF: usize = 0x28;
    pub const STREAM: usize = 0x30;
    pub const EVENT_QUEUE: usize = 0x38;
    pub const MODULES: usize = 0x40;
    pub const STATE: usize = 0x48;
    pub const JOIN_HANDLE: usize = 0x50;
    pub const LATCH: usize = 0x68;
    pub const SIZE: usize = 0x70;
}

/// Internal field offsets inside `ArcInner<Mutex<ConnectionState>>` on Linux/Android.
pub struct MutexField;

impl MutexField {
    pub const FUTEX: usize = 0x10;
    pub const POISON: usize = 0x14;
    pub const DATA: usize = 0x15;
}

pub const NO_STREAM_FD: i32 = -1;

/// Disconnect trigger classification and resulting transport state.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DisconnectCause {
    LocalRequest,
    WriteFailed,
    ReadFailed,
}

impl DisconnectCause {
    pub const fn writes_event_to_socket(self) -> bool {
        matches!(self, DisconnectCause::LocalRequest)
    }

    pub const fn dispatches_locally(self) -> bool {
        !self.writes_event_to_socket()
    }

    pub const fn resulting_state(self) -> ConnectionState {
        match self {
            Self::LocalRequest => ConnectionState::Disconnected,
            Self::ReadFailed | Self::WriteFailed => ConnectionState::Connected,
        }
    }
}

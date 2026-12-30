//! Reverse-engineering audit metadata for `graphwar_backend`.

pub use crate::_scaffold::re_meta::graphwar_client_connection_handler::Link;

pub const MODULE: &str = "graphwar_backend";
pub const SOURCE_FILE: &str = "src/graphwar_backend.rs";

/// IPv6 loopback octets (`::1`) used when connecting to an embedded local server.
pub const LOCAL_SERVER_IP: [u8; 16] = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1];

/// `SocketAddr` variant discriminant for IPv6 (`SocketAddr::V6`).
pub const SOCKET_ADDR_V6: u16 = 1;

#[derive(Debug, Clone, Copy)]
pub struct Func {
    pub name: &'static str,
    pub arm64: u64,
    pub arm64_size: u32,
    pub x86: Option<u64>,
    pub link: Link,
}

pub const FUNCTIONS: &[Func] = &[
    Func { name: "GraphwarBackend::setup_level", arm64: 0x406b4c, arm64_size: 88, x86: Some(0x5147b0), link: Link::Observed },
    Func { name: "GraphwarBackend::stop_client", arm64: 0x406ba4, arm64_size: 104, x86: Some(0x5147f0), link: Link::Observed },
    Func { name: "GraphwarBackend::stop_server", arm64: 0x406c0c, arm64_size: 88, x86: Some(0x514860), link: Link::Observed },
    Func { name: "GraphwarBackend::start_server", arm64: 0x406c64, arm64_size: 216, x86: Some(0x5148a0), link: Link::Observed },
    Func { name: "GraphwarBackend::button_pressed", arm64: 0x406d3c, arm64_size: 324, x86: Some(0x514a10), link: Link::Observed },
    Func { name: "GraphwarBackend::subscribe_to_event", arm64: 0x406e80, arm64_size: 488, x86: Some(0x514b40), link: Link::Unique },
    Func { name: "GraphwarBackend::stop_lan_broadcaster", arm64: 0x407068, arm64_size: 172, x86: Some(0x514d20), link: Link::Observed },
    Func { name: "GraphwarBackend::resubscribe_to_events", arm64: 0x407114, arm64_size: 268, x86: Some(0x514d80), link: Link::Unique },
    Func { name: "GraphwarBackend::start_lan_broadcaster", arm64: 0x407220, arm64_size: 144, x86: Some(0x514ea0), link: Link::Observed },
    Func { name: "GraphwarBackend::start_client_to_replay", arm64: 0x4072b0, arm64_size: 428, x86: Some(0x514f20), link: Link::Unique },
    Func { name: "GraphwarBackend::get_next_clip_checkpoint", arm64: 0x40745c, arm64_size: 156, x86: Some(0x515140), link: Link::Observed },
    Func { name: "GraphwarBackend::stop_server_broker_handler", arm64: 0x4074f8, arm64_size: 136, x86: Some(0x5151b0), link: Link::Observed },
    Func { name: "GraphwarBackend::subscribe_to_event_with_id", arm64: 0x407580, arm64_size: 264, x86: Some(0x515320), link: Link::Observed },
    Func { name: "GraphwarBackend::start_server_broker_handler", arm64: 0x4077bc, arm64_size: 140, x86: Some(0x515500), link: Link::Observed },
    Func { name: "GraphwarBackend::start_client_to_local_server", arm64: 0x407848, arm64_size: 852, x86: Some(0x515590), link: Link::Observed },
    Func { name: "GraphwarBackend::start_client_to_remote_server", arm64: 0x407b9c, arm64_size: 364, x86: Some(0x5159a0), link: Link::Observed },
    Func { name: "GraphwarBackend::new", arm64: 0x407d08, arm64_size: 488, x86: Some(0x515b30), link: Link::Observed },
    Func { name: "GraphwarBackend::process", arm64: 0x407ef0, arm64_size: 1392, x86: Some(0x515dc0), link: Link::Unique },
];

pub const LOCATIONS: &[(u32, u32)] = &[
    (79, 51),
    (86, 55),
    (87, 52),
    (88, 67),
    (90, 58),
    (92, 58),
    (93, 58),
    (173, 37),
    (173, 99),
    (344, 28),
    (350, 70),
    (359, 49),
];

pub struct BackendField;

impl BackendField {
    pub const MODE: usize = 0x00;
    pub const STATE: usize = 0x60;
    pub const LAN_BROADCASTER: usize = 0x110;
    pub const SHARED: usize = 0x1d0;
    pub const CLIENT: usize = 0x1e0;
    pub const MODULES: usize = 0x220;
    pub const BROKER: usize = 0x228;
    pub const BROKER_SLOT_SIZE: usize = 0x38;
    pub const BROKER_MAP: usize = 0x230;
    pub const LAN_TABLE: usize = 0x188;
    pub const LAN_FD: usize = 0x1c8;
    pub const LAN_SLOT_SIZE: usize = 0xc0;
    pub const CLIP_CHECKPOINTS: usize = 0x48;
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ClientTarget {
    Local { server_port: u16 },
    Remote,
    Replay,
}

impl ClientTarget {
    pub const fn opens_socket(self) -> bool {
        !matches!(self, ClientTarget::Replay)
    }

    pub const fn address_source(self) -> &'static str {
        match self {
            ClientTarget::Local { .. } => {
                "SocketAddr::V6(::1, GraphwarGameServer::get_server_port())"
            }
            ClientTarget::Remote => "调用方传入已解析的 SocketAddr（SocketAddr::from_str 的结果）",
            ClientTarget::Replay => "[::1]:0（读取本地录像，不调用 connect）",
        }
    }
}

pub const fn local_client_allowed(backend_state: u64, server_port: Option<u16>) -> bool {
    backend_state != 4 && server_port.is_some()
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HostChannel {
    LanBroadcast,
    Broker,
}

impl HostChannel {
    pub const fn field_offset(self) -> usize {
        match self {
            HostChannel::LanBroadcast => BackendField::LAN_BROADCASTER,
            HostChannel::Broker => BackendField::BROKER,
        }
    }

    pub const fn transport(self) -> &'static str {
        match self {
            HostChannel::LanBroadcast => {
                "UDP / IPv6 组播 ff02::1 / 明文 JSON / 无长度前缀（一包一条）"
            }
            HostChannel::Broker => "TCP / u16 大端长度 + JSON",
        }
    }
}

pub const PLAYER_SLOT_EMPTY: u32 = 2;
pub const SERVER_SLOT_EMPTY: u32 = 4;
pub const LAN_SLOT_EMPTY: u64 = 0x8000_0000_0000_0001;
pub const LAN_FD_CLOSED: i32 = -1;

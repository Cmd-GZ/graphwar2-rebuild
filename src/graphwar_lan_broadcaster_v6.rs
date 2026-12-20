//! Local-network room broadcaster and discovery cache over IPv6 UDP multicast (`ff02::1`).

use std::collections::HashMap;
use std::io;
use std::net::{IpAddr, Ipv6Addr, SocketAddr, SocketAddrV6, UdpSocket};
use std::time::{Duration, Instant};

#[cfg(not(feature = "player-build"))]
pub use crate::_scaffold::lan_runtime::LanTickSummary;
#[cfg(feature = "player-build")]
type LanTickSummary = ();
use crate::graphwar_game_info::GameInfo;
use crate::graphwar_game_state_manager::GraphwarGameState as GameState;
use crate::graphwar_lan_vbox::RoomSnapshot;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_turn_manager::TurnMode;

/// Default UDP port used for LAN multicast room announcements.
pub const DEFAULT_BROADCAST_PORT: u16 = 42968;

/// Link-local all-nodes IPv6 multicast group address.
pub const GROUP_ADDR_V6: &str = "ff02::1";

/// Unspecified IPv6 bind address required to receive multicast datagrams.
pub const BIND_ADDR: &str = "::";

/// Loopback IPv6 literal written into outgoing local `GameInfo` payloads before sender-IP substitution.
pub const LOCAL_ADDR: &str = "::1";

/// Maximum UDP datagram buffer size in bytes for a single `recv_from` call.
pub const RECV_BUF: usize = 1000;

/// Time-to-live in seconds for discovered LAN room entries (`elapsed_secs >= 10` expires).
pub const ENTRY_TTL_SECS: u64 = 10;

/// Minimum interval in seconds between outgoing room broadcasts (`elapsed > 1s`).
pub const BROADCAST_PERIOD_SECS: u64 = 1;

/// Byte stride of each `(SocketAddr, LanGameInfoInt)` bucket entry in the room table.
pub const BUCKET_STRIDE: usize = 0x78;

/// Byte offset of the discovered-rooms map inside `GraphwarLanBroadcasterV6`.
pub const OFF_ROOMS: usize = 0x78;
/// Byte offset of the discovered-rooms entry count inside `GraphwarLanBroadcasterV6`.
pub const OFF_ROOMS_LEN: usize = 0x90;
/// Byte offset of the discovered-rooms `RandomState` hasher inside `GraphwarLanBroadcasterV6`.
pub const OFF_ROOMS_HASHER: usize = 0x98;

/// Sentinel file descriptor value indicating an unbound UDP socket on Unix builds.
pub const FD_NONE: i32 = -1;

/// Total size in bytes of `GraphwarLanBroadcasterV6` on 64-bit Unix targets.
pub const STRUCT_SIZE: usize = 0xc0;

/// Byte offset of the LAN room table relative to `GraphwarModuleContainer`.
pub const VBOX_ROOM_TABLE_OFF: usize = 0x1a0;

/// Discovered LAN room announcement paired with the local timestamp when it was last received.
#[repr(C)]
#[derive(Debug, Clone, PartialEq)]
pub struct LanGameInfoInt {
    /// Decoded 9-field room announcement with its IP rewritten to the datagram sender.
    pub info: GameInfo,
    /// Local timestamp of the most recent packet from this sender, used for TTL expiration.
    pub seen_at: Instant,
}

/// Non-blocking IPv6 multicast broadcaster and listener for LAN room discovery.
#[repr(C)]
#[derive(Debug)]
pub struct GraphwarLanBroadcasterV6 {
    room_info: Option<GameInfo>,
    pub last_broadcast: Instant,
    pub group: SocketAddr,
    pub rooms: HashMap<SocketAddr, LanGameInfoInt>,
    #[cfg(windows)]
    socket: Option<UdpSocket>,
    multicast: Ipv6Addr,
    #[cfg(not(windows))]
    socket: Option<UdpSocket>,
    pub port: u16,
}

impl GraphwarLanBroadcasterV6 {
    pub fn new(port: u16) -> Self {
        let multicast = GROUP_ADDR_V6.parse().expect("ff02::1");
        Self {
            room_info: None,
            group: SocketAddr::V6(SocketAddrV6::new(multicast, port, 0, 0)),
            rooms: HashMap::new(),
            multicast,
            socket: None,
            port,
            last_broadcast: Instant::now(),
        }
    }

    /// Binds an IPv6 UDP socket to `[::]:port`, joins the multicast group, and enables non-blocking I/O.
    pub fn start(&mut self) -> io::Result<SocketAddr> {
        let addr = SocketAddr::new(BIND_ADDR.parse().expect("::"), self.port);
        self.bind(addr)
    }

    pub(crate) fn bind(&mut self, addr: SocketAddr) -> io::Result<SocketAddr> {
        let bound = UdpSocket::bind(addr);
        self.socket = None;
        self.socket = Some(bound?);
        let socket = self.socket.as_ref().unwrap();
        if addr.is_ipv6() {
            let _ = socket.join_multicast_v6(&self.multicast, 0);
        }
        let _ = socket.set_nonblocking(true);
        socket.local_addr()
    }

    pub fn local_addr(&self) -> Option<SocketAddr> {
        self.socket.as_ref()?.local_addr().ok()
    }

    pub fn is_live(&self) -> bool {
        self.socket.is_some()
    }

    pub fn clear_room_info(&mut self) {
        self.room_info = None;
    }

    pub fn has_room_info(&self) -> bool {
        self.room_info.is_some()
    }

    pub fn room_info(&self) -> Option<&GameInfo> {
        self.room_info.as_ref()
    }

    /// Polls at most one incoming datagram, prunes expired entries, and sends a due announcement.
    pub fn process(&mut self) -> LanTickSummary {
        let _probe =
            crate::time_probe::TimeProbe::new("src/graphwar_lan_broadcaster_v6.rs:78", false);
        self.process_with_clock(Instant::now)
    }

    pub(crate) fn process_with_clock(&mut self, now: impl Fn() -> Instant) -> LanTickSummary {
        self.process_io(now, UdpSocket::recv_from, |s, data, addr| {
            s.send_to(data, addr)
        })
    }

    fn process_io(
        &mut self,
        now: impl Fn() -> Instant,
        recv: impl FnOnce(&UdpSocket, &mut [u8]) -> io::Result<(usize, SocketAddr)>,
        send: impl FnOnce(&UdpSocket, &[u8], SocketAddr) -> io::Result<usize>,
    ) -> LanTickSummary {
        let Some(socket) = &self.socket else {
            return Default::default();
        };
        let mut buf = [0; RECV_BUF];
        let _received = match recv(socket, &mut buf) {
            Ok((n, from)) => self.receive(from, &buf[..n], &now),
            Err(err) if err.kind() == io::ErrorKind::WouldBlock => false,
            Err(err) => {
                println!(
                    "[{}] src/graphwar_lan_broadcaster_v6.rs:104 - {}",
                    chrono::Utc::now(),
                    format!("LAN broadcast socket error, closing: {err}")
                );
                self.stop();
                #[cfg(feature = "player-build")]
                return;
                #[cfg(not(feature = "player-build"))]
                return LanTickSummary {
                    socket_closed_on_error: true,
                    ..Default::default()
                };
            }
        };

        let _expired = self.expire(&now);
        let mut _sent = false;
        if self.room_info.is_some() && self.due_to_broadcast(now()) {
            if let Some(data) = self.broadcast_payload() {
                _sent = send(self.socket.as_ref().unwrap(), data.as_bytes(), self.group).is_ok();
            }
            self.last_broadcast = now();
        }
        #[cfg(not(feature = "player-build"))]
        LanTickSummary {
            received: usize::from(_received),
            expired: _expired,
            broadcast_sent: _sent,
            socket_closed_on_error: false,
        }
    }

    /// Updates the local room metadata to broadcast, storing `port` as the game server port.
    #[allow(clippy::too_many_arguments)]
    pub fn set_room_info(
        &mut self,
        room_name: String,
        game_state: GameState,
        current_player_count: u32,
        port: u16,
        axis_mode: AxisMode,
        function_mode: FunctionMode,
        turn_mode: TurnMode,
        time_mode: TimeMode,
        locked: bool,
    ) {
        self.room_info = Some(GameInfo {
            room_name,
            game_state,
            current_player_count,
            address: local_broadcast_address(port),
            axis_mode,
            function_mode,
            turn_mode,
            time_mode,
            locked,
        });
    }

    pub fn broadcast_payload(&self) -> Option<String> {
        match serde_json::to_string(self.room_info.as_ref()?) {
            Ok(text) => Some(text),
            Err(_) => {
                println!(
                    "[{}] src/graphwar_lan_broadcaster_v6.rs:126 - {}",
                    chrono::Utc::now(),
                    "Failed to serialize game info.".to_owned()
                );
                None
            }
        }
    }

    pub fn due_to_broadcast(&self, now: Instant) -> bool {
        now.duration_since(self.last_broadcast) > Duration::from_secs(BROADCAST_PERIOD_SECS)
    }

    pub(crate) fn expire(&mut self, now: impl Fn() -> Instant) -> usize {
        let before = self.rooms.len();
        self.rooms
            .retain(|_, r| now().duration_since(r.seen_at).as_secs() < ENTRY_TTL_SECS);
        before - self.rooms.len()
    }

    /// Parses an incoming JSON datagram and stores it keyed by `from`, keeping the sender IP
    /// (including IPv6 scope and flowinfo) while substituting the game server port from the payload.
    pub(crate) fn receive(
        &mut self,
        from: SocketAddr,
        bytes: &[u8],
        now: impl Fn() -> Instant,
    ) -> bool {
        if bytes.len() > RECV_BUF {
            return false;
        }
        let Ok(text) = std::str::from_utf8(bytes) else {
            return false;
        };
        let Ok(mut info) = serde_json::from_str::<GameInfo>(text) else {
            println!(
                "[{}] src/graphwar_lan_broadcaster_v6.rs:97 - {}",
                chrono::Utc::now(),
                format!("Failed to deserialize {text}.")
            );
            return false;
        };
        let port = info.address.port();
        info.address = from;
        info.address.set_port(port);
        self.rooms.insert(
            from,
            LanGameInfoInt {
                info,
                seen_at: now(),
            },
        );
        true
    }

    /// Looks up the latest `GameInfo` received from `from`.
    pub fn get_game_info(&self, from: &SocketAddr) -> Option<&GameInfo> {
        self.rooms.get(from).map(|r| &r.info)
    }

    pub fn get_room_snapshot(&self, from: &SocketAddr) -> Option<RoomSnapshot> {
        self.get_game_info(from).map(RoomSnapshot::from)
    }

    pub fn get_all_games(&self) -> impl Iterator<Item = (&SocketAddr, &GameInfo)> {
        self.rooms.iter().map(|(addr, room)| (addr, &room.info))
    }

    pub fn get_games(&self) -> Vec<(SocketAddr, RoomSnapshot)> {
        self.get_all_games()
            .map(|(addr, room)| (*addr, RoomSnapshot::from(room)))
            .collect()
    }

    /// Closes the active UDP socket while preserving cached rooms, local room metadata, and timer state.
    pub fn stop(&mut self) {
        self.socket = None;
    }
}

/// Builds the `[::1]:port` socket address embedded in outgoing LAN broadcast JSON payloads.
pub fn local_broadcast_address(port: u16) -> SocketAddr {
    let ip: IpAddr = LOCAL_ADDR.parse().expect("failed to parse ::1");
    SocketAddr::new(ip, port)
}

/// Returns `true` if `addr` is an IPv6 multicast socket address targeting `port`.
pub fn is_group_target(addr: &SocketAddr, port: u16) -> bool {
    match addr {
        SocketAddr::V6(v6) => v6.ip().is_multicast() && v6.port() == port,
        SocketAddr::V4(_) => false,
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_lan_broadcaster_v6.rs"]
mod tests;

//! Local-network room broadcaster and discovery cache over IPv6 UDP multicast (`ff02::1`).

use std::collections::HashMap;
use std::io;
use std::net::{IpAddr, Ipv6Addr, SocketAddr, SocketAddrV6, UdpSocket};
use std::time::{Duration, Instant};

#[cfg(not(feature = "player-build"))]
use crate::_scaffold::lan_runtime::LanTickSummary;
use crate::graphwar_game_info::GameInfo;
use crate::graphwar_game_state_manager::GraphwarGameState as GameState;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_turn_manager::TurnMode;

// Research callers can query ephemeral ports after binding.
#[cfg(feature = "player-build")]
pub(crate) type LanStart = ();
#[cfg(not(feature = "player-build"))]
pub(crate) type LanStart = io::Result<SocketAddr>;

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
#[derive(Debug)]
pub struct GraphwarLanBroadcasterV6 {
    socket: Option<UdpSocket>,
    pub rooms: HashMap<SocketAddr, LanGameInfoInt>,
    room_info: Option<GameInfo>,
    pub last_broadcast: Instant,
    pub group: SocketAddr,
    multicast: Ipv6Addr,
    pub port: u16,
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    use std::mem::{offset_of, size_of};
    type Lan = GraphwarLanBroadcasterV6;

    let extra = if cfg!(windows) { 8 } else { 0 };
    assert!(size_of::<Lan>() == 192 + extra);
    assert!(offset_of!(Lan, room_info) == 0);
    assert!(offset_of!(Lan, last_broadcast) == 72);
    assert!(offset_of!(Lan, group) == 88);
    assert!(offset_of!(Lan, rooms) == 120);
    assert!(offset_of!(Lan, multicast) == 168 + extra);
    assert!(offset_of!(Lan, socket) == if cfg!(windows) { 168 } else { 184 });
    assert!(offset_of!(Lan, port) == if cfg!(windows) { 192 } else { 188 });
};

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
    pub fn start(&mut self) -> LanStart {
        let addr = SocketAddr::new(BIND_ADDR.parse().expect("::"), self.port);
        self.bind(addr)
    }

    pub(crate) fn bind(&mut self, addr: SocketAddr) -> LanStart {
        let socket = match UdpSocket::bind(addr) {
            Ok(socket) => self.socket.insert(socket),
            Err(_err) => {
                self.socket = None;
                #[cfg(feature = "player-build")]
                return;
                #[cfg(not(feature = "player-build"))]
                return Err(_err);
            }
        };
        if cfg!(feature = "player-build") || addr.is_ipv6() {
            let _ = socket.join_multicast_v6(&self.multicast, 0);
        }
        let _ = socket.set_nonblocking(true);
        #[cfg(not(feature = "player-build"))]
        {
            socket.local_addr()
        }
    }

    #[cfg(not(feature = "player-build"))]
    pub fn local_addr(&self) -> Option<SocketAddr> {
        self.socket.as_ref()?.local_addr().ok()
    }

    #[cfg(not(feature = "player-build"))]
    pub fn is_live(&self) -> bool {
        self.socket.is_some()
    }

    #[cfg(not(feature = "player-build"))]
    pub fn clear_room_info(&mut self) {
        self.room_info = None;
    }

    #[cfg(not(feature = "player-build"))]
    pub fn room_info(&self) -> Option<&GameInfo> {
        self.room_info.as_ref()
    }

    /// Polls at most one incoming datagram, prunes expired entries, and sends a due announcement.
    pub fn process(&mut self, #[cfg(not(feature = "player-build"))] tick: &mut LanTickSummary) {
        let _probe =
            crate::time_probe::TimeProbe::new("src/graphwar_lan_broadcaster_v6.rs:78", false);
        self.process_io(
            Instant::now,
            UdpSocket::recv_from,
            |s, data, addr| s.send_to(data, addr),
            #[cfg(not(feature = "player-build"))]
            tick,
        );
    }

    pub(crate) fn process_io(
        &mut self,
        now: impl Fn() -> Instant,
        recv: impl FnOnce(&UdpSocket, &mut [u8]) -> io::Result<(usize, SocketAddr)>,
        send: impl FnOnce(&UdpSocket, &[u8], SocketAddr) -> io::Result<usize>,
        #[cfg(not(feature = "player-build"))] tick: &mut LanTickSummary,
    ) {
        #[cfg(not(feature = "player-build"))]
        {
            *tick = LanTickSummary::default();
        }
        let Some(socket) = &self.socket else {
            return;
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
                #[cfg(not(feature = "player-build"))]
                {
                    tick.socket_closed_on_error = true;
                }
                return;
            }
        };

        let _expired = self.expire(&now);
        let mut _sent = false;
        if let Some(info) = &self.room_info {
            if self.due_to_broadcast(now()) {
                let encoded = serde_json::to_string(info);
                if let Ok(data) = encoded {
                    _sent = send(self.socket.as_ref().unwrap(), data.as_bytes(), self.group).is_ok();
                } else {
                    println!(
                        "[{}] src/graphwar_lan_broadcaster_v6.rs:126 - {}",
                        chrono::Utc::now(),
                        "Failed to serialize game info.".to_owned()
                    );
                }
                self.last_broadcast = now();
            }
        }
        #[cfg(not(feature = "player-build"))]
        {
            tick.received = usize::from(_received);
            tick.expired = _expired;
            tick.broadcast_sent = _sent;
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

    #[cfg(not(feature = "player-build"))]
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
        let parsed = serde_json::from_str::<GameInfo>(text);
        let Ok(mut info) = parsed else {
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

    pub fn get_all_games(&self) -> impl Iterator<Item = (&SocketAddr, &GameInfo)> {
        self.rooms.iter().map(|(addr, room)| (addr, &room.info))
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

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_lan_broadcaster_v6.rs"]
mod tests;

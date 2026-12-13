//! LAN diagnostics, fixed-time probes and explicit loopback bindings.
//! These helpers do not add fields to the original UDP handler.
use std::io;
use std::net::SocketAddr;
use std::time::Instant;

use crate::graphwar_game_info::GameInfo;
use crate::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6;

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct LanTickSummary {
    pub received: usize,
    pub expired: usize,
    pub broadcast_sent: bool,
    pub socket_closed_on_error: bool,
}

#[derive(Debug, Default)]
pub(crate) struct LanDiagnostics {
    pub received: u64,
    pub sent: u64,
}

impl LanDiagnostics {
    pub fn record(&mut self, tick: &LanTickSummary) {
        self.received += tick.received as u64;
        self.sent += u64::from(tick.broadcast_sent);
    }
}

impl GraphwarLanBroadcasterV6 {
    /// Give a test its own unicast endpoints. Only this opt-in path redirects
    /// a zero destination port back to the socket assigned by the OS.
    pub fn start_on(&mut self, bind: SocketAddr, mut target: SocketAddr) -> io::Result<SocketAddr> {
        let actual = self.bind(bind)?;
        if target.port() == 0 {
            target.set_port(actual.port());
        }
        self.group = target;
        Ok(actual)
    }

    pub fn publish(&mut self, info: GameInfo, port: u16) {
        self.set_room_info(
            info.room_name,
            info.game_state,
            info.current_player_count,
            port,
            info.axis_mode,
            info.function_mode,
            info.turn_mode,
            info.time_mode,
            info.locked,
        );
    }

    pub fn process_at(&mut self, now: Instant) -> LanTickSummary {
        self.process_with_clock(|| now)
    }

    pub fn ingest(&mut self, from: SocketAddr, bytes: &[u8], now: Instant) -> bool {
        self.receive(from, bytes, || now)
    }

    pub fn expire_stale(&mut self, now: Instant) -> usize {
        self.expire(|| now)
    }
}

impl crate::graphwar_backend::GraphwarBackend {
    pub fn start_lan_broadcaster_live_with_addrs(
        &mut self,
        bind: SocketAddr,
        target: SocketAddr,
    ) -> io::Result<SocketAddr> {
        self.install_lan(bind.port(), |lan| lan.start_on(bind, target))
    }
}

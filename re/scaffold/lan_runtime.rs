//! LAN diagnostics, fixed-time probes and explicit loopback bindings.
//! These helpers do not add fields to the original UDP handler.
use std::io;
use std::net::SocketAddr;
use std::time::Instant;

use crate::graphwar_backend::GraphwarBackend;
use crate::graphwar_game_info::GameInfo;
use crate::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6;
use crate::graphwar_server_broker_handler::BrokerTickSummary;

// A child being spawned can briefly retain a UDP fd until exec. Keep
// stdout capture and ephemeral binds outside immediate rebind assertions.
#[cfg(test)]
pub(crate) fn socket_test_guard() -> std::sync::MutexGuard<'static, ()> {
    static LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());
    LOCK.lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
}

/// Per-frame network polling summary returned by [`GraphwarBackend::process_live_network`].
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct BackendNetworkTickSummary {
    /// Single-frame UDP receive/transmit/TTL summary if a LAN broadcaster is installed.
    pub lan: Option<LanTickSummary>,
    /// Single-frame TCP polling summary if a global broker handler is installed.
    pub broker: Option<BrokerTickSummary>,
}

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

impl GraphwarBackend {
    pub fn start_lan_broadcaster_live_with_addrs(
        &mut self,
        bind: SocketAddr,
        target: SocketAddr,
    ) -> io::Result<SocketAddr> {
        self.install_lan(bind.port(), |lan| lan.start_on(bind, target))
    }

    pub fn set_live_lan_room_info(&mut self, info: GameInfo, server_port: u16) -> bool {
        let Some(lan) = &mut self.lan_broadcaster else {
            return false;
        };
        lan.publish(info, server_port);
        true
    }

    pub fn clear_live_lan_room_info(&mut self) -> bool {
        let Some(lan) = &mut self.lan_broadcaster else {
            return false;
        };
        lan.clear_room_info();
        true
    }

    pub fn is_live_lan_running(&self) -> bool {
        self.lan_broadcaster
            .as_ref()
            .is_some_and(GraphwarLanBroadcasterV6::is_live)
    }

    pub fn live_lan_local_addr(&self) -> Option<SocketAddr> {
        self.lan_broadcaster.as_ref()?.local_addr()
    }

    pub fn live_lan_has_room_info(&self) -> bool {
        self.lan_broadcaster
            .as_ref()
            .is_some_and(GraphwarLanBroadcasterV6::has_room_info)
    }

    /// Polls installed LAN and broker network handlers for one frame using the current monotonic clock.
    pub fn process_live_network(&mut self) -> BackendNetworkTickSummary {
        self.poll_network(GraphwarLanBroadcasterV6::process)
    }

    /// Polls installed LAN and broker network handlers for one frame at explicit timestamp `now`.
    pub fn process_live_network_at(&mut self, now: Instant) -> BackendNetworkTickSummary {
        self.poll_network(|lan| lan.process_at(now))
    }

    fn poll_network(
        &mut self,
        poll: impl FnOnce(&mut GraphwarLanBroadcasterV6) -> LanTickSummary,
    ) -> BackendNetworkTickSummary {
        let lan = self.lan_broadcaster.as_mut().map(poll);
        if let Some(tick) = &lan {
            self.record_lan_diagnostics(tick);
        }
        BackendNetworkTickSummary {
            lan,
            broker: self.process_broker(),
        }
    }
}

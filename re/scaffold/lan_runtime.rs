//! LAN diagnostics, fixed-time probes and explicit loopback bindings.
//! These helpers do not add fields to the original UDP handler.
use std::collections::BTreeMap;
use std::io;
use std::net::{SocketAddr, UdpSocket};
use std::rc::Rc;
use std::sync::{Arc, Mutex, MutexGuard, OnceLock};
use std::time::Instant;

use crate::_scaffold::broker_runtime::{BrokerDiagnostics, BrokerTickSummary};
use crate::graphwar_backend::GraphwarBackend;
use crate::graphwar_game_info::GameInfo;
use crate::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6;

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

/// Injectable clock and socket operations for one research poll.
pub struct LanPoll<'a> {
    pub(crate) now: &'a dyn Fn() -> Instant,
    pub(crate) recv: &'a mut dyn FnMut(&UdpSocket, &mut [u8]) -> io::Result<(usize, SocketAddr)>,
    pub(crate) send: &'a mut dyn FnMut(&UdpSocket, &[u8], SocketAddr) -> io::Result<usize>,
    pub(crate) tick: &'a mut LanTickSummary,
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

/// Returns `true` if `addr` is an IPv6 multicast socket address targeting `port`.
pub fn is_group_target(addr: &SocketAddr, port: u16) -> bool {
    match addr {
        SocketAddr::V6(v6) => v6.ip().is_multicast() && v6.port() == port,
        SocketAddr::V4(_) => false,
    }
}

impl GraphwarLanBroadcasterV6 {
    pub fn has_room_info(&self) -> bool {
        self.room_info().is_some()
    }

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

    pub(crate) fn process_io(
        &mut self,
        now: impl Fn() -> Instant,
        mut recv: impl FnMut(&UdpSocket, &mut [u8]) -> io::Result<(usize, SocketAddr)>,
        mut send: impl FnMut(&UdpSocket, &[u8], SocketAddr) -> io::Result<usize>,
        tick: &mut LanTickSummary,
    ) {
        *tick = LanTickSummary::default();
        self.process(LanPoll {
            now: &now,
            recv: &mut recv,
            send: &mut send,
            tick,
        });
    }

    fn poll_with(&mut self, now: impl Fn() -> Instant) -> LanTickSummary {
        let mut tick = LanTickSummary::default();
        self.process_io(now, UdpSocket::recv_from, UdpSocket::send_to, &mut tick);
        tick
    }

    pub fn process_observed(&mut self) -> LanTickSummary {
        self.poll_with(Instant::now)
    }

    pub fn process_at(&mut self, now: Instant) -> LanTickSummary {
        self.poll_with(|| now)
    }

    pub fn ingest(&mut self, from: SocketAddr, bytes: &[u8], now: Instant) -> bool {
        self.receive(from, bytes, || now)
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
        self.poll_network(GraphwarLanBroadcasterV6::process_observed)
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
        let broker = self.broker.as_mut().map(|handler| handler.process_observed());
        if let Some(tick) = &broker {
            self.record_broker_diagnostics(tick);
        }
        BackendNetworkTickSummary { lan, broker }
    }
}

// These lookups must remain available during thread teardown without
// advancing RandomState. Worker threads only receive the error slot.
static LAN: Mutex<BTreeMap<usize, LanDiagnostics>> = Mutex::new(BTreeMap::new());
static BROKER: Mutex<BTreeMap<usize, BrokerDiagnostics>> = Mutex::new(BTreeMap::new());

fn entries<T>(table: &Mutex<BTreeMap<usize, T>>) -> MutexGuard<'_, BTreeMap<usize, T>> {
    table
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
}

// Retain only the key. No table lock spans disconnect or server shutdown.
pub(crate) struct NetworkCleanup(usize);

impl Drop for NetworkCleanup {
    fn drop(&mut self) {
        entries(&LAN).remove(&self.0);
        entries(&BROKER).remove(&self.0);
    }
}

impl GraphwarBackend {
    pub(crate) fn diagnostics_cleanup(&self) -> NetworkCleanup {
        NetworkCleanup(self.diagnostics_key())
    }

    fn diagnostics_key(&self) -> usize {
        Rc::as_ptr(&self.subscriptions) as usize
    }

    pub(crate) fn reset_lan_diagnostics(&self) {
        entries(&LAN).remove(&self.diagnostics_key());
    }

    pub(crate) fn record_lan_diagnostics(&self, tick: &LanTickSummary) {
        if tick.received != 0 || tick.broadcast_sent {
            entries(&LAN)
                .entry(self.diagnostics_key())
                .or_default()
                .record(tick);
        }
    }

    pub fn live_lan_packets_received(&self) -> u64 {
        entries(&LAN)
            .get(&self.diagnostics_key())
            .map_or(0, |d| d.received)
    }

    pub fn live_lan_broadcasts_sent(&self) -> u64 {
        entries(&LAN)
            .get(&self.diagnostics_key())
            .map_or(0, |d| d.sent)
    }

    pub(crate) fn reset_broker_diagnostics(&self) {
        entries(&BROKER).remove(&self.diagnostics_key());
    }

    pub(crate) fn begin_broker_diagnostics(&self) -> Arc<OnceLock<String>> {
        let entry = BrokerDiagnostics::default();
        let error = entry.error.clone();
        entries(&BROKER).insert(self.diagnostics_key(), entry);
        error
    }

    pub(crate) fn record_broker_diagnostics(&self, tick: &BrokerTickSummary) {
        if tick.unexpected != 0 || tick.disconnected {
            entries(&BROKER)
                .entry(self.diagnostics_key())
                .or_default()
                .observe(tick);
        }
    }

    pub fn live_broker_error(&self) -> Option<String> {
        entries(&BROKER)
            .get(&self.diagnostics_key())?
            .error
            .get()
            .cloned()
    }

    pub fn live_broker_unexpected(&self) -> u64 {
        entries(&BROKER)
            .get(&self.diagnostics_key())
            .map_or(0, |d| d.unexpected)
    }

    pub fn live_broker_disconnects(&self) -> u64 {
        entries(&BROKER)
            .get(&self.diagnostics_key())
            .map_or(0, |d| d.disconnects)
    }
}

#[cfg(test)]
mod diagnostics_tests {
    use super::*;

    #[test]
    fn borrowed_connection_cannot_leave_diagnostics_for_a_later_backend() {
        use crate::graphwar_client_connection_handler::GraphwarClientConnectionHandler;
        use crate::graphwar_game_client::GraphwarGameClient;
        use std::net::{Ipv6Addr, TcpStream};
        use std::panic::{catch_unwind, AssertUnwindSafe};

        let mut backend = GraphwarBackend::default();
        let client = GraphwarGameClient::new((Ipv6Addr::LOCALHOST, 0).into(), None);
        let handler = client.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
        backend.client = Some(client);
        let key = backend.diagnostics_key();
        // Reserve the allocation so another parallel test cannot reuse the address.
        let reserved = Rc::downgrade(&backend.subscriptions);
        backend.record_lan_diagnostics(&LanTickSummary {
            received: 7,
            ..Default::default()
        });
        let error = backend.begin_broker_diagnostics();
        error.set("old session".into()).unwrap();
        assert_eq!(backend.live_lan_packets_received(), 7);
        assert_eq!(backend.live_broker_error().as_deref(), Some("old session"));

        let held = handler.borrow();
        let err = catch_unwind(AssertUnwindSafe(|| drop(backend)))
            .expect_err("disconnect must still check the handler borrow");
        drop(held);
        let text = err
            .downcast_ref::<String>()
            .map(String::as_str)
            .or_else(|| err.downcast_ref::<&str>().copied());
        assert!(
            text.is_some_and(|msg| msg.contains("already borrowed")),
            "{text:?}"
        );
        assert!(reserved.upgrade().is_none());
        let remaining = (
            entries(&LAN).contains_key(&key),
            entries(&BROKER).contains_key(&key),
        );
        assert_eq!(remaining, (false, false));
        assert_eq!(Arc::strong_count(&error), 1);
    }

    #[test]
    fn idle_polls_leave_no_entries_and_stopped_workers_cannot_update_new_sessions() {
        use crate::graphwar_server_broker_handler::GraphwarServerBrokerHandler;

        let mut a = GraphwarBackend::default();
        let key = a.diagnostics_key();
        // Keep this allocation reserved through the post-drop checks in parallel tests.
        let _reserved = Rc::downgrade(&a.subscriptions);
        let b = GraphwarBackend::default();
        let empty = || {
            assert!(!entries(&LAN).contains_key(&key));
            assert!(!entries(&BROKER).contains_key(&key));
        };
        a.lan_broadcaster = Some(GraphwarLanBroadcasterV6::new(0));
        a.broker = Some(GraphwarServerBrokerHandler::new());
        let tick = a.process_live_network();
        assert_eq!(tick.lan, Some(LanTickSummary::default()));
        assert_eq!(tick.broker, Some(BrokerTickSummary::default()));
        empty();

        a.record_lan_diagnostics(&LanTickSummary {
            received: 2,
            broadcast_sent: true,
            ..Default::default()
        });
        assert!(!entries(&BROKER).contains_key(&key));
        let old = a.begin_broker_diagnostics();
        a.record_broker_diagnostics(&BrokerTickSummary {
            unexpected: 3,
            disconnected: true,
            ..Default::default()
        });
        assert_eq!(
            (a.live_broker_unexpected(), a.live_broker_disconnects()),
            (3, 1)
        );
        assert_eq!(
            (b.live_broker_unexpected(), b.live_lan_packets_received()),
            (0, 0)
        );

        a.stop_server_broker_handler();
        assert_eq!(Arc::strong_count(&old), 1);
        a.broker = Some(GraphwarServerBrokerHandler::new());
        let current = a.begin_broker_diagnostics();
        std::thread::spawn(move || old.set("stale".into()).unwrap())
            .join()
            .unwrap();
        assert_eq!(
            (a.live_broker_error(), a.live_broker_disconnects()),
            (None, 0)
        );
        assert_eq!(
            (a.live_lan_packets_received(), a.live_lan_broadcasts_sent()),
            (2, 1)
        );
        current.set("new".into()).unwrap();
        a.stop_lan_broadcaster();
        assert_eq!(a.live_broker_error().as_deref(), Some("new"));
        assert_eq!(a.live_lan_packets_received(), 0);

        a.lan_broadcaster = Some(GraphwarLanBroadcasterV6::new(0));
        a.record_lan_diagnostics(&LanTickSummary {
            received: 1,
            ..Default::default()
        });
        drop(a);
        empty();
        assert_eq!(Arc::strong_count(&current), 1);
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn diagnostics_survive_an_owner_thread_local_destructor() {
        use std::cell::RefCell;
        use std::panic::{catch_unwind, AssertUnwindSafe};
        use std::sync::atomic::{AtomicBool, Ordering};

        struct Owner(GraphwarBackend, Arc<AtomicBool>);
        impl Drop for Owner {
            fn drop(&mut self) {
                let ok = catch_unwind(AssertUnwindSafe(|| {
                    self.0.live_lan_packets_received() == 4
                        && self.0.live_broker_error().as_deref() == Some("done")
                }))
                .unwrap_or(false);
                self.1.store(ok, Ordering::SeqCst);
            }
        }

        thread_local! {
            static OWNER: RefCell<Option<Owner>> = const { RefCell::new(None) };
        }
        let observed = Arc::new(AtomicBool::new(false));
        let flag = observed.clone();
        std::thread::spawn(move || {
            OWNER.with_borrow_mut(|slot| {
                let owner = slot.insert(Owner(GraphwarBackend::default(), flag));
                owner.0.record_lan_diagnostics(&LanTickSummary {
                    received: 4,
                    ..Default::default()
                });
                owner
                    .0
                    .begin_broker_diagnostics()
                    .set("done".into())
                    .unwrap();
            });
        })
        .join()
        .unwrap();
        assert!(observed.load(Ordering::SeqCst));
    }
}

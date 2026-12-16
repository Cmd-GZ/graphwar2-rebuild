//! Global lobby broker client that connects asynchronously and maintains active room snapshots.

use std::collections::HashMap;
use std::net::{SocketAddr, TcpStream};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;

use crate::graphwar_event::{GraphwarEvent, VersionInfoEvent};
use crate::graphwar_game_info::GameInfo;
use crate::graphwar_game_state_manager::GraphwarGameState as GameState;
use crate::graphwar_lan_vbox::RoomSnapshot;
use crate::server_broker_request_connection::{
    ServerBrokerRequestConnectionClient, CONNECT_TIMEOUT_SECS, VERSION,
};

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_server_broker_handler::*;

/// Default directory URL queried when no explicit `--broker-address` is supplied.
pub const DEFAULT_BROKER_URL: &str = crate::graphwar_backend::GLOBAL_SERVER_URL;

/// Default example broker port shown in CLI help (`127.0.0.1:42970`).
pub const DEFAULT_BROKER_PORT: u16 = 42970;

/// Legacy fallback socket address constant retained for API compatibility.
pub const FALLBACK_BROKER_ADDR: &str = crate::graphwar_backend::FALLBACK_SOCKET_ADDR;

/// TCP connection timeout in seconds when connecting to the broker.
pub const BROKER_CONNECT_TIMEOUT_SECS: u64 = CONNECT_TIMEOUT_SECS;

/// Operating system identifier sent in the initial `VersionInfo` handshake frame.
pub const DEFAULT_SYSTEM_NAME: &str = std::env::consts::OS;

/// Target broker endpoint selected from CLI flags or directory URL.
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) enum BrokerEndpoint {
    Direct(SocketAddr),
    #[cfg(feature = "gdext-bindings")]
    Directory(String),
}

impl BrokerEndpoint {
    fn resolve(&self, _diagnostics: &OnceLock<String>) -> Option<SocketAddr> {
        match self {
            Self::Direct(addr) => Some(*addr),
            #[cfg(feature = "gdext-bindings")]
            Self::Directory(url) => get_global_server_address(url, _diagnostics),
        }
    }
}

// Diagnostic failure stages matching the original broker error messages.
enum BrokerFailure<'a> {
    Connect(&'a SocketAddr),
    #[cfg(any(feature = "gdext-bindings", test))]
    Parse(&'a str),
    #[cfg(any(feature = "gdext-bindings", test))]
    Text,
    #[cfg(any(feature = "gdext-bindings", test))]
    Get,
}

impl BrokerFailure<'_> {
    fn format_line(self, utc: &str) -> String {
        let (source, message) = match self {
            Self::Connect(addr) => (62, format!("Failed to connect to broker at {addr}.")),
            #[cfg(any(feature = "gdext-bindings", test))]
            Self::Parse(text) => (73, format!("Failed to parse global server address: {text}.")),
            #[cfg(any(feature = "gdext-bindings", test))]
            Self::Text => (78, crate::graphwar_backend::MSG_NO_GLOBAL_ADDR.to_owned()),
            #[cfg(any(feature = "gdext-bindings", test))]
            Self::Get => (83, crate::graphwar_backend::MSG_NO_GLOBAL_ADDR.to_owned()),
        };
        format!("[{utc}] src/graphwar_server_broker_handler.rs:{source} - {message}")
    }

    fn report(self, diagnostics: &OnceLock<String>, detail: String) {
        println!("{}", self.format_line(&chrono::Utc::now().to_string()));
        let _ = diagnostics.set(detail);
    }
}

/// Fetch the global broker `SocketAddr` over HTTP and parse the trimmed response body.
#[cfg(feature = "gdext-bindings")]
fn get_global_server_address(url: &str, diagnostics: &OnceLock<String>) -> Option<SocketAddr> {
    let fetch_error = |source: BrokerFailure, err| {
        source.report(diagnostics, format!("{} {err}", crate::graphwar_backend::MSG_NO_GLOBAL_ADDR));
    };
    let response = reqwest::blocking::get(url).map_err(|e| fetch_error(BrokerFailure::Get, e)).ok()?;
    let text = response.text().map_err(|e| fetch_error(BrokerFailure::Text, e)).ok()?;
    // Preserve the untrimmed body for error reporting if parsing fails.
    match parse_global_server_address(&text) {
        Ok(addr) => Some(addr),
        Err(err) => {
            BrokerFailure::Parse(&text).report(diagnostics, err);
            None
        }
    }
}

#[cfg(any(feature = "gdext-bindings", test))]
fn parse_global_server_address(text: &str) -> Result<SocketAddr, String> {
    text.trim()
        .parse()
        .map_err(|e| format!("Failed to parse global server address: {e}."))
}

/// Host-side summary of a single [`GraphwarServerBrokerHandler::process`] poll.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct BrokerTickSummary {
    pub frames_read: usize,
    pub inserted: usize,
    pub removed: usize,
    pub unexpected: usize,
    pub disconnected: bool,
}

/// Maintains the asynchronous broker connection and the active global room table.
#[repr(C)]
#[derive(Debug)]
pub struct GraphwarServerBrokerHandler {
    connection: Arc<Mutex<Option<ServerBrokerRequestConnectionClient>>>,
    pub rooms: HashMap<SocketAddr, GameInfo>,
}

impl Default for GraphwarServerBrokerHandler {
    fn default() -> Self {
        Self::new()
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Applied {
    Inserted,
    Removed,
    NotFound,
    Unexpected,
}

impl GraphwarServerBrokerHandler {
    /// Construct a disconnected broker handler with an empty room map.
    pub fn new() -> Self {
        Self {
            connection: Arc::new(Mutex::new(None)),
            rooms: HashMap::new(),
        }
    }

    pub fn is_live_connected(&self) -> bool {
        self.connection.lock().unwrap().is_some()
    }

    /// Spawn a detached worker thread to resolve the broker endpoint, connect, send `VersionInfo`,
    /// and publish the live connection handle.
    pub(crate) fn start(
        &mut self,
        endpoint: BrokerEndpoint,
        timeout: Duration,
        error: Arc<OnceLock<String>>,
    ) -> std::io::Result<()> {
        let connection = Arc::clone(&self.connection);
        let worker = std::thread::Builder::new().spawn(move || {
            let Some(target) = endpoint.resolve(&error) else {
                return;
            };
            let mut client = match TcpStream::connect_timeout(&target, timeout) {
                Ok(stream) => ServerBrokerRequestConnectionClient::new(stream, target),
                Err(e) => {
                    BrokerFailure::Connect(&target)
                        .report(&error, format!("Failed to connect to broker at {target}: {e}"));
                    return;
                }
            };
            // Install the connection even if sending the initial VersionInfo frame fails.
            let version = GraphwarEvent::VersionInfo(VersionInfoEvent {
                version: VERSION.to_owned(),
                system: DEFAULT_SYSTEM_NAME.to_owned(),
            });
            if let Err(e) = client.send_event(&version) {
                let _ = error.set(format!("Failed to send broker version: {e:?}"));
            }
            *connection.lock().unwrap() = Some(client);
        })?;
        drop(worker);
        Ok(())
    }

    /// Drop the active broker connection while leaving `rooms` intact until the handler drops.
    pub fn stop(&mut self) {
        *self.connection.lock().unwrap() = None;
    }

    /// Look up [`GameInfo`] by room socket address.
    pub fn get_game_info(&self, addr: &SocketAddr) -> Option<&GameInfo> {
        self.rooms.get(addr)
    }

    /// Look up a room by address and convert it to a [`RoomSnapshot`].
    pub fn get_room_snapshot(&self, addr: &SocketAddr) -> Option<RoomSnapshot> {
        self.get_game_info(addr).map(RoomSnapshot::from)
    }

    /// Iterate over all active rooms in hash-map order.
    pub fn get_all_games(&self) -> impl Iterator<Item = (&SocketAddr, &GameInfo)> {
        self.rooms.iter()
    }

    /// Collect all active rooms as `(SocketAddr, RoomSnapshot)` pairs in hash-map order.
    pub fn get_games(&self) -> Vec<(SocketAddr, RoomSnapshot)> {
        self.rooms
            .iter()
            .map(|(addr, info)| (*addr, RoomSnapshot::from(info)))
            .collect()
    }

    /// Parse and apply a single JSON event string to the room map.
    pub fn apply_event(&mut self, text: &str) -> Option<Applied> {
        Some(self.apply(serde_json::from_str(text).ok()?))
    }

    fn apply(&mut self, event: GraphwarEvent) -> Applied {
        let address = match event {
            GraphwarEvent::GameInfo(event) => {
                let info = event.game_info;
                if info.game_state == GameState::Setup {
                    self.rooms.insert(info.address, info);
                    return Applied::Inserted;
                }
                info.address
            }
            GraphwarEvent::GameRemoved(event) => event.game_address,
            // Only GameInfo and GameRemoved are expected from the broker stream.
            _ => return Applied::Unexpected,
        };
        if self.rooms.remove(&address).is_some() {
            Applied::Removed
        } else {
            Applied::NotFound
        }
    }

    /// Drain incoming frames under the connection lock, then apply room table updates.
    pub fn process(&mut self) -> BrokerTickSummary {
        let events = {
            let mut connection = self.connection.lock().unwrap();
            let Some(client) = connection.as_mut() else {
                return BrokerTickSummary::default();
            };
            client.process()
        };
        self.process_events(events)
    }

    pub fn process_events(&mut self, events: Option<Vec<GraphwarEvent>>) -> BrokerTickSummary {
        let mut summary = BrokerTickSummary::default();
        let Some(events) = events else {
            self.stop();
            self.rooms.clear();
            summary.disconnected = true;
            return summary;
        };
        summary.frames_read = events.len();
        for event in events {
            match self.apply(event) {
                Applied::Inserted => summary.inserted += 1,
                Applied::Removed => summary.removed += 1,
                Applied::Unexpected => summary.unexpected += 1,
                Applied::NotFound => {}
            }
        }
        summary
    }

    /// Number of rooms currently listed in the table.
    pub fn len(&self) -> usize {
        self.rooms.len()
    }

    /// Whether the room table is empty.
    pub fn is_empty(&self) -> bool {
        self.rooms.is_empty()
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_server_broker_handler.rs"]
mod tests;

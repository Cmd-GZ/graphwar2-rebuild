//! Session and networking backend orchestrator (`GraphwarBackend`).
//! Manages embedded server, client, replay player, LAN IPv6 multicast broadcaster, and global broker subsystems across 60 Hz frames.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;

#[cfg(not(feature = "player-build"))] use crate::_scaffold::{broker_runtime::BrokerDiagnostics, lan_runtime::LanDiagnostics};
use crate::_scaffold::lan_runtime::LanTickSummary;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_game_client::{CommandAction, GraphwarGameClient};
use crate::graphwar_game_server::{GraphwarGameServer, ServerThreadConfig};
use crate::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6;
use crate::graphwar_player_config::GraphwarPlayerConfig;
use crate::graphwar_replay_player::ReplayInjectTarget;
use crate::graphwar_server_broker_handler::{
    BrokerEndpoint, BrokerTickSummary, GraphwarServerBrokerHandler, BROKER_CONNECT_TIMEOUT_SECS,
};

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_backend::*;

/// Default room name initialized on backend construction and local server connection.
pub const DEFAULT_ROOM_NAME: &str = "Graphwar Game";

/// IPv6 loopback octets (`::1`) used when connecting to an embedded local server.
pub const LOCAL_SERVER_IP: [u8; 16] = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1];

/// `SocketAddr` variant discriminant for IPv6 (`SocketAddr::V6`).
pub const SOCKET_ADDR_V6: u16 = 1;

/// Link-local all-nodes IPv6 multicast address used for LAN room broadcasts.
pub const LAN_MULTICAST: &str = "ff02::1";

/// IPv6 loopback address literal used by the LAN broadcaster.
pub const LAN_LOOPBACK: &str = "::1";

/// HTTPS endpoint serving the plain-text global broker `SocketAddr`.
pub const GLOBAL_SERVER_URL: &str = "https://graphwar.com/graphwar_II_ip.txt";

/// Crash-guard cache path written before querying the local IP address in setup controls.
pub const LOCAL_IP_CACHE: &str = "user://local_ip.config";

/// Placeholder socket address literal used in event-handler sample payloads.
pub const FALLBACK_SOCKET_ADDR: &str = "127.0.0.1:8080";

/// Log message emitted when fetching [`GLOBAL_SERVER_URL`] fails.
pub const MSG_NO_GLOBAL_ADDR: &str = "Failed to get global server address.";

/// Subsystem step executed during a single [`GraphwarBackend::process`] frame.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProcessStep {
    /// Advances `GraphwarReplayPlayer::process` when a replay player is active.
    ReplayPlayer,
    /// Advances `GraphwarGameClient::process`.
    GameClient,
    /// Publishes current setup room metadata to the LAN broadcaster when hosting.
    LanRoomInfo,
    /// Advances `GraphwarLanBroadcasterV6::process`.
    LanBroadcaster,
    /// Advances `GraphwarServerBrokerHandler::process`.
    Broker,
}

/// Evaluates the ordered per-frame subsystem steps given slot discriminants and readiness flags.
pub fn process_steps(
    mode: u64,
    has_client: bool,
    has_lan: bool,
    backend_state: u64,
    lan_ready: bool,
    has_broker: bool,
) -> Vec<ProcessStep> {
    let mut steps = Vec::new();
    if has_client {
        if mode != 2 {
            steps.push(ProcessStep::ReplayPlayer);
        }
        steps.push(ProcessStep::GameClient);
    }
    if has_lan {
        if backend_state != 4 && has_client && lan_ready {
            steps.push(ProcessStep::LanRoomInfo);
        }
        steps.push(ProcessStep::LanBroadcaster);
    }
    if has_broker {
        steps.push(ProcessStep::Broker);
    }
    steps
}

type Subscription = (String, Box<dyn FnMut(&GraphwarEvent)>);
type Subscriptions = Rc<RefCell<HashMap<u32, Subscription>>>;

/// Top-level session backend owning optional replay player, local server, game client, LAN broadcaster, and broker handler slots.
#[repr(C)]
pub struct GraphwarBackend {
    /// Active replay player (`Some` during replay playback).
    pub replay: Option<crate::graphwar_replay_player::GraphwarReplayPlayer>,
    /// Embedded local match server.
    pub server: Option<GraphwarGameServer>,
    /// Latest unsubmitted function input string mirrored from the UI.
    pub function_text: String,
    /// Current hosted room name.
    pub room_name: String,
    /// Inline IPv6 UDP multicast LAN room broadcaster and scanner.
    pub lan_broadcaster: Option<GraphwarLanBroadcasterV6>,
    /// Shared player configuration passed into newly created game clients.
    pub player_config: Rc<RefCell<GraphwarPlayerConfig>>,
    /// Persistent UI event subscriptions re-attached whenever a new client is installed.
    pub subscriptions: Subscriptions,
    /// Active game client (local, remote, or replay).
    pub client: Option<GraphwarGameClient>,
    /// Inline TCP directory broker handler for global room listings.
    pub broker: Option<GraphwarServerBrokerHandler>,
    /// Target `(ipv6_octets, port)` recorded when creating the current client.
    pub client_addr: Option<([u8; 16], u16)>,
}

#[cfg(target_pointer_width = "64")]
const _: () = assert!(std::mem::size_of::<GraphwarBackend>() == if cfg!(windows) { 640 } else { 632 });

/// Per-frame network polling summary returned by [`GraphwarBackend::process_live_network`].
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct BackendNetworkTickSummary {
    /// Single-frame UDP receive/transmit/TTL summary if a LAN broadcaster is installed.
    pub lan: Option<LanTickSummary>,
    /// Single-frame TCP polling summary if a global broker handler is installed.
    pub broker: Option<BrokerTickSummary>,
}

/// Placeholder `[::1]:0` address passed when constructing an offline replay client.
pub const REPLAY_CLIENT_ADDR: ([u8; 16], u16) =
    ([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1], 0);

/// Ordered steps performed by [`GraphwarBackend::start_client_to_replay`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReplayStartStep {
    NewClient,
    NewReplayPlayer,
    DropOldPlayer,
    InstallClient,
    InstallPlayer,
    Resubscribe,
    GoToNextCheckpoint,
}

/// Ordered teardown steps performed by [`GraphwarBackend::stop_client`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StopClientStep {
    DisconnectClient,
    DropClient,
    DropPlayer,
}

impl GraphwarBackend {
    /// Classifies a UI button command into `"start_game"`, `"fire"`, or ignored.
    pub(crate) fn classify_button(name: &str) -> CommandAction {
        use crate::events::Event;
        use crate::graphwar_game_client::{CMD_FIRE, CMD_START_GAME};
        match name.len() {
            10 if name == CMD_START_GAME => CommandAction::Queue(Event::GameStartRequest),
            4 if name == CMD_FIRE => CommandAction::FireRequest,
            _ => CommandAction::Ignored,
        }
    }
}

impl std::fmt::Debug for GraphwarBackend {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("GraphwarBackend")
            .field("has_client", &self.client.is_some())
            .field("has_replay", &self.replay.is_some())
            .field("client_addr", &self.client_addr)
            .finish_non_exhaustive()
    }
}

impl Default for GraphwarBackend {
    fn default() -> Self {
        Self::new(Rc::default())
    }
}

impl GraphwarBackend {
    /// Creates an idle backend retaining a shared reference to `player_config`.
    pub fn new(player_config: Rc<RefCell<GraphwarPlayerConfig>>) -> Self {
        Self {
            replay: None,
            function_text: String::new(),
            room_name: DEFAULT_ROOM_NAME.to_owned(),
            player_config,
            subscriptions: Rc::default(),
            client: None,
            server: None,
            client_addr: None,
            lan_broadcaster: None,
            broker: None,
        }
    }

    // Dev diagnostics live in a sidecar table gated out of `player-build`.
    /// Returns `(subscription_id, event_name)` pairs sorted by ID for inspection.
    pub fn subscription_names(&self) -> Vec<(u32, String)> {
        let mut names = self
            .subscriptions
            .borrow()
            .iter()
            .map(|(&id, (name, _))| (id, name.clone()))
            .collect::<Vec<_>>();
        names.sort_unstable_by_key(|v| v.0);
        names
    }

    /// Allocates a subscription ID, records `(name, callback)` in `self.subscriptions`, and attaches a proxy to `self.client` if active.
    pub fn subscribe_to_event(
        &mut self,
        name: &str,
        callback: impl FnMut(&GraphwarEvent) + 'static,
    ) -> bool {
        let id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        self.subscriptions
            .borrow_mut()
            .insert(id, (name.to_owned(), Box::new(callback)));
        Self::subscribe_to_event_with_id(
            Rc::clone(&self.subscriptions),
            self.client.as_mut(),
            name,
            id,
        )
    }

    /// Waits for local players on the active client, then configures `level` on the embedded server.
    pub fn setup_level(
        &mut self,
        level: &str,
        process: impl FnMut(&mut GraphwarGameClient) -> bool,
    ) -> bool {
        let Some(server) = self.server.as_ref() else {
            return false;
        };
        let Some(client) = self.client.as_mut() else {
            return false;
        };
        client.wait_for_players::<std::net::TcpStream>(process, std::thread::sleep)
            && server.setup_level(level)
    }

    /// Disconnects and drops the active client (if any), then drops the replay player (if any).
    pub fn stop_client(&mut self) -> Vec<StopClientStep> {
        let mut steps = Vec::new();
        if let Some(client) = &self.client {
            client.disconnect();
            steps.push(StopClientStep::DisconnectClient);
            steps.push(StopClientStep::DropClient);
            self.client = None;
        }
        if self.replay.is_some() {
            steps.push(StopClientStep::DropPlayer);
            self.replay = None;
        }
        steps
    }

    /// Returns the cached port of the embedded local server without blocking.
    pub fn local_server_port(&self) -> Option<u16> {
        self.server.as_ref()?.cached_port
    }

    /// Stops the embedded server thread and clears the server slot.
    pub fn stop_server(&mut self) {
        if let Some(server) = self.server.as_mut() {
            server.stop();
        }
        self.server = None;
    }

    /// Spawns a new embedded server thread and installs it into `self.server`.
    pub fn start_server(&mut self, port: Option<u16>, config: ServerThreadConfig) {
        let mut server = GraphwarGameServer::new(port, false);
        server.start(config);
        self.server = Some(server);
    }

    /// Returns the first clip checkpoint strictly greater than `current`, or `None` if no replay player is active.
    pub fn get_next_clip_checkpoint(&self, current: u32) -> Option<u32> {
        self.replay.as_ref()?.get_next_clip_checkpoint(current)
    }

    /// Pauses the active replay session if both client and replay player are present.
    pub fn pause_replay(&mut self) {
        let Some(client) = &mut self.client else {
            return;
        };
        if let Some(player) = &self.replay {
            player.pause(client);
        }
    }

    /// Toggles pause state on the active replay session.
    pub fn toggle_replay_pause(&mut self) {
        let Some(client) = &mut self.client else {
            return;
        };
        if let Some(player) = &self.replay {
            player.toggle_pause(client);
        }
    }

    /// Returns `true` if both client and replay player are active and currently paused.
    pub fn is_paused(&self) -> bool {
        let Some(client) = &self.client else {
            return false;
        };
        self.replay
            .as_ref()
            .is_some_and(|player| player.is_paused(client))
    }

    /// Advances the active replay by one tick using `attach` to wrap event injection on the client.
    pub fn advance_replay_tick<'a, T: ReplayInjectTarget>(
        &'a mut self,
        attach: impl FnOnce(&'a mut GraphwarGameClient) -> T,
    ) {
        let Some(client) = &mut self.client else {
            return;
        };
        if let Some(player) = &mut self.replay {
            player.go_to_next_tick(&mut attach(client));
        }
    }

    /// Seeks the active replay to its first checkpoint.
    pub fn go_to_first_replay_checkpoint<'a, T: ReplayInjectTarget>(
        &'a mut self,
        attach: impl FnOnce(&'a mut GraphwarGameClient) -> T,
    ) {
        let Some(client) = &mut self.client else {
            return;
        };
        if let Some(player) = &mut self.replay {
            player.go_to_first_checkpoint(&mut attach(client));
        }
    }

    /// Seeks the active replay to the next checkpoint.
    pub fn go_to_next_replay_checkpoint<'a, T: ReplayInjectTarget>(
        &'a mut self,
        attach: impl FnOnce(&'a mut GraphwarGameClient) -> T,
    ) {
        let Some(client) = &mut self.client else {
            return;
        };
        if let Some(player) = &mut self.replay {
            player.go_to_next_checkpoint(&mut attach(client));
        }
    }

    /// Seeks the active replay to the previous checkpoint.
    pub fn go_to_previous_replay_checkpoint<'a, T: ReplayInjectTarget>(
        &'a mut self,
        attach: impl FnOnce(&'a mut GraphwarGameClient) -> T,
    ) {
        let Some(client) = &mut self.client else {
            return;
        };
        if let Some(player) = &mut self.replay {
            player.go_to_previous_checkpoint(&mut attach(client));
        }
    }

    /// Installs and starts the LAN IPv6 multicast broadcaster if the slot is currently empty.
    pub fn start_lan_broadcaster(&mut self, port: u16) -> std::io::Result<std::net::SocketAddr> {
        self.install_lan(port, GraphwarLanBroadcasterV6::start)
    }

    pub(crate) fn install_lan(
        &mut self,
        port: u16,
        start: impl FnOnce(&mut GraphwarLanBroadcasterV6) -> std::io::Result<std::net::SocketAddr>,
    ) -> std::io::Result<std::net::SocketAddr> {
        if let Some(lan) = &self.lan_broadcaster {
            return lan.local_addr().ok_or_else(|| {
                std::io::Error::new(
                    std::io::ErrorKind::AlreadyExists,
                    "LAN broadcaster already installed without an open socket",
                )
            });
        }
        let mut lan = GraphwarLanBroadcasterV6::new(port);
        let result = start(&mut lan);
        // Install the broadcaster even on bind failure so `stop_lan_broadcaster` remains required to clear the slot.
        self.lan_broadcaster = Some(lan);
        result
    }

    /// Closes the LAN socket and clears the LAN broadcaster slot.
    pub fn stop_lan_broadcaster(&mut self) {
        if let Some(lan) = &mut self.lan_broadcaster {
            lan.stop();
            self.lan_broadcaster = None;
            #[cfg(not(feature = "player-build"))] self.reset_lan_diagnostics();
        }
    }

    pub fn set_live_lan_room_info(
        &mut self,
        info: crate::graphwar_game_info::GameInfo,
        server_port: u16,
    ) -> bool {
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

    pub fn live_lan_local_addr(&self) -> Option<std::net::SocketAddr> {
        self.lan_broadcaster.as_ref()?.local_addr()
    }

    pub fn live_lan_has_room_info(&self) -> bool {
        self.lan_broadcaster
            .as_ref()
            .is_some_and(GraphwarLanBroadcasterV6::has_room_info)
    }

    #[cfg(not(feature = "player-build"))] pub fn live_lan_packets_received(&self) -> u64 {
        self.lan_diagnostics_counts().0
    }

    #[cfg(not(feature = "player-build"))] pub fn live_lan_broadcasts_sent(&self) -> u64 {
        self.lan_diagnostics_counts().1
    }

    fn process_lan(&mut self, now: Option<std::time::Instant>) -> Option<LanTickSummary> {
        let lan = self.lan_broadcaster.as_mut()?;
        let tick = match now {
            Some(t) => lan.process_at(t),
            None => lan.process(),
        };
        #[cfg(not(feature = "player-build"))] self.record_lan_diagnostics(&tick);
        Some(tick)
    }

    pub fn live_broker_running(&self) -> bool {
        self.broker.is_some()
    }

    /// Starts and installs a `GraphwarServerBrokerHandler` if the broker slot is currently empty.
    pub(crate) fn start_server_broker_handler(
        &mut self,
        endpoint: &BrokerEndpoint,
        timeout: std::time::Duration,
    ) -> bool {
        if self.broker.is_some() {
            return false;
        }
        let mut handler = GraphwarServerBrokerHandler::new();
        let error = self.take_broker_error_slot();
        #[cfg(not(feature = "player-build"))] let fallback = error.clone();
        if let Err(e) = handler.start(endpoint.clone(), timeout, error) {
            #[cfg(not(feature = "player-build"))]
            let _ = fallback.set(format!("Failed to spawn broker thread: {e}"));
            #[cfg(feature = "player-build")] let _ = e;
            // Broker thread failed to spawn; keep slot empty.
            return false;
        }
        self.broker = Some(handler);
        true
    }

    /// Stops the active broker connection and clears the broker slot.
    pub fn stop_server_broker_handler(&mut self) -> bool {
        let Some(handler) = self.broker.as_mut() else {
            return false;
        };
        handler.stop();
        self.broker = None;
        #[cfg(not(feature = "player-build"))] let _ = self.reset_broker_diagnostics();
        true
    }

    /// Starts the global broker handler toward an explicit `SocketAddr` when provided.
    pub fn start_server_broker_handler_live(&mut self, addr: Option<std::net::SocketAddr>) -> bool {
        addr.is_some_and(|addr| self.start_broker_endpoint(&BrokerEndpoint::Direct(addr)))
    }

    pub fn start_server_broker_handler_live_with_timeout(
        &mut self,
        addr: std::net::SocketAddr,
        timeout: std::time::Duration,
    ) -> bool {
        self.start_server_broker_handler(&BrokerEndpoint::Direct(addr), timeout)
    }

    pub(crate) fn start_broker_endpoint(&mut self, endpoint: &BrokerEndpoint) -> bool {
        self.start_server_broker_handler(
            endpoint,
            std::time::Duration::from_secs(BROKER_CONNECT_TIMEOUT_SECS),
        )
    }

    #[cfg(not(feature = "player-build"))] pub fn live_broker_error(&self) -> Option<String> {
        self.broker_diagnostics_error()
    }

    pub fn is_live_broker_connected(&self) -> bool {
        self.broker.as_ref().is_some_and(|h| h.is_live_connected())
    }

    #[cfg(not(feature = "player-build"))] pub fn live_broker_unexpected(&self) -> u64 {
        self.broker_diagnostics_counts().0
    }

    #[cfg(not(feature = "player-build"))] pub fn live_broker_disconnects(&self) -> u64 {
        self.broker_diagnostics_counts().1
    }

    fn process_broker(&mut self) -> Option<BrokerTickSummary> {
        let tick = self.broker.as_mut()?.process();
        #[cfg(not(feature = "player-build"))] self.observe_broker_diagnostics(&tick);
        Some(tick)
    }

    /// Returns a snapshot of discovered LAN rooms, or `None` if the LAN broadcaster is not installed.
    pub fn lan_rooms(
        &self,
    ) -> Option<Vec<(std::net::SocketAddr, crate::graphwar_lan_vbox::RoomSnapshot)>> {
        Some(self.lan_broadcaster.as_ref()?.get_games())
    }

    /// Returns a snapshot of discovered global broker rooms, or `None` if the broker handler is not installed.
    pub fn broker_rooms(
        &self,
    ) -> Option<Vec<(std::net::SocketAddr, crate::graphwar_lan_vbox::RoomSnapshot)>> {
        Some(self.broker.as_ref()?.get_games())
    }

    /// Looks up a discovered LAN room snapshot by `addr`.
    pub fn get_lan_game_info(
        &self,
        addr: &std::net::SocketAddr,
    ) -> Option<crate::graphwar_lan_vbox::RoomSnapshot> {
        self.lan_broadcaster.as_ref()?.get_room_snapshot(addr)
    }

    /// Looks up a discovered broker room snapshot by `addr`.
    pub fn get_broker_game_info(
        &self,
        addr: &std::net::SocketAddr,
    ) -> Option<crate::graphwar_lan_vbox::RoomSnapshot> {
        self.broker.as_ref()?.get_room_snapshot(addr)
    }

    /// Polls installed LAN and broker network handlers for one frame using the current monotonic clock.
    pub fn process_live_network(&mut self) -> BackendNetworkTickSummary {
        BackendNetworkTickSummary {
            lan: self.process_lan(None),
            broker: self.process_broker(),
        }
    }

    /// Polls installed LAN and broker network handlers for one frame at explicit timestamp `now`.
    pub fn process_live_network_at(
        &mut self,
        now: std::time::Instant,
    ) -> BackendNetworkTickSummary {
        BackendNetworkTickSummary {
            lan: self.process_lan(Some(now)),
            broker: self.process_broker(),
        }
    }

    /// Re-attaches every subscription in `self.subscriptions` to `self.client`, returning how many were installed.
    pub fn resubscribe_to_events(&mut self) -> usize {
        let mut installed = 0;
        for (&id, (name, _)) in self.subscriptions.borrow().iter() {
            if Self::subscribe_to_event_with_id(
                Rc::clone(&self.subscriptions),
                self.client.as_mut(),
                name,
                id,
            ) {
                installed += 1;
            }
        }
        installed
    }

    /// Installs a forwarding closure on `client` that looks up `id` in `subscriptions` on each event.
    pub fn subscribe_to_event_with_id(
        subscriptions: Subscriptions,
        client: Option<&mut GraphwarGameClient>,
        name: &str,
        id: u32,
    ) -> bool {
        let Some(client) = client else {
            return false;
        };
        client.subscribe_to_event(
            name,
            Box::new(move |event| {
                if let Some((_, callback)) = subscriptions.borrow_mut().get_mut(&id) {
                    callback(event);
                }
            }),
        );
        true
    }

    /// Initializes an offline client and replay player for `events`, re-subscribes UI listeners, and advances to the first checkpoint.
    pub fn start_client_to_replay<'a, T: ReplayInjectTarget>(
        &'a mut self,
        events: Vec<crate::graphwar_game_recorder::EventInfo>,
        attach: impl FnOnce(&'a mut GraphwarGameClient) -> T,
    ) -> Vec<ReplayStartStep> {
        let mut steps = Vec::with_capacity(7);

        let client = GraphwarGameClient::new(None, Some(self.player_config.clone()));
        self.client_addr = Some(REPLAY_CLIENT_ADDR);
        steps.push(ReplayStartStep::NewClient);

        let replay = crate::graphwar_replay_player::GraphwarReplayPlayer::new(events);
        steps.push(ReplayStartStep::NewReplayPlayer);
        self.client = Some(client);
        steps.push(ReplayStartStep::InstallClient);
        if self.replay.is_some() {
            steps.push(ReplayStartStep::DropOldPlayer);
        }
        self.replay = Some(replay);
        steps.push(ReplayStartStep::InstallPlayer);

        self.resubscribe_to_events();
        steps.push(ReplayStartStep::Resubscribe);

        let mut target = attach(self.client.as_mut().unwrap());
        self.replay
            .as_mut()
            .unwrap()
            .go_to_next_checkpoint(&mut target);
        steps.push(ReplayStartStep::GoToNextCheckpoint);
        steps
    }

    /// Runs one 60 Hz frame across the replay player, game client, LAN broadcaster, and broker handler in fixed order.
    pub fn process(&mut self, host: &mut dyn BackendProcessHost) -> Vec<ProcessStep> {
        self.process_inner(host, None)
    }

    /// Runs one 60 Hz frame at explicit timestamp `now`.
    pub fn process_at(
        &mut self,
        host: &mut dyn BackendProcessHost,
        now: std::time::Instant,
    ) -> Vec<ProcessStep> {
        self.process_inner(host, Some(now))
    }

    fn process_inner(
        &mut self,
        host: &mut dyn BackendProcessHost,
        now: Option<std::time::Instant>,
    ) -> Vec<ProcessStep> {
        let mut steps = Vec::new();
        if let Some(client) = &mut self.client {
            if let Some(player) = &mut self.replay {
                host.process_replay_player(player, client);
                steps.push(ProcessStep::ReplayPlayer);
            }
            host.process_game_client(client);
            steps.push(ProcessStep::GameClient);
        }
        if self.lan_broadcaster.is_some() {
            if let Some(port) = self.refresh_lan_room() {
                host.set_lan_room_info(port);
                steps.push(ProcessStep::LanRoomInfo);
            }
            self.process_lan(now);
            host.process_lan_broadcaster();
            steps.push(ProcessStep::LanBroadcaster);
        }
        if self.process_broker().is_some() {
            host.process_broker();
            steps.push(ProcessStep::Broker);
        }
        steps
    }

    /// Refreshes LAN room broadcast metadata when hosting a local server in `GameState::Setup` with a bound port.
    #[inline(always)]
    fn refresh_lan_room(&mut self) -> Option<u16> {
        use crate::graphwar_game_state_manager::GraphwarGameState as GameState;
        use crate::graphwar_game_state_manager::GraphwarGameStateManager;
        use crate::graphwar_mode_manager::GraphwarModeManager;
        use crate::graphwar_player_manager::GraphwarPlayerManager;
        use crate::graphwar_turn_manager::TurnManager;

        let server = self.server.as_mut()?;
        let modules = self.client.as_ref()?.modules.borrow();
        let state = modules
            .get_module::<GraphwarGameStateManager>()
            .expect("game state");
        let state = state.borrow();
        if state.game_state() != GameState::Setup {
            return None;
        }
        let modes = modules.get_module::<GraphwarModeManager>().expect("modes");
        let turns = modules.get_module::<TurnManager>().expect("turns");
        let players = modules
            .get_module::<GraphwarPlayerManager>()
            .expect("players");
        let name = state.game_name.clone();
        let count = players.borrow().len() as u32;
        let port = server.get_server_port()?;
        let modes = modes.borrow();
        self.lan_broadcaster.as_mut()?.set_room_info(
            name,
            GameState::Setup,
            count,
            port,
            modes.axis_mode,
            modes.function_mode,
            turns.borrow().get_turn_mode(),
            modes.time_mode,
            state.lock,
        );
        Some(port)
    }

    /// Connects an offline-wired client to the embedded local server (`[::1]:port`), re-subscribes listeners, and queues the default room name.
    pub fn connect_local_server(&mut self) -> Vec<LocalClientStartStep> {
        self.start_client_to_local_server(Self::offline_client)
    }

    fn offline_client(
        addr: std::net::SocketAddr,
        config: Rc<RefCell<GraphwarPlayerConfig>>,
    ) -> GraphwarGameClient {
        let mut client = GraphwarGameClient::new(Some(addr), Some(config));
        client.start_game_recorder();
        client
    }

    /// Connects a new client to the local embedded server, installs its game recorder, re-subscribes events, and queues `GameNameRequest`.
    pub(crate) fn start_client_to_local_server(
        &mut self,
        connect: impl FnOnce(
            std::net::SocketAddr,
            Rc<RefCell<GraphwarPlayerConfig>>,
        ) -> GraphwarGameClient,
    ) -> Vec<LocalClientStartStep> {
        let mut steps = Vec::new();
        let Some(port) = self
            .server
            .as_mut()
            .and_then(GraphwarGameServer::get_server_port)
        else {
            return steps;
        };

        let client = connect(
            (std::net::Ipv6Addr::LOCALHOST, port).into(),
            self.player_config.clone(),
        );
        self.client_addr = Some((LOCAL_SERVER_IP, port));
        steps.push(LocalClientStartStep::NewClient);
        steps.push(LocalClientStartStep::AttachRecorder);
        steps.push(LocalClientStartStep::Connect);

        if self.client.is_some() {
            steps.push(LocalClientStartStep::DropOldClient);
        }
        self.client = Some(client);
        steps.push(LocalClientStartStep::InstallClient);

        self.resubscribe_to_events();
        steps.push(LocalClientStartStep::Resubscribe);
        self.room_name = DEFAULT_ROOM_NAME.to_owned();
        self.client
            .as_ref()
            .unwrap()
            .event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::GameNameRequest(ge::GameNameRequestEvent {
                game_name: self.room_name.clone(),
            }));
        steps.push(LocalClientStartStep::QueueGameNameRequest);
        steps
    }

    /// Connects an offline-wired client to a pre-parsed remote `SocketAddr` and re-subscribes listeners.
    pub fn connect_remote_server(
        &mut self,
        addr: &std::net::SocketAddr,
    ) -> Vec<RemoteClientStartStep> {
        self.start_client_to_remote_server(addr, Self::offline_client)
    }

    /// Connects a new client to `addr`, installs its game recorder, replaces any previous client, and re-subscribes events.
    pub(crate) fn start_client_to_remote_server(
        &mut self,
        addr: &std::net::SocketAddr,
        connect: impl FnOnce(
            std::net::SocketAddr,
            Rc<RefCell<GraphwarPlayerConfig>>,
        ) -> GraphwarGameClient,
    ) -> Vec<RemoteClientStartStep> {
        let mut steps = Vec::new();
        let ip_bytes = match addr.ip() {
            std::net::IpAddr::V6(v6) => v6.octets(),
            std::net::IpAddr::V4(v4) => v4.to_ipv6_mapped().octets(),
        };
        let client = connect(*addr, self.player_config.clone());
        self.client_addr = Some((ip_bytes, addr.port()));
        steps.push(RemoteClientStartStep::NewClient);
        steps.push(RemoteClientStartStep::AttachRecorder);
        steps.push(RemoteClientStartStep::Connect);

        if self.client.is_some() {
            steps.push(RemoteClientStartStep::DropOldClient);
        }
        self.client = Some(client);
        steps.push(RemoteClientStartStep::InstallClient);

        self.resubscribe_to_events();
        steps.push(RemoteClientStartStep::Resubscribe);
        steps
    }

    /// Forwards an add-bot request for difficulty `level` to the active client.
    pub fn request_add_bot(&mut self, level: u32) -> bool {
        self.client
            .as_mut()
            .is_some_and(|client| client.request_add_bot(level))
    }

    /// Forwards a team-change request for `player_id` to the active client.
    pub fn request_team_change(&mut self, player_id: u32) -> bool {
        let Some(client) = &mut self.client else {
            return false;
        };
        client.request_change_team(player_id);
        true
    }

    /// Forwards a remove-player request for `player_id` to the active client.
    pub fn request_remove_player(&mut self, player_id: u32) -> bool {
        let Some(client) = &mut self.client else {
            return false;
        };
        client.request_remove_player(player_id);
        true
    }

    /// Forwards an add-soldier request for `player_id` to the active client.
    pub fn request_add_soldier(&mut self, player_id: u32) -> bool {
        let Some(client) = &mut self.client else {
            return false;
        };
        client.request_add_soldier(player_id);
        true
    }

    /// Forwards a remove-soldier request for `player_id` to the active client.
    pub fn request_remove_soldier(&mut self, player_id: u32) -> bool {
        let Some(client) = &mut self.client else {
            return false;
        };
        client.request_remove_soldier(player_id);
        true
    }

    /// Requests cycling the room's axis mode on the active client.
    pub fn request_axis_mode_change(&mut self) -> bool {
        let Some(client) = &mut self.client else {
            return false;
        };
        client.request_axis_mode_change();
        true
    }

    /// Requests cycling the room's function mode on the active client.
    pub fn request_function_mode_change(&mut self) -> bool {
        let Some(client) = &mut self.client else {
            return false;
        };
        client.request_function_mode_change();
        true
    }

    /// Requests cycling the room's turn mode on the active client.
    pub fn request_turn_mode_change(&mut self) -> bool {
        let Some(client) = &mut self.client else {
            return false;
        };
        client.request_turn_mode_change();
        true
    }

    /// Requests cycling the room's time mode on the active client.
    pub fn request_time_mode_change(&mut self) -> bool {
        let Some(client) = &mut self.client else {
            return false;
        };
        client.request_time_mode_change();
        true
    }

    /// Requests toggling the room lock flag on the active client.
    pub fn request_lock_change(&mut self) -> bool {
        let Some(client) = &mut self.client else {
            return false;
        };
        client.request_lock_change();
        true
    }

    /// Stores `name` as `self.room_name` and forwards a rename request if a client is active.
    pub fn set_game_name(&mut self, name: String) -> bool {
        self.room_name = name;
        let Some(client) = &mut self.client else {
            return false;
        };
        client.request_game_name_change(&self.room_name);
        true
    }

    /// Updates `self.function_text` and notifies the active client of the draft function text.
    pub fn function_text_update(&mut self, text: &str) -> bool {
        self.function_text = text.to_owned();
        let Some(client) = self.client.as_mut() else {
            return false;
        };
        client.update_function(text);
        true
    }

    /// Handles `"start_game"` and `"fire"` commands from buttons or keyboard submission.
    pub fn button_pressed(&mut self, command: &str) -> BackendButtonAction {
        match Self::classify_button(command) {
            CommandAction::Queue(_) => {
                let Some(client) = &mut self.client else {
                    return BackendButtonAction::Ignored;
                };
                client.request_start_game();
                BackendButtonAction::GameStartRequest
            }
            CommandAction::FireRequest => {
                let text = self.function_text.clone();
                let Some(client) = &mut self.client else {
                    return BackendButtonAction::Ignored;
                };
                client.fire_function(&text);
                BackendButtonAction::FireFunction(text)
            }
            CommandAction::Ignored => BackendButtonAction::Ignored,
        }
    }

    /// Returns `true` if a game client is currently installed.
    pub fn has_client(&self) -> bool {
        self.client.is_some()
    }

    /// Returns `true` if both a game client and a replay player are currently installed.
    pub fn is_replay_active(&self) -> bool {
        self.client.is_some() && self.replay.is_some()
    }
}

/// Host callbacks invoked by [`GraphwarBackend::process`] for per-frame subsystem stepping.
pub trait BackendProcessHost {
    fn process_replay_player(
        &mut self,
        _player: &mut crate::graphwar_replay_player::GraphwarReplayPlayer,
        _client: &mut GraphwarGameClient,
    );
    fn process_game_client(&mut self, _client: &mut GraphwarGameClient);
    fn set_lan_room_info(&mut self, _port: u16) {}
    fn process_lan_broadcaster(&mut self) {}
    fn process_broker(&mut self) {}
}

/// No-op client/replay [`BackendProcessHost`] used when polling only live LAN and broker networking.
#[derive(Debug, Clone, Default)]
pub struct LiveNetworkBackendHost;

impl BackendProcessHost for LiveNetworkBackendHost {
    fn process_replay_player(
        &mut self,
        _player: &mut crate::graphwar_replay_player::GraphwarReplayPlayer,
        _client: &mut GraphwarGameClient,
    ) {
    }
    fn process_game_client(&mut self, _client: &mut GraphwarGameClient) {}
}

/// [`BackendProcessHost`] implementation that records the sequence of executed [`ProcessStep`]s.
#[derive(Debug, Clone, Default)]
pub struct RecordingBackendHost {
    pub calls: Vec<ProcessStep>,
    pub last_lan_port: Option<u16>,
}

impl BackendProcessHost for RecordingBackendHost {
    fn process_replay_player(
        &mut self,
        _player: &mut crate::graphwar_replay_player::GraphwarReplayPlayer,
        _client: &mut GraphwarGameClient,
    ) {
        self.calls.push(ProcessStep::ReplayPlayer);
    }

    fn process_game_client(&mut self, _client: &mut GraphwarGameClient) {
        self.calls.push(ProcessStep::GameClient);
    }

    fn set_lan_room_info(&mut self, port: u16) {
        self.last_lan_port = Some(port);
        self.calls.push(ProcessStep::LanRoomInfo);
    }

    fn process_lan_broadcaster(&mut self) {
        self.calls.push(ProcessStep::LanBroadcaster);
    }

    fn process_broker(&mut self) {
        self.calls.push(ProcessStep::Broker);
    }
}

/// Ordered steps executed by [`GraphwarBackend::start_client_to_local_server`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LocalClientStartStep {
    NewClient,
    AttachRecorder,
    Connect,
    DropOldClient,
    InstallClient,
    Resubscribe,
    QueueGameNameRequest,
}

/// Ordered steps executed by [`GraphwarBackend::start_client_to_remote_server`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RemoteClientStartStep {
    NewClient,
    AttachRecorder,
    Connect,
    DropOldClient,
    InstallClient,
    Resubscribe,
}

/// Action dispatched by [`GraphwarBackend::button_pressed`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BackendButtonAction {
    Ignored,
    GameStartRequest,
    FireFunction(String),
}

#[cfg(not(feature = "player-build"))]
#[derive(Default)]
struct BackendDiagnostics {
    lan: LanDiagnostics,
    broker: BrokerDiagnostics,
}

#[cfg(not(feature = "player-build"))]
fn backend_diagnostics_table() -> &'static std::sync::Mutex<HashMap<usize, BackendDiagnostics>> {
    static TABLE: std::sync::OnceLock<std::sync::Mutex<HashMap<usize, BackendDiagnostics>>> =
        std::sync::OnceLock::new();
    TABLE.get_or_init(|| std::sync::Mutex::new(HashMap::new()))
}

#[cfg(not(feature = "player-build"))]
impl Drop for GraphwarBackend {
    fn drop(&mut self) {
        let key = self.diagnostics_key();
        if let Ok(mut table) = backend_diagnostics_table().lock() {
            table.remove(&key);
        }
    }
}

#[cfg(not(feature = "player-build"))]
impl GraphwarBackend {
    fn take_broker_error_slot(&self) -> std::sync::Arc<std::sync::OnceLock<String>> {
        self.reset_broker_diagnostics()
    }

    fn diagnostics_key(&self) -> usize {
        Rc::as_ptr(&self.subscriptions) as usize
    }

    fn reset_lan_diagnostics(&self) {
        let key = self.diagnostics_key();
        if let Ok(mut table) = backend_diagnostics_table().lock() {
            if let Some(entry) = table.get_mut(&key) {
                entry.lan = LanDiagnostics::default();
            }
        }
    }

    fn lan_diagnostics_counts(&self) -> (u64, u64) {
        let key = self.diagnostics_key();
        backend_diagnostics_table()
            .lock()
            .ok()
            .and_then(|table| table.get(&key).map(|e| (e.lan.received, e.lan.sent)))
            .unwrap_or((0, 0))
    }

    fn record_lan_diagnostics(&self, tick: &LanTickSummary) {
        let key = self.diagnostics_key();
        if let Ok(mut table) = backend_diagnostics_table().lock() {
            table.entry(key).or_default().lan.record(tick);
        }
    }

    fn reset_broker_diagnostics(&self) -> std::sync::Arc<std::sync::OnceLock<String>> {
        let key = self.diagnostics_key();
        if let Ok(mut table) = backend_diagnostics_table().lock() {
            let entry = table.entry(key).or_default();
            entry.broker = BrokerDiagnostics::default();
            return entry.broker.error.clone();
        }
        std::sync::Arc::new(std::sync::OnceLock::new())
    }

    fn broker_diagnostics_error(&self) -> Option<String> {
        let key = self.diagnostics_key();
        backend_diagnostics_table()
            .lock()
            .ok()
            .and_then(|table| table.get(&key).and_then(|e| e.broker.error.get().cloned()))
    }

    fn broker_diagnostics_counts(&self) -> (u64, u64) {
        let key = self.diagnostics_key();
        backend_diagnostics_table()
            .lock()
            .ok()
            .and_then(|table| table.get(&key).map(|e| (e.broker.unexpected, e.broker.disconnects)))
            .unwrap_or((0, 0))
    }

    fn observe_broker_diagnostics(&self, tick: &BrokerTickSummary) {
        let key = self.diagnostics_key();
        if let Ok(mut table) = backend_diagnostics_table().lock() {
            table.entry(key).or_default().broker.observe(tick);
        }
    }
}

#[cfg(feature = "player-build")]
impl GraphwarBackend {
    fn take_broker_error_slot(&self) -> std::sync::Arc<std::sync::OnceLock<String>> {
        std::sync::Arc::new(std::sync::OnceLock::new())
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_backend__lifecycle_tests.rs"]
mod lifecycle_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_backend__replay_session_tests.rs"]
mod replay_session_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_backend__denom_t106_tests.rs"]
mod denom_t106_tests;

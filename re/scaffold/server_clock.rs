//! Clock, deterministic input and statistics for explicit server tests.

use super::rng::ChaCha12;
use super::server_scope::ServerScope;
use crate::graphwar_game_info::GameInfo;
use crate::graphwar_game_server::{
    run_server, GameServerData, GraphwarGameServer, ServerThreadChannels, ROOM_INFO_UPDATE_EVENTS,
    SERVER_DEFAULT_BIND_ADDR, SERVER_STOP_LOG_MSG,
};
use crate::graphwar_game_state_manager::GraphwarGameStateManager;
use crate::graphwar_server_connection_handler::ServerListener;
use crate::graphwar_tick_handler::{GraphwarTickHandler, NANOS_PER_TICK};
use std::cell::RefCell;
use std::net::{SocketAddr, TcpListener};
use std::rc::Rc;
use std::time::Duration;

/// Overrides for explicit tests and reproducible captures.
#[derive(Debug, Clone)]
pub struct ServerThreadConfig {
    /// Default bind address when `requested_port` is `None`.
    pub bind_addr: String,
    /// Initial room name stored on `GraphwarGameStateManager`.
    pub room_name: String,
    /// Optional deterministic RNG seed (`None` uses thread-local randomness).
    pub seed: Option<[u8; 32]>,
    /// Whether to drive ticks via a fast non-sleeping virtual test clock.
    pub virtual_clock: bool,
    /// Optional tick limit after which the server loop exits automatically.
    pub max_ticks: Option<u32>,
    /// Optional upper bound in milliseconds for each idle sleep call (`0` = uncapped).
    pub max_sleep_ms: u64,
}

impl Default for ServerThreadConfig {
    fn default() -> Self {
        Self {
            bind_addr: SERVER_DEFAULT_BIND_ADDR.to_string(),
            room_name: "Graphwar Game".to_string(),
            seed: None,
            virtual_clock: false,
            max_ticks: None,
            max_sleep_ms: 0,
        }
    }
}

/// Statistics from an explicitly observed worker.
#[derive(Default, Debug, Clone)]
pub struct ServerThreadSummary {
    pub bound_port: Option<u16>,
    pub bound_addr: Option<SocketAddr>,
    pub assembled_managers: usize,
    pub room_info_subscriptions: usize,
    pub ticks_executed: u32,
    pub periodic_checks: u32,
    pub commands_handled: Vec<String>,
    pub last_level: Option<String>,
    pub removed_players_on_shutdown: usize,
    pub accepted_connections: u32,
    pub stop_log: String,
    pub final_room_info: GameInfo,
}

impl GraphwarGameServer {
    pub fn start_with_config(&mut self, config: ServerThreadConfig) {
        self.start_on(move |channels| {
            run_configured(config, channels);
        });
    }
}

impl crate::graphwar_backend::GraphwarBackend {
    pub fn start_server_with_config(&mut self, port: Option<u16>, config: ServerThreadConfig) {
        let mut server = GraphwarGameServer::new(port, false);
        server.start_with_config(config);
        self.server = Some(server);
    }
}

pub trait ServerClock {
    fn before_poll(&mut self, _data: &mut GameServerData) {}
    fn before_wait(&mut self, _clock: &mut GraphwarTickHandler) {}
    fn sleep(&mut self, duration: Duration);
    fn after_poll(
        &mut self,
        _data: &GameServerData,
        _commands: &[String],
        _ticks: u32,
        _periodic: u32,
    ) {
    }
}

pub(crate) struct ThreadClock {
    pub virtual_clock: bool,
    pub sleep_limit: Option<Duration>,
    pub wait_for_commands: bool,
}

impl ServerClock for ThreadClock {
    fn before_poll(&mut self, data: &mut GameServerData) {
        if self.virtual_clock {
            let tick = data
                .modules
                .borrow()
                .get_module::<GraphwarTickHandler>()
                .unwrap();
            let mut tick = tick.borrow_mut();
            // Alternate a due poll and an idle poll. Counter resets never rewind
            // the monotonic clock. Advance past the exact deadline by one ns.
            let ahead = if self.wait_for_commands {
                0
            } else {
                NANOS_PER_TICK
            };
            let instant = tick.elapsed + Duration::from_nanos(u64::from(ahead) + 1);
            tick.set_elapsed_time(instant);
            self.wait_for_commands = !self.wait_for_commands;
        }
    }

    fn sleep(&mut self, duration: Duration) {
        if !self.virtual_clock {
            std::thread::sleep(self.sleep_limit.map_or(duration, |cap| duration.min(cap)));
        }
    }
}

pub(crate) struct WorkerProbe<'a> {
    pub(crate) config: ServerThreadConfig,
    pub(crate) clock: &'a mut dyn ServerClock,
    summary: ServerThreadSummary,
    scope: Option<ServerScope>,
    removed_before_shutdown: usize,
}

impl<'a> WorkerProbe<'a> {
    pub(crate) fn start(&mut self, data: &GameServerData, local: SocketAddr) {
        self.summary.bound_port = Some(local.port());
        self.summary.bound_addr = Some(local);
        self.summary.assembled_managers = data.modules.borrow().len();
        self.summary.room_info_subscriptions = ROOM_INFO_UPDATE_EVENTS.len();
        self.summary.stop_log = SERVER_STOP_LOG_MSG.to_owned();

        let state = data
            .modules
            .borrow()
            .get_module::<GraphwarGameStateManager>()
            .unwrap();
        state.borrow_mut().game_name = std::mem::take(&mut self.config.room_name);
        let rng = self
            .config
            .seed
            .as_ref()
            .map_or(ChaCha12::Thread, ChaCha12::from_seed);
        self.scope = Some(ServerScope::new(
            &data.event_queue,
            Rc::new(RefCell::new(rng)),
        ));
    }

    pub(crate) fn enter(&self) -> impl Drop {
        self.scope.as_ref().unwrap().enter()
    }

    pub(crate) fn shutdown(&mut self, data: &GameServerData) -> impl Drop {
        let state = data
            .modules
            .borrow()
            .get_module::<GraphwarGameStateManager>()
            .unwrap();
        self.removed_before_shutdown = state.borrow().removed_entities.len();
        self.enter()
    }

    pub(crate) fn after_removal(&mut self, state: &RefCell<GraphwarGameStateManager>) {
        self.summary.removed_players_on_shutdown =
            state.borrow().removed_entities.len() - self.removed_before_shutdown;
    }

    pub(crate) fn prepare_wait<'p>(
        mut probe: Option<&'p mut Self>,
        tick: &RefCell<GraphwarTickHandler>,
    ) -> impl FnOnce(Duration) + 'p + use<'a, 'p> {
        if let Some(p) = probe.as_mut() {
            p.clock.before_wait(&mut tick.borrow_mut());
        }
        move |duration| match probe {
            Some(p) => p.clock.sleep(duration),
            None => std::thread::sleep(duration),
        }
    }

    pub(crate) fn command(&mut self, command: String, started: bool) {
        if started {
            self.summary.last_level = Some(command.clone());
        }
        self.summary.commands_handled.push(command);
    }

    pub(crate) fn tick(&mut self, periodic: bool) {
        let s = &mut self.summary;
        s.ticks_executed = s.ticks_executed.wrapping_add(1);
        s.periodic_checks = s.periodic_checks.wrapping_add(u32::from(periodic));
    }

    pub(crate) fn after_poll(&mut self, data: &mut GameServerData) {
        let s = &self.summary;
        self.clock.after_poll(
            data,
            &s.commands_handled,
            s.ticks_executed,
            s.periodic_checks,
        );
        if self.config.max_ticks.is_some_and(|n| s.ticks_executed >= n) {
            data.running = false;
        }
    }
}

/// Exercise the real startup and worker loop with both OS boundaries scripted.
pub fn game_server_thread_with_clock<L: ServerListener>(
    config: ServerThreadConfig,
    channels: ServerThreadChannels,
    bind: impl FnOnce(&str) -> std::io::Result<L>,
    clock: &mut dyn ServerClock,
) -> ServerThreadSummary {
    let room = channels.room_info.clone();
    let mut probe = WorkerProbe {
        config,
        clock,
        summary: ServerThreadSummary::default(),
        scope: None,
        removed_before_shutdown: 0,
    };
    run_server(channels, bind, Some(&mut probe));
    if let Some(scope) = &probe.scope {
        probe.summary.accepted_connections = scope.accepted();
    }
    probe.summary.final_room_info = room.lock().map(|info| info.clone()).unwrap_or_default();
    probe.summary
}

/// Drive the same listener and command loop with a test clock.
pub fn game_server_thread_on<L: ServerListener>(
    config: ServerThreadConfig,
    channels: ServerThreadChannels,
    listener: L,
    clock: &mut impl ServerClock,
) -> ServerThreadSummary {
    game_server_thread_with_clock(config, channels, |_| Ok(listener), clock)
}

/// Override the bind call and record the results of the server run.
pub fn game_server_thread_with<L: ServerListener>(
    config: ServerThreadConfig,
    channels: ServerThreadChannels,
    bind: impl FnOnce(&str) -> std::io::Result<L>,
) -> ServerThreadSummary {
    let mut clock = ThreadClock {
        virtual_clock: config.virtual_clock,
        wait_for_commands: false,
        sleep_limit: (config.max_sleep_ms != 0).then(|| Duration::from_millis(config.max_sleep_ms)),
    };
    game_server_thread_with_clock(config, channels, bind, &mut clock)
}

/// Test entry point with a real TCP listener.
pub fn run_configured(
    config: ServerThreadConfig,
    channels: ServerThreadChannels,
) -> ServerThreadSummary {
    game_server_thread_with(config, channels, |addr| TcpListener::bind(addr))
}

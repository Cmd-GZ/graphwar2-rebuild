//! Local server, control channel and room advertisements.

#[cfg(not(feature = "player-build"))]
use crate::_scaffold::server_clock::WorkerProbe;
use crate::graphwar_ban_list::GraphwarBanList;
use crate::graphwar_color_manager::GraphwarColorManager;
use crate::graphwar_effect_manager::GraphwarEffectManager;
use crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_function_manager::GraphwarFunctionManager;
use crate::graphwar_game_info::GameInfo;
use crate::graphwar_game_state_manager::{GraphwarGameState as GameState, GraphwarGameStateManager};
use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
use crate::graphwar_level_manager::GraphwarLevelManager;
use crate::graphwar_life_manager::LifeState;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_name_manager::GraphwarNameManager;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_rank_manager::GraphwarRankManager;
use crate::graphwar_server_connection_handler::{GraphwarServerConnectionHandler, ServerListener};
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::GraphwarTeamManager;
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::graphwar_turn_manager::{GraphwarTurnManager, TurnMode};

use chrono::Utc;
use std::cell::RefCell;
use std::net::{SocketAddr, TcpListener};
use std::rc::Rc;
use std::sync::{mpsc, Arc, Mutex};

/// Report an unexpected exit while the host waits for a port.
pub const SERVER_THREAD_DIED: &str = "Server thread died before reporting port.";

// Take the timestamp before constructing the owned message.
macro_rules! room_log {
    ($message:expr) => {
        println!(concat!("[{}] src/graphwar_game_server.rs:", line!(), " - {}"), Utc::now(), $message)
    };
}

/// Host handle owning the embedded game server thread, control channels, port handoff, and shared `GameInfo`.
#[repr(C)]
pub struct GraphwarGameServer {
    pub to_server: Option<mpsc::Sender<RxTxData>>,
    pub from_server: Option<mpsc::Receiver<RxTxData>>,
    pub port_rx: Option<mpsc::Receiver<Result<u16, String>>>,
    /// Last room name passed to [`Self::set_name`].
    pub name: String,
    pub room_info: Arc<Mutex<GameInfo>>,
    pub room_info_updated: Arc<Mutex<bool>>,
    pub thread: Option<std::thread::JoinHandle<()>>,
    pub requested_port: Option<u16>,
    pub cached_port: Option<u16>,
    pub check_single_connection: bool,
}

impl GraphwarGameServer {
    /// Keep the initial room snapshot disconnected until the first update.
    pub fn new(requested_port: Option<u16>, check_single_connection: bool) -> Self {
        let info = GameInfo {
            room_name: String::new(),
            game_state: GameState::Disconnected,
            current_player_count: 0,
            address: (std::net::Ipv6Addr::UNSPECIFIED, 0).into(),
            axis_mode: AxisMode::EveryUnit,
            function_mode: FunctionMode::NormalFunction,
            turn_mode: TurnMode::SequentialTurns,
            time_mode: TimeMode::Timer1m,
            locked: false,
        };
        Self {
            to_server: None,
            from_server: None,
            port_rx: None,
            name: String::new(),
            room_info: Arc::new(Mutex::new(info)),
            room_info_updated: Arc::new(Mutex::new(false)),
            thread: None,
            requested_port,
            cached_port: None,
            check_single_connection,
        }
    }

    /// Include an explicitly requested port in the thread name.
    pub fn thread_name(port: Option<u16>) -> String {
        match port {
            Some(n) => format!("room-{n}"),
            None => AUTO_THREAD_NAME.to_owned(),
        }
    }

    /// Spawn the embedded [`game_server_thread`] and install its control and port channels.
    pub fn start(&mut self) {
        self.start_on(|channels| {
            game_server_thread(channels);
        });
    }

    /// Spawn the server thread with a custom worker body while sharing channel and thread setup.
    #[doc(hidden)]
    #[inline(always)]
    pub fn start_on(&mut self, run: impl FnOnce(ServerThreadChannels) + Send + 'static) {
        let (to_server, inbound) = mpsc::channel();
        let (outbound, from_server) = mpsc::channel();
        let (port_tx, port_rx) = mpsc::channel();
        self.to_server = Some(to_server);
        self.from_server = Some(from_server);
        self.port_rx = Some(port_rx);
        self.cached_port = None;
        let channels = ServerThreadChannels {
            port_tx,
            inbound,
            outbound,
            room_info: self.room_info.clone(),
            room_state: self.room_info_updated.clone(),
            requested_port: self.requested_port,
            check_single_connection: self.check_single_connection,
        };
        let handle = std::thread::Builder::new()
            .name(Self::thread_name(self.requested_port))
            .spawn(move || run(channels))
            .expect(SPAWN_FAILED_MSG);
        self.thread = Some(handle);
    }

    pub fn set_name(&mut self, name: &str) {
        self.name = name.to_owned();
        if let Some(tx) = &self.to_server {
            let _ = tx.send({
                let mut command = SERVER_NAME_PREFIX.to_owned();
                command.push_str(name);
                RxTxData(command)
            });
        }
    }

    pub fn reset_modes(&self) {
        if let Some(tx) = &self.to_server {
            let _ = tx.send(SERVER_RESET_MODES_CMD.into());
        }
    }

    /// Forward a campaign level key (such as `"level_0"`) over the server control channel.
    pub fn setup_level(&self, name: &str) {
        if let Some(tx) = &self.to_server {
            let _ = tx.send(name.into());
        }
    }

    /// Send `"stop"` and join the server thread if active, logging join failures without panicking.
    pub fn stop(&mut self) {
        let Some(thread) = self.thread.take() else { return };
        if let Some(tx) = &self.to_server {
            let _ = tx.send(SERVER_STOP_CMD.into());
            if let Err(_payload) = thread.join() {
                room_log!(SERVER_JOIN_FAILED_MSG.to_owned());
            }
        }
    }

    /// Return the bound server port, blocking once on `port_rx` if not yet cached.
    pub fn get_server_port(&mut self) -> Option<u16> {
        if self.cached_port.is_none() {
            let rx = self.port_rx.take()?;
            match rx.recv() {
                Ok(Ok(port)) => self.cached_port = Some(port),
                Ok(Err(err)) => room_log!(format!("Server failed to bind: {err}")),
                Err(_) => room_log!(SERVER_THREAD_DIED.to_owned()),
            }
        }
        self.cached_port
    }

    /// Check whether `room_info` has been updated since the last consumed read.
    pub fn is_game_info_updated(&self) -> bool {
        *self.room_info_updated.lock().unwrap()
    }

    /// Clone the current [`GameInfo`] snapshot, clearing the update flag unless `keep_updated` is true.
    pub fn get_game_info(&self, keep_updated: bool) -> GameInfo {
        let mut room_info_updated = self.room_info_updated.lock().unwrap();
        if !keep_updated {
            *room_info_updated = false;
        }
        self.room_info.lock().unwrap().clone()
    }
}

/// Report the room port through the dedicated channel before the first poll.
pub fn game_server_thread(channels: ServerThreadChannels) {
    #[cfg(feature = "player-build")] run_server(channels);
    #[cfg(not(feature = "player-build"))] run_server(channels, |addr| TcpListener::bind(addr), None);
}
impl GameServerData {
    #[cfg_attr(feature = "player-build", inline(always))]
    pub fn assemble<#[cfg(not(feature = "player-build"))] L: ServerListener>(
        &mut self,
        #[cfg(feature = "player-build")] bind: Option<u16>,
        #[cfg(not(feature = "player-build"))] bind: impl FnOnce() -> std::io::Result<L>,
        check_single_connection: bool,
    ) -> Result<BoundAddress, String> {
        let (modules, queue, handler) = (&self.modules, &self.event_queue, &mut self.event_handler);
        let listen = |handler| {
            let server = GraphwarServerConnectionHandler::<L>::new(
                handler, queue.clone(), Rc::downgrade(modules), bind, check_single_connection,
            ).map_err(|error| error.to_string())?;
            #[cfg(feature = "player-build")] let server = (server, ());
            Ok::<_, String>(server)
        };
        let local_addr;
        modules.borrow_mut().add_module(GraphwarTickHandler::new(handler, queue.clone()));
        modules.borrow_mut().add_module(GraphwarBanList::new());
        modules.borrow_mut().add_module({ let (server, addr) = listen(handler)?; local_addr = addr; server });
        modules.borrow_mut().add_module(GraphwarPlayerManager::new(handler, queue.clone(), Rc::downgrade(modules)));
        modules.borrow_mut().add_module(SoldierTable::new(handler, queue.clone(), Rc::downgrade(modules)));
        modules.borrow_mut().add_module(GraphwarPlanePosManager::new(handler, queue.clone()));
        modules.borrow_mut().add_module(GraphwarGameStateManager::new(handler, queue.clone(), Rc::downgrade(modules), true));
        modules.borrow_mut().add_module(GraphwarFunctionManager::new(queue.clone(), Rc::downgrade(modules)));
        modules.borrow_mut().add_module(GraphwarTargetManager::new(handler, queue.clone(), Rc::downgrade(modules)));
        modules.borrow_mut().add_module(GraphwarTeamManager::new(handler, queue.clone(), Rc::downgrade(modules)));
        modules.borrow_mut().add_module(LifeState::new(handler, queue.clone()));
        modules.borrow_mut().add_module(GraphwarObstacleManager::new(handler, queue.clone(), Rc::downgrade(modules)));
        modules.borrow_mut().add_module(GraphwarTurnManager::new(handler, queue.clone(), Rc::downgrade(modules)));
        modules.borrow_mut().add_module(GraphwarEffectManager::new(handler, queue.clone(), Rc::downgrade(modules)));
        modules.borrow_mut().add_module(GraphwarModeManager::new(handler, queue.clone(), Rc::downgrade(modules)));
        modules.borrow_mut().add_module(GraphwarGraphicsManager::new(handler, queue.clone(), Rc::downgrade(modules)));
        modules.borrow_mut().add_module(GraphwarEntityEffectManager::new(handler, queue.clone(), Rc::downgrade(modules)));
        modules.borrow_mut().add_module(GraphwarNameManager::new(handler, queue.clone(), Rc::downgrade(modules)));
        modules.borrow_mut().add_module(GraphwarColorManager::new(handler, queue.clone(), Rc::downgrade(modules)));
        modules.borrow_mut().add_module(GraphwarRankManager::new(handler, queue.clone(), Rc::downgrade(modules)));
        #[cfg(feature = "player-build")] self.subscribe_to_room_info_updates();
        #[cfg(not(feature = "player-build"))] self.subscribe_to_room_info_updates::<L>();
        Ok(local_addr)
    }

    pub fn new(state: Arc<Mutex<bool>>, room_info: Arc<Mutex<GameInfo>>) -> Self {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let event_handler = GraphwarEventHandler::new(Rc::clone(&queue));
        Self {
            event_queue: queue,
            event_handler,
            modules: Rc::new(RefCell::new(GraphwarModuleContainer::new())),
            default_name: String::new(),
            room_info,
            state,
            running: true,
        }
    }

    fn subscribe_to_room_info_updates<#[cfg(not(feature = "player-build"))] L: ServerListener>(&mut self) {
        let modules = self.modules.clone();
        let (room_info, room_info_updated) = (self.room_info.clone(), self.state.clone());
        let (room_info_updated, room_info) = (room_info_updated.clone(), room_info.clone());
        let modules = modules.clone();
        let update = Box::new(move |_: &GraphwarEvent| {
            let game_state_manager = modules.borrow().get_module::<GraphwarGameStateManager>().unwrap();
            let game_state = game_state_manager.borrow().state;
            let room_name = game_state_manager.borrow().game_name.to_string();
            let locked = game_state_manager.borrow().lock;

            let player_manager = modules.borrow().get_module::<GraphwarPlayerManager>().unwrap();
            let current_player_count = player_manager.borrow().len() as u32;

            let server_connection_handler = modules.borrow().get_module::<GraphwarServerConnectionHandler<L>>().unwrap();
            let server_port = server_connection_handler.borrow().local_port;

            let mode_manager = modules.borrow().get_module::<GraphwarModeManager>().unwrap();
            let axis_mode = mode_manager.borrow().axis_mode;
            let function_mode = mode_manager.borrow().function_mode;
            let time_mode = mode_manager.borrow().time_mode;

            let turn_manager = modules.borrow().get_module::<GraphwarTurnManager>().unwrap();
            let turn_mode = turn_manager.borrow().get_turn_mode();

            let mut room_info_updated = room_info_updated.lock().unwrap();
            *room_info_updated = true;

            let mut room_info = room_info.lock().unwrap();
            room_info.room_name = room_name;
            room_info.game_state = game_state;
            room_info.current_player_count = current_player_count;
            room_info.address = SocketAddr::new("::1".parse().unwrap(), server_port);
            room_info.axis_mode = axis_mode;
            room_info.function_mode = function_mode;
            room_info.turn_mode = turn_mode;
            room_info.time_mode = time_mode;
            room_info.locked = locked;
        });

        for name in ROOM_INFO_UPDATE_EVENTS {
            self.event_handler.subscribe_to_event(name, update.clone());
        }
    }

    /// Run until stopped. A tick takes priority over polling the control channel.
    ///
    /// Both channel halves are released before the room and the port sender.
    #[inline(always)]
    fn run<L: ServerListener>(
        &mut self,
        inbound: mpsc::Receiver<RxTxData>,
        _outbound: mpsc::Sender<RxTxData>,
        #[cfg(not(feature = "player-build"))] mut probe: Option<&mut WorkerProbe<'_>>,
    ) {
        #[cfg(feature = "player-build")]
        use std::thread::sleep;
        while self.running {
            #[cfg(not(feature = "player-build"))]
            if let Some(p) = probe.as_mut() {
                p.clock.before_poll(self);
            }
            let tick_handler = self.modules.borrow().get_module::<GraphwarTickHandler>().unwrap();

            if tick_handler.borrow_mut().should_tick() {
                tick_handler.borrow_mut().tick();
                self.dispatch_tick::<L>(#[cfg(not(feature = "player-build"))] probe.as_deref_mut());
            } else {
                #[cfg(feature = "player-build")] self.process_commands(&inbound);
                #[cfg(not(feature = "player-build"))] self.process_commands::<L>(&inbound, probe.as_deref_mut());
                #[cfg(not(feature = "player-build"))]
                let sleep = WorkerProbe::prepare_wait(probe.as_deref_mut(), &tick_handler);
                if let Some(t) = tick_handler.borrow_mut().get_time_to_tick() { sleep(t); }
            }
            #[cfg(not(feature = "player-build"))]
            if let Some(p) = probe.as_mut() { p.after_poll(self); }
        }

        room_log!(SERVER_STOP_LOG_MSG.to_owned());
        #[cfg(not(feature = "player-build"))]
        let _active = probe.as_mut().map(|p| p.shutdown(self));
        let game_state_manager = self.modules.borrow().get_module::<GraphwarGameStateManager>().unwrap();
        game_state_manager.borrow_mut().remove_all_players();
        #[cfg(not(feature = "player-build"))]
        if let Some(p) = probe { p.after_removal(&game_state_manager); }
        self.event_handler.process_events();
    }

    #[inline(always)]
    fn dispatch_tick<L: ServerListener>(&mut self, #[cfg(not(feature = "player-build"))] probe: Option<&mut WorkerProbe<'_>>) {
        #[cfg(not(feature = "player-build"))]
        let _active = probe.as_ref().map(|p| p.enter());
        self.event_handler.process_events();
        let tick_handler = self.modules.borrow().get_module::<GraphwarTickHandler>().unwrap();
        let current_tick = tick_handler.borrow().current_tick();
        let periodic = current_tick % SERVER_PERIODIC_TICK_MODULO == 0;
        #[cfg(not(feature = "player-build"))]
        if let Some(p) = probe { p.tick(periodic); }
        if !periodic { return; }

        let player_manager = self.modules.borrow().get_module::<GraphwarPlayerManager>().unwrap();
        let player_count = player_manager.borrow().get_num_players();
        if player_count == 0 {
            return;
        }

        // Check both borrows even though the periodic poll publishes nothing.
        // Keep the handles alive until both checks have finished.
        let server_connection_handler = self.modules.borrow().get_module::<GraphwarServerConnectionHandler<L>>().unwrap();
        let connections = server_connection_handler.borrow();
        drop(connections);
        let game_state_manager = self.modules.borrow().get_module::<GraphwarGameStateManager>().unwrap();
        let _state_ref = game_state_manager.borrow();
    }

    fn process_commands<#[cfg(not(feature = "player-build"))] L: ServerListener>(&mut self, inbound: &mpsc::Receiver<RxTxData>,
        #[cfg(not(feature = "player-build"))] mut probe: Option<&mut WorkerProbe<'_>>,
    ) {
        loop {
            match inbound.try_recv() {
                Ok(RxTxData(command)) => {
                    #[cfg(not(feature = "player-build"))]
                    let _active = probe.as_ref().map(|p| p.enter());
                    let mut _started = Default::default();
                    match command.as_str() {
                        SERVER_STOP_CMD => self.running = false, // Drain commands after stop too.
                        s if s.starts_with(SERVER_LEVEL_PREFIX) => {
                            let server_connection_handler = self.modules.borrow().get_module::<GraphwarServerConnectionHandler<L>>().unwrap();
                            let client_id = server_connection_handler.borrow().get_client_id();
                            if let Some(id) = client_id {
                                _started = GraphwarLevelManager::setup_level(&command, id, &self.modules, &self.event_queue, &mut self.event_handler);
                            }
                        }
                        s if s.starts_with(SERVER_NAME_PREFIX) => {
                            let name = s.strip_prefix(SERVER_NAME_PREFIX).unwrap();
                            self.default_name = name.to_owned();
                            let state_manager = self.modules.borrow().get_module::<GraphwarGameStateManager>().unwrap();
                            state_manager.borrow_mut().set_name(name.to_owned());
                        }
                        SERVER_RESET_MODES_CMD => {
                            let mode_manager = self.modules.borrow().get_module::<GraphwarModeManager>().unwrap();
                            let turn_manager = self.modules.borrow().get_module::<GraphwarTurnManager>().unwrap();
                            let tick_handler = self.modules.borrow().get_module::<GraphwarTickHandler>().unwrap();
                            mode_manager.borrow_mut().set_time_mode(TimeMode::Timer1m);
                            mode_manager.borrow_mut().set_axis_mode(AxisMode::EveryUnit);
                            mode_manager.borrow_mut().set_function_mode(FunctionMode::NormalFunction);
                            turn_manager.borrow_mut().set_turn_mode(TurnMode::SequentialTurns);
                            tick_handler.borrow_mut().set_tick(0);
                            let state_manager = self.modules.borrow().get_module::<GraphwarGameStateManager>().unwrap();
                            state_manager.borrow_mut().set_state(GameState::Setup);
                            state_manager.borrow_mut().set_name(self.default_name.clone());
                            state_manager.borrow_mut().set_lock(false);
                        }
                        _ => {}
                    }
                    #[cfg(not(feature = "player-build"))]
                    if let Some(p) = probe.as_mut() {
                        p.command(command, _started);
                    }
                }
                Err(_) => break,
            }
        }
    }
}

#[inline(always)]
pub(crate) fn run_server<#[cfg(not(feature = "player-build"))] L: ServerListener>(
    channels: ServerThreadChannels,
    #[cfg(not(feature = "player-build"))] bind: impl FnOnce(&str) -> std::io::Result<L>,
    #[cfg(not(feature = "player-build"))] mut probe: Option<&mut WorkerProbe<'_>>,
) {
    #[cfg(not(feature = "player-build"))]
    let default_addr = probe.as_ref()
        .map_or(SERVER_DEFAULT_BIND_ADDR, |p| p.config.bind_addr.as_str());
    let mut game_server_data = GameServerData::new(channels.room_state, channels.room_info);
    let result = game_server_data.assemble(
        #[cfg(feature = "player-build")] channels.requested_port,
        #[cfg(not(feature = "player-build"))]
        || match channels.requested_port {
            Some(port) => bind(&format!("[::]:{port}")),
            None => bind(default_addr),
        },
        channels.check_single_connection,
    );
    match result {
        Ok(_local_addr) => {
            #[cfg(not(feature = "player-build"))]
            if let Some(p) = probe.as_mut() { p.start(&game_server_data, _local_addr); }
            let port = game_server_data.modules.borrow()
                .get_module::<GraphwarServerConnectionHandler<L>>().unwrap()
                .borrow().local_port;
            let _ = channels.port_tx.send(Ok(port));
            game_server_data.run::<L>(
                channels.inbound,
                channels.outbound,
                #[cfg(not(feature = "player-build"))]
                probe,
            );
        }
        Err(error) => {
            // Release the partial room before notifying the host.
            let data = game_server_data;
            drop((data.modules, data.event_handler, data.event_queue, data.state, data.room_info));
            let _ = channels.port_tx.send(Err(error));
            drop(channels.outbound);
            drop(channels.inbound);
        }
    }
}

#[cfg(feature = "player-build")]
type BoundAddress = ();
#[cfg(not(feature = "player-build"))]
type BoundAddress = SocketAddr;
#[cfg(feature = "player-build")]
type L = TcpListener;

/// Thread-local server state holding the 20-manager container, event queue, and shared room snapshot handles.
pub struct GameServerData {
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub event_handler: GraphwarEventHandler,
    pub modules: Rc<RefCell<GraphwarModuleContainer>>,
    pub default_name: String,
    pub room_info: Arc<Mutex<GameInfo>>,
    pub state: Arc<Mutex<bool>>,
    pub running: bool,
}

/// Control channel command payload exchanged between [`GraphwarGameServer`] and [`game_server_thread`].
#[derive(Debug, PartialEq, Eq)]
#[repr(transparent)]
pub struct RxTxData(pub String);

impl From<&str> for RxTxData {
    fn from(command: &str) -> Self {
        Self(command.to_owned())
    }
}

/// Events that refresh the room snapshot, in subscription order.
pub const ROOM_INFO_UPDATE_EVENTS: [&str; 9] = [
    "game_name_info_event",
    "player_info_event",
    "game_state_info_event",
    "axis_mode_info_event",
    "function_mode_info_event",
    "turn_mode_info_event",
    "time_mode_info_event",
    "entity_removed_event",
    "lock_info_event",
];

/// Thread label when the caller leaves port selection to the OS.
pub const AUTO_THREAD_NAME: &str = "room-auto";
/// Failure to start the worker is fatal.
pub const SPAWN_FAILED_MSG: &str = "Failed to spawn game server thread";

/// Control channel stop command.
pub const SERVER_STOP_CMD: &str = "stop";
/// Control channel mode reset command.
pub const SERVER_RESET_MODES_CMD: &str = "reset_modes";
/// Control channel campaign level command prefix (`level_0`..`level_20`).
pub const SERVER_LEVEL_PREFIX: &str = "level_";
/// Control channel room name update command prefix.
pub const SERVER_NAME_PREFIX: &str = "name_";
/// Default IPv6 wildcard bind address with OS-assigned port.
pub const SERVER_DEFAULT_BIND_ADDR: &str = "[::]:0";
/// Normal server thread shutdown log message.
pub const SERVER_STOP_LOG_MSG: &str =
    "Game server thread stopping normally (self.running set to false).";
/// Log message emitted when joining the server thread fails during `stop`.
pub const SERVER_JOIN_FAILED_MSG: &str = "Failed to join server thread.";
/// Panic message emitted if the accepted server TCP stream cannot be set non-blocking.
pub const SERVER_NONBLOCKING_ERR_MSG: &str = "Cannot set server tcp stream non-blocking";
/// Periodic maintenance tick modulus (300 ticks = 5 seconds at 60 Hz).
pub const SERVER_PERIODIC_TICK_MODULO: u32 = 300;
/// Total number of managers registered into `GraphwarModuleContainer` by [`game_server_thread`].
pub const SERVER_MANAGER_COUNT: usize = 20;

/// Names of the 20 server managers in registration order.
pub const SERVER_MANAGER_NAMES: [&str; SERVER_MANAGER_COUNT] = [
    "GraphwarTickHandler",
    "GraphwarBanList",
    "GraphwarServerConnectionHandler",
    "GraphwarPlayerManager",
    "GraphwarSoldierManager",
    "GraphwarPlanePosManager",
    "GraphwarGameStateManager",
    "GraphwarFunctionManager",
    "GraphwarTargetManager",
    "GraphwarTeamManager",
    "GraphwarLifeManager",
    "GraphwarObstacleManager",
    "GraphwarTurnManager",
    "GraphwarEffectManager",
    "GraphwarModeManager",
    "GraphwarGraphicsManager",
    "GraphwarEntityEffectManager",
    "GraphwarNameManager",
    "GraphwarColorManager",
    "GraphwarRankManager",
];

/// Channels and shared state passed into [`game_server_thread`] at spawn time.
#[repr(C)]
pub struct ServerThreadChannels {
    pub port_tx: mpsc::Sender<Result<u16, String>>,
    pub inbound: mpsc::Receiver<RxTxData>,
    pub outbound: mpsc::Sender<RxTxData>,
    pub room_info: Arc<Mutex<GameInfo>>,
    pub room_state: Arc<Mutex<bool>>,
    pub requested_port: Option<u16>,
    pub check_single_connection: bool,
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_server__f3_start_tests.rs"]
mod f3_start_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_server__f3_room_info_update_tests.rs"]
mod f3_room_info_update_tests;

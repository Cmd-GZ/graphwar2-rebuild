//! Local server, control channel and room advertisements.

#[cfg(not(feature = "player-build"))]
use crate::_scaffold::server_clock::WorkerProbe;
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_info::GameInfo;
use crate::graphwar_game_state_manager::{GraphwarGameState as GameState, GraphwarGameStateManager};
use crate::graphwar_mode_manager::GraphwarModeManager;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_server_connection_handler::{GraphwarServerConnectionHandler, ServerListener};
use crate::graphwar_turn_manager::TurnManager;

use std::cell::RefCell;
use std::net::{IpAddr, SocketAddr, TcpListener};
use std::rc::Rc;
use std::str::FromStr;
use std::sync::{mpsc, Arc, Mutex};
#[cfg(not(feature = "player-build"))] #[doc(hidden)] pub use crate::_scaffold::re_meta::graphwar_game_server::*;

/// Error message logged when the server thread exits before sending its bound port.
pub const SERVER_THREAD_DIED: &str = "Server thread died before reporting port.";

/// Prefix logged when the server thread fails to bind its TCP listener.
pub const SERVER_BIND_FAILED_PREFIX: &str = "Server failed to bind: ";

/// Source file and line prefix formatted into `get_server_port` error logs.
pub const LOG_FMT_FILE_LINE: &str = "src/graphwar_game_server.rs:175";

/// Thread name used when no explicit port is requested (`None`).
pub const AUTO_THREAD_NAME: &str = "room-auto";

/// Thread name prefix used when an explicit port is requested (`room-<port>`).
pub const THREAD_NAME_PREFIX: &str = "room-";

/// Panic message emitted if `std::thread::Builder::spawn` fails for the game server thread.
pub const SPAWN_FAILED_MSG: &str = "Failed to spawn game server thread";

/// Control channel command payload exchanged between [`GraphwarGameServer`] and [`game_server_thread`].
#[derive(Debug, PartialEq, Eq)]
#[repr(transparent)]
pub struct RxTxData(pub String);

impl From<&str> for RxTxData {
    fn from(command: &str) -> Self {
        Self(command.to_owned())
    }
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
    pub room_state: Arc<Mutex<bool>>,
    pub thread: Option<std::thread::JoinHandle<()>>,
    pub requested_port: Option<u16>,
    pub cached_port: Option<u16>,
    pub check_single_connection: bool,
}

impl GraphwarGameServer {
    pub fn new(requested_port: Option<u16>, check_single_connection: bool) -> Self {
        use crate::graphwar_mode_manager::{AxisMode, TimeMode};
        let info = GameInfo {
            game_state: GameState::Disconnected,
            address: (std::net::Ipv6Addr::UNSPECIFIED, 0).into(),
            axis_mode: AxisMode::EveryUnit,
            time_mode: TimeMode::Timer1m,
            ..GameInfo::default()
        };
        Self {
            to_server: None,
            from_server: None,
            port_rx: None,
            name: String::new(),
            room_info: Arc::new(Mutex::new(info)),
            room_state: Arc::new(Mutex::new(false)),
            thread: None,
            requested_port,
            cached_port: None,
            check_single_connection,
        }
    }

    pub fn thread_name(port: Option<u16>) -> String {
        match port {
            Some(n) => format!("{THREAD_NAME_PREFIX}{n}"),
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
        let channels = ServerThreadChannels {
            port_tx,
            inbound,
            outbound,
            room_info: self.room_info.clone(),
            room_state: self.room_state.clone(),
            requested_port: self.requested_port,
            check_single_connection: self.check_single_connection,
        };
        let handle = std::thread::Builder::new()
            .name(Self::thread_name(self.requested_port))
            .spawn(move || run(channels))
            .expect(SPAWN_FAILED_MSG);
        self.to_server = Some(to_server);
        self.from_server = Some(from_server);
        self.port_rx = Some(port_rx);
        self.thread = Some(handle);
    }

    /// Store `name` locally and send a `name_<name>` control command if the server is running.
    pub fn set_name(&mut self, name: &str) {
        self.name = name.to_owned();
        if let Some(tx) = &self.to_server {
            let _ = tx.send(RxTxData(format!("{SERVER_NAME_PREFIX}{name}")));
        }
    }

    /// Send a `reset_modes` command to reset modes, tick counter, lock state, and room name.
    pub fn reset_modes(&self) {
        if let Some(tx) = &self.to_server {
            let _ = tx.send(SERVER_RESET_MODES_CMD.into());
        }
    }

    /// Check whether `room_info` has been updated since the last consumed read.
    pub fn is_game_info_updated(&self) -> bool {
        *self.room_state.lock().expect("room update mutex poisoned")
    }

    /// Clone the current [`GameInfo`] snapshot, clearing the update flag unless `keep_updated` is true.
    pub fn get_game_info(&self, keep_updated: bool) -> GameInfo {
        let mut updated = self.room_state.lock().expect("room update mutex poisoned");
        if !keep_updated {
            *updated = false;
        }
        let info = self.room_info.lock().expect("GameInfo mutex poisoned");
        let result = info.clone();
        drop(updated);
        drop(info);
        result
    }

    /// Forward a campaign level key (such as `"level_0"`) over the server control channel.
    pub fn setup_level(&self, name: &str) -> bool {
        self.to_server.as_ref().is_some_and(|tx| tx.send(name.into()).is_ok())
    }

    /// Return the bound server port, blocking once on `port_rx` if not yet cached.
    pub fn get_server_port(&mut self) -> Option<u16> {
        if self.cached_port.is_none() {
            let rx = self.port_rx.take()?;
            match rx.recv() {
                Ok(Ok(port)) => self.cached_port = Some(port),
                Ok(Err(err)) => eprintln!("{LOG_FMT_FILE_LINE} - {SERVER_BIND_FAILED_PREFIX}{err}"),
                Err(_) => eprintln!("{LOG_FMT_FILE_LINE} - {SERVER_THREAD_DIED}"),
            }
        }
        self.cached_port
    }

    /// Send `"stop"` and join the server thread if active, logging join failures without panicking.
    pub fn stop(&mut self) {
        let Some(thread) = self.thread.take() else { return };
        if let Some(tx) = &self.to_server {
            let _ = tx.send(SERVER_STOP_CMD.into());
            if thread.join().is_err() {
                eprintln!("{SERVER_JOIN_FAILED_MSG}");
            }
        }
    }
}

/// Loopback IPv6 address literal used when publishing local room info snapshots.
pub const ROOM_INFO_LOCAL_ADDR: &str = "::1";

/// The nine events subscribed by [`GameServerData::subscribe_to_room_info_updates`] in registration order.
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

/// Thread-local server state holding the 20-manager container, event queue, and shared room snapshot handles.
#[repr(C)]
pub struct GameServerData {
    pub default_name: String,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub event_handler: GraphwarEventHandler,
    pub modules: Rc<RefCell<GraphwarModuleContainer>>,
    pub room_info: Arc<Mutex<GameInfo>>,
    pub state: Arc<Mutex<bool>>,
    pub running: bool,
}

/// Run the embedded 60 Hz server until it receives a stop command.
pub fn game_server_thread(channels: ServerThreadChannels) {
    run_server(
        channels,
        |addr| TcpListener::bind(addr),
        #[cfg(not(feature = "player-build"))]
        None,
    );
}

#[inline(always)]
pub(crate) fn run_server<L: ServerListener>(
    channels: ServerThreadChannels,
    bind: impl FnOnce(&str) -> std::io::Result<L>,
    #[cfg(not(feature = "player-build"))] mut probe: Option<&mut WorkerProbe<'_>>,
) {
    use crate::graphwar_level_manager::GraphwarLevelManager;
    use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use crate::graphwar_tick_handler::GraphwarTickHandler;
    use crate::graphwar_turn_manager::TurnMode;

    let default_addr = SERVER_DEFAULT_BIND_ADDR;
    #[cfg(not(feature = "player-build"))]
    let default_addr = probe
        .as_ref()
        .map_or(default_addr, |p| p.config.bind_addr.as_str());
    let result = match channels.requested_port {
        Some(port) => bind(&format!("[::]:{port}")),
        None => bind(default_addr),
    };
    let listener = match result {
        Ok(listener) => listener,
        Err(error) => {
            let _ = channels.port_tx.send(Err(error.to_string()));
            return;
        }
    };
    let local_addr = listener
        .local_addr()
        .expect("bound listener must have local_addr");
    let mut data = GameServerData::for_thread(channels.room_state, channels.room_info);
    data.assemble(listener, channels.check_single_connection);
    #[cfg(not(feature = "player-build"))]
    let scope = probe.as_mut().map(|p| p.start(&data, local_addr));
    let _ = channels.port_tx.send(Ok(local_addr.port()));

    while data.running {
        #[cfg(not(feature = "player-build"))]
        if let Some(p) = probe.as_mut() {
            p.clock.before_poll(&mut data);
        }
        let tick_handler = data.module::<GraphwarTickHandler>();
        let due = tick_handler.borrow_mut().should_tick();
        if due {
            tick_handler.borrow_mut().tick();
            {
                #[cfg(not(feature = "player-build"))]
                let _active = scope.as_ref().map(|s| s.enter());
                data.event_handler.process_events();
            }
            let current = data.module::<GraphwarTickHandler>().borrow().current_tick();
            let periodic = current % SERVER_PERIODIC_TICK_MODULO == 0;
            #[cfg(not(feature = "player-build"))]
            if let Some(p) = probe.as_mut() {
                p.tick(periodic);
            }
            if periodic {
                let players = data.module::<GraphwarPlayerManager>();
                let count = players.borrow().get_num_players();
                if count != 0 {
                    let connections = data.module::<GraphwarServerConnectionHandler<L>>();
                    drop(connections.borrow());
                    let state = data.module::<GraphwarGameStateManager>();
                    drop(state.borrow());
                }
            }
        } else {
            loop {
                let cmd = match channels.inbound.try_recv() {
                    Ok(RxTxData(cmd)) => cmd,
                    Err(mpsc::TryRecvError::Empty) => break,
                    Err(mpsc::TryRecvError::Disconnected) => {
                        // A detached room must not outlive its last control handle.
                        data.running = false;
                        break;
                    }
                };
                #[cfg(not(feature = "player-build"))]
                let _active = scope.as_ref().map(|s| s.enter());
                if cmd == SERVER_STOP_CMD {
                    data.running = false;
                } else if cmd.starts_with(SERVER_LEVEL_PREFIX) {
                    let connections = data.module::<GraphwarServerConnectionHandler<L>>();
                    let owner = connections.borrow().get_client_id();
                    if let Some(owner) = owner {
                        let _started = GraphwarLevelManager::setup_level(
                            &cmd,
                            owner,
                            &data.modules,
                            &data.event_queue,
                            &mut data.event_handler,
                        );
                        #[cfg(not(feature = "player-build"))]
                        if let Some(p) = probe.as_mut().filter(|_| _started) {
                            p.summary.last_level = Some(cmd.clone());
                        }
                    }
                } else if let Some(new_name) = cmd.strip_prefix(SERVER_NAME_PREFIX) {
                    data.default_name = new_name.to_owned();
                    data.module::<GraphwarGameStateManager>()
                        .borrow_mut()
                        .set_name(new_name.to_owned());
                } else if cmd == SERVER_RESET_MODES_CMD {
                    let modes = data.module::<GraphwarModeManager>();
                    let turns = data.module::<TurnManager>();
                    let tick = data.module::<GraphwarTickHandler>();
                    modes.borrow_mut().set_time_mode(TimeMode::Timer1m);
                    modes.borrow_mut().set_axis_mode(AxisMode::EveryUnit);
                    modes
                        .borrow_mut()
                        .set_function_mode(FunctionMode::NormalFunction);
                    turns.borrow_mut().set_turn_mode(TurnMode::SequentialTurns);
                    tick.borrow_mut().set_tick(0);
                    let state = data.module::<GraphwarGameStateManager>();
                    state.borrow_mut().set_state(GameState::Setup);
                    state.borrow_mut().set_name(data.default_name.clone());
                    state.borrow_mut().set_lock(false);
                }
                #[cfg(not(feature = "player-build"))]
                if let Some(p) = probe.as_mut() {
                    p.summary.commands_handled.push(cmd);
                }
            }
            let tick = tick_handler.borrow_mut();
            #[cfg(not(feature = "player-build"))]
            let mut tick = tick;
            #[cfg(not(feature = "player-build"))]
            if let Some(p) = probe.as_mut() {
                p.clock.before_wait(&mut tick);
            }
            if let Some(remaining) = tick.get_time_to_tick() {
                #[cfg(feature = "player-build")]
                std::thread::sleep(remaining);
                #[cfg(not(feature = "player-build"))]
                match probe.as_mut() {
                    Some(p) => p.clock.sleep(remaining),
                    None => std::thread::sleep(remaining),
                }
            }
        }
        #[cfg(not(feature = "player-build"))]
        if let Some(p) = probe.as_mut() {
            p.after_poll(&mut data);
        }
    }

    eprintln!("{SERVER_STOP_LOG_MSG}");
    let state = data.module::<GraphwarGameStateManager>();
    {
        let mut state = state.borrow_mut();
        #[cfg(not(feature = "player-build"))]
        let before = state.removed_entities.len();
        state.remove_all_players();
        #[cfg(not(feature = "player-build"))]
        if let Some(p) = probe.as_mut() {
            p.summary.removed_players_on_shutdown = state.removed_entities.len() - before;
        }
    }
    #[cfg(not(feature = "player-build"))]
    let _active = scope.as_ref().map(|s| s.enter());
    data.event_handler.process_events();
    #[cfg(not(feature = "player-build"))]
    if let (Some(p), Some(s)) = (probe, scope.as_ref()) {
        p.summary.accepted_connections = s.accepted();
    }
}

impl GameServerData {
    fn module<M: 'static>(&self) -> Rc<RefCell<M>> {
        self.modules.borrow().get_module().expect("server module")
    }

    fn for_thread(state: Arc<Mutex<bool>>, room_info: Arc<Mutex<GameInfo>>) -> Self {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        // Construct the event handler before the module container to match server thread startup.
        let event_handler = GraphwarEventHandler::new(Rc::clone(&queue));
        let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        Self {
            default_name: String::new(),
            event_queue: queue,
            event_handler,
            modules,
            room_info,
            state,
            running: true,
        }
    }

    /// Initialize an empty [`GameServerData`] prior to calling [`Self::assemble`].
    pub fn new(
        modules: Rc<RefCell<GraphwarModuleContainer>>,
        state: Arc<Mutex<bool>>,
        room_info: Arc<Mutex<GameInfo>>,
    ) -> Self {
        Self::with_queue(modules, state, room_info, Rc::new(RefCell::new(GraphwarEventQueue::new())))
    }

    fn with_queue(
        modules: Rc<RefCell<GraphwarModuleContainer>>,
        state: Arc<Mutex<bool>>,
        room_info: Arc<Mutex<GameInfo>>,
        queue: Rc<RefCell<GraphwarEventQueue>>,
    ) -> Self {
        Self {
            default_name: String::new(),
            event_queue: Rc::clone(&queue),
            event_handler: GraphwarEventHandler::new(queue),
            modules,
            room_info,
            state,
            running: true,
        }
    }

    /// Construct and register all 20 server managers in order, then subscribe to room info update events.
    pub fn assemble<L: ServerListener>(
        &mut self,
        listener: L,
        check_single_connection: bool,
    ) -> RoomInfoUpdate {
        use crate::graphwar_ban_list::GraphwarBanList;
        use crate::graphwar_color_manager::GraphwarColorManager;
        use crate::graphwar_effect_manager::GraphwarEffectManager;
        use crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
        use crate::graphwar_function_manager::GraphwarFunctionManager;
        use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
        use crate::graphwar_life_manager::LifeState;
        use crate::graphwar_name_manager::GraphwarNameManager;
        use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
        use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
        use crate::graphwar_rank_manager::GraphwarRankManager;
        use crate::graphwar_soldier_manager::SoldierTable;
        use crate::graphwar_target_manager::GraphwarTargetManager;
        use crate::graphwar_team_manager::GraphwarTeamManager;
        use crate::graphwar_tick_handler::GraphwarTickHandler;

        let modules = &self.modules;
        let weak_modules = Rc::downgrade(modules);
        let event_queue = &self.event_queue;
        let tick_handler = GraphwarTickHandler::new(&mut self.event_handler, Rc::clone(event_queue));
        modules.borrow_mut().add_module(tick_handler);
        let ban_list = GraphwarBanList::new();
        modules.borrow_mut().add_module(ban_list);
        let server_conn_handler = GraphwarServerConnectionHandler::new(
            &mut self.event_handler, event_queue.clone(), weak_modules.clone(), listener,
            check_single_connection,
        );
        modules.borrow_mut().add_module(server_conn_handler);
        let player_manager = GraphwarPlayerManager::new(&mut self.event_handler, event_queue.clone(), weak_modules.clone());
        modules.borrow_mut().add_module(player_manager);
        let soldier_manager = SoldierTable::new(&mut self.event_handler, event_queue.clone(), weak_modules.clone());
        modules.borrow_mut().add_module(soldier_manager);
        let plane_pos_manager = GraphwarPlanePosManager::new(
            &mut self.event_handler, Rc::clone(event_queue),
        );
        modules.borrow_mut().add_module(plane_pos_manager);
        let game_state_manager = GraphwarGameStateManager::new(
            &mut self.event_handler,
            event_queue.clone(),
            weak_modules.clone(),
            true,
        );
        modules.borrow_mut().add_module(game_state_manager);
        let function_manager =
            GraphwarFunctionManager::new(Rc::clone(event_queue), weak_modules.clone());
        modules.borrow_mut().add_module(function_manager);
        let target_manager = GraphwarTargetManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(target_manager);
        let team_manager = GraphwarTeamManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(team_manager);
        let life_manager = LifeState::new(&mut self.event_handler, Rc::clone(event_queue));
        modules.borrow_mut().add_module(life_manager);

        let obstacle_manager = GraphwarObstacleManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(obstacle_manager);
        let turn_manager = TurnManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(turn_manager);
        let effect_manager = GraphwarEffectManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(effect_manager);
        let mode_manager = GraphwarModeManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(mode_manager);
        let graphics_manager = GraphwarGraphicsManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(graphics_manager);
        let entity_effect_manager = GraphwarEntityEffectManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(entity_effect_manager);
        let name_manager = GraphwarNameManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(name_manager);
        let color_manager = GraphwarColorManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(color_manager);
        let rank_manager = GraphwarRankManager::new(
            &mut self.event_handler, Rc::clone(event_queue), weak_modules.clone(),
        );
        modules.borrow_mut().add_module(rank_manager);

        self.subscribe_room_info_for::<L>()
    }

    /// Subscribe a [`RoomInfoUpdate`] callback to each of the nine [`ROOM_INFO_UPDATE_EVENTS`].
    pub fn subscribe_to_room_info_updates(&mut self) -> RoomInfoUpdate {
        self.subscribe_room_info_for::<TcpListener>()
    }

    fn subscribe_room_info_for<L: ServerListener>(&mut self) -> RoomInfoUpdate {
        let update = RoomInfoUpdate {
            modules: Rc::clone(&self.modules),
            state: Arc::clone(&self.state),
            room_info: Arc::clone(&self.room_info),
        };
        for name in ROOM_INFO_UPDATE_EVENTS {
            let callback = update.clone();
            self.event_handler.subscribe_to_event(name, Box::new(move |_| callback.call_for::<L>()));
        }
        update
    }

    /// Count subscribers registered under `name` on this server's event handler.
    pub fn room_info_subscriber_count(&self, name: &str) -> usize {
        self.event_handler.subscriber_count(name)
    }
}

/// Callback environment that snapshots five server managers into the shared [`GameInfo`] mutex.
#[derive(Clone)]
pub struct RoomInfoUpdate {
    modules: Rc<RefCell<GraphwarModuleContainer>>,
    state: Arc<Mutex<bool>>,
    room_info: Arc<Mutex<GameInfo>>,
}

impl RoomInfoUpdate {
    /// Return the nine event names this publisher subscribes to in registration order.
    pub fn event_names(&self) -> &'static [&'static str] {
        &ROOM_INFO_UPDATE_EVENTS
    }

    /// Snapshot all nine [`GameInfo`] fields from the server managers and mark `state` updated.
    pub fn call(&self) {
        self.call_for::<TcpListener>();
    }

    fn call_for<L: ServerListener>(&self) {
        let (room_name, game_state, current_player_count, local_port, axis_mode, function_mode, time_mode, turn_mode, locked) = {
            let modules = self.modules.borrow();
            let game_state_manager = modules
                .get_module::<GraphwarGameStateManager>()
                .expect("GameServerData: GraphwarGameStateManager not registered");
            let game_state_manager = game_state_manager.borrow();
            let player_manager = modules
                .get_module::<GraphwarPlayerManager>()
                .expect("GameServerData: GraphwarPlayerManager not registered");
            let player_manager = player_manager.borrow();
            let connection = modules
                .get_module::<GraphwarServerConnectionHandler<L>>()
                .expect("GameServerData: GraphwarServerConnectionHandler not registered");
            let local_port = connection.borrow().local_port;
            let mode_manager = modules
                .get_module::<GraphwarModeManager>()
                .expect("GameServerData: GraphwarModeManager not registered");
            let mode_manager = mode_manager.borrow();
            let turn_manager = modules
                .get_module::<TurnManager>()
                .expect("GameServerData: GraphwarTurnManager not registered");
            let turn_manager = turn_manager.borrow();
            (
                game_state_manager.game_name.clone(),
                game_state_manager.state,
                u32::try_from(player_manager.len()).unwrap_or(u32::MAX),
                local_port,
                mode_manager.axis_mode,
                mode_manager.function_mode,
                mode_manager.time_mode,
                turn_manager.get_turn_mode(),
                game_state_manager.lock,
            )
        };

        // Acquire `state` before `room_info` in the same lock order as `get_game_info`,
        // releasing `room_info` before `state` so readers never observe a stale snapshot.
        let mut updated = self.state.lock().expect("room update mutex poisoned");
        *updated = true;

        let ip = IpAddr::from_str(ROOM_INFO_LOCAL_ADDR).expect("\"::1\" is a valid IpAddr");
        let address = SocketAddr::new(ip, local_port);

        let mut info = self.room_info.lock().expect("GameInfo mutex poisoned");
        info.room_name = room_name;
        info.game_state = game_state;
        info.current_player_count = current_player_count;
        info.address = address;
        info.axis_mode = axis_mode;
        info.function_mode = function_mode;
        info.turn_mode = turn_mode;
        info.time_mode = time_mode;
        info.locked = locked;
        drop(info);
        drop(updated);
    }
}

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

//! Client module registration, outbound requests and 60 Hz event processing.
//! The backend owns the active client.

use std::cell::RefCell;
use std::rc::Rc;

use crate::events::Event;
use crate::graphwar_backend::GraphwarBackend;
use crate::graphwar_client_connection_handler::{GraphwarClientConnectionHandler, Transport};
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_recorder::GraphwarGameRecorder;
use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_player_config::GraphwarPlayerConfig;
use crate::graphwar_tick_handler::GraphwarTickHandler;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_game_client::*;

/// Command key forwarded from the UI button bus to request starting the match.
pub const CMD_START_GAME: &str = "start_game";
/// Command key forwarded from the UI button bus to fire the current function.
pub const CMD_FIRE: &str = "fire";

/// Classified action for a forwarded button command name.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CommandAction {
    /// Push `Event` onto the outbound client event queue.
    Queue(Event),
    /// Delegate to [`GraphwarGameClient::fire_function`].
    FireRequest,
    /// Ignore unrecognized button command names.
    Ignored,
}

/// Classify a UI command string via [`GraphwarBackend::classify_button`].
pub fn on_command(name: &str) -> CommandAction {
    GraphwarBackend::classify_button(name)
}

impl GraphwarGameClient {
    /// Queue a `GameStartRequest` event.
    pub fn request_start_game(&mut self) {
        #[cfg(not(feature = "player-build"))]
        {
            use crate::_scaffold::function_probe::{record_button, ButtonRequest};
            record_button(|| ButtonRequest::StartGame);
        }
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::GameStartRequest(ge::GameStartRequestEvent {}),
        );
    }

    /// Queue a `ChangeTeamRequest` for `player_id`.
    pub fn request_change_team(&mut self, player_id: u32) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::ChangeTeamRequest(ge::ChangeTeamRequestEvent { player_id }),
        );
    }

    /// Queue a `RemovePlayerRequest` for `player_id`.
    pub fn request_remove_player(&mut self, player_id: u32) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::RemovePlayerRequest(ge::RemovePlayerRequestEvent { player_id }),
        );
    }

    /// Queue an `AddSoldierRequest` for `player_id`.
    pub fn request_add_soldier(&mut self, player_id: u32) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::AddSoldierRequest(ge::AddSoldierRequestEvent { player_id }),
        );
    }

    /// Queue a `RemoveSoldierRequest` for `player_id`.
    pub fn request_remove_soldier(&mut self, player_id: u32) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::RemoveSoldierRequest(ge::RemoveSoldierRequestEvent { player_id }),
        );
    }

    /// Queue an `AxisModeChangeRequest`.
    pub fn request_axis_mode_change(&mut self) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::AxisModeChangeRequest(ge::AxisModeChangeRequestEvent {}),
        );
    }

    /// Queue a `FunctionModeChangeRequest`.
    pub fn request_function_mode_change(&mut self) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::FunctionModeChangeRequest(ge::FunctionModeChangeRequestEvent {}),
        );
    }

    /// Queue a `TurnModeChangeRequest`.
    pub fn request_turn_mode_change(&mut self) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::TurnModeChangeRequest(ge::TurnModeChangeRequestEvent {}),
        );
    }

    /// Queue a `TimeModeChangeRequest`.
    pub fn request_time_mode_change(&mut self) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::TimeModeChangeRequest(ge::TimeModeChangeRequestEvent {}),
        );
    }
}

/// UI command keys `add_bot_0`..`add_bot_5` and their corresponding bot difficulty level values.
pub const ADD_BOT_KEYS: &[(&str, u32)] = &[
    ("add_bot_0", 3),
    ("add_bot_1", 10),
    ("add_bot_2", 25),
    ("add_bot_3", 100),
    ("add_bot_4", 250),
    ("add_bot_5", 1000),
];

/// Map an `add_bot_N` command key to its bot difficulty level, or `None` if unrecognized.
pub fn add_bot_value(key: &str) -> Option<u32> {
    ADD_BOT_KEYS.iter().find(|(k, _)| *k == key).map(|(_, v)| *v)
}

#[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
pub use live_runtime::FrameTicks;

/// Core game client owning the shared event queue, event handler, and 22-manager module container.
#[repr(C)]
pub struct GraphwarGameClient {
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub event_handler: GraphwarEventHandler,
    pub modules: Rc<RefCell<GraphwarModuleContainer>>,
}

impl GraphwarGameClient {
    /// Create the client and its modules for a live or replay endpoint.
    pub fn new(
        addr: std::net::SocketAddr,
        config: Option<Rc<RefCell<GraphwarPlayerConfig>>>,
    ) -> Self {
        Self::with_transport::<std::net::TcpStream>(
            addr, config,
            #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
            None,
        )
    }

    /// Construct a game client over a generic [`Transport`].
    pub fn with_transport<S: Transport + Send + 'static>(
        addr: std::net::SocketAddr,
        config: Option<Rc<RefCell<GraphwarPlayerConfig>>>,
        #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))] level_override: Option<Box<dyn Fn() -> Option<u32>>>,
    ) -> Self {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(Rc::clone(&queue));
        let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        modules
            .borrow_mut()
            .add_module(GraphwarTickHandler::new(&mut handler, queue.clone()));
        modules.borrow_mut().add_module(GraphwarClientConnectionHandler::<S>::new(
            &mut handler, queue.clone(), Rc::downgrade(&modules), addr,
        ));
        modules.borrow_mut().add_module(GraphwarLocalPlayerManager::new(
            &mut handler, queue.clone(), Rc::downgrade(&modules), config,
            #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
            level_override,
        ));
        register_game_modules(&modules, &mut handler, &queue, true, false);
        Self {
            event_queue: queue,
            event_handler: handler,
            modules,
        }
    }

    /// Construct and install a [`GraphwarGameRecorder`] module for live match recording.
    pub fn start_game_recorder(&mut self) {
        let mut modules = self.modules.borrow_mut();
        modules.add_module(GraphwarGameRecorder::new(
            &mut self.event_handler,
            self.event_queue.clone(),
            Rc::downgrade(&self.modules),
        ));
    }

    /// Start the asynchronous TCP connection via [`GraphwarClientConnectionHandler::connect`].
    pub fn connect(&self) {
        let handler = self.get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>();
        handler.borrow_mut().connect();
    }

    /// Dispatch a single inbound server [`GraphwarEvent`] into the client managers without pumping the queue.
    pub fn inject_event(&self, event: GraphwarEvent) {
        crate::graphwar_remote_event_handler::GraphwarRemoteEventHandler::handle_server_remote_event(
            event,
            &self.event_queue,
            &Rc::downgrade(&self.modules),
        );
    }

    /// Drain and dispatch all pending events in the client event queue.
    pub fn process_events(&mut self) {
        #[cfg(not(feature = "player-build"))]
        if let Some(probe) = crate::_scaffold::replay::probe::observer(self) {
            while let Some((event, _)) = self.event_handler.process_next_event() {
                probe.dispatched(self, &event);
            }
            #[cfg(test)]
            probe.pumped(self);
            return;
        }
        self.event_handler.process_events();
    }

    /// Subscribe `callback` to `name` on the client's [`GraphwarEventHandler`].
    pub fn subscribe_to_event(
        &mut self,
        name: &str,
        callback: Box<dyn FnMut(&GraphwarEvent)>,
    ) {
        self.event_handler.subscribe_to_event(name, callback);
    }

    /// Pump frames until a player belongs to this connection, even if the
    /// game state changes before the player's entry arrives.
    pub fn wait_for_players<
        #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
        S: Transport + Send + 'static,
    >(
        &mut self,
        #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
        mut process: impl FnMut(&mut Self),
        #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
        mut sleep: impl FnMut(std::time::Duration),
    ) {
        use crate::graphwar_player_manager::GraphwarPlayerManager;
        #[cfg(all(feature = "player-build", any(not(test), feature = "standalone")))]
        use std::{net::TcpStream as S, thread::sleep};

        loop {
            let connection = self.get_module::<GraphwarClientConnectionHandler<S>>();
            {
                let handler = connection.borrow_mut();
                if let Some(connection_id) = handler.connection_id {
                    let players = self.get_module::<GraphwarPlayerManager>();
                    if !players
                        .borrow_mut()
                        .get_players_from_connection(connection_id)
                        .is_empty()
                    {
                        return;
                    }
                }
            }
            #[cfg(all(feature = "player-build", any(not(test), feature = "standalone")))]
            self.process();
            #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
            process(self);
            sleep(std::time::Duration::from_millis(1));
        }
    }

    fn process_with(
        &mut self,
        mut due: impl FnMut(&GraphwarTickHandler) -> bool,
        mut pump: impl FnMut(&mut Self),
    ) {
        let tick = self.get_module::<GraphwarTickHandler>();
        while due(&tick.borrow_mut()) {
            self.tick();
            pump(self);
        }
    }
}

/// Register the shared set of game state managers into `modules` in initialization order.
pub(crate) fn register_game_modules(
    modules: &Rc<RefCell<GraphwarModuleContainer>>,
    handler: &mut GraphwarEventHandler,
    queue: &Rc<RefCell<GraphwarEventQueue>>,
    record_history: bool,
    is_server: bool,
) {
    use crate::function_history_recorder::FunctionHistoryRecorder;
    use crate::game::GraphwarGameStateManager;
    use crate::graphwar_color_manager::GraphwarColorManager;
    use crate::graphwar_computer_player_manager::GraphwarComputerPlayerManager;
    use crate::graphwar_effect_manager::GraphwarEffectManager;
    use crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
    use crate::graphwar_function_manager::GraphwarFunctionManager;
    use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
    use crate::graphwar_life_manager::GraphwarLifeManager;
    use crate::graphwar_mode_manager::GraphwarModeManager;
    use crate::graphwar_name_manager::GraphwarNameManager;
    use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
    use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
    use crate::graphwar_player_manager::GraphwarPlayerManager;
    use crate::graphwar_rank_manager::GraphwarRankManager;
    use crate::graphwar_soldier_manager::SoldierTable;
    use crate::graphwar_target_manager::GraphwarTargetManager;
    use crate::graphwar_team_manager::GraphwarTeamManager;
    use crate::graphwar_turn_manager::GraphwarTurnManager;

    macro_rules! add {
        ($manager:expr) => {
            modules.borrow_mut().add_module($manager)
        };
    }

    add!(GraphwarPlayerManager::new(
        handler,
        queue.clone(),
        Rc::downgrade(modules)
    ));
    add!(SoldierTable::new(handler, queue.clone(), Rc::downgrade(modules)));
    add!(GraphwarPlanePosManager::new(handler, queue.clone()));
    add!(GraphwarGameStateManager::new(
        handler,
        queue.clone(),
        Rc::downgrade(modules),
        is_server
    ));
    add!(GraphwarFunctionManager::new(queue.clone(), Rc::downgrade(modules)));
    add!(GraphwarTargetManager::new(handler, queue.clone(), Rc::downgrade(modules)));
    add!(GraphwarTeamManager::new(handler, queue.clone(), Rc::downgrade(modules)));
    add!(GraphwarLifeManager::new(handler, queue.clone()));
    add!(GraphwarObstacleManager::new(handler, queue.clone(), Rc::downgrade(modules)));
    add!(GraphwarTurnManager::new(handler, queue.clone(), Rc::downgrade(modules)));
    add!(GraphwarEffectManager::new(handler, queue.clone(), Rc::downgrade(modules)));
    add!(GraphwarModeManager::new(handler, queue.clone(), Rc::downgrade(modules)));
    add!(GraphwarGraphicsManager::new(handler, queue.clone(), Rc::downgrade(modules)));
    add!(GraphwarEntityEffectManager::new(handler, queue.clone(), Rc::downgrade(modules)));
    add!(GraphwarComputerPlayerManager::new(handler, queue.clone(), Rc::downgrade(modules)));
    if record_history {
        add!(FunctionHistoryRecorder::new(handler, queue.clone(), Rc::downgrade(modules)));
    }
    add!(GraphwarNameManager::new(handler, queue.clone(), Rc::downgrade(modules)));
    add!(GraphwarColorManager::new(handler, queue.clone(), Rc::downgrade(modules)));
    add!(GraphwarRankManager::new(handler, queue.clone(), Rc::downgrade(modules)));
}

impl GraphwarGameClient {
    /// Query the current TCP [`ConnectionState`](crate::graphwar_client_connection_handler::ConnectionState).
    pub fn get_connection_state(&self) -> crate::graphwar_client_connection_handler::ConnectionState {
        self.get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>()
            .borrow()
            .get_connection_state()
    }

    /// Close the active TCP connection via [`GraphwarClientConnectionHandler::disconnect`].
    pub fn disconnect(&self) {
        let handler = self.get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>();
        handler.borrow_mut().disconnect();
    }

    /// Run the 60 Hz fixed-step catch-up loop, ticking and pumping events while ticks are due.
    pub fn process(&mut self) {
        self.process_with(GraphwarTickHandler::should_tick, Self::process_events);
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_client__conn_facade_tests.rs"]
mod conn_facade_tests;

/// Saturating nanosecond difference `later - earlier` between two `(secs, nanos)` timestamps.
pub fn nanos_between(later: (u64, u32), earlier: (u64, u32)) -> u64 {
    let l = later.0 as u128 * 1_000_000_000 + later.1 as u128;
    let e = earlier.0 as u128 * 1_000_000_000 + earlier.1 as u128;
    l.saturating_sub(e).min(u64::MAX as u128) as u64
}

/// Add `d` nanoseconds to a `(secs, nanos)` timestamp with normalized carry.
pub fn add_nanos(base: (u64, u32), d: u64) -> (u64, u32) {
    let t = base.0 as u128 * 1_000_000_000 + base.1 as u128 + d as u128;
    ((t / 1_000_000_000) as u64, (t % 1_000_000_000) as u32)
}

impl GraphwarGameClient {
    /// Look up a registered manager `M` and return its cloned `Rc<RefCell<M>>` after releasing the container borrow.
    pub fn get_module<M: 'static>(&self) -> Rc<RefCell<M>> {
        self.modules.borrow().get_module::<M>().unwrap()
    }

    /// Advance [`GraphwarTickHandler`] by one 60 Hz step after releasing the container borrow.
    pub fn tick(&self) {
        let tick = self.get_module::<GraphwarTickHandler>();
        tick.borrow_mut().tick();
        #[cfg(not(feature = "player-build"))]
        if let Some(probe) = crate::_scaffold::replay::probe::observer(self) {
            probe.step();
        }
    }

    /// Send [`Self::update_function`] followed by a `FunctionFireRequest` for the first active local human player.
    pub fn fire_function(&mut self, function: &str) {
        #[cfg(not(feature = "player-build"))]
        {
            use crate::_scaffold::function_probe::{record_button, ButtonRequest};
            record_button(|| ButtonRequest::Fire(function.to_owned()));
        }
        use crate::graphwar_computer_player_manager::GraphwarComputerPlayerManager;
        use crate::graphwar_turn_manager::GraphwarTurnManager;
        self.update_function(function);
        let turns = self.get_module::<GraphwarTurnManager>();
        let turns = turns.borrow();
        let local = self.get_module::<GraphwarLocalPlayerManager>();
        let bots = self.get_module::<GraphwarComputerPlayerManager>();
        let players = turns.get_current_turn_players();
        for player_id in players {
            if !local.borrow().is_local_player(player_id) || bots.borrow().is_computer_player(player_id) {
                continue;
            }
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::FunctionFireRequest(
                    ge::FunctionFireRequestEvent { player_id },
                ));
            return;
        }
    }

    /// Queue a `FunctionUpdateRequest` for the first current-turn player that is local and not a bot.
    pub fn update_function(&mut self, function: &str) {
        use crate::graphwar_computer_player_manager::GraphwarComputerPlayerManager;
        use crate::graphwar_turn_manager::GraphwarTurnManager;
        let turns = self.get_module::<GraphwarTurnManager>();
        let turns = turns.borrow();
        let local = self.get_module::<GraphwarLocalPlayerManager>();
        let bots = self.get_module::<GraphwarComputerPlayerManager>();
        let players = turns.get_current_turn_players();
        for player_id in players {
            if !local.borrow().is_local_player(player_id) || bots.borrow().is_computer_player(player_id) {
                continue;
            }
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::FunctionUpdateRequest(
                    ge::FunctionUpdateRequestEvent {
                        player_id,
                        function: function.to_owned(),
                    },
                ));
            return;
        }
    }

    /// Queue a `NewBotRequest` with `level` if the client connection has an assigned `connection_id`.
    pub fn request_add_bot(&mut self, level: u32) {
        let handler = self.get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>();
        let handler = handler.borrow_mut();
        let Some(connection_id) = handler.connection_id else { return };
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::NewBotRequest(ge::NewBotRequestEvent {
                connection_id,
                level,
            }),
        );
    }

    /// Queue a `ChatMessageRequest` tagged with the local `connection_id` if connected.
    pub fn send_chat_message(&mut self, message: String) {
        let handler = self.get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>();
        let handler = handler.borrow_mut();
        let Some(connection_id) = handler.connection_id else { return };
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::ChatMessageRequest(ge::ChatMessageRequestEvent {
                entity_id: connection_id,
                message,
            }),
        );
    }

    /// Queue a `LockRequest` toggling the current room lock state in `GraphwarGameStateManager`.
    pub fn request_lock_change(&mut self) {
        use crate::graphwar_game_state_manager::GraphwarGameStateManager;
        let state = self.get_module::<GraphwarGameStateManager>();
        let state = state.borrow_mut();
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::LockRequest(ge::LockRequestEvent { lock: !state.lock }),
        );
    }

    /// Queue a `GameNameRequest` to change the room name.
    pub fn request_game_name_change(&mut self, game_name: &str) {
        self.event_queue.borrow_mut().add_event(
            GraphwarEvent::GameNameRequest(ge::GameNameRequestEvent {
                game_name: game_name.to_owned(),
            }),
        );
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_client__f3_landing_tests.rs"]
mod f3_landing_tests;

#[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
#[path = "../re/scaffold/live_runtime.rs"]
pub mod live_runtime;

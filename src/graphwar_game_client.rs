//! Client module registration, outbound requests and frame processing.

use std::{cell::RefCell, net::{SocketAddr, TcpStream}, rc::Rc};

use crate::{
    function_history_recorder::FunctionHistoryRecorder,
    graphwar_client_connection_handler::{GraphwarClientConnectionHandler, Transport},
    graphwar_color_manager::GraphwarColorManager,
    graphwar_computer_player_manager::GraphwarComputerPlayerManager,
    graphwar_effect_manager::GraphwarEffectManager, graphwar_entity_effect_manager::GraphwarEntityEffectManager,
    graphwar_event::{self as ge, GraphwarEvent},
    graphwar_event_handler::GraphwarEventHandler, graphwar_event_queue::GraphwarEventQueue,
    graphwar_function_manager::GraphwarFunctionManager,
    graphwar_game_recorder::GraphwarGameRecorder, graphwar_game_state_manager::GraphwarGameStateManager,
    graphwar_graphics_manager::GraphwarGraphicsManager, graphwar_life_manager::GraphwarLifeManager,
    graphwar_local_player_manager::GraphwarLocalPlayerManager,
    graphwar_mode_manager::GraphwarModeManager,
    graphwar_module_container::GraphwarModuleContainer,
    graphwar_name_manager::GraphwarNameManager, graphwar_obstacle_manager::GraphwarObstacleManager,
    graphwar_plane_pos_manager::GraphwarPlanePosManager,
    graphwar_player_config::GraphwarPlayerConfig, graphwar_player_manager::GraphwarPlayerManager,
    graphwar_rank_manager::GraphwarRankManager, graphwar_soldier_manager::SoldierTable,
    graphwar_target_manager::GraphwarTargetManager, graphwar_team_manager::GraphwarTeamManager,
    graphwar_tick_handler::GraphwarTickHandler, graphwar_turn_manager::GraphwarTurnManager,
};

/// Core game client owning the shared event queue, event handler, and 22-manager module container.
#[repr(C)]
pub struct GraphwarGameClient {
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub event_handler: GraphwarEventHandler,
    pub modules: Rc<RefCell<GraphwarModuleContainer>>,
}

impl GraphwarGameClient {
    pub fn new(addr: SocketAddr, config: Option<Rc<RefCell<GraphwarPlayerConfig>>>) -> Self {
        #[cfg(all(feature = "player-build", any(not(test), feature = "standalone")))]
        { Self::with_transport(addr, config) }
        #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
        { Self::with_transport::<TcpStream>(addr, config, None) }
    }
    #[cfg_attr(all(feature = "player-build", any(not(test), feature = "standalone")), inline(always))]
    pub fn with_transport<#[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))] Stream: Transport + Send + 'static>(
        addr: SocketAddr,
        config: Option<Rc<RefCell<GraphwarPlayerConfig>>>,
        #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
        level_override: Option<Box<dyn Fn() -> Option<u32>>>,
    ) -> Self {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let weak_modules = || Rc::downgrade(&modules);
        modules.borrow_mut().add_module(GraphwarTickHandler::new(&mut handler, queue.clone()));
        modules.borrow_mut().add_module(GraphwarClientConnectionHandler::<Stream>::new(&mut handler, queue.clone(), weak_modules(), addr));
        modules.borrow_mut().add_module(GraphwarLocalPlayerManager::new(&mut handler, queue.clone(), weak_modules(), config.clone(), #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))] level_override));
        modules.borrow_mut().add_module(GraphwarPlayerManager::new(&mut handler, queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(SoldierTable::new(&mut handler, queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(GraphwarPlanePosManager::new(&mut handler, queue.clone()));
        modules.borrow_mut().add_module(GraphwarGameStateManager::new(&mut handler, queue.clone(), weak_modules(), false));
        modules.borrow_mut().add_module(GraphwarFunctionManager::new(queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(GraphwarTargetManager::new(&mut handler, queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(GraphwarTeamManager::new(&mut handler, queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(GraphwarLifeManager::new(&mut handler, queue.clone()));
        modules.borrow_mut().add_module(GraphwarObstacleManager::new(&mut handler, queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(GraphwarTurnManager::new(&mut handler, queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(GraphwarEffectManager::new(&mut handler, queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(GraphwarModeManager::new(&mut handler, queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(GraphwarGraphicsManager::new(&mut handler, queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(GraphwarEntityEffectManager::new(&mut handler, queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(GraphwarComputerPlayerManager::new(&mut handler, queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(FunctionHistoryRecorder::new(&mut handler, queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(GraphwarNameManager::new(&mut handler, queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(GraphwarColorManager::new(&mut handler, queue.clone(), weak_modules()));
        modules.borrow_mut().add_module(GraphwarRankManager::new(&mut handler, queue.clone(), weak_modules()));
        Self {
            event_queue: queue,
            event_handler: handler,
            modules,
        }
    }

    /// Register the recorder while holding the container for the whole operation.
    pub fn start_game_recorder(&mut self) {
        self.modules.borrow_mut().add_module(GraphwarGameRecorder::new(
            &mut self.event_handler,
            self.event_queue.clone(),
            Rc::downgrade(&self.modules),
        ));
    }

    pub fn connect(&self) {
        let connection_handler = self.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
        let mut connection_handler = connection_handler.borrow_mut();
        connection_handler.connect();
    }
    #[cfg(all(feature = "player-build", any(not(test), feature = "standalone")))]
    pub fn wait_for_players(&mut self) { self.wait_for_players_with::<TcpStream>(Self::process, std::thread::sleep); }
    pub(crate) fn wait_for_players_with<S: Transport + Send + 'static>(&mut self, mut process: impl FnMut(&mut Self), mut sleep: impl FnMut(std::time::Duration)) {
        loop {
            let connection_handler = self.get_module::<GraphwarClientConnectionHandler<S>>();
            if let Some(connection_id) = connection_handler.borrow_mut().connection_id {
                let player_manager = self.get_module::<GraphwarPlayerManager>();
                let owned_ids = player_manager.borrow_mut().get_players_from_connection(connection_id);
                if !owned_ids.is_empty() {
                    return;
                }
            }

            // Only the handler reference survives the frame and the sleep.
            process(self);
            sleep(std::time::Duration::from_millis(1));
        }
    }

    /// Release the registry before shutting down the transport.
    pub fn disconnect(&self) {
        let connection_handler = self.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
        let mut connection_handler = connection_handler.borrow_mut();
        connection_handler.disconnect();
    }

    pub fn get_connection_state(&self) -> crate::graphwar_client_connection_handler::ConnectionState {
        let connection_handler = self.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
        let connection_handler = connection_handler.borrow();
        connection_handler.get_connection_state()
    }

    pub fn process(&mut self) { self.process_with(|| {}, Self::process_events); }
    pub(crate) fn process_with(&mut self, mut poll: impl FnMut(), mut pump: impl FnMut(&mut Self)) {
        let tick_handler = self.modules.borrow().get_module::<GraphwarTickHandler>().unwrap();
        poll();
        while tick_handler.borrow_mut().should_tick() {
            self.tick();
            pump(self);
            poll();
        }
    }
    pub fn tick(&self) {
        let tick_handler = self.modules.borrow().get_module::<GraphwarTickHandler>().unwrap();
        tick_handler.borrow_mut().tick();
        #[cfg(not(feature = "player-build"))]
        if let Some(probe) = crate::_scaffold::replay::probe::observer(self) {
            probe.step();
        }
    }

    pub fn subscribe_to_event(&mut self, name: &str, callback: Box<dyn FnMut(&GraphwarEvent)>) {
        self.event_handler.subscribe_to_event(name, callback);
    }

    pub fn get_module<M: 'static>(&self) -> Rc<RefCell<M>> {
        self.modules.borrow().get_module::<M>().unwrap()
    }

    pub fn fire_function(&mut self, function: &str) {
        #[cfg(not(feature = "player-build"))] record_button(|| ButtonRequest::Fire(function.to_owned()));
        self.update_function(function);
        let turn_manager = self.get_module::<GraphwarTurnManager>();
        let turn_manager = turn_manager.borrow();
        let local_player_manager = self.get_module::<GraphwarLocalPlayerManager>();
        let computer_player_manager = self.get_module::<GraphwarComputerPlayerManager>();
        let players = turn_manager.get_current_turn_players();
        for owner in players {
            if local_player_manager.borrow().is_local_player(owner) && !computer_player_manager.borrow().is_computer_player(owner) {
                self.event_queue.borrow_mut().add_event(GraphwarEvent::FunctionFireRequest(ge::FunctionFireRequestEvent { player_id: owner }));
                return;
            }
        }
    }

    pub fn update_function(&mut self, function: &str) {
        let turn_manager = self.get_module::<GraphwarTurnManager>();
        let turn_manager = turn_manager.borrow();
        let local_player_manager = self.get_module::<GraphwarLocalPlayerManager>();
        let computer_player_manager = self.get_module::<GraphwarComputerPlayerManager>();
        let players = turn_manager.get_current_turn_players();
        for owner in players {
            if local_player_manager.borrow().is_local_player(owner) && !computer_player_manager.borrow().is_computer_player(owner) {
                self.event_queue.borrow_mut().add_event(GraphwarEvent::FunctionUpdateRequest(ge::FunctionUpdateRequestEvent { player_id: owner, function: function.to_owned() }));
                return;
            }
        }
    }
    pub fn request_start_game(&mut self) {
        #[cfg(not(feature = "player-build"))] record_button(|| ButtonRequest::StartGame);
        self.event_queue.borrow_mut().add_event(GraphwarEvent::GameStartRequest(ge::GameStartRequestEvent {}));
    }

    pub fn request_change_team(&mut self, player_id: u32) {
        self.event_queue.borrow_mut().add_event(GraphwarEvent::ChangeTeamRequest(ge::ChangeTeamRequestEvent { player_id }));
    }

    pub fn request_remove_player(&mut self, player_id: u32) {
        self.event_queue.borrow_mut().add_event(GraphwarEvent::RemovePlayerRequest(ge::RemovePlayerRequestEvent { player_id }));
    }

    pub fn request_add_soldier(&mut self, player_id: u32) {
        self.event_queue.borrow_mut().add_event(GraphwarEvent::AddSoldierRequest(ge::AddSoldierRequestEvent { player_id }));
    }

    pub fn request_remove_soldier(&mut self, player_id: u32) {
        self.event_queue.borrow_mut().add_event(GraphwarEvent::RemoveSoldierRequest(ge::RemoveSoldierRequestEvent { player_id }));
    }

    pub fn request_axis_mode_change(&mut self) {
        self.event_queue.borrow_mut().add_event(GraphwarEvent::AxisModeChangeRequest(ge::AxisModeChangeRequestEvent {}));
    }

    pub fn request_function_mode_change(&mut self) {
        self.event_queue.borrow_mut().add_event(GraphwarEvent::FunctionModeChangeRequest(ge::FunctionModeChangeRequestEvent {}));
    }

    pub fn request_turn_mode_change(&mut self) {
        self.event_queue.borrow_mut().add_event(GraphwarEvent::TurnModeChangeRequest(ge::TurnModeChangeRequestEvent {}));
    }

    pub fn request_time_mode_change(&mut self) {
        self.event_queue.borrow_mut().add_event(GraphwarEvent::TimeModeChangeRequest(ge::TimeModeChangeRequestEvent {}));
    }

    pub fn request_game_name_change(&mut self, game_name: &str) {
        self.event_queue.borrow_mut().add_event(GraphwarEvent::GameNameRequest(ge::GameNameRequestEvent { game_name: game_name.to_owned() }));
    }

    pub fn request_lock_change(&mut self) {
        let game_state_manager = self.get_module::<GraphwarGameStateManager>();
        let state = game_state_manager.borrow_mut();
        self.event_queue.borrow_mut().add_event(GraphwarEvent::LockRequest(ge::LockRequestEvent { lock: !state.lock }));
    }

    /// A bot request needs the ID assigned by the room.
    pub fn request_add_bot(&mut self, level: u32) {
        let connection_handler = self.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
        if let Some(connection_id) = connection_handler.borrow_mut().connection_id {
            self.event_queue.borrow_mut().add_event(GraphwarEvent::NewBotRequest(ge::NewBotRequestEvent { connection_id, level }));
        };
    }

    pub fn send_chat_message(&mut self, message: String) {
        let connection_handler = self.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
        if let Some(connection_id) = connection_handler.borrow_mut().connection_id {
            self.event_queue.borrow_mut().add_event(GraphwarEvent::ChatMessageRequest(
                ge::ChatMessageRequestEvent { entity_id: connection_id, message },
            ));
        };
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
            self.event_handler
                .process_events_with(|event, _| probe.dispatched(&self.modules, event));
            #[cfg(test)]
            probe.pumped(self);
            return;
        }
        self.event_handler.process_events();
    }
}

#[cfg(not(feature = "player-build"))]
use crate::_scaffold::function_probe::{record_button, ButtonRequest};

/// Command key forwarded from the UI button bus to request starting the match.
pub const CMD_START_GAME: &str = "start_game";
/// Command key forwarded from the UI button bus to fire the current function.
pub const CMD_FIRE: &str = "fire";

#[cfg(all(feature = "player-build", any(not(test), feature = "standalone")))]
type Stream = TcpStream;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_client__conn_facade_tests.rs"]
mod conn_facade_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_client__f3_landing_tests.rs"]
mod f3_landing_tests;

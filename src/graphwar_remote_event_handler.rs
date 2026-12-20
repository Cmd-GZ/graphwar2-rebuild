//! Client-to-server request dispatch, server-to-client broadcast dispatch, and leader verification.

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::_scaffold::remote::{
    ClientRequestContext, ServerResponse, ServerResponseContext, StreamRequest,
};
pub use crate::_scaffold::remote::{
    assemble_remote_modules, assemble_server_remote_modules, ClientRemoteHost,
    ModuleContainerClientRemoteHost, ModuleContainerRemoteHost, ServerRemoteHost,
};
use crate::events::Event;
use crate::graphwar_color_manager::GraphwarColor;
use crate::graphwar_effect_manager::EffectType;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_game_state_manager::GraphwarGameState as GameState;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_team_manager::GraphwarTeam;
use crate::graphwar_turn_manager::TurnMode;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_remote_event_handler::*;

/// Stateless dispatcher for inbound client requests and server state broadcasts.
pub struct GraphwarRemoteEventHandler;

impl GraphwarRemoteEventHandler {
    /// Return `true` when the player table is non-empty and `connection_id` equals the minimum
    /// connection ID currently registered in `GraphwarPlayerManager`.
    pub fn is_leader(modules: &Weak<RefCell<GraphwarModuleContainer>>, connection_id: u32) -> bool {
        let manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(modules).unwrap();
        let manager = manager.borrow();
        manager.get_leader_connection_id() == Some(connection_id)
    }

    /// Dispatch a client-to-server [`GraphwarEvent`] against the live server module container,
    /// event queue, and reply stream.
    pub fn handle_client_remote_event<S: std::io::Write>(
        connection_id: u32,
        event: GraphwarEvent,
        stream: &mut crate::graphwar_stream_buffer::GraphwarStreamBuffer<S>,
        event_queue: &Rc<RefCell<crate::graphwar_event_queue::GraphwarEventQueue>>,
        modules: &Weak<RefCell<GraphwarModuleContainer>>,
    ) {
        let mut host = StreamRequest { stream, event_queue, modules };
        Self::dispatch_client_request(connection_id, event, &mut host);
    }

    /// Apply a server-to-client event across the 41 explicit broadcast arms and 33 diagnostic fallback arms.
    pub fn dispatch_server_response<H: ServerRemoteHost>(event: GraphwarEvent, host: &mut H) {
        match event {
            GraphwarEvent::TickReply(ge::TickReplyEvent { current_tick }) => {
                let state = host.gsm_get_state();
                if tick_reply_updates_tick(state) {
                    host.tick_handler_set_current_tick(current_tick);
                }
            }
            GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id }) => {
                host.push_event(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent {
                    connection_id,
                }));
            }
            GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent { connection_id: _, reason }) => {
                host.gsm_set_state(GameState::Disconnected);
                host.log_connection_removed(reason.as_deref());
                host.gsm_set_disconnection_reason(reason);
            }
            GraphwarEvent::BotAdded(ge::BotAddedEvent { connection_id: _, player_id, level }) => {
                let (elite_count, per_slot_individuals, limit) = bot_difficulty_params(level);
                host.computer_player_add(player_id, level, elite_count, per_slot_individuals, limit);
            }
            GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent { player_id, connection_id }) => {
                host.player_add(player_id, connection_id);
            }
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) => {
                host.push_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }));
            }
            GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent { soldier_id, player_id }) => {
                host.soldier_add(soldier_id, player_id);
            }
            GraphwarEvent::TargetInfo(ge::TargetInfoEvent { target_id }) => {
                host.target_add(target_id);
            }
            GraphwarEvent::TeamInfo(ge::TeamInfoEvent { entity_id, team }) => {
                host.team_add(entity_id, team);
            }
            GraphwarEvent::RemoveTeam(ge::RemoveTeamEvent { entity_id }) => {
                host.team_remove(entity_id);
            }
            GraphwarEvent::PosInfo(ge::PosInfoEvent { entity_id, pos_x, pos_y, radius }) => {
                host.plane_pos_set(entity_id, [pos_x, pos_y, radius]);
            }
            GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id, alive }) => {
                if !host.life_has_pending_death(entity_id) {
                    let current_tick = host.tick_handler_get_current_tick();
                    let death_tick = if alive { None } else { Some(current_tick) };
                    host.life_set_alive(entity_id, alive, death_tick);
                }
            }
            GraphwarEvent::LifeQueuedDeath(ge::LifeQueuedDeathEvent { entity_id, tick }) => {
                host.life_set_queued_death(entity_id, tick);
            }
            GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent { game_name }) => {
                host.gsm_set_name(game_name);
            }
            GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state }) => {
                host.gsm_set_state(game_state);
            }
            GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id }) => {
                host.gsm_report_fired_function(soldier_id);
            }
            GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent { owner_id, function, corrected_function }) => {
                host.function_set(owner_id, &function, corrected_function.as_deref());
            }
            GraphwarEvent::FunctionActive(ge::FunctionActiveEvent { owner_id, active_tick }) => {
                host.function_set_active_tick(owner_id, Some(active_tick));
            }
            GraphwarEvent::FunctionPoints(points) => Self::handle_function_points_event(points, host),
            GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}) => {
                host.obstacle_clear();
            }
            GraphwarEvent::AddObstacle(ge::AddObstacleEvent { pos_x, pos_y, radius }) => {
                host.obstacle_add(pos_x, pos_y, radius);
            }
            GraphwarEvent::DestroyObstacle(ge::DestroyObstacleEvent { pos_x, pos_y, radius }) => {
                if !host.obstacle_has_queued_destruction(pos_x, pos_y, radius) {
                    host.obstacle_destroy(pos_x, pos_y, radius);
                }
            }
            GraphwarEvent::QueueDestroyObstacle(ge::QueueDestroyObstacleEvent {
                pos_x,
                pos_y,
                radius,
                tick,
            }) => {
                host.obstacle_queue_destroy(pos_x, pos_y, radius, tick);
            }
            GraphwarEvent::TurnInfo(ge::TurnInfoEvent { player_id, soldier_id }) => {
                host.turn_set(player_id, soldier_id);
            }
            GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
                effect_id,
                pos_x,
                pos_y,
                effect_type,
                start_tick,
            }) => {
                host.effect_add(effect_id, (pos_x, pos_y), effect_type, start_tick);
            }
            GraphwarEvent::AxisModeInfo(ge::AxisModeInfoEvent { axis_mode }) => {
                host.mode_set_axis(axis_mode);
            }
            GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent { function_mode }) => {
                host.mode_set_function(function_mode);
            }
            GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent { turn_mode }) => {
                host.turn_set_mode(turn_mode);
            }
            GraphwarEvent::TimeModeInfo(ge::TimeModeInfoEvent { time_mode }) => {
                host.mode_set_time(time_mode);
            }
            GraphwarEvent::EndOfTurnInfo(ge::EndOfTurnInfoEvent { end_of_turn_tick, time_mode }) => {
                let tick = if time_mode == TimeMode::TimerInf { None } else { Some(end_of_turn_tick) };
                host.turn_set_end_of_turn_tick(tick);
            }
            GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent { entity_id, graphics_str }) => {
                host.graphics_set_skin(entity_id, graphics_str);
            }
            GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent { entity_id, graphics_str }) => {
                host.graphics_set_face(entity_id, graphics_str);
            }
            GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent { entity_id, graphics_str }) => {
                host.graphics_set_hat(entity_id, graphics_str);
            }
            GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent { entity_id, effect_type }) => {
                host.entity_effect_set(entity_id, effect_type);
            }
            GraphwarEvent::TurnLimitInfo(ge::TurnLimitInfoEvent { turn_limit }) => {
                host.gsm_set_turn_limit(turn_limit);
            }
            GraphwarEvent::TurnCountInfo(ge::TurnCountInfoEvent { turn_count }) => {
                host.gsm_set_turn_count(turn_count);
            }
            GraphwarEvent::NameInfo(ge::NameInfoEvent { entity_id, name }) => {
                host.name_set(entity_id, name);
            }
            GraphwarEvent::ColorInfo(ge::ColorInfoEvent { entity_id, color }) => {
                host.color_set(entity_id, color);
            }
            GraphwarEvent::RankInfo(ge::RankInfoEvent { entity_id, rank }) => {
                host.rank_set(entity_id, rank);
            }
            GraphwarEvent::LockInfo(ge::LockInfoEvent { lock }) => {
                host.gsm_set_lock(lock);
            }
            message @ GraphwarEvent::ChatMessage(_) => host.push_event(message),
            other => {
                host.log_unhandled_event(other.event());
            }
        }
    }

    /// Sample and clip a shot trajectory between `start_x` and `end_x` according to the owner's team.
    fn handle_function_points_event<H: ServerRemoteHost>(
        event: ge::FunctionPointsEvent,
        host: &mut H,
    ) {
        let ge::FunctionPointsEvent { owner_id, start_x, start_y, end_x } = event;
        let function = host.function_get(owner_id);
        let team = host.team_get(owner_id);
        let (Some(function), Some(team)) = (function, team) else {
            return;
        };
        let mode = host.mode_get_function();
        let mut points =
            host.calculate_function(&function, team, mode, start_x, start_y, FUNCTION_POINTS_STEP);
        match team {
            GraphwarTeam::Team1 => points.retain(|&(x, _)| start_x <= x && x <= end_x),
            GraphwarTeam::Team2 => points.retain(|&(x, _)| end_x <= x && x <= start_x),
        }
        host.function_set_points(owner_id, points);
    }

    /// Dispatch a server-to-client [`GraphwarEvent`] against the live client module container and event queue.
    pub fn handle_server_remote_event(
        event: GraphwarEvent,
        event_queue: &Rc<RefCell<crate::graphwar_event_queue::GraphwarEventQueue>>,
        modules: &Weak<RefCell<GraphwarModuleContainer>>,
    ) {
        let mut host = ServerResponse { event_queue, modules };
        Self::dispatch_server_response(event, &mut host);
    }

    /// Validate permissions/ownership and apply a client-to-server request across the 25 explicit
    /// request arms and 49 diagnostic fallback arms.
    pub fn dispatch_client_request<H: ClientRemoteHost>(
        connection_id: u32,
        event: GraphwarEvent,
        host: &mut H,
    ) {
        match event {
            GraphwarEvent::TickRequest(ge::TickRequestEvent {}) => {
                let current_tick = host.tick_handler_get_current_tick();
                host.stream_write_tick_reply(current_tick);
            }
            GraphwarEvent::NewConnectionRequest(ge::NewConnectionRequestEvent {
                major_version,
                minor_version: _,
            }) => {
                if major_version != REQUIRED_MAJOR_VERSION {
                    host.log_diagnostic(ClientRemoteLog::IncompatibleVersion);
                    host.push_event(GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
                        connection_id,
                        reason: Some(REASON_INCOMPATIBLE_VERSION.to_string()),
                    }));
                } else if host.ban_list_is_connection_banned(connection_id) {
                    host.push_event(GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
                        connection_id,
                        reason: Some(REASON_KICKED.to_string()),
                    }));
                } else {
                    host.push_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id }));
                }
            }
            GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent { connection_id: _, reason: _ }) => {
                host.push_event(GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
                    connection_id,
                    reason: None,
                }));
            }
            GraphwarEvent::NewPlayerRequest(ge::NewPlayerRequestEvent { connection_id: requested_id }) => {
                if requested_id != connection_id {
                    host.log_diagnostic(ClientRemoteLog::IncorrectId {
                        event: Event::NewPlayerRequest,
                        connection_id,
                        requested_id,
                    });
                } else if let Some(player_id) = host.gsm_request_new_player(connection_id) {
                    for _ in 0..INITIAL_PLAYER_SOLDIERS {
                        host.gsm_request_add_soldier(player_id);
                    }
                }
            }
            GraphwarEvent::NewBotRequest(ge::NewBotRequestEvent { connection_id: requested_id, level }) => {
                if host.is_leader(connection_id) {
                    if requested_id != connection_id {
                        host.log_diagnostic(ClientRemoteLog::IncorrectId {
                            event: Event::NewBotRequest,
                            connection_id,
                            requested_id,
                        });
                    } else if let Some(player_id) = host.gsm_request_new_player(connection_id) {
                        for _ in 0..INITIAL_PLAYER_SOLDIERS {
                            host.gsm_request_add_soldier(player_id);
                        }
                        host.push_event(GraphwarEvent::BotAdded(ge::BotAddedEvent {
                            connection_id,
                            player_id,
                            level,
                        }));
                    }
                }
            }
            GraphwarEvent::ChangeTeamRequest(ge::ChangeTeamRequestEvent { player_id }) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_change_team(player_id);
                }
            }
            GraphwarEvent::RemovePlayerRequest(ge::RemovePlayerRequestEvent { player_id }) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_remove_player(player_id);
                }
            }
            GraphwarEvent::AddSoldierRequest(ge::AddSoldierRequestEvent { player_id }) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_add_soldier(player_id);
                }
            }
            GraphwarEvent::RemoveSoldierRequest(ge::RemoveSoldierRequestEvent { player_id }) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_remove_soldier(player_id);
                }
            }
            GraphwarEvent::AxisModeChangeRequest(ge::AxisModeChangeRequestEvent {}) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_axis_mode_change();
                }
            }
            GraphwarEvent::FunctionModeChangeRequest(ge::FunctionModeChangeRequestEvent {}) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_function_mode_change();
                }
            }
            GraphwarEvent::TurnModeChangeRequest(ge::TurnModeChangeRequestEvent {}) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_turn_mode_change();
                }
            }
            GraphwarEvent::TimeModeChangeRequest(ge::TimeModeChangeRequestEvent {}) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_time_mode_change();
                }
            }
            GraphwarEvent::GameNameRequest(ge::GameNameRequestEvent { game_name }) => {
                if host.is_leader(connection_id) {
                    host.gsm_set_name(truncate_game_name(&game_name));
                }
            }
            GraphwarEvent::GameStartRequest(ge::GameStartRequestEvent {}) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_start_game();
                }
            }
            GraphwarEvent::FunctionFireRequest(ge::FunctionFireRequestEvent { player_id }) => {
                if let Some(owner_conn) = host.player_get_connection(player_id) {
                    if owner_conn == connection_id {
                        host.gsm_request_fire_function(player_id);
                    } else {
                        host.log_diagnostic(ClientRemoteLog::IncorrectPlayerId {
                            event: Event::FunctionFireRequest,
                            connection_id,
                            player_id,
                        });
                    }
                }
            }
            GraphwarEvent::FunctionUpdateRequest(ge::FunctionUpdateRequestEvent { player_id, function }) => {
                if let Some(owner_conn) = host.player_get_connection(player_id) {
                    if owner_conn == connection_id {
                        host.gsm_request_update_function(player_id, &function);
                    } else {
                        host.log_diagnostic(ClientRemoteLog::IncorrectPlayerId {
                            event: Event::FunctionUpdateRequest,
                            connection_id,
                            player_id,
                        });
                    }
                }
            }
            GraphwarEvent::FunctionsCalculated(ge::FunctionsCalculatedEvent {}) => {
                host.gsm_set_function_calculated(connection_id);
            }
            GraphwarEvent::SkinGraphicsRequest(ge::SkinGraphicsRequestEvent { entity_id, graphics_str }) => {
                if let Some(owner_conn) = host.player_get_connection(entity_id) {
                    if owner_conn == connection_id {
                        host.graphics_set_skin(entity_id, graphics_str.clone());
                        for soldier_id in host.soldier_get_by_owner(entity_id) {
                            host.graphics_set_skin(soldier_id, graphics_str.clone());
                        }
                    } else {
                        host.log_diagnostic(ClientRemoteLog::IncorrectPlayerId {
                            event: Event::SkinGraphicsRequest,
                            connection_id,
                            player_id: entity_id,
                        });
                    }
                }
            }
            GraphwarEvent::FaceGraphicsRequest(ge::FaceGraphicsRequestEvent { entity_id, graphics_str }) => {
                if let Some(owner_conn) = host.player_get_connection(entity_id) {
                    if owner_conn == connection_id {
                        host.graphics_set_face(entity_id, graphics_str.clone());
                        for soldier_id in host.soldier_get_by_owner(entity_id) {
                            host.graphics_set_face(soldier_id, graphics_str.clone());
                        }
                    } else {
                        host.log_diagnostic(ClientRemoteLog::IncorrectPlayerId {
                            event: Event::FaceGraphicsRequest,
                            connection_id,
                            player_id: entity_id,
                        });
                    }
                }
            }
            GraphwarEvent::HatGraphicsRequest(ge::HatGraphicsRequestEvent { entity_id, graphics_str }) => {
                if let Some(owner_conn) = host.player_get_connection(entity_id) {
                    if owner_conn == connection_id {
                        host.graphics_set_hat(entity_id, graphics_str.clone());
                        for soldier_id in host.soldier_get_by_owner(entity_id) {
                            host.graphics_set_hat(soldier_id, graphics_str.clone());
                        }
                    } else {
                        host.log_diagnostic(ClientRemoteLog::IncorrectPlayerId {
                            event: Event::HatGraphicsRequest,
                            connection_id,
                            player_id: entity_id,
                        });
                    }
                }
            }
            GraphwarEvent::NameRequest(ge::NameRequestEvent { entity_id, name }) => {
                if let Some(owner_conn) = host.player_get_connection(entity_id) {
                    if owner_conn == connection_id {
                        host.name_set(entity_id, name);
                    } else {
                        host.log_diagnostic(ClientRemoteLog::IncorrectPlayerId {
                            event: Event::NameRequest,
                            connection_id,
                            player_id: entity_id,
                        });
                    }
                }
            }
            GraphwarEvent::RankRequest(ge::RankRequestEvent { entity_id, rank }) => {
                if let Some(owner_conn) = host.player_get_connection(entity_id) {
                    if owner_conn == connection_id {
                        host.rank_set(entity_id, rank);
                    } else {
                        host.log_diagnostic(ClientRemoteLog::IncorrectPlayerId {
                            event: Event::RankRequest,
                            connection_id,
                            player_id: entity_id,
                        });
                    }
                }
            }
            GraphwarEvent::LockRequest(ge::LockRequestEvent { lock }) => {
                if host.is_leader(connection_id) {
                    host.gsm_set_lock(lock);
                }
            }
            GraphwarEvent::ChatMessageRequest(ge::ChatMessageRequestEvent { entity_id, message }) => {
                if entity_id != connection_id {
                    host.log_diagnostic(ClientRemoteLog::IncorrectId {
                        event: Event::ChatMessageRequest,
                        connection_id,
                        requested_id: entity_id,
                    });
                } else {
                    host.push_event(GraphwarEvent::ChatMessage(ge::ChatMessageEvent {
                        entity_id: connection_id,
                        message,
                    }));
                }
            }
            other => {
                host.log_diagnostic(ClientRemoteLog::UnhandledEvent { event: other.event() });
            }
        }
    }
}

/// Ascending wire discriminants of the 25 explicit client-to-server request arms.
pub const EXPLICIT_CLIENT_TAGS: [u16; 25] = [
    1, 4, 6, 8, 9, 11, 12, 16, 17, 18, 19, 20, 21, 22, 31, 32, 34, 38, 50, 52, 54, 59, 66, 68, 70,
];

/// Required `major_version` string checked on `NewConnectionRequest`.
pub const REQUIRED_MAJOR_VERSION: &str = "2.0";

/// Disconnect reason sent when `NewConnectionRequest.major_version` mismatches.
pub const REASON_INCOMPATIBLE_VERSION: &str = "Incompatible version.";

/// Disconnect reason sent when a connecting client is in `GraphwarBanList`.
pub const REASON_KICKED: &str = "You have been kicked.";

/// Maximum room name length in Unicode scalar values for `GameNameRequest`.
pub const GAME_NAME_MAX_CHARS: usize = 12;

/// Number of initial soldiers spawned per new player or bot in `Setup` state.
pub const INITIAL_PLAYER_SOLDIERS: usize = 2;

/// Truncate a requested room name to at most [`GAME_NAME_MAX_CHARS`] Unicode scalar values.
pub fn truncate_game_name(name: &str) -> String {
    let mut out = name.to_string();
    if let Some((byte_idx, _)) = out.char_indices().nth(GAME_NAME_MAX_CHARS) {
        out.truncate(byte_idx);
    }
    out
}

/// Ascending wire discriminants of the 41 explicit server-to-client broadcast arms.
pub const EXPLICIT_SERVER_TAGS: [u16; 41] = [
    2, 5, 6, 10, 13, 14, 15, 23, 24, 25, 26, 27, 28, 29, 30, 33, 35, 36, 37, 39, 40, 41, 42, 43,
    44, 45, 46, 47, 48, 49, 51, 53, 55, 56, 57, 58, 60, 61, 67, 69, 71,
];

/// Trajectory sampling step passed to `GraphwarShotCalculator::calculate_function` on `FunctionPoints`.
pub const FUNCTION_POINTS_STEP: f64 = crate::SERVER_STEP;

/// Guard determining whether `TickReply` updates `GraphwarTickHandler::current_tick`:
/// suppressed during `SynchronizingResults` and `ExecutingResults`.
pub const fn tick_reply_updates_tick(state: GameState) -> bool {
    let disc = match state {
        GameState::Connecting => 0u8,
        GameState::Setup => 1,
        GameState::WaitingForFunctions => 2,
        GameState::CalculatingResults => 3,
        GameState::SynchronizingResults => 4,
        GameState::ExecutingResults => 5,
        GameState::EndingGame => 6,
        GameState::Disconnected => 7,
    };
    (disc & 6) != 4
}

/// Map `BotAdded.level` into `(elite_count, per_slot_individuals, limit)`.
pub const fn bot_difficulty_params(level: u32) -> (u32, u32, u32) {
    (
        crate::graphwar_computer_player_manager::elite_for_level(level),
        crate::graphwar_computer_player_manager::PER_SLOT_INDIVIDUALS,
        crate::graphwar_computer_player_manager::limit_for_level(level),
    )
}

impl<H: ServerResponseContext> ServerRemoteHost for H {
    fn push_event(&mut self, event: GraphwarEvent) {
        self.queue().borrow_mut().add_event(event);
    }

    fn log_connection_removed(&mut self, reason: Option<&str>) {
        self.report(ServerRemoteLog::ConnectionRemoved(reason));
    }

    fn log_unhandled_event(&mut self, event: Event) {
        self.report(ServerRemoteLog::UnhandledEvent(event));
    }

    fn tick_handler_get_current_tick(&mut self) -> u32 {
        let m = self.get_module::<crate::graphwar_tick_handler::GraphwarTickHandler>();
        let tick = m.borrow().current_tick();
        tick
    }

    fn tick_handler_set_current_tick(&mut self, tick: u32) {
        let m = self.get_module::<crate::graphwar_tick_handler::GraphwarTickHandler>();
        m.borrow_mut().set_tick(tick);
    }

    fn gsm_get_state(&mut self) -> GameState {
        let m = self.get_module::<crate::game::GraphwarGameStateManager>();
        let state = m.borrow().game_state();
        state
    }

    fn gsm_set_state(&mut self, state: GameState) {
        self.game_state_manager().borrow_mut().set_state(state);
    }

    fn gsm_set_disconnection_reason(&mut self, reason: Option<String>) {
        self.game_state_manager()
            .borrow_mut()
            .set_disconnect_reason(reason);
    }

    fn gsm_set_name(&mut self, name: String) {
        self.game_state_manager().borrow_mut().set_name(name);
    }

    fn gsm_report_fired_function(&mut self, soldier_id: u32) {
        self.game_state_manager()
            .borrow_mut()
            .report_fired_function(soldier_id);
    }

    fn gsm_set_turn_limit(&mut self, turn_limit: Option<u32>) {
        self.game_state_manager()
            .borrow_mut()
            .set_turn_limit(turn_limit);
    }

    fn gsm_set_turn_count(&mut self, turn_count: u32) {
        self.game_state_manager()
            .borrow_mut()
            .set_turn_count(turn_count);
    }

    fn gsm_set_lock(&mut self, lock: bool) {
        self.game_state_manager().borrow_mut().set_lock(lock);
    }

    fn computer_player_add(
        &mut self,
        player_id: u32,
        level: u32,
        elite_count: u32,
        per_slot_individuals: u32,
        limit: u32,
    ) {
        use crate::graphwar_computer_player_manager::{ComputerPlayers, NewBot};
        let bots = self.get_module::<ComputerPlayers>();
        match self.bot_name_index() {
            Some(word) => bots.borrow_mut().add_with_name_word(
                NewBot::with_params(player_id, level, elite_count, per_slot_individuals, limit),
                word,
            ),
            None => bots.borrow_mut().add_computer_player(
                player_id, level, elite_count, per_slot_individuals, limit,
            ),
        }
    }

    fn player_add(&mut self, player_id: u32, connection_id: u32) {
        let pm = self.get_module::<crate::graphwar_player_manager::GraphwarPlayerManager>();
        pm.borrow_mut().add_player(player_id, connection_id);
    }

    fn soldier_add(&mut self, soldier_id: u32, player_id: u32) {
        let sm = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        sm.borrow_mut().add_soldier(soldier_id, player_id);
    }

    fn target_add(&mut self, target_id: u32) {
        let tm = self.get_module::<crate::graphwar_target_manager::GraphwarTargetManager>();
        tm.borrow_mut().add_target(target_id);
    }

    fn team_add(&mut self, entity_id: u32, team: GraphwarTeam) {
        self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>()
            .borrow_mut().add_to_team(entity_id, team);
    }

    fn team_remove(&mut self, entity_id: u32) {
        self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>()
            .borrow_mut().remove_from_team(entity_id);
    }

    fn team_get(&mut self, entity_id: u32) -> Option<GraphwarTeam> {
        let tm = self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>();
        let team = tm.borrow().get_team(entity_id);
        team
    }

    fn plane_pos_set(&mut self, entity_id: u32, pos: [f64; 3]) {
        let pm = self.get_module::<crate::graphwar_plane_pos_manager::GraphwarPlanePosManager>();
        pm.borrow().set_position(entity_id, pos.into());
    }

    fn life_has_pending_death(&mut self, entity_id: u32) -> bool {
        let lm = self.get_module::<crate::graphwar_life_manager::LifeState>();
        let queued = lm.borrow().has_pending_entity(entity_id);
        queued
    }

    fn life_set_alive(&mut self, entity_id: u32, alive: bool, death_tick: Option<u32>) {
        self.get_module::<crate::graphwar_life_manager::LifeState>()
            .borrow_mut().set_alive(entity_id, alive, death_tick);
    }

    fn life_set_queued_death(&mut self, entity_id: u32, tick: u32) {
        self.get_module::<crate::graphwar_life_manager::LifeState>()
            .borrow_mut().set_queued_death(entity_id, tick);
    }

    fn function_set(&mut self, owner_id: u32, function: &str, corrected_function: Option<&str>) {
        let fm = self.get_module::<crate::graphwar_function_manager::GraphwarFunctionManager>();
        fm.borrow_mut()
            .set_function(owner_id, function, corrected_function);
    }

    fn function_get(&mut self, owner_id: u32) -> Option<crate::math_function::MathFunction> {
        let fm = self.get_module::<crate::graphwar_function_manager::GraphwarFunctionManager>();
        let function = fm.borrow().get_function(owner_id);
        function
    }

    fn function_set_active_tick(&mut self, owner_id: u32, active_tick: Option<u32>) {
        let fm = self.get_module::<crate::graphwar_function_manager::GraphwarFunctionManager>();
        fm.borrow_mut()
            .set_function_active_tick(owner_id, active_tick);
    }

    fn function_set_points(&mut self, owner_id: u32, points: Vec<(f64, f64)>) {
        let fm = self.get_module::<crate::graphwar_function_manager::GraphwarFunctionManager>();
        fm.borrow_mut().set_function_points(owner_id, Some(points));
    }

    fn obstacle_clear(&mut self) {
        self.get_module::<crate::graphwar_obstacle_manager::GraphwarObstacleManager>()
            .borrow().clear_obstacles();
    }

    fn obstacle_add(&mut self, pos_x: f64, pos_y: f64, radius: f64) {
        self.get_module::<crate::graphwar_obstacle_manager::GraphwarObstacleManager>()
            .borrow().add_obstacle([pos_x, pos_y], radius);
    }

    fn obstacle_has_queued_destruction(&mut self, pos_x: f64, pos_y: f64, radius: f64) -> bool {
        self.get_module::<crate::graphwar_obstacle_manager::GraphwarObstacleManager>()
            .borrow().is_destruction_queued([pos_x, pos_y], radius)
    }

    fn obstacle_destroy(&mut self, pos_x: f64, pos_y: f64, radius: f64) {
        self.get_module::<crate::graphwar_obstacle_manager::GraphwarObstacleManager>()
            .borrow().destroy_obstacle([pos_x, pos_y], radius);
    }

    fn obstacle_queue_destroy(&mut self, pos_x: f64, pos_y: f64, radius: f64, tick: u32) {
        self.get_module::<crate::graphwar_obstacle_manager::GraphwarObstacleManager>()
            .borrow_mut().queue_destroy_obstacle([pos_x, pos_y], radius, tick);
    }

    fn turn_set(&mut self, player_id: u32, soldier_id: u32) {
        self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>()
            .borrow_mut().set_turn(player_id, soldier_id);
    }

    fn turn_set_mode(&mut self, mode: TurnMode) {
        self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>()
            .borrow_mut().set_turn_mode(mode);
    }

    fn turn_set_end_of_turn_tick(&mut self, end_of_turn_tick: Option<u32>) {
        self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>()
            .borrow_mut().set_end_of_turn_tick(
                u32::from(end_of_turn_tick.is_some()), end_of_turn_tick.unwrap_or(0),
            );
    }

    fn effect_add(
        &mut self,
        effect_id: u32,
        pos: (f64, f64),
        effect_type: EffectType,
        start_tick: u32,
    ) {
        let em = self.get_module::<crate::graphwar_effect_manager::GraphwarEffectManager>();
        em.borrow_mut().add_effect(effect_id, pos, effect_type, start_tick);
    }

    fn mode_set_axis(&mut self, mode: AxisMode) {
        self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>()
            .borrow_mut().set_axis_mode(mode);
    }

    fn mode_set_function(&mut self, mode: FunctionMode) {
        self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>()
            .borrow_mut().set_function_mode(mode);
    }

    fn mode_get_function(&mut self) -> FunctionMode {
        let mm = self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>();
        let mode = mm.borrow().get_function_mode();
        mode
    }

    fn mode_set_time(&mut self, mode: TimeMode) {
        self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>()
            .borrow_mut().set_time_mode(mode);
    }

    fn graphics_set_skin(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        gm.borrow_mut().set_skin_graphics(entity_id, graphics_str);
    }

    fn graphics_set_face(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        gm.borrow_mut().set_face_graphics(entity_id, graphics_str);
    }

    fn graphics_set_hat(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        gm.borrow_mut().set_hat_graphics(entity_id, graphics_str);
    }

    fn entity_effect_set(&mut self, entity_id: u32, effect_type: EffectType) {
        let eem =
            self.get_module::<crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager>();
        eem.borrow_mut().set_entity_effect(entity_id, effect_type);
    }

    fn name_set(&mut self, entity_id: u32, name: String) {
        let nm = self.get_module::<crate::graphwar_name_manager::GraphwarNameManager>();
        nm.borrow_mut().set_name(entity_id, name);
    }

    fn color_set(&mut self, entity_id: u32, color: GraphwarColor) {
        let cm = self.get_module::<crate::graphwar_color_manager::GraphwarColorManager>();
        cm.borrow_mut().set_color(entity_id, color);
    }

    fn rank_set(&mut self, entity_id: u32, rank: Option<u32>) {
        use crate::graphwar_rank_manager::GraphwarRankManager;

        let rm = self.get_module::<GraphwarRankManager>();
        rm.borrow_mut().set_rank(entity_id, rank);
    }
}

/// Diagnostic log kinds emitted by `handle_server_remote_event`.
pub enum ServerRemoteLog<'a> {
    ConnectionRemoved(Option<&'a str>),
    UnhandledEvent(Event),
}

impl ServerRemoteLog<'_> {
    pub fn format_line(&self, utc: &str) -> String {
        let prefix = format!("[{utc}] src/graphwar_remote_event_handler.rs");
        match self {
            Self::ConnectionRemoved(reason) => format!("{prefix}:465 - {reason:?}"),
            Self::UnhandledEvent(event) => format!(
                r#"{prefix}:129 - Server event handler can't handle event "Discriminant({})"."#,
                event.wire_tag(),
            ),
        }
    }
}

/// Diagnostic log kinds emitted by `handle_client_remote_event`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ClientRemoteLog {
    /// Unhandled inbound event discriminant (line 77).
    UnhandledEvent { event: Event },
    /// Client `NewConnectionRequest` major version mismatch (line 155).
    IncompatibleVersion,
    /// Mismatched connection ID in `NewPlayerRequest`, `NewBotRequest`, or `ChatMessageRequest`.
    IncorrectId {
        event: Event,
        connection_id: u32,
        requested_id: u32,
    },
    /// Request targeting a player not owned by `connection_id`.
    IncorrectPlayerId {
        event: Event,
        connection_id: u32,
        player_id: u32,
    },
}

impl ClientRemoteLog {
    /// Format a diagnostic line matching the original stdout log template.
    pub fn format_line(&self, utc: &str) -> String {
        let prefix = format!("[{utc}] src/graphwar_remote_event_handler.rs:{}", self.source_line());
        match self {
            Self::IncompatibleVersion => prefix,
            Self::UnhandledEvent { event } => format!(
                r#"{prefix} - Client event handler can't handle event "Discriminant({})"."#,
                event.wire_tag(),
            ),
            Self::IncorrectId { connection_id, requested_id, .. } => format!(
                r#"{prefix} - Client "{connection_id}" sent request with incorrect id "{requested_id}"."#,
            ),
            Self::IncorrectPlayerId { connection_id, player_id, .. } => format!(
                r#"{prefix} - Client "{connection_id}" sent request with incorrect player id "{player_id}"."#,
            ),
        }
    }

    /// Original source line number in `src/graphwar_remote_event_handler.rs` for each log site.
    pub const fn source_line(&self) -> u32 {
        match self {
            ClientRemoteLog::UnhandledEvent { .. } => 77,
            ClientRemoteLog::IncompatibleVersion => 155,
            ClientRemoteLog::IncorrectId { event, .. } => match event {
                Event::NewPlayerRequest => 175,
                Event::NewBotRequest => 193,
                Event::ChatMessageRequest => 437,
                _ => 0,
            },
            ClientRemoteLog::IncorrectPlayerId { event, .. } => match event {
                Event::FunctionFireRequest => 216,
                Event::FunctionUpdateRequest => 233,
                Event::NameRequest => 326,
                Event::SkinGraphicsRequest => 349,
                Event::FaceGraphicsRequest => 372,
                Event::HatGraphicsRequest => 395,
                Event::RankRequest => 417,
                _ => 0,
            },
        }
    }
}

impl<H: ClientRequestContext> ClientRemoteHost for H {
    fn stream_write_tick_reply(&mut self, current_tick: u32) {
        self.reply(current_tick);
    }

    fn push_event(&mut self, event: GraphwarEvent) {
        if let Some(trace) = self.trace() {
            trace.pushed_client_events.push(event.clone());
        }
        self.queue().borrow_mut().add_event(event);
    }

    fn log_diagnostic(&mut self, log: ClientRemoteLog) {
        if let Some(trace) = self.trace() {
            trace.diagnostics.push(log);
        } else {
            println!("{}", log.format_line(&chrono::Utc::now().to_string()));
        }
    }

    fn is_leader(&mut self, connection_id: u32) -> bool {
        GraphwarRemoteEventHandler::is_leader(self.registry(), connection_id)
    }

    fn tick_handler_get_current_tick(&mut self) -> u32 {
        let th = self.get_module::<crate::graphwar_tick_handler::GraphwarTickHandler>();
        let tick = th.borrow().current_tick();
        tick
    }

    fn ban_list_is_connection_banned(&mut self, connection_id: u32) -> bool {
        let bl = self.get_module::<crate::graphwar_ban_list::GraphwarBanList>();
        let banned = bl.borrow().is_connection_banned(connection_id);
        banned
    }

    fn player_get_connection(&mut self, player_id: u32) -> Option<u32> {
        let pm = self.get_module::<crate::graphwar_player_manager::GraphwarPlayerManager>();
        let conn = pm.borrow().get_player_connection_id(player_id);
        conn
    }

    fn soldier_get_by_owner(&mut self, owner_id: u32) -> Vec<u32> {
        let sm = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        let owned = sm.borrow().get_soldiers_from_owner(owner_id);
        owned
    }

    fn gsm_request_new_player(&mut self, connection_id: u32) -> Option<u32> {
        if let Some(trace) = self.trace() {
            trace.pending_new_player_requests.push(connection_id);
        }
        self.game_state_manager().borrow_mut().request_new_player(connection_id)
    }

    fn gsm_request_add_soldier(&mut self, player_id: u32) {
        let manager = self.game_state_manager();
        if let Some(trace) = self.trace() {
            if manager.borrow().game_state() == GameState::Setup {
                trace.pending_add_soldier_requests.push(player_id);
            }
        }
        manager.borrow_mut().request_add_soldier(player_id);
    }

    fn gsm_request_change_team(&mut self, player_id: u32) {
        self.game_state_manager().borrow_mut().request_change_team(player_id);
    }

    fn gsm_request_remove_player(&mut self, player_id: u32) {
        self.game_state_manager().borrow_mut().request_remove_player(player_id);
    }

    fn gsm_request_remove_soldier(&mut self, player_id: u32) {
        self.game_state_manager()
            .borrow_mut()
            .request_remove_soldier(player_id);
    }

    fn gsm_request_axis_mode_change(&mut self) {
        self.game_state_manager().borrow_mut().request_axis_mode_change();
    }

    fn gsm_request_function_mode_change(&mut self) {
        self.game_state_manager().borrow_mut().request_function_mode_change();
    }

    fn gsm_request_turn_mode_change(&mut self) {
        self.game_state_manager().borrow_mut().request_turn_mode_change();
    }

    fn gsm_request_time_mode_change(&mut self) {
        self.game_state_manager().borrow_mut().request_time_mode_change();
    }

    fn gsm_set_name(&mut self, game_name: String) {
        self.game_state_manager().borrow_mut().set_name(game_name);
    }

    fn gsm_request_start_game(&mut self) {
        let manager = self.game_state_manager();
        let mut manager = manager.borrow_mut();
        match self.trace() {
            Some(trace) => trace.trace_start_request(&mut manager),
            None => manager.request_start_game(),
        }
    }

    fn gsm_request_fire_function(&mut self, player_id: u32) {
        if self
            .game_state_manager()
            .borrow_mut()
            .request_fire_function(player_id)
        {
            if let Some(trace) = self.trace() {
                trace.auto_fire_triggers += 1;
            }
        }
    }

    fn gsm_request_update_function(&mut self, player_id: u32, function: &str) {
        if let Some(trace) = self.trace() {
            trace.pending_function_updates.push((player_id, function.to_string()));
        }
        self.game_state_manager()
            .borrow_mut()
            .request_update_function(player_id, function);
    }

    fn gsm_set_function_calculated(&mut self, connection_id: u32) {
        let manager = self.game_state_manager();
        let mut manager = manager.borrow_mut();
        match self.trace() {
            Some(trace) => trace.trace_results_ack(&mut manager, connection_id),
            None => manager.set_function_calculated(connection_id),
        }
    }

    fn gsm_set_lock(&mut self, lock: bool) {
        self.game_state_manager().borrow_mut().set_lock(lock);
    }

    fn graphics_set_skin(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        gm.borrow_mut().set_skin_graphics(entity_id, graphics_str);
    }

    fn graphics_set_face(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        gm.borrow_mut().set_face_graphics(entity_id, graphics_str);
    }

    fn graphics_set_hat(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        gm.borrow_mut().set_hat_graphics(entity_id, graphics_str);
    }

    fn name_set(&mut self, entity_id: u32, name: String) {
        let nm = self.get_module::<crate::graphwar_name_manager::GraphwarNameManager>();
        nm.borrow_mut().set_name(entity_id, name);
    }

    fn rank_set(&mut self, entity_id: u32, rank: Option<u32>) {
        use crate::graphwar_rank_manager::GraphwarRankManager;

        let rm = self.get_module::<GraphwarRankManager>();
        rm.borrow_mut().set_rank(entity_id, rank);
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_remote_event_handler__leader_tests.rs"]
mod leader_tests;

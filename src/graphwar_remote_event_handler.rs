//! Client-to-server request dispatch, server-to-client broadcast dispatch, and leader verification.

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::_scaffold::remote::{ClientRequestContext, StreamRequest};
#[cfg(not(feature = "player-build"))]
use crate::_scaffold::remote::server_probe;
#[cfg(not(feature = "player-build"))]
pub use crate::_scaffold::remote::ModuleContainerRemoteHost;
pub use crate::_scaffold::remote::{
    assemble_remote_modules, assemble_server_remote_modules, ClientRemoteHost,
    ModuleContainerClientRemoteHost,
};
use crate::events::Event;
use crate::graphwar_color_manager::GraphwarColorManager;
use crate::graphwar_computer_player_manager::GraphwarComputerPlayerManager;
use crate::graphwar_effect_manager::GraphwarEffectManager;
use crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_function_manager::GraphwarFunctionManager;
use crate::graphwar_game_state_manager::{GraphwarGameState as GameState, GraphwarGameStateManager};
use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
use crate::graphwar_life_manager::GraphwarLifeManager;
use crate::graphwar_mode_manager::{GraphwarModeManager, TimeMode};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_name_manager::GraphwarNameManager;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_rank_manager::GraphwarRankManager;
use crate::graphwar_shot_calculator::GraphwarShotCalculator;
use crate::graphwar_soldier_manager::GraphwarSoldierManager;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::graphwar_turn_manager::GraphwarTurnManager;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_remote_event_handler::*;

macro_rules! manager {
    ($modules:expr, $kind:ident) => {{
        #[cfg(not(feature = "player-build"))]
        server_probe::lookup(stringify!($kind));
        GraphwarModuleContainer::get_module_wk::<$kind>($modules).unwrap()
    }};
}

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

    fn handle_function_points_event(
        event: ge::FunctionPointsEvent,
        modules: &Weak<RefCell<GraphwarModuleContainer>>,
    ) {
        let ge::FunctionPointsEvent {
            owner_id,
            start_x,
            start_y,
            end_x,
        } = event;
        let functions = manager!(modules, GraphwarFunctionManager);
        let mut functions = functions.borrow_mut();
        let function = functions.get_function(owner_id);
        let team = manager!(modules, GraphwarTeamManager)
            .borrow()
            .get_team(owner_id);
        let (Some(function), Some(team)) = (function, team) else {
            return;
        };
        let mode = manager!(modules, GraphwarModeManager)
            .borrow()
            .get_function_mode();
        let mut points = GraphwarShotCalculator::calculate_function(
            &function,
            team == GraphwarTeam::Team2,
            mode,
            start_x,
            start_y,
            FUNCTION_POINTS_STEP,
        );
        #[cfg(not(feature = "player-build"))]
        server_probe::sampled(&mut points);
        match team {
            GraphwarTeam::Team1 => points.retain(|&(x, _)| start_x <= x && x <= end_x),
            GraphwarTeam::Team2 => points.retain(|&(x, _)| end_x <= x && x <= start_x),
        }
        functions.set_function_points(owner_id, Some(points));
    }

    /// Apply a broadcast to the receiving client.
    pub fn handle_server_remote_event(
        event: GraphwarEvent,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        modules: &Weak<RefCell<GraphwarModuleContainer>>,
    ) {
        match event {
            GraphwarEvent::TickReply(ge::TickReplyEvent { current_tick }) => {
                let clock = manager!(modules, GraphwarTickHandler);
                let state = manager!(modules, GraphwarGameStateManager)
                    .borrow()
                    .game_state();
                if tick_reply_updates_tick(state) {
                    clock.borrow_mut().set_tick(current_tick);
                }
            }
            GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id }) => {
                event_queue
                    .borrow_mut()
                    .add_event(GraphwarEvent::ConnectedToServer(
                        ge::ConnectedToServerEvent { connection_id },
                    ));
            }
            GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent { reason, .. }) => {
                let game = manager!(modules, GraphwarGameStateManager);
                game.borrow_mut().set_state(GameState::Disconnected);
                ServerRemoteLog::ConnectionRemoved(reason.as_deref()).emit();
                game.borrow_mut().set_disconnect_reason(reason);
            }
            GraphwarEvent::BotAdded(ge::BotAddedEvent {
                player_id, level, ..
            }) => {
                let (elite, individuals, limit) = bot_difficulty_params(level);
                manager!(modules, GraphwarComputerPlayerManager)
                    .borrow_mut()
                    .add_computer_player(player_id, level, elite, individuals, limit);
            }
            GraphwarEvent::PlayerInfo(e) => {
                manager!(modules, GraphwarPlayerManager)
                    .borrow_mut()
                    .add_player(e.player_id, e.connection_id);
            }
            e @ (GraphwarEvent::EntityRemoved(_) | GraphwarEvent::ChatMessage(_)) => {
                event_queue.borrow_mut().add_event(e);
            }
            GraphwarEvent::SoldierInfo(e) => {
                manager!(modules, GraphwarSoldierManager)
                    .borrow_mut()
                    .add_soldier(e.soldier_id, e.player_id);
            }
            GraphwarEvent::TargetInfo(e) => {
                manager!(modules, GraphwarTargetManager)
                    .borrow_mut()
                    .add_target(e.target_id);
            }
            GraphwarEvent::TeamInfo(e) => {
                manager!(modules, GraphwarTeamManager)
                    .borrow_mut()
                    .add_to_team(e.entity_id, e.team);
            }
            GraphwarEvent::RemoveTeam(e) => {
                manager!(modules, GraphwarTeamManager)
                    .borrow_mut()
                    .remove_from_team(e.entity_id);
            }
            GraphwarEvent::PosInfo(e) => {
                manager!(modules, GraphwarPlanePosManager)
                    .borrow_mut()
                    .set_position(e.entity_id, [e.pos_x, e.pos_y, e.radius].into());
            }
            GraphwarEvent::LifeInfo(e) => {
                let life = manager!(modules, GraphwarLifeManager);
                if !life.borrow().has_pending_entity(e.entity_id) {
                    let tick = manager!(modules, GraphwarTickHandler)
                        .borrow_mut()
                        .current_tick();
                    life.borrow_mut()
                        .set_alive(e.entity_id, e.alive, (!e.alive).then_some(tick));
                }
            }
            GraphwarEvent::LifeQueuedDeath(e) => {
                manager!(modules, GraphwarLifeManager)
                    .borrow_mut()
                    .set_queued_death(e.entity_id, e.tick);
            }
            GraphwarEvent::GameNameInfo(e) => {
                manager!(modules, GraphwarGameStateManager)
                    .borrow_mut()
                    .set_name(e.game_name);
            }
            GraphwarEvent::GameStateInfo(e) => {
                manager!(modules, GraphwarGameStateManager)
                    .borrow_mut()
                    .set_state(e.game_state);
            }
            GraphwarEvent::FunctionFire(e) => {
                manager!(modules, GraphwarGameStateManager)
                    .borrow_mut()
                    .report_fired_function(e.soldier_id);
            }
            GraphwarEvent::FunctionInfo(e) => {
                manager!(modules, GraphwarFunctionManager)
                    .borrow_mut()
                    .set_function(e.owner_id, &e.function, e.corrected_function.as_deref());
            }
            GraphwarEvent::FunctionActive(e) => {
                manager!(modules, GraphwarFunctionManager)
                    .borrow_mut()
                    .set_function_active_tick(e.owner_id, Some(e.active_tick));
            }
            GraphwarEvent::FunctionPoints(event) => {
                Self::handle_function_points_event(event, modules);
            }
            GraphwarEvent::ClearObstacles(_) => {
                manager!(modules, GraphwarObstacleManager)
                    .borrow_mut()
                    .clear_obstacles();
            }
            GraphwarEvent::AddObstacle(e) => {
                manager!(modules, GraphwarObstacleManager)
                    .borrow_mut()
                    .add_obstacle([e.pos_x, e.pos_y], e.radius);
            }
            GraphwarEvent::DestroyObstacle(e) => {
                let obstacles = manager!(modules, GraphwarObstacleManager);
                let obstacles = obstacles.borrow_mut();
                let pos = [e.pos_x, e.pos_y];
                if !obstacles.is_destruction_queued(pos, e.radius) {
                    obstacles.destroy_obstacle(pos, e.radius);
                }
            }
            GraphwarEvent::QueueDestroyObstacle(e) => {
                manager!(modules, GraphwarObstacleManager)
                    .borrow_mut()
                    .queue_destroy_obstacle([e.pos_x, e.pos_y], e.radius, e.tick);
            }
            GraphwarEvent::TurnInfo(e) => {
                manager!(modules, GraphwarTurnManager)
                    .borrow_mut()
                    .set_turn(e.player_id, e.soldier_id);
            }
            GraphwarEvent::EffectInfo(e) => {
                manager!(modules, GraphwarEffectManager)
                    .borrow_mut()
                    .add_effect(e.effect_id, (e.pos_x, e.pos_y), e.effect_type, e.start_tick);
            }
            GraphwarEvent::AxisModeInfo(e) => {
                manager!(modules, GraphwarModeManager)
                    .borrow_mut()
                    .set_axis_mode(e.axis_mode);
            }
            GraphwarEvent::FunctionModeInfo(e) => {
                manager!(modules, GraphwarModeManager)
                    .borrow_mut()
                    .set_function_mode(e.function_mode);
            }
            GraphwarEvent::TurnModeInfo(e) => {
                manager!(modules, GraphwarTurnManager)
                    .borrow_mut()
                    .set_turn_mode(e.turn_mode);
            }
            GraphwarEvent::TimeModeInfo(e) => {
                manager!(modules, GraphwarModeManager)
                    .borrow_mut()
                    .set_time_mode(e.time_mode);
            }
            GraphwarEvent::EndOfTurnInfo(e) => {
                let timer_on = u32::from(e.time_mode != TimeMode::TimerInf);
                manager!(modules, GraphwarTurnManager)
                    .borrow_mut()
                    .set_end_of_turn_tick(timer_on, e.end_of_turn_tick);
            }
            GraphwarEvent::SkinGraphicsInfo(e) => {
                manager!(modules, GraphwarGraphicsManager)
                    .borrow_mut()
                    .set_skin_graphics(e.entity_id, e.graphics_str);
            }
            GraphwarEvent::FaceGraphicsInfo(e) => {
                manager!(modules, GraphwarGraphicsManager)
                    .borrow_mut()
                    .set_face_graphics(e.entity_id, e.graphics_str);
            }
            GraphwarEvent::HatGraphicsInfo(e) => {
                manager!(modules, GraphwarGraphicsManager)
                    .borrow_mut()
                    .set_hat_graphics(e.entity_id, e.graphics_str);
            }
            GraphwarEvent::EntityEffectInfo(e) => {
                manager!(modules, GraphwarEntityEffectManager)
                    .borrow_mut()
                    .set_entity_effect(e.entity_id, e.effect_type);
            }
            GraphwarEvent::TurnLimitInfo(e) => {
                manager!(modules, GraphwarGameStateManager)
                    .borrow_mut()
                    .set_turn_limit(e.turn_limit);
            }
            GraphwarEvent::TurnCountInfo(e) => {
                manager!(modules, GraphwarGameStateManager)
                    .borrow_mut()
                    .set_turn_count(e.turn_count);
            }
            GraphwarEvent::NameInfo(e) => {
                manager!(modules, GraphwarNameManager)
                    .borrow_mut()
                    .set_name(e.entity_id, e.name);
            }
            GraphwarEvent::ColorInfo(e) => {
                manager!(modules, GraphwarColorManager)
                    .borrow_mut()
                    .set_color(e.entity_id, e.color);
            }
            GraphwarEvent::RankInfo(e) => {
                manager!(modules, GraphwarRankManager)
                    .borrow_mut()
                    .set_rank(e.entity_id, e.rank);
            }
            GraphwarEvent::LockInfo(e) => {
                manager!(modules, GraphwarGameStateManager)
                    .borrow_mut()
                    .set_lock(e.lock);
            }
            other => ServerRemoteLog::UnhandledEvent(other.event()).emit(),
        }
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

/// Diagnostic log kinds emitted by `handle_server_remote_event`.
pub enum ServerRemoteLog<'a> {
    ConnectionRemoved(Option<&'a str>),
    UnhandledEvent(Event),
}

impl ServerRemoteLog<'_> {
    fn emit(self) {
        #[cfg(not(feature = "player-build"))]
        if server_probe::capture(&self) {
            return;
        }
        println!("{}", self.format_line(&chrono::Utc::now().to_string()));
    }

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

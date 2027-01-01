//! Dispatch client requests and server broadcasts.

use std::{cell::RefCell, rc::{Rc, Weak}};

#[cfg(not(feature = "player-build"))]
use crate::_scaffold::remote::{server_probe, ClientRemoteLog, ServerRemoteLog};
#[cfg(not(feature = "player-build"))]
use server_probe::ObservedModules as GraphwarModuleContainer;
use crate::graphwar_ban_list::GraphwarBanList;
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
#[cfg(feature = "player-build")]
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_name_manager::GraphwarNameManager;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_rank_manager::GraphwarRankManager;
use crate::graphwar_shot_calculator::GraphwarShotCalculator;
use crate::graphwar_soldier_manager::GraphwarSoldierManager;
use crate::graphwar_stream_buffer::GraphwarStreamBuffer;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::graphwar_turn_manager::GraphwarTurnManager;

type Modules = Weak<RefCell<crate::graphwar_module_container::GraphwarModuleContainer>>;
type Queue = Rc<RefCell<GraphwarEventQueue>>;

pub struct GraphwarRemoteEventHandler;

impl GraphwarRemoteEventHandler {
    /// Apply a client request to the room or write the reply to its stream.
    pub fn handle_client_remote_event(
        connection_id: u32,
        event: GraphwarEvent,
        #[cfg(feature = "player-build")] stream: &mut std::net::TcpStream,
        #[cfg(not(feature = "player-build"))] stream: &mut impl std::io::Write,
        event_queue: &Queue,
        modules: &Modules,
    ) {
        match event {
            GraphwarEvent::TickRequest(_event) => Self::handle_tick_request_event(stream, modules),
            GraphwarEvent::NewConnectionRequest(event) => Self::handle_new_connection_request_event(connection_id, event, event_queue, modules),
            GraphwarEvent::ConnectionRemoved(event) => Self::handle_client_connection_removed_event(connection_id, event, event_queue),
            GraphwarEvent::NewPlayerRequest(event) => Self::handle_new_player_request_event(connection_id, event, modules),
            GraphwarEvent::NewBotRequest(event) => Self::handle_new_bot_request_event(connection_id, event, event_queue, modules),
            GraphwarEvent::ChangeTeamRequest(event) => Self::handle_change_team_request_event(connection_id, event, modules),
            GraphwarEvent::RemovePlayerRequest(event) => Self::handle_remove_player_request_event(connection_id, event, modules),
            GraphwarEvent::AddSoldierRequest(event) => Self::handle_add_soldier_request_event(connection_id, event, modules),
            GraphwarEvent::RemoveSoldierRequest(event) => Self::handle_remove_soldier_request_event(connection_id, event, modules),
            GraphwarEvent::AxisModeChangeRequest(_event) => Self::handle_axis_mode_change_request_event(connection_id, modules),
            GraphwarEvent::FunctionModeChangeRequest(_event) => Self::handle_function_mode_change_request_event(connection_id, modules),
            GraphwarEvent::TurnModeChangeRequest(_event) => Self::handle_turn_mode_change_request_event(connection_id, modules),
            GraphwarEvent::TimeModeChangeRequest(_event) => Self::handle_time_mode_change_request_event(connection_id, modules),
            GraphwarEvent::GameNameRequest(event) => Self::handle_game_name_request_event(connection_id, event, modules),
            GraphwarEvent::GameStartRequest(_event) => Self::handle_game_start_request_event(connection_id, modules),
            GraphwarEvent::FunctionFireRequest(event) => Self::handle_function_fire_request_event(connection_id, event, modules),
            GraphwarEvent::FunctionUpdateRequest(event) => Self::handle_function_update_request_event(connection_id, event, modules),
            GraphwarEvent::FunctionsCalculated(_event) => Self::handle_functions_calculated_event(connection_id, modules),
            GraphwarEvent::SkinGraphicsRequest(event) => Self::handle_skin_graphics_request_event(connection_id, event, modules),
            GraphwarEvent::FaceGraphicsRequest(event) => Self::handle_face_graphics_request_event(connection_id, event, modules),
            GraphwarEvent::HatGraphicsRequest(event) => Self::handle_hat_graphics_request_event(connection_id, event, modules),
            GraphwarEvent::NameRequest(event) => Self::handle_name_request_event(connection_id, event, modules),
            GraphwarEvent::RankRequest(event) => Self::handle_rank_request_event(connection_id, event, modules),
            GraphwarEvent::LockRequest(event) => Self::handle_lock_request_event(connection_id, event, modules),
            GraphwarEvent::ChatMessageRequest(event) => Self::handle_chat_message_request_event(connection_id, event, event_queue),
            _ => remote_log!(unhandled_client, event),
        }
    }

    /// Apply a broadcast to the receiving client.
    pub fn handle_server_remote_event(
        event: GraphwarEvent,
        event_queue: &Queue,
        modules: &Modules,
    ) {
        match event {
            GraphwarEvent::TickReply(event) => Self::handle_tick_reply_event(event, modules),
            GraphwarEvent::NewConnection(event) => Self::handle_new_connection_event(event, event_queue),
            GraphwarEvent::ConnectionRemoved(event) => Self::handle_server_connection_removed_event(event, modules),
            GraphwarEvent::BotAdded(event) => Self::handle_bot_added_event(event, modules),
            GraphwarEvent::PlayerInfo(event) => Self::handle_player_info_event(event, modules),
            GraphwarEvent::EntityRemoved(event) => Self::handle_entity_removed_event(event, event_queue),
            GraphwarEvent::SoldierInfo(event) => Self::handle_soldier_info_event(event, modules),
            GraphwarEvent::TargetInfo(event) => Self::handle_target_info_event(event, modules),
            GraphwarEvent::TeamInfo(event) => Self::handle_team_info_event(event, modules),
            GraphwarEvent::RemoveTeam(event) => Self::handle_remove_team_event(event, modules),
            GraphwarEvent::PosInfo(event) => Self::handle_pos_info_event(event, modules),
            GraphwarEvent::LifeInfo(event) => Self::handle_life_info_event(event, modules),
            GraphwarEvent::LifeQueuedDeath(event) => Self::handle_life_queued_death_event(event, modules),
            GraphwarEvent::GameNameInfo(event) => Self::handle_game_name_info_event(event, modules),
            GraphwarEvent::GameStateInfo(event) => Self::handle_game_state_info_event(event, modules),
            GraphwarEvent::FunctionFire(event) => Self::handle_function_fire_event(event, modules),
            GraphwarEvent::FunctionInfo(event) => Self::handle_function_info_event(event, modules),
            GraphwarEvent::FunctionActive(event) => Self::handle_function_active_event(event, modules),
            GraphwarEvent::FunctionPoints(event) => Self::handle_function_points_event(event, modules),
            GraphwarEvent::ClearObstacles(_event) => Self::handle_clear_obstacles_event(modules),
            GraphwarEvent::AddObstacle(event) => Self::handle_add_obstacle_event(event, modules),
            GraphwarEvent::DestroyObstacle(event) => Self::handle_destroy_obstacle_event(event, modules),
            GraphwarEvent::QueueDestroyObstacle(event) => Self::handle_queue_destroy_obstacle_event(event, modules),
            GraphwarEvent::TurnInfo(event) => Self::handle_turn_info_event(event, modules),
            GraphwarEvent::EffectInfo(event) => Self::handle_effect_info_event(event, modules),
            GraphwarEvent::AxisModeInfo(event) => Self::handle_axis_mode_info_event(event, modules),
            GraphwarEvent::FunctionModeInfo(event) => Self::handle_function_mode_info_event(event, modules),
            GraphwarEvent::TurnModeInfo(event) => Self::handle_turn_mode_info_event(event, modules),
            GraphwarEvent::TimeModeInfo(event) => Self::handle_time_mode_info_event(event, modules),
            GraphwarEvent::EndOfTurnInfo(event) => Self::handle_end_of_turn_info_event(event, modules),
            GraphwarEvent::SkinGraphicsInfo(event) => Self::handle_skin_graphics_info_event(event, modules),
            GraphwarEvent::FaceGraphicsInfo(event) => Self::handle_face_graphics_info_event(event, modules),
            GraphwarEvent::HatGraphicsInfo(event) => Self::handle_hat_graphics_info_event(event, modules),
            GraphwarEvent::EntityEffectInfo(event) => Self::handle_entity_effect_info_event(event, modules),
            GraphwarEvent::TurnLimitInfo(event) => Self::handle_turn_limit_info_event(event, modules),
            GraphwarEvent::TurnCountInfo(event) => Self::handle_turn_count_info_event(event, modules),
            GraphwarEvent::NameInfo(event) => Self::handle_name_info_event(event, modules),
            GraphwarEvent::ColorInfo(event) => Self::handle_color_info_event(event, modules),
            GraphwarEvent::RankInfo(event) => Self::handle_rank_info_event(event, modules),
            GraphwarEvent::LockInfo(event) => Self::handle_lock_info_event(event, modules),
            GraphwarEvent::ChatMessage(event) => Self::handle_chat_message_event(event, event_queue),
            _ => remote_log!(unhandled_server, event),
        }
    }

    /// Only the lowest connection ID in a nonempty player table leads the room.
    pub fn is_leader(modules: &Modules, connection_id: u32) -> bool {
        let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(modules).unwrap();
        let leader_id = player_manager.borrow().get_leader_connection_id();
        leader_id == Some(connection_id)
    }

    fn handle_tick_request_event<#[cfg(not(feature = "player-build"))] Stream: std::io::Write>(
        stream: &mut Stream, modules: &Modules,
    ) {
        let tick_handler = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(modules).unwrap();

        let tick_response = ge::TickReplyEvent { current_tick: tick_handler.borrow_mut().current_tick() };
        let _ = GraphwarStreamBuffer::write_event(stream, &GraphwarEvent::TickReply(tick_response));
    }

    fn handle_new_connection_request_event(connection_id: u32, event: ge::NewConnectionRequestEvent, event_queue: &Queue, modules: &Modules) {
        let removed = |reason: &str| GraphwarEvent::ConnectionRemoved(
            ge::ConnectionRemovedEvent { connection_id, reason: Some(reason.to_owned()) });
        let ban_list = GraphwarModuleContainer::get_module_wk::<GraphwarBanList>(modules).unwrap();

        if event.major_version != REQUIRED_MAJOR_VERSION {
            remote_log!(incompatible);
            event_queue.borrow_mut().add_event(removed(REASON_INCOMPATIBLE_VERSION));
        } else if ban_list.borrow().is_connection_banned(connection_id) {
            event_queue.borrow_mut().add_event(removed(REASON_KICKED));
        } else {
            event_queue.borrow_mut().add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id }));
        }
    }

    fn handle_new_player_request_event(connection_id: u32, event: ge::NewPlayerRequestEvent, modules: &Modules) {
        let requested_id = event.connection_id;

        if connection_id == requested_id {
            let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
            let new_player_id = state_manager.borrow_mut().request_new_player(connection_id);
            if let Some(player_id) = new_player_id {
                state_manager.borrow_mut().request_add_soldier(player_id);
                state_manager.borrow_mut().request_add_soldier(player_id);
            }
        } else {
            remote_log!(wrong_id, NewPlayerRequest, connection_id, requested_id);
        }
    }

    fn handle_new_bot_request_event(connection_id: u32, event: ge::NewBotRequestEvent, event_queue: &Queue, modules: &Modules) {
        let requested_id = event.connection_id;
        let level = event.level;

        if Self::is_leader(modules, connection_id) {
            if connection_id == requested_id {
                let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
                let new_player_id = state_manager.borrow_mut().request_new_player(connection_id);
                if let Some(player_id) = new_player_id {
                    state_manager.borrow_mut().request_add_soldier(player_id);
                    state_manager.borrow_mut().request_add_soldier(player_id);
                    event_queue.borrow_mut().add_event(GraphwarEvent::BotAdded(ge::BotAddedEvent { connection_id, player_id, level }));
                }
            } else {
                remote_log!(wrong_id, NewBotRequest, connection_id, requested_id);
            }
        }
    }

    fn handle_game_start_request_event(connection_id: u32, modules: &Modules) {
        if Self::is_leader(modules, connection_id) {
            let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
            state_manager.borrow_mut().request_start_game();
        }
    }

    fn handle_function_fire_request_event(connection_id: u32, event: ge::FunctionFireRequestEvent, modules: &Modules) {
        let player_id = event.player_id;

        let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(modules).unwrap();
        let player_connection_id = player_manager.borrow_mut().get_player_connection_id(player_id);

        if let Some(player_connection_id) = player_connection_id {
            if connection_id == player_connection_id {
                let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
                state_manager.borrow_mut().request_fire_function(player_id);
            } else {
                remote_log!(wrong_player, FunctionFireRequest, connection_id, player_id);
            }
        }
    }

    fn handle_function_update_request_event(connection_id: u32, event: ge::FunctionUpdateRequestEvent, modules: &Modules) {
        let player_id = event.player_id;
        let function = event.function;

        let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(modules).unwrap();
        let player_connection_id = player_manager.borrow_mut().get_player_connection_id(player_id);

        if let Some(player_connection_id) = player_connection_id {
            if connection_id == player_connection_id {
                let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
                state_manager.borrow_mut().request_update_function(player_id, &function);
            } else {
                remote_log!(wrong_player, FunctionUpdateRequest, connection_id, player_id);
            }
        }
    }

    fn handle_change_team_request_event(connection_id: u32, event: ge::ChangeTeamRequestEvent, modules: &Modules) {
        let player_id = event.player_id;
        if Self::is_leader(modules, connection_id) {
            let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
            state_manager.borrow_mut().request_change_team(player_id);
        }
    }

    fn handle_remove_player_request_event(connection_id: u32, event: ge::RemovePlayerRequestEvent, modules: &Modules) {
        let player_id = event.player_id;
        if Self::is_leader(modules, connection_id) {
            let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
            state_manager.borrow_mut().request_remove_player(player_id);
        }
    }

    fn handle_add_soldier_request_event(connection_id: u32, event: ge::AddSoldierRequestEvent, modules: &Modules) {
        let player_id = event.player_id;
        if Self::is_leader(modules, connection_id) {
            let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
            state_manager.borrow_mut().request_add_soldier(player_id);
        }
    }

    fn handle_remove_soldier_request_event(connection_id: u32, event: ge::RemoveSoldierRequestEvent, modules: &Modules) {
        let player_id = event.player_id;
        if Self::is_leader(modules, connection_id) {
            let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
            state_manager.borrow_mut().request_remove_soldier(player_id);
        }
    }

    fn handle_axis_mode_change_request_event(connection_id: u32, modules: &Modules) {
        if Self::is_leader(modules, connection_id) {
            let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
            state_manager.borrow_mut().request_axis_mode_change();
        }
    }

    fn handle_function_mode_change_request_event(connection_id: u32, modules: &Modules) {
        if Self::is_leader(modules, connection_id) {
            let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
            state_manager.borrow_mut().request_function_mode_change();
        }
    }

    fn handle_turn_mode_change_request_event(connection_id: u32, modules: &Modules) {
        if Self::is_leader(modules, connection_id) {
            let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
            state_manager.borrow_mut().request_turn_mode_change();
        }
    }

    fn handle_time_mode_change_request_event(connection_id: u32, modules: &Modules) {
        if Self::is_leader(modules, connection_id) {
            let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
            state_manager.borrow_mut().request_time_mode_change();
        }
    }

    fn handle_game_name_request_event(connection_id: u32, event: ge::GameNameRequestEvent, modules: &Modules) {
        let requested_name = event.game_name;

        if Self::is_leader(modules, connection_id) {
            let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
            let mut game_name = requested_name.clone();
            let bytes = game_name_len(&game_name);
            game_name.truncate(bytes);
            state_manager.borrow_mut().set_name(game_name);
        }
    }

    fn handle_client_connection_removed_event(connection_id: u32, _event: ge::ConnectionRemovedEvent, event_queue: &Queue) {
        event_queue.borrow_mut().add_event(GraphwarEvent::ConnectionRemoved(
            ge::ConnectionRemovedEvent { connection_id, reason: None }));
    }

    fn handle_name_request_event(connection_id: u32, event: ge::NameRequestEvent, modules: &Modules) {
        let ge::NameRequestEvent { entity_id, name } = event;

        let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(modules).unwrap();
        let player_connection_id = player_manager.borrow_mut().get_player_connection_id(entity_id);

        if let Some(player_connection_id) = player_connection_id {
            if connection_id == player_connection_id {
                let name_manager = GraphwarModuleContainer::get_module_wk::<GraphwarNameManager>(modules).unwrap();
                name_manager.borrow_mut().set_name(entity_id, name);
            } else {
                remote_log!(wrong_player, NameRequest, connection_id, entity_id);
            }
        }
    }

    fn handle_skin_graphics_request_event(connection_id: u32, event: ge::SkinGraphicsRequestEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let graphics_str = event.graphics_str;

        let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(modules).unwrap();
        let player_connection_id = player_manager.borrow_mut().get_player_connection_id(entity_id);

        if let Some(player_connection_id) = player_connection_id {
            if connection_id == player_connection_id {
                let graphics_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGraphicsManager>(modules).unwrap();
                graphics_manager.borrow_mut().set_skin_graphics(entity_id, graphics_str.clone());

                let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(modules).unwrap();
                for soldier_id in soldier_manager.borrow().get_soldiers_from_owner(entity_id) {
                    graphics_manager.borrow_mut()
                        .set_skin_graphics(soldier_id, graphics_str.clone());
                }
            } else {
                remote_log!(wrong_player, SkinGraphicsRequest, connection_id, entity_id);
            }
        }
    }

    fn handle_face_graphics_request_event(connection_id: u32, event: ge::FaceGraphicsRequestEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let graphics_str = event.graphics_str;

        let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(modules).unwrap();
        let player_connection_id = player_manager.borrow_mut().get_player_connection_id(entity_id);

        if let Some(player_connection_id) = player_connection_id {
            if connection_id == player_connection_id {
                let graphics_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGraphicsManager>(modules).unwrap();
                graphics_manager.borrow_mut().set_face_graphics(entity_id, graphics_str.clone());

                let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(modules).unwrap();
                for soldier_id in soldier_manager.borrow().get_soldiers_from_owner(entity_id) {
                    graphics_manager.borrow_mut()
                        .set_face_graphics(soldier_id, graphics_str.clone());
                }
            } else {
                remote_log!(wrong_player, FaceGraphicsRequest, connection_id, entity_id);
            }
        }
    }

    fn handle_hat_graphics_request_event(connection_id: u32, event: ge::HatGraphicsRequestEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let graphics_str = event.graphics_str;

        let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(modules).unwrap();
        let player_connection_id = player_manager.borrow_mut().get_player_connection_id(entity_id);

        if let Some(player_connection_id) = player_connection_id {
            if connection_id == player_connection_id {
                let graphics_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGraphicsManager>(modules).unwrap();
                graphics_manager.borrow_mut().set_hat_graphics(entity_id, graphics_str.clone());

                let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(modules).unwrap();
                for soldier_id in soldier_manager.borrow().get_soldiers_from_owner(entity_id) {
                    graphics_manager.borrow_mut()
                        .set_hat_graphics(soldier_id, graphics_str.clone());
                }
            } else {
                remote_log!(wrong_player, HatGraphicsRequest, connection_id, entity_id);
            }
        }
    }

    fn handle_functions_calculated_event(connection_id: u32, modules: &Modules) {
        let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
        state_manager.borrow_mut().set_function_calculated(connection_id);
    }

    fn handle_rank_request_event(connection_id: u32, event: ge::RankRequestEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let rank = event.rank;

        let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(modules).unwrap();
        let player_connection_id = player_manager.borrow_mut().get_player_connection_id(entity_id);

        if let Some(player_connection_id) = player_connection_id {
            if connection_id == player_connection_id {
                let rank_manager = GraphwarModuleContainer::get_module_wk::<GraphwarRankManager>(modules).unwrap();
                rank_manager.borrow_mut().set_rank(entity_id, rank);
            } else {
                remote_log!(wrong_player, RankRequest, connection_id, entity_id);
            }
        }
    }

    fn handle_lock_request_event(connection_id: u32, event: ge::LockRequestEvent, modules: &Modules) {
        let lock = event.lock;

        if Self::is_leader(modules, connection_id) {
            let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
            state_manager.borrow_mut().set_lock(lock);
        }
    }

    fn handle_chat_message_request_event(connection_id: u32, event: ge::ChatMessageRequestEvent, event_queue: &Queue) {
        let ge::ChatMessageRequestEvent { entity_id, message } = event;
        if connection_id == entity_id {
            let chat = GraphwarEvent::ChatMessage(ge::ChatMessageEvent { entity_id, message });
            event_queue.borrow_mut().add_event(chat);
        } else {
            remote_log!(wrong_id, ChatMessageRequest, connection_id, entity_id);
        }
    }

    fn handle_tick_reply_event(event: ge::TickReplyEvent, modules: &Modules) {
        let tick = event.current_tick;

        let tick_handler = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(modules).unwrap();

        // Result playback advances on the local clock. Do not reset it
        // while synchronizing or executing the received batch.
        let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
        let state = state_manager.borrow().game_state();
        if !matches!(state, GameState::SynchronizingResults | GameState::ExecutingResults) {
            tick_handler.borrow_mut().set_tick(tick);
        }
    }

    fn handle_new_connection_event(event: ge::NewConnectionEvent, event_queue: &Queue) {
        let connected = ge::ConnectedToServerEvent { connection_id: event.connection_id };
        event_queue.borrow_mut().add_event(GraphwarEvent::ConnectedToServer(connected));
    }

    fn handle_server_connection_removed_event(
        event: ge::ConnectionRemovedEvent, modules: &Modules,
    ) {
        let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
        state_manager.borrow_mut().set_state(GameState::Disconnected);
        remote_log!(removed, event.reason);
        state_manager.borrow_mut().set_disconnect_reason(event.reason);
    }

    fn handle_player_info_event(event: ge::PlayerInfoEvent, modules: &Modules) {
        let player_id = event.player_id;
        let connection_id = event.connection_id;

        let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(modules).unwrap();
        player_manager.borrow_mut().add_player(player_id, connection_id);
    }

    fn handle_entity_removed_event(event: ge::EntityRemovedEvent, event_queue: &Queue) {
        let removal = GraphwarEvent::EntityRemoved(event);
        event_queue.borrow_mut().add_event(removal);
    }

    fn handle_bot_added_event(event: ge::BotAddedEvent, modules: &Modules) {
        use crate::graphwar_computer_player_manager::{tier_for_level, NewBot, ELITE_PER_TIER, LIMIT_PER_TIER, PER_SLOT_INDIVIDUALS};

        let player_id = event.player_id;
        let level = event.level;

        let bot_manager = GraphwarModuleContainer::get_module_wk::<GraphwarComputerPlayerManager>(modules).unwrap();

        // Adjacent tiers can share one parameter while differing in the other.
        let bot = match tier_for_level(level) {
            0 => NewBot {
                player_id,
                level,
                elite_count: ELITE_PER_TIER[0],
                per_slot_individuals: PER_SLOT_INDIVIDUALS,
                limit: LIMIT_PER_TIER[0],
            },
            1 => NewBot {
                player_id,
                level,
                elite_count: ELITE_PER_TIER[1],
                per_slot_individuals: PER_SLOT_INDIVIDUALS,
                limit: LIMIT_PER_TIER[1],
            },
            2 => NewBot {
                player_id,
                level,
                elite_count: ELITE_PER_TIER[2],
                per_slot_individuals: PER_SLOT_INDIVIDUALS,
                limit: LIMIT_PER_TIER[2],
            },
            3 => NewBot {
                player_id,
                level,
                elite_count: ELITE_PER_TIER[3],
                per_slot_individuals: PER_SLOT_INDIVIDUALS,
                limit: LIMIT_PER_TIER[3],
            },
            4 => NewBot {
                player_id,
                level,
                elite_count: ELITE_PER_TIER[4],
                per_slot_individuals: PER_SLOT_INDIVIDUALS,
                limit: LIMIT_PER_TIER[4],
            },
            _ => NewBot {
                player_id,
                level,
                elite_count: ELITE_PER_TIER[5],
                per_slot_individuals: PER_SLOT_INDIVIDUALS,
                limit: LIMIT_PER_TIER[5],
            },
        };

        bot_manager.borrow_mut().add_computer_player(bot.player_id, bot.level, bot.elite_count, bot.per_slot_individuals, bot.limit);
    }

    fn handle_soldier_info_event(event: ge::SoldierInfoEvent, modules: &Modules) {
        let soldier_id = event.soldier_id;
        let player_id = event.player_id;

        let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(modules).unwrap();
        soldier_manager.borrow_mut().add_soldier(soldier_id, player_id);
    }

    fn handle_target_info_event(event: ge::TargetInfoEvent, modules: &Modules) {
        let target_id = event.target_id;

        let target_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTargetManager>(modules).unwrap();
        target_manager.borrow_mut().add_target(target_id);
    }

    fn handle_team_info_event(event: ge::TeamInfoEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let team = event.team;

        let team_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(modules).unwrap();
        team_manager.borrow_mut().add_to_team(entity_id, team);
    }

    fn handle_remove_team_event(event: ge::RemoveTeamEvent, modules: &Modules) {
        let entity_id = event.entity_id;

        let team_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(modules).unwrap();
        team_manager.borrow_mut().remove_from_team(entity_id);
    }

    fn handle_pos_info_event(event: ge::PosInfoEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let pos_x = event.pos_x;
        let pos_y = event.pos_y;
        let radius = event.radius;

        let pos_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(modules).unwrap();
        pos_manager.borrow_mut().set_position(entity_id, [pos_x, pos_y, radius].into());
    }

    fn handle_life_info_event(event: ge::LifeInfoEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let alive = event.alive;

        let life_manager = GraphwarModuleContainer::get_module_wk::<GraphwarLifeManager>(modules).unwrap();

        // Apply queued deaths at their scheduled tick. Otherwise read the
        // clock even for surviving entities. Drop the shared borrow before
        // setting the new state.
        if life_manager.borrow().is_death_queued(entity_id) == false {
            let tick_handler = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(modules).unwrap();
            let current_tick = tick_handler.borrow_mut().current_tick();
            let death_tick = if alive {
                None
            } else {
                Some(current_tick)
            };

            life_manager.borrow_mut().set_alive(entity_id, alive, death_tick);
        }
    }

    fn handle_life_queued_death_event(event: ge::LifeQueuedDeathEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let tick = event.tick;

        let life_manager = GraphwarModuleContainer::get_module_wk::<GraphwarLifeManager>(modules).unwrap();
        life_manager.borrow_mut().set_queued_death(entity_id, tick);
    }

    fn handle_game_state_info_event(event: ge::GameStateInfoEvent, modules: &Modules) {
        let game_state = event.game_state;

        let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
        state_manager.borrow_mut().set_state(game_state);
    }

    fn handle_function_fire_event(event: ge::FunctionFireEvent, modules: &Modules) {
        let soldier_id = event.soldier_id;

        let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
        state_manager.borrow_mut().report_fired_function(soldier_id);
    }

    fn handle_function_info_event(
        event: ge::FunctionInfoEvent,
        modules: &Modules,
    ) {
        let ge::FunctionInfoEvent {
            owner_id,
            function,
            corrected_function,
        } = event;

        let corrected_function = corrected_function.as_deref();

        let function_manager = GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(modules).unwrap();
        function_manager.borrow_mut().set_function(owner_id, &function, corrected_function);
    }

    fn handle_function_active_event(event: ge::FunctionActiveEvent, modules: &Modules) {
        let owner_id = event.owner_id;
        let active_tick = event.active_tick;

        let function_manager = GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(modules).unwrap();
        function_manager.borrow_mut().set_function_active_tick(owner_id, Some(active_tick));
    }

    fn handle_function_points_event(event: ge::FunctionPointsEvent, modules: &Modules) {
        let owner_id = event.owner_id;
        let start_x = event.start_x;
        let start_y = event.start_y;
        let end_x = event.end_x;

        let function_manager = GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(modules).unwrap();
        let mut function_manager = function_manager.borrow_mut();
        let function = function_manager.get_function(owner_id);

        let team_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(modules).unwrap();
        let owner_team = team_manager.borrow().get_team(owner_id);

        if let (Some(function), Some(team)) = (function, owner_team) {
            let function_mode = GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(modules).unwrap().borrow().get_function_mode();
            let mut points = GraphwarShotCalculator::calculate_function(
                &function, team == GraphwarTeam::Team2, function_mode, start_x, start_y, FUNCTION_POINTS_STEP,
            );
            #[cfg(not(feature = "player-build"))]
            server_probe::sampled(&mut points);

            match team {
                GraphwarTeam::Team1 => points.retain(|p| start_x <= p.x && p.x <= end_x),
                GraphwarTeam::Team2 => points.retain(|p| end_x <= p.x && p.x <= start_x),
            }
            function_manager.set_function_points(owner_id, Some(points));
        }
    }

    fn handle_clear_obstacles_event(modules: &Modules) {
        let obstacle_manager = GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(modules).unwrap();
        let obstacle_manager_ref = obstacle_manager.borrow_mut();

        obstacle_manager_ref.clear_obstacles();
    }

    fn handle_add_obstacle_event(event: ge::AddObstacleEvent, modules: &Modules) {
        let pos_x = event.pos_x;
        let pos_y = event.pos_y;
        let radius = event.radius;

        let obstacle_manager = GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(modules).unwrap();
        let obstacle_manager_ref = obstacle_manager.borrow_mut();

        obstacle_manager_ref.add_obstacle([pos_x, pos_y], radius);
    }

    fn handle_destroy_obstacle_event(event: ge::DestroyObstacleEvent, modules: &Modules) {
        let pos_x = event.pos_x;
        let pos_y = event.pos_y;
        let radius = event.radius;

        let obstacle_manager = GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(modules).unwrap();
        let obstacle_manager_ref = obstacle_manager.borrow_mut();

        let position = [pos_x, pos_y];

        // A queued crater will be carved by its tick callback.
        // An immediate notification for it must not carve twice.
        if obstacle_manager_ref.is_destruction_queued(position, radius) {
            return;
        }

        obstacle_manager_ref.destroy_obstacle(position, radius);
    }

    fn handle_queue_destroy_obstacle_event(event: ge::QueueDestroyObstacleEvent, modules: &Modules) {
        let pos_x = event.pos_x;
        let pos_y = event.pos_y;
        let radius = event.radius;
        let tick = event.tick;

        let obstacle_manager = GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(modules).unwrap();
        let mut obstacle_manager = obstacle_manager.borrow_mut();

        obstacle_manager.queue_destroy_obstacle([pos_x, pos_y], radius, tick);
    }

    fn handle_turn_info_event(event: ge::TurnInfoEvent, modules: &Modules) {
        let player_id = event.player_id;
        let soldier_id = event.soldier_id;

        let turn_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(modules).unwrap();
        turn_manager.borrow_mut().set_turn(player_id, soldier_id);
    }

    fn handle_effect_info_event(event: ge::EffectInfoEvent, modules: &Modules) {
        let ge::EffectInfoEvent {
            pos_x,
            pos_y,
            effect_id,
            start_tick,
            effect_type,
        } = event;

        let effect_manager = GraphwarModuleContainer::get_module_wk::<GraphwarEffectManager>(modules).unwrap();
        effect_manager.borrow_mut().add_effect(effect_id, [pos_x, pos_y], effect_type, start_tick);
    }

    fn handle_axis_mode_info_event(event: ge::AxisModeInfoEvent, modules: &Modules) {
        let axis_mode = event.axis_mode;

        let mode_manager = GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(modules).unwrap();
        mode_manager.borrow_mut().set_axis_mode(axis_mode);
    }

    fn handle_function_mode_info_event(event: ge::FunctionModeInfoEvent, modules: &Modules) {
        let function_mode = event.function_mode;

        let mode_manager = GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(modules).unwrap();
        mode_manager.borrow_mut().set_function_mode(function_mode);
    }

    fn handle_turn_mode_info_event(event: ge::TurnModeInfoEvent, modules: &Modules) {
        let turn_mode = event.turn_mode;

        let turn_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(modules).unwrap();
        turn_manager.borrow_mut().set_turn_mode(turn_mode);
    }

    fn handle_time_mode_info_event(event: ge::TimeModeInfoEvent, modules: &Modules) {
        let time_mode = event.time_mode;

        let mode_manager = GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(modules).unwrap();
        mode_manager.borrow_mut().set_time_mode(time_mode);
    }

    fn handle_end_of_turn_info_event(event: ge::EndOfTurnInfoEvent, modules: &Modules) {
        let time_mode = event.time_mode;
        let end_of_turn_tick = event.end_of_turn_tick;

        let end = (time_mode != TimeMode::TimerInf).then_some(end_of_turn_tick);

        #[cfg(not(feature = "player-build"))]
        let end = (u32::from(end.is_some()), end_of_turn_tick).into();

        let turn_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(modules).unwrap();
        turn_manager.borrow_mut().set_end_of_turn_tick(end);
    }

    fn handle_game_name_info_event(event: ge::GameNameInfoEvent, modules: &Modules) {
        let game_name = event.game_name;

        let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
        state_manager.borrow_mut().set_name(game_name);
    }

    fn handle_skin_graphics_info_event(event: ge::SkinGraphicsInfoEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let graphics_str = event.graphics_str;

        let graphics_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGraphicsManager>(modules).unwrap();
        graphics_manager.borrow_mut().set_skin_graphics(entity_id, graphics_str);
    }

    fn handle_face_graphics_info_event(event: ge::FaceGraphicsInfoEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let graphics_str = event.graphics_str;

        let graphics_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGraphicsManager>(modules).unwrap();
        graphics_manager.borrow_mut().set_face_graphics(entity_id, graphics_str);
    }

    fn handle_hat_graphics_info_event(event: ge::HatGraphicsInfoEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let graphics_str = event.graphics_str;

        let graphics_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGraphicsManager>(modules).unwrap();
        graphics_manager.borrow_mut().set_hat_graphics(entity_id, graphics_str);
    }

    fn handle_entity_effect_info_event(event: ge::EntityEffectInfoEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let effect_type = event.effect_type;

        let entity_effect_manager = GraphwarModuleContainer::get_module_wk::<GraphwarEntityEffectManager>(modules).unwrap();
        entity_effect_manager.borrow_mut().set_entity_effect(entity_id, effect_type);
    }

    fn handle_turn_limit_info_event(event: ge::TurnLimitInfoEvent, modules: &Modules) {
        let turn_limit = event.turn_limit;

        let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
        state_manager.borrow_mut().set_turn_limit(turn_limit);
    }

    fn handle_turn_count_info_event(event: ge::TurnCountInfoEvent, modules: &Modules) {
        let turn_count = event.turn_count;

        let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
        state_manager.borrow_mut().set_turn_count(turn_count);
    }

    fn handle_name_info_event(event: ge::NameInfoEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let name = event.name;

        let name_manager = GraphwarModuleContainer::get_module_wk::<GraphwarNameManager>(modules).unwrap();
        name_manager.borrow_mut().set_name(entity_id, name);
    }

    fn handle_color_info_event(event: ge::ColorInfoEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let color = event.color;

        let color_manager = GraphwarModuleContainer::get_module_wk::<GraphwarColorManager>(modules).unwrap();
        color_manager.borrow_mut().set_color(entity_id, color);
    }

    fn handle_rank_info_event(event: ge::RankInfoEvent, modules: &Modules) {
        let entity_id = event.entity_id;
        let rank = event.rank;

        let rank_manager = GraphwarModuleContainer::get_module_wk::<GraphwarRankManager>(modules).unwrap();
        rank_manager.borrow_mut().set_rank(entity_id, rank);
    }

    fn handle_lock_info_event(event: ge::LockInfoEvent, modules: &Modules) {
        let lock = event.lock;
        let state_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(modules).unwrap();
        state_manager.borrow_mut().set_lock(lock);
    }

    fn handle_chat_message_event(event: ge::ChatMessageEvent, event_queue: &Queue) {
        event_queue.borrow_mut().add_event(GraphwarEvent::ChatMessage(event));
    }
}

/// Required `major_version` string checked on `NewConnectionRequest`.
pub const REQUIRED_MAJOR_VERSION: &str = "2.0";

/// Disconnect reason sent when `NewConnectionRequest.major_version` mismatches.
pub const REASON_INCOMPATIBLE_VERSION: &str = "Incompatible version.";

/// Disconnect reason sent when a connecting client is in `GraphwarBanList`.
pub const REASON_KICKED: &str = "You have been kicked.";

/// Maximum room name length in Unicode scalar values for `GameNameRequest`.
pub const GAME_NAME_MAX_CHARS: usize = 12;

fn game_name_len(name: &str) -> usize {
    name.char_indices().nth(GAME_NAME_MAX_CHARS).map_or(name.len(), |(i, _)| i)
}

#[cfg(not(feature = "player-build"))]
pub fn truncate_game_name(name: &str) -> String {
    name[..game_name_len(name)].to_owned()
}

/// Trajectory sampling step passed to `GraphwarShotCalculator::calculate_function` on `FunctionPoints`.
pub const FUNCTION_POINTS_STEP: f64 = crate::SERVER_STEP;

#[cfg(not(feature = "player-build"))]
/// Map `BotAdded.level` into `(elite_count, per_slot_individuals, limit)`.
pub const fn bot_difficulty_params(level: u32) -> (u32, u32, u32) {
    (
        crate::graphwar_computer_player_manager::elite_for_level(level),
        crate::graphwar_computer_player_manager::PER_SLOT_INDIVIDUALS,
        crate::graphwar_computer_player_manager::limit_for_level(level),
    )
}

macro_rules! remote_log {
    (unhandled_client, $event:expr) => {
        remote_log!(@write capture_client, ClientRemoteLog::UnhandledEvent { event: $event.event() },
            r#"Client event handler can't handle event "{:?}"."#, std::mem::discriminant(&$event))
    };
    (unhandled_server, $event:expr) => {
        remote_log!(@write capture, ServerRemoteLog::UnhandledEvent($event.event()),
            r#"Server event handler can't handle event "{:?}"."#, std::mem::discriminant(&$event))
    };
    (incompatible) => {
        remote_log!(@write capture_client, ClientRemoteLog::IncompatibleVersion)
    };
    (removed, $reason:expr) => {
        remote_log!(@write capture, ServerRemoteLog::ConnectionRemoved($reason.as_deref()), "{:?}", $reason)
    };
    (wrong_id, $request:ident, $id:expr, $requested:expr) => {
        remote_log!(@write capture_client, ClientRemoteLog::IncorrectId {
            event: ge::Event::$request, connection_id: $id, requested_id: $requested,
        }, r#"Client "{}" sent request with incorrect id "{}"."#, $id, $requested)
    };
    (wrong_player, $request:ident, $id:expr, $requested:expr) => {
        remote_log!(@write capture_client, ClientRemoteLog::IncorrectPlayerId {
            event: ge::Event::$request, connection_id: $id, player_id: $requested,
        }, r#"Client "{}" sent request with incorrect player id "{}"."#, $id, $requested)
    };
    (@write $probe:ident, $record:expr $(, $format:literal $(, $arg:expr)*)?) => {{
        #[cfg(not(feature = "player-build"))]
        let captured = server_probe::$probe(&$record);
        #[cfg(feature = "player-build")]
        let captured = false;
        if !captured {
            remote_log!(@print $(format!($format $(, $arg)*))?);
        }
    }};
    (@print) => {
        println!(concat!("[{}] src/graphwar_remote_event_handler.rs:", line!()), chrono::Utc::now())
    };
    (@print $message:expr) => {
        println!(concat!("[{}] src/graphwar_remote_event_handler.rs:", line!(), " - {}"), chrono::Utc::now(), $message)
    };
}
use remote_log;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_remote_event_handler__leader_tests.rs"]
mod leader_tests;

#[cfg(feature = "player-build")]
type Stream = std::net::TcpStream;

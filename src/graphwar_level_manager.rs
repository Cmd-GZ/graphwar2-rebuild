//! Campaign level preview metadata table, per-level match setup routines, and terrain acceptance
//! predicates (`GraphwarLevelManager`).

use std::cell::RefCell;
use std::rc::Rc;
use rand::Rng;
#[cfg(feature = "player-build")]
use rand::thread_rng;
use vector2d::Vector2D;

#[cfg(not(feature = "player-build"))]
use crate::_scaffold::server_scope::level_stream;

use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_state_manager::GraphwarGameStateManager;
use crate::graphwar_level_generator::GraphwarLevelGenerator;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_path_calculator::GraphwarPathCalculator;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_soldier_manager::GraphwarSoldierManager;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use crate::graphwar_turn_manager::{GraphwarTurnManager, TurnMode};

/// Total number of campaign levels (`level_0` through `level_20`).
pub const LEVEL_COUNT: usize = 21;

/// Highest zero-based campaign level index.
pub const MAX_LEVEL_INDEX: u32 = 20;

type Modules = Rc<RefCell<GraphwarModuleContainer>>;

// Only the research server reports whether the setup reached start_game.
#[cfg(feature = "player-build")]
type SetupStatus = ();
#[cfg(not(feature = "player-build"))]
type SetupStatus = bool;

#[cfg(feature = "player-build")]
const STARTED: SetupStatus = ();
#[cfg(feature = "player-build")]
const NOT_STARTED: SetupStatus = ();
#[cfg(not(feature = "player-build"))]
const STARTED: SetupStatus = true;
#[cfg(not(feature = "player-build"))]
const NOT_STARTED: SetupStatus = false;

/// Campaign level metadata table and match-setup dispatcher.
pub struct GraphwarLevelManager {
    levels: std::collections::HashMap<String, LevelData>,
}

impl GraphwarLevelManager {
    /// Dispatches a `"level_0"` .. `"level_20"` command to the corresponding campaign level setup routine.
    pub fn setup_level(
        name: &str,
        connection_id: u32,
        modules: &Rc<RefCell<GraphwarModuleContainer>>,
        queue: &Rc<RefCell<GraphwarEventQueue>>,
        handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        match name {
            "level_0" => Self::setup_level_0(connection_id, modules, queue, handler),
            "level_1" => Self::setup_level_1(connection_id, modules, queue, handler),
            "level_2" => Self::setup_level_2(connection_id, modules, queue, handler),
            "level_3" => Self::setup_level_3(connection_id, modules, queue, handler),
            "level_4" => Self::setup_level_4(connection_id, modules, queue, handler),
            "level_5" => Self::setup_level_5(connection_id, modules, queue, handler),
            "level_6" => Self::setup_level_6(connection_id, modules, queue, handler),
            "level_7" => Self::setup_level_7(connection_id, modules, queue, handler),
            "level_8" => Self::setup_level_8(connection_id, modules, queue, handler),
            "level_9" => Self::setup_level_9(connection_id, modules, queue, handler),
            "level_10" => Self::setup_level_10(connection_id, modules, queue, handler),
            "level_11" => Self::setup_level_11(connection_id, modules, queue, handler),
            "level_12" => Self::setup_level_12(connection_id, modules, queue, handler),
            "level_13" => Self::setup_level_13(connection_id, modules, queue, handler),
            "level_14" => Self::setup_level_14(connection_id, modules, queue, handler),
            "level_15" => Self::setup_level_15(connection_id, modules, queue, handler),
            "level_16" => Self::setup_level_16(connection_id, modules, queue, handler),
            "level_17" => Self::setup_level_17(connection_id, modules, queue, handler),
            "level_18" => Self::setup_level_18(connection_id, modules, queue, handler),
            "level_19" => Self::setup_level_19(connection_id, modules, queue, handler),
            "level_20" => Self::setup_level_20(connection_id, modules, queue, handler),
            _ => NOT_STARTED,
        }
    }

    /// Sets up Campaign Level 0 (1 soldier, 1 target, no obstacles, bounded target slope).
    fn setup_level_0(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let target_manager = modules.borrow_mut().get_module::<GraphwarTargetManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();
        let pos_manager = modules.borrow_mut().get_module::<GraphwarPlanePosManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 0".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 1);
            event_handler.process_events();

            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            event_handler.process_events();

            mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);

            let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
            let terrain = Box::new(|| {
                let obstacle_manager = modules.borrow_mut().get_module::<GraphwarObstacleManager>().unwrap();
                obstacle_manager.borrow_mut().clear_obstacles();
            });

            let accept = Box::new(|| {
                let target_manager = target_manager.borrow();
                let soldier_manager = soldier_manager.borrow();
                let pos_manager = pos_manager.borrow();

                let target_id = target_manager.get_all_targets().next().unwrap();
                let soldier_id = soldier_manager.get_all_soldiers().next().unwrap();

                let target_pos = pos_manager.get_position(*target_id).unwrap();
                let soldier_pos = pos_manager.get_position(*soldier_id).unwrap();

                let slope = (target_pos.pos_y - soldier_pos.pos_y) / (target_pos.pos_x - soldier_pos.pos_x);
                slope.abs() > 0.1 && slope.abs() < 2.0
            });
            generator.generate_level_custom(terrain, accept);

            state_manager.borrow_mut().start_game();
            STARTED
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 1 (1 soldier, 1 target, 5 turns, no obstacles, bounded target slope).
    fn setup_level_1(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let target_manager = modules.borrow_mut().get_module::<GraphwarTargetManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();
        let pos_manager = modules.borrow_mut().get_module::<GraphwarPlanePosManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 1".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 1);
            event_handler.process_events();

            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            event_handler.process_events();

            mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
            state_manager.borrow_mut().set_turn_limit(Some(5));

            let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
            let terrain = Box::new(|| {
                let obstacle_manager = modules.borrow_mut().get_module::<GraphwarObstacleManager>().unwrap();
                obstacle_manager.borrow_mut().clear_obstacles();
            });

            let accept = Box::new(|| {
                let target_manager = target_manager.borrow();
                let soldier_manager = soldier_manager.borrow();
                let pos_manager = pos_manager.borrow();

                let target_id = target_manager.get_all_targets().next().unwrap();
                let soldier_id = soldier_manager.get_all_soldiers().next().unwrap();

                let target_pos = pos_manager.get_position(*target_id).unwrap();
                let soldier_pos = pos_manager.get_position(*soldier_id).unwrap();

                let slope = (target_pos.pos_y - soldier_pos.pos_y) / (target_pos.pos_x - soldier_pos.pos_x);
                slope.abs() > 0.1 && slope.abs() < 2.0
            });
            generator.generate_level_custom(terrain, accept);

            state_manager.borrow_mut().start_game();
            STARTED
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 2 (1 soldier, 1 target, 5 turns, center obstacle blocking direct line).
    fn setup_level_2(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        #[cfg(not(feature = "player-build"))]
        let thread_rng = level_stream(event_queue);
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let target_manager = modules.borrow_mut().get_module::<GraphwarTargetManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();
        let pos_manager = modules.borrow_mut().get_module::<GraphwarPlanePosManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 2".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 1);
            event_handler.process_events();

            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            event_handler.process_events();

            mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
            state_manager.borrow_mut().set_turn_limit(Some(5));

            let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
            let terrain = Box::new(|| {
                let obstacle_manager = modules.borrow_mut().get_module::<GraphwarObstacleManager>().unwrap();
                obstacle_manager.borrow_mut().clear_obstacles();
                let radius = thread_rng().gen::<f64>() * 5.0 + 3.0;
                obstacle_manager.borrow_mut().add_obstacle([0.0, 0.0], radius);
            });

            let accept = Box::new(|| {
                let target_manager = target_manager.borrow();
                let soldier_manager = soldier_manager.borrow();
                let pos_manager = pos_manager.borrow();

                let target_id = target_manager.get_all_targets().next().unwrap();
                let soldier_id = soldier_manager.get_all_soldiers().next().unwrap();

                let target_pos = pos_manager.get_position(*target_id).unwrap();
                let soldier_pos = pos_manager.get_position(*soldier_id).unwrap();

                let mut pos = Vector2D::new(soldier_pos.pos_x, soldier_pos.pos_y);
                let target = Vector2D::new(target_pos.pos_x, target_pos.pos_y);
                let step = (target - pos).normalise() * 0.05;
                let obstacle_manager = modules.borrow_mut().get_module::<GraphwarObstacleManager>().unwrap();
                let mut blocked = false;
                for _ in 0..1000 {
                    pos += step;
                    if obstacle_manager.borrow().is_obstacle(&pos) {
                        blocked = true;
                    }
                    if pos.x > target_pos.pos_x {
                        break;
                    }
                }

                let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                let paths = calculator.calculate_paths();
                let mut reached = false;
                if let Some(path) = paths.get(soldier_id) {
                    reached = path.iter().any(|id| id == target_id);
                }
                blocked && reached
            });
            generator.generate_level_custom(terrain, accept);

            state_manager.borrow_mut().start_game();
            STARTED
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 3 (2 soldiers, 3 targets, 10 turns, center obstacle, unconditional layout).
    fn setup_level_3(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        #[cfg(not(feature = "player-build"))]
        let thread_rng = level_stream(event_queue);
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 3".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 2);
            event_handler.process_events();

            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            event_handler.process_events();

            mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
            state_manager.borrow_mut().set_turn_limit(Some(10));

            let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
            let terrain = Box::new(|| {
                let obstacle_manager = modules.borrow_mut().get_module::<GraphwarObstacleManager>().unwrap();
                obstacle_manager.borrow_mut().clear_obstacles();
                let radius = thread_rng().gen::<f64>() * 5.0 + 3.0;
                obstacle_manager.borrow_mut().add_obstacle([0.0, 0.0], radius);
            });

            let accept = Box::new(|| true);
            generator.generate_level_custom(terrain, accept);

            state_manager.borrow_mut().start_game();
            STARTED
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 4 (1 soldier, 1 target, 10 turns, scattered obstacles `min_count = 15`).
    fn setup_level_4(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let target_manager = modules.borrow_mut().get_module::<GraphwarTargetManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();
        let pos_manager = modules.borrow_mut().get_module::<GraphwarPlanePosManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 4".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 1);
            event_handler.process_events();

            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            event_handler.process_events();

            mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
            state_manager.borrow_mut().set_turn_limit(Some(10));

            let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
            let terrain = Box::new(|| {
                GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 15);
            });

            let accept = Box::new(|| {
                let target_manager = target_manager.borrow();
                let soldier_manager = soldier_manager.borrow();
                let pos_manager = pos_manager.borrow();

                let target_id = target_manager.get_all_targets().next().unwrap();
                let soldier_id = soldier_manager.get_all_soldiers().next().unwrap();

                let target_pos = pos_manager.get_position(*target_id).unwrap();
                let soldier_pos = pos_manager.get_position(*soldier_id).unwrap();

                let mut pos = Vector2D::new(soldier_pos.pos_x, soldier_pos.pos_y);
                let target = Vector2D::new(target_pos.pos_x, target_pos.pos_y);
                let step = (target - pos).normalise() * 0.05;
                let obstacle_manager = modules.borrow_mut().get_module::<GraphwarObstacleManager>().unwrap();
                let mut blocked = false;
                for _ in 0..1000 {
                    pos += step;
                    if obstacle_manager.borrow().is_obstacle(&pos) {
                        blocked = true;
                    }
                    if pos.x > target_pos.pos_x {
                        break;
                    }
                }

                let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                let paths = calculator.calculate_paths();
                let mut reached = false;
                if let Some(path) = paths.get(soldier_id) {
                    reached = path.iter().any(|id| id == target_id);
                }
                blocked && reached && soldier_pos.pos_x < -15.0 && target_pos.pos_x > 15.0
            });
            generator.generate_level_custom(terrain, accept);

            state_manager.borrow_mut().start_game();
            STARTED
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 5 (2 soldiers vs. difficulty-3 bot, scattered obstacles `min_count = 5`).
    fn setup_level_5(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 5".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 2);
            event_handler.process_events();

            let bot_id = state_manager.borrow_mut().request_new_player(connection_id);
            event_handler.process_events();
            if let Some(bot_id) = bot_id {
                team_manager.borrow_mut().add_to_team(bot_id, GraphwarTeam::Team2);
                event_handler.process_events();

                let event = ge::BotAddedEvent { connection_id, player_id: bot_id, level: 3 };
                event_queue.borrow_mut().add_event(GraphwarEvent::BotAdded(event));
                event_handler.process_events();

                state_manager.borrow_mut().set_player_num_soldiers(bot_id, 2);
                event_handler.process_events();

                mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);

                let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
                let terrain = Box::new(|| {
                    GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5);
                });

                let accept = Box::new(|| {
                    let soldier_manager = soldier_manager.borrow();
                    let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                    let paths = calculator.calculate_paths();
                    let mut valid = true;
                    for soldier_id in soldier_manager.get_soldiers_from_owner(player_id) {
                        for opponent_id in soldier_manager.get_soldiers_from_owner(bot_id) {
                            if let Some(path) = paths.get(&soldier_id) {
                                if !path.iter().any(|&id| id == opponent_id) {
                                    valid = false;
                                    break;
                                }
                            }
                        }
                    }
                    valid
                });
                generator.generate_level_custom(terrain, accept);

                state_manager.borrow_mut().start_game();
                STARTED
            } else {
                NOT_STARTED
            }
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 6 (1 soldier, 2 all-in-one-shot targets, 6 turns, scattered obstacles `min_count = 10`).
    fn setup_level_6(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let target_manager = modules.borrow_mut().get_module::<GraphwarTargetManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();
        let pos_manager = modules.borrow_mut().get_module::<GraphwarPlanePosManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 6".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 1);
            event_handler.process_events();

            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            state_manager.borrow_mut().reset_targets_on_partial_hit = true;
            event_handler.process_events();

            mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
            state_manager.borrow_mut().set_turn_limit(Some(6));

            let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
            let terrain = Box::new(|| {
                GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10);
            });

            let accept = Box::new(|| {
                let target_manager = target_manager.borrow();
                let soldier_manager = soldier_manager.borrow();
                let pos_manager = pos_manager.borrow();

                let target_ids: Vec<_> = target_manager.get_all_targets().map(|id| *id).collect();
                let soldier_id = soldier_manager.get_all_soldiers().next().unwrap();

                let soldier_pos = pos_manager.get_position(*soldier_id).unwrap();
                let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                let paths = calculator.calculate_paths();

                let mut valid = soldier_pos.pos_x < -10.0;
                if let Some(path) = paths.get(soldier_id) {
                    for target_id in &target_ids {
                        if !path.iter().any(|id| id == target_id) {
                            valid = false;
                            break;
                        }
                    }
                }

                let mut leftmost = None;
                let mut min_x = 0.0;
                for target_id in &target_ids {
                    let target_pos = pos_manager.get_position(*target_id).unwrap();
                    if leftmost.is_none() || target_pos.pos_x < min_x {
                        leftmost = Some(target_id);
                        min_x = target_pos.pos_x;
                    }
                }

                if let Some(source) = leftmost {
                    if let Some(path) = paths.get(source) {
                        for target_id in target_ids {
                            if !path.iter().any(|&id| id == target_id) {
                                valid = false;
                                break;
                            }
                        }
                    }
                }
                valid
            });
            generator.generate_level_custom(terrain, accept);

            state_manager.borrow_mut().start_game();
            STARTED
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 7 (1 soldier, 1 target, 1 turn, scattered obstacles `min_count = 6`).
    fn setup_level_7(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let target_manager = modules.borrow_mut().get_module::<GraphwarTargetManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();
        let pos_manager = modules.borrow_mut().get_module::<GraphwarPlanePosManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 7".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 1);
            event_handler.process_events();

            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            event_handler.process_events();

            mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
            state_manager.borrow_mut().set_turn_limit(Some(1));

            let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
            let terrain = Box::new(|| {
                GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 6);
            });

            let accept = Box::new(|| {
                let target_manager = target_manager.borrow();
                let soldier_manager = soldier_manager.borrow();
                let pos_manager = pos_manager.borrow();

                let target_id = target_manager.get_all_targets().next().unwrap();
                let soldier_id = soldier_manager.get_all_soldiers().next().unwrap();

                let target_pos = pos_manager.get_position(*target_id).unwrap();
                let soldier_pos = pos_manager.get_position(*soldier_id).unwrap();

                let mut pos = Vector2D::new(soldier_pos.pos_x, soldier_pos.pos_y);
                let target = Vector2D::new(target_pos.pos_x, target_pos.pos_y);
                let step = (target - pos).normalise() * 0.05;
                let obstacle_manager = modules.borrow_mut().get_module::<GraphwarObstacleManager>().unwrap();
                let mut blocked = false;
                for _ in 0..1000 {
                    pos += step;
                    if obstacle_manager.borrow().is_obstacle(&pos) {
                        blocked = true;
                    }
                    if pos.x > target_pos.pos_x {
                        break;
                    }
                }

                let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                let paths = calculator.calculate_paths();
                let mut reached = false;
                if let Some(path) = paths.get(soldier_id) {
                    reached = path.iter().any(|id| id == target_id);
                }
                blocked && reached && soldier_pos.pos_x < -10.0 && target_pos.pos_x > 10.0
            });
            generator.generate_level_custom(terrain, accept);

            state_manager.borrow_mut().start_game();
            STARTED
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 8 (1 soldier, 3 all-in-one-shot targets, 6 turns, scattered obstacles `min_count = 10`).
    fn setup_level_8(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let target_manager = modules.borrow_mut().get_module::<GraphwarTargetManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();
        let pos_manager = modules.borrow_mut().get_module::<GraphwarPlanePosManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 8".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 1);
            event_handler.process_events();

            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            state_manager.borrow_mut().reset_targets_on_partial_hit = true;
            event_handler.process_events();

            mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
            state_manager.borrow_mut().set_turn_limit(Some(6));

            let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
            let terrain = Box::new(|| {
                GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10);
            });

            let accept = Box::new(|| {
                let target_manager = target_manager.borrow();
                let soldier_manager = soldier_manager.borrow();
                let pos_manager = pos_manager.borrow();

                let target_ids: Vec<_> = target_manager.get_all_targets().map(|id| *id).collect();
                let soldier_id = soldier_manager.get_all_soldiers().next().unwrap();

                let soldier_pos = pos_manager.get_position(*soldier_id).unwrap();
                let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                let paths = calculator.calculate_paths();

                let mut valid = soldier_pos.pos_x < -10.0;
                if let Some(path) = paths.get(soldier_id) {
                    for target_id in &target_ids {
                        if !path.iter().any(|id| id == target_id) {
                            valid = false;
                            break;
                        }
                    }
                }

                if let Some(source) = target_ids.first() {
                    if let Some(path) = paths.get(source) {
                        for target_id in &target_ids {
                            if !path.iter().any(|id| id == target_id) {
                                valid = false;
                                break;
                            }
                        }
                    } else {
                        valid = false;
                    }
                }
                valid
            });
            generator.generate_level_custom(terrain, accept);

            state_manager.borrow_mut().start_game();
            STARTED
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 9 (3 soldiers vs. difficulty-25 bot, scattered obstacles `min_count = 5`).
    fn setup_level_9(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 9".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 3);
            event_handler.process_events();

            let bot_id = state_manager.borrow_mut().request_new_player(connection_id);
            event_handler.process_events();
            if let Some(bot_id) = bot_id {
                team_manager.borrow_mut().add_to_team(bot_id, GraphwarTeam::Team2);
                event_handler.process_events();

                let event = ge::BotAddedEvent { connection_id, player_id: bot_id, level: 25 };
                event_queue.borrow_mut().add_event(GraphwarEvent::BotAdded(event));
                event_handler.process_events();

                state_manager.borrow_mut().set_player_num_soldiers(bot_id, 3);
                event_handler.process_events();

                mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);

                let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
                let terrain = Box::new(|| {
                    GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5);
                });

                let accept = Box::new(|| {
                    let soldier_manager = soldier_manager.borrow();
                    let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                    let paths = calculator.calculate_paths();
                    let mut valid = true;
                    for soldier_id in soldier_manager.get_soldiers_from_owner(player_id) {
                        for opponent_id in soldier_manager.get_soldiers_from_owner(bot_id) {
                            if let Some(path) = paths.get(&soldier_id) {
                                if !path.iter().any(|&id| id == opponent_id) {
                                    valid = false;
                                    break;
                                }
                            }
                        }
                    }
                    valid
                });
                generator.generate_level_custom(terrain, accept);

                state_manager.borrow_mut().start_game();
                STARTED
            } else {
                NOT_STARTED
            }
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 10 (1 soldier, 2 all-in-one-shot targets, 6 turns, `EveryFive` grid).
    fn setup_level_10(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let target_manager = modules.borrow_mut().get_module::<GraphwarTargetManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();
        let pos_manager = modules.borrow_mut().get_module::<GraphwarPlanePosManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 10".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 1);
            event_handler.process_events();

            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            state_manager.borrow_mut().reset_targets_on_partial_hit = true;
            event_handler.process_events();

            mode_manager.borrow_mut().set_axis_mode(AxisMode::EveryFive);
            mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
            state_manager.borrow_mut().set_turn_limit(Some(6));

            let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
            let terrain = Box::new(|| {
                GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10);
            });

            let accept = Box::new(|| {
                let target_manager = target_manager.borrow();
                let soldier_manager = soldier_manager.borrow();
                let pos_manager = pos_manager.borrow();

                let target_ids: Vec<_> = target_manager.get_all_targets().map(|id| *id).collect();
                let soldier_id = soldier_manager.get_all_soldiers().next().unwrap();

                let soldier_pos = pos_manager.get_position(*soldier_id).unwrap();
                let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                let paths = calculator.calculate_paths();

                let mut valid = soldier_pos.pos_x < -10.0;
                if let Some(path) = paths.get(soldier_id) {
                    for target_id in &target_ids {
                        if !path.iter().any(|id| id == target_id) {
                            valid = false;
                            break;
                        }
                    }
                }

                if let Some(source) = target_ids.first() {
                    if let Some(path) = paths.get(source) {
                        for target_id in &target_ids {
                            if !path.iter().any(|id| id == target_id) {
                                valid = false;
                                break;
                            }
                        }
                    } else {
                        valid = false;
                    }
                }
                valid
            });
            generator.generate_level_custom(terrain, accept);

            state_manager.borrow_mut().start_game();
            STARTED
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 11 (3 soldiers vs. difficulty-50 bot, `SimultaneousTurns`, `EveryFive` grid).
    fn setup_level_11(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let turn_manager = modules.borrow_mut().get_module::<GraphwarTurnManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 11".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 3);
            event_handler.process_events();

            let bot_id = state_manager.borrow_mut().request_new_player(connection_id);
            event_handler.process_events();
            if let Some(bot_id) = bot_id {
                team_manager.borrow_mut().add_to_team(bot_id, GraphwarTeam::Team2);
                event_handler.process_events();

                let event = ge::BotAddedEvent { connection_id, player_id: bot_id, level: 50 };
                event_queue.borrow_mut().add_event(GraphwarEvent::BotAdded(event));
                event_handler.process_events();

                state_manager.borrow_mut().set_player_num_soldiers(bot_id, 3);
                event_handler.process_events();

                mode_manager.borrow_mut().set_axis_mode(AxisMode::EveryFive);
                mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
                turn_manager.borrow_mut().set_turn_mode(TurnMode::SimultaneousTurns);

                let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
                let terrain = Box::new(|| {
                    GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5);
                });

                let accept = Box::new(|| {
                    let soldier_manager = soldier_manager.borrow();
                    let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                    let paths = calculator.calculate_paths();
                    let mut valid = true;
                    for soldier_id in soldier_manager.get_soldiers_from_owner(player_id) {
                        for opponent_id in soldier_manager.get_soldiers_from_owner(bot_id) {
                            if let Some(path) = paths.get(&soldier_id) {
                                if !path.iter().any(|&id| id == opponent_id) {
                                    valid = false;
                                    break;
                                }
                            }
                        }
                    }
                    valid
                });
                generator.generate_level_custom(terrain, accept);

                state_manager.borrow_mut().start_game();
                STARTED
            } else {
                NOT_STARTED
            }
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 12 (1 soldier, 1 target, 5 turns, center obstacle, `OnlyMain` axes).
    fn setup_level_12(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        #[cfg(not(feature = "player-build"))]
        let thread_rng = level_stream(event_queue);
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let target_manager = modules.borrow_mut().get_module::<GraphwarTargetManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();
        let pos_manager = modules.borrow_mut().get_module::<GraphwarPlanePosManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 12".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 1);
            event_handler.process_events();

            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            event_handler.process_events();

            mode_manager.borrow_mut().set_axis_mode(AxisMode::OnlyMain);
            mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
            state_manager.borrow_mut().set_turn_limit(Some(5));

            let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
            let terrain = Box::new(|| {
                let obstacle_manager = modules.borrow_mut().get_module::<GraphwarObstacleManager>().unwrap();
                obstacle_manager.borrow_mut().clear_obstacles();
                let radius = thread_rng().gen::<f64>() * 5.0 + 3.0;
                obstacle_manager.borrow_mut().add_obstacle([0.0, 0.0], radius);
            });

            let accept = Box::new(|| {
                let target_manager = target_manager.borrow();
                let soldier_manager = soldier_manager.borrow();
                let pos_manager = pos_manager.borrow();

                let target_id = target_manager.get_all_targets().next().unwrap();
                let soldier_id = soldier_manager.get_all_soldiers().next().unwrap();

                let target_pos = pos_manager.get_position(*target_id).unwrap();
                let soldier_pos = pos_manager.get_position(*soldier_id).unwrap();

                let mut pos = Vector2D::new(soldier_pos.pos_x, soldier_pos.pos_y);
                let step = (Vector2D::new(target_pos.pos_x, target_pos.pos_y) - pos).normalise() * 0.05;
                let obstacle_manager = modules.borrow_mut().get_module::<GraphwarObstacleManager>().unwrap();

                for _ in 0..1000 {
                    pos += step;
                    if obstacle_manager.borrow().is_obstacle(&pos) {
                        return true;
                    }
                    if pos.x > target_pos.pos_x {
                        break;
                    }
                }
                false
            });
            generator.generate_level_custom(terrain, accept);

            state_manager.borrow_mut().start_game();
            STARTED
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 13 (1 soldier, 2 all-in-one-shot targets, 5 turns, `OnlyMain` axes).
    fn setup_level_13(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let target_manager = modules.borrow_mut().get_module::<GraphwarTargetManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();
        let pos_manager = modules.borrow_mut().get_module::<GraphwarPlanePosManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 13".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 1);
            event_handler.process_events();

            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            state_manager.borrow_mut().reset_targets_on_partial_hit = true;
            event_handler.process_events();

            mode_manager.borrow_mut().set_axis_mode(AxisMode::OnlyMain);
            mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
            state_manager.borrow_mut().set_turn_limit(Some(5));

            let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
            let terrain = Box::new(|| {
                GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10);
            });

            let accept = Box::new(|| {
                let target_manager = target_manager.borrow();
                let soldier_manager = soldier_manager.borrow();
                let pos_manager = pos_manager.borrow();

                let target_ids: Vec<_> = target_manager.get_all_targets().map(|id| *id).collect();
                let soldier_id = soldier_manager.get_all_soldiers().next().unwrap();

                let soldier_pos = pos_manager.get_position(*soldier_id).unwrap();
                let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                let paths = calculator.calculate_paths();

                let mut valid = soldier_pos.pos_x < -10.0;
                if let Some(path) = paths.get(soldier_id) {
                    for target_id in &target_ids {
                        if !path.iter().any(|id| id == target_id) {
                            valid = false;
                            break;
                        }
                    }
                }

                if let Some(source) = target_ids.first() {
                    if let Some(path) = paths.get(source) {
                        for target_id in &target_ids {
                            if !path.iter().any(|id| id == target_id) {
                                valid = false;
                                break;
                            }
                        }
                    } else {
                        valid = false;
                    }
                }
                valid
            });
            generator.generate_level_custom(terrain, accept);

            state_manager.borrow_mut().start_game();
            STARTED
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 14 (4 soldiers vs. difficulty-100 bot, `SimultaneousTurns`, `OnlyMain` axes).
    fn setup_level_14(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();
        let turn_manager = modules.borrow_mut().get_module::<GraphwarTurnManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 14".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 4);
            event_handler.process_events();

            let bot_id = state_manager.borrow_mut().request_new_player(connection_id);
            event_handler.process_events();
            if let Some(bot_id) = bot_id {
                team_manager.borrow_mut().add_to_team(bot_id, GraphwarTeam::Team2);
                event_handler.process_events();

                let event = ge::BotAddedEvent { connection_id, player_id: bot_id, level: 100 };
                event_queue.borrow_mut().add_event(GraphwarEvent::BotAdded(event));
                event_handler.process_events();

                state_manager.borrow_mut().set_player_num_soldiers(bot_id, 4);
                event_handler.process_events();

                mode_manager.borrow_mut().set_axis_mode(AxisMode::OnlyMain);
                mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
                turn_manager.borrow_mut().set_turn_mode(TurnMode::SimultaneousTurns);

                let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
                let terrain = Box::new(|| {
                    GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 5);
                });

                let accept = Box::new(|| {
                    let soldier_manager = soldier_manager.borrow();
                    let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                    let paths = calculator.calculate_paths();
                    let mut valid = true;
                    for soldier_id in soldier_manager.get_soldiers_from_owner(player_id) {
                        for opponent_id in soldier_manager.get_soldiers_from_owner(bot_id) {
                            if let Some(path) = paths.get(&soldier_id) {
                                if !path.iter().any(|&id| id == opponent_id) {
                                    valid = false;
                                    break;
                                }
                            }
                        }
                    }
                    valid
                });
                generator.generate_level_custom(terrain, accept);

                state_manager.borrow_mut().start_game();
                STARTED
            } else {
                NOT_STARTED
            }
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 15 (5 soldiers vs. difficulty-250 bot, `NoAxis`).
    fn setup_level_15(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();
        let turn_manager = modules.borrow_mut().get_module::<GraphwarTurnManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 15".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 5);
            event_handler.process_events();

            let bot_id = state_manager.borrow_mut().request_new_player(connection_id);
            event_handler.process_events();
            if let Some(bot_id) = bot_id {
                team_manager.borrow_mut().add_to_team(bot_id, GraphwarTeam::Team2);
                event_handler.process_events();

                let event = ge::BotAddedEvent { connection_id, player_id: bot_id, level: 250 };
                event_queue.borrow_mut().add_event(GraphwarEvent::BotAdded(event));
                event_handler.process_events();

                state_manager.borrow_mut().set_player_num_soldiers(bot_id, 5);
                event_handler.process_events();

                mode_manager.borrow_mut().set_axis_mode(AxisMode::NoAxis);
                mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
                turn_manager.borrow_mut().set_turn_mode(TurnMode::SequentialTurns);

                let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
                let terrain = Box::new(|| {
                    GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10);
                });

                let accept = Box::new(|| {
                    let soldier_manager = soldier_manager.borrow();
                    let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                    let paths = calculator.calculate_paths();
                    let mut valid = true;
                    for soldier_id in soldier_manager.get_soldiers_from_owner(player_id) {
                        for opponent_id in soldier_manager.get_soldiers_from_owner(bot_id) {
                            if let Some(path) = paths.get(&soldier_id) {
                                if !path.iter().any(|&id| id == opponent_id) {
                                    valid = false;
                                    break;
                                }
                            }
                        }
                    }
                    valid
                });
                generator.generate_level_custom(terrain, accept);

                state_manager.borrow_mut().start_game();
                STARTED
            } else {
                NOT_STARTED
            }
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 16 (1 soldier, 1 target, `DiffEqFunction`, no obstacles, bounded target slope).
    fn setup_level_16(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let target_manager = modules.borrow_mut().get_module::<GraphwarTargetManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();
        let pos_manager = modules.borrow_mut().get_module::<GraphwarPlanePosManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 16".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 1);
            event_handler.process_events();

            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            event_handler.process_events();

            mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
            mode_manager.borrow_mut().set_function_mode(FunctionMode::DiffEqFunction);

            let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
            let terrain = Box::new(|| {
                let obstacle_manager = modules.borrow_mut().get_module::<GraphwarObstacleManager>().unwrap();
                obstacle_manager.borrow_mut().clear_obstacles();
            });

            let accept = Box::new(|| {
                let target_manager = target_manager.borrow();
                let soldier_manager = soldier_manager.borrow();
                let pos_manager = pos_manager.borrow();

                let target_id = target_manager.get_all_targets().next().unwrap();
                let soldier_id = soldier_manager.get_all_soldiers().next().unwrap();

                let target_pos = pos_manager.get_position(*target_id).unwrap();
                let soldier_pos = pos_manager.get_position(*soldier_id).unwrap();

                let slope = (target_pos.pos_y - soldier_pos.pos_y) / (target_pos.pos_x - soldier_pos.pos_x);
                slope.abs() > 0.1 && slope.abs() < 2.0
            });
            generator.generate_level_custom(terrain, accept);

            state_manager.borrow_mut().start_game();
            STARTED
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 17 (1 soldier, 2 all-in-one-shot targets, 6 turns, `DiffEqFunction`).
    fn setup_level_17(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let target_manager = modules.borrow_mut().get_module::<GraphwarTargetManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();
        let pos_manager = modules.borrow_mut().get_module::<GraphwarPlanePosManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 17".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 1);
            event_handler.process_events();

            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            state_manager.borrow_mut().add_target(GraphwarTeam::Team2);
            state_manager.borrow_mut().reset_targets_on_partial_hit = true;
            event_handler.process_events();

            mode_manager.borrow_mut().set_function_mode(FunctionMode::DiffEqFunction);
            mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
            state_manager.borrow_mut().set_turn_limit(Some(6));

            let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
            let terrain = Box::new(|| {
                GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10);
            });

            let accept = Box::new(|| {
                let target_manager = target_manager.borrow();
                let soldier_manager = soldier_manager.borrow();
                let pos_manager = pos_manager.borrow();

                let target_ids: Vec<_> = target_manager.get_all_targets().map(|id| *id).collect();
                let soldier_id = soldier_manager.get_all_soldiers().next().unwrap();

                let soldier_pos = pos_manager.get_position(*soldier_id).unwrap();
                let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                let paths = calculator.calculate_paths();

                let mut valid = soldier_pos.pos_x < -10.0;
                if let Some(path) = paths.get(soldier_id) {
                    for target_id in &target_ids {
                        if !path.iter().any(|id| id == target_id) {
                            valid = false;
                            break;
                        }
                    }
                }

                let mut leftmost = None;
                let mut min_x = 0.0;
                for target_id in &target_ids {
                    let target_pos = pos_manager.get_position(*target_id).unwrap();
                    if leftmost.is_none() || target_pos.pos_x < min_x {
                        leftmost = Some(target_id);
                        min_x = target_pos.pos_x;
                    }
                }

                if let Some(source) = leftmost {
                    if let Some(path) = paths.get(source) {
                        for target_id in target_ids {
                            if !path.iter().any(|&id| id == target_id) {
                                valid = false;
                                break;
                            }
                        }
                    }
                }
                valid
            });
            generator.generate_level_custom(terrain, accept);

            state_manager.borrow_mut().start_game();
            STARTED
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 18 (3 soldiers vs. difficulty-100 bot, `DiffEqFunction`).
    fn setup_level_18(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 18".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 3);
            event_handler.process_events();

            let bot_id = state_manager.borrow_mut().request_new_player(connection_id);
            event_handler.process_events();
            if let Some(bot_id) = bot_id {
                team_manager.borrow_mut().add_to_team(bot_id, GraphwarTeam::Team2);
                event_handler.process_events();

                let event = ge::BotAddedEvent { connection_id, player_id: bot_id, level: 100 };
                event_queue.borrow_mut().add_event(GraphwarEvent::BotAdded(event));
                event_handler.process_events();

                state_manager.borrow_mut().set_player_num_soldiers(bot_id, 3);
                event_handler.process_events();

                mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
                mode_manager.borrow_mut().set_function_mode(FunctionMode::DiffEqFunction);

                let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
                let terrain = Box::new(|| {
                    GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10);
                });

                let accept = Box::new(|| {
                    let soldier_manager = soldier_manager.borrow();
                    let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                    let paths = calculator.calculate_paths();
                    let mut valid = true;
                    for soldier_id in soldier_manager.get_soldiers_from_owner(player_id) {
                        for opponent_id in soldier_manager.get_soldiers_from_owner(bot_id) {
                            if let Some(path) = paths.get(&soldier_id) {
                                if !path.iter().any(|&id| id == opponent_id) {
                                    valid = false;
                                    break;
                                }
                            }
                        }
                    }
                    valid
                });
                generator.generate_level_custom(terrain, accept);

                state_manager.borrow_mut().start_game();
                STARTED
            } else {
                NOT_STARTED
            }
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 19 (4 soldiers vs. difficulty-100 bot, `DiffEqFunction`, `OnlyMain` axes).
    fn setup_level_19(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 19".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 4);
            event_handler.process_events();

            let bot_id = state_manager.borrow_mut().request_new_player(connection_id);
            event_handler.process_events();
            if let Some(bot_id) = bot_id {
                team_manager.borrow_mut().add_to_team(bot_id, GraphwarTeam::Team2);
                event_handler.process_events();

                let event = ge::BotAddedEvent { connection_id, player_id: bot_id, level: 100 };
                event_queue.borrow_mut().add_event(GraphwarEvent::BotAdded(event));
                event_handler.process_events();

                state_manager.borrow_mut().set_player_num_soldiers(bot_id, 4);
                event_handler.process_events();

                mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
                mode_manager.borrow_mut().set_axis_mode(AxisMode::OnlyMain);
                mode_manager.borrow_mut().set_function_mode(FunctionMode::DiffEqFunction);

                let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
                let terrain = Box::new(|| {
                    GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 10);
                });

                let accept = Box::new(|| {
                    let soldier_manager = soldier_manager.borrow();
                    let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                    let paths = calculator.calculate_paths();
                    let mut valid = true;
                    for soldier_id in soldier_manager.get_soldiers_from_owner(player_id) {
                        for opponent_id in soldier_manager.get_soldiers_from_owner(bot_id) {
                            if let Some(path) = paths.get(&soldier_id) {
                                if !path.iter().any(|&id| id == opponent_id) {
                                    valid = false;
                                    break;
                                }
                            }
                        }
                    }
                    valid
                });
                generator.generate_level_custom(terrain, accept);

                state_manager.borrow_mut().start_game();
                STARTED
            } else {
                NOT_STARTED
            }
        } else {
            NOT_STARTED
        }
    }

    /// Sets up Campaign Level 20 (5 soldiers vs. difficulty-250 bot, `DiffEqFunction`, `NoAxis`, `min_count = 15`).
    fn setup_level_20(
        connection_id: u32,
        modules: &Modules,
        event_queue: &Rc<RefCell<GraphwarEventQueue>>,
        event_handler: &mut GraphwarEventHandler,
    ) -> SetupStatus {
        let state_manager = modules.borrow_mut().get_module::<GraphwarGameStateManager>().unwrap();
        let player_manager = modules.borrow_mut().get_module::<GraphwarPlayerManager>().unwrap();
        let team_manager = modules.borrow_mut().get_module::<GraphwarTeamManager>().unwrap();
        let mode_manager = modules.borrow_mut().get_module::<GraphwarModeManager>().unwrap();
        let soldier_manager = modules.borrow_mut().get_module::<GraphwarSoldierManager>().unwrap();

        let player_id = player_manager.borrow_mut().get_players_from_connection(connection_id).first().copied();
        if let Some(player_id) = player_id {

            state_manager.borrow_mut().set_name("Level 20".to_owned());
            event_handler.process_events();

            team_manager.borrow_mut().add_to_team(player_id, GraphwarTeam::Team1);
            event_handler.process_events();

            state_manager.borrow_mut().set_player_num_soldiers(player_id, 5);
            event_handler.process_events();

            let bot_id = state_manager.borrow_mut().request_new_player(connection_id);
            event_handler.process_events();
            if let Some(bot_id) = bot_id {
                team_manager.borrow_mut().add_to_team(bot_id, GraphwarTeam::Team2);
                event_handler.process_events();

                let event = ge::BotAddedEvent { connection_id, player_id: bot_id, level: 250 };
                event_queue.borrow_mut().add_event(GraphwarEvent::BotAdded(event));
                event_handler.process_events();

                state_manager.borrow_mut().set_player_num_soldiers(bot_id, 5);
                event_handler.process_events();

                mode_manager.borrow_mut().set_time_mode(TimeMode::TimerInf);
                mode_manager.borrow_mut().set_axis_mode(AxisMode::NoAxis);
                mode_manager.borrow_mut().set_function_mode(FunctionMode::DiffEqFunction);

                let generator = GraphwarLevelGenerator { modules: Rc::downgrade(modules), event_queue: event_queue.clone() };
                let terrain = Box::new(|| {
                    GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), 15);
                });

                let accept = Box::new(|| {
                    let soldier_manager = soldier_manager.borrow();
                    let calculator = GraphwarPathCalculator { modules: Rc::downgrade(modules) };
                    let paths = calculator.calculate_paths();
                    let mut valid = true;
                    for soldier_id in soldier_manager.get_soldiers_from_owner(player_id) {
                        for opponent_id in soldier_manager.get_soldiers_from_owner(bot_id) {
                            if let Some(path) = paths.get(&soldier_id) {
                                if !path.iter().any(|&id| id == opponent_id) {
                                    valid = false;
                                    break;
                                }
                            }
                        }
                    }
                    valid
                });
                generator.generate_level_custom(terrain, accept);

                state_manager.borrow_mut().start_game();
                STARTED
            } else {
                NOT_STARTED
            }
        } else {
            NOT_STARTED
        }
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_level_manager.rs"]
pub(crate) mod tests;

/// Packed 4-byte mode configuration word (`function`, `turn`, `axis`, `time` in little-endian order).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LevelModes {
    pub mode_word: u32,
}

impl LevelModes {
    /// `FunctionMode` byte: `0` = normal `f(x)`, `1` = differential equation (`level_16..=20`).
    pub fn function(self) -> u8 {
        (self.mode_word & 0xff) as u8
    }

    /// `TurnMode` byte: `0` = `SequentialTurns`, `1` = `SimultaneousTurns` (`level_11` and `level_14`).
    pub fn turn(self) -> u8 {
        ((self.mode_word >> 8) & 0xff) as u8
    }

    /// `AxisMode` byte: `3` = `EveryUnit`, `2` = `EveryFive`, `1` = `OnlyMain`, `0` = `NoAxis`.
    pub fn axis(self) -> u8 {
        ((self.mode_word >> 16) & 0xff) as u8
    }

    /// `TimeMode` byte (`5` = `TimerInf` across all 21 campaign levels).
    pub fn time(self) -> u8 {
        ((self.mode_word >> 24) & 0xff) as u8
    }
}

/// Byte size of [`LevelData`] in 64-bit builds.
pub const LEVEL_DATA_SIZE: usize = 64;

/// Campaign preview popup entry stored inside [`GraphwarLevelManager`].
#[repr(C)]
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LevelData {
    pub title: String,
    pub description: String,
    pub turn_limit: Option<u32>,
    pub modes: LevelModes,
}

impl GraphwarLevelManager {
    /// Build the preview entries. Level 10 shows four turns but starts with six.
    pub fn new() -> Self {
        let mut levels = std::collections::HashMap::new();
        levels.insert(
            "level_0".to_owned(),
            LevelData {
                title: "Level 0".to_owned(),
                description: "Write a function of x to hit the target.".to_owned(),
                turn_limit: None,
                modes: LevelModes { mode_word: 0x0503_0000 },
            },
        );
        levels.insert(
            "level_1".to_owned(),
            LevelData {
                title: "Level 1".to_owned(),
                description: "A constant is always added to your function. You can see it on the bottom right corner of the screen. It makes sure the function is shot by your soldier.".to_owned(),
                turn_limit: Some(5),
                modes: LevelModes { mode_word: 0x0503_0000 },
            },
        );
        levels.insert(
            "level_2".to_owned(),
            LevelData {
                title: "Level 2".to_owned(),
                description: "There are obstacles in the cartesian plane that don't let your function go through. Try to make a function that goes around them.".to_owned(),
                turn_limit: Some(5),
                modes: LevelModes { mode_word: 0x0503_0000 },
            },
        );
        levels.insert(
            "level_3".to_owned(),
            LevelData {
                title: "Level 3".to_owned(),
                description: "You now have multiple soldiers in your team. At each turn you will shoot from a different one.".to_owned(),
                turn_limit: Some(10),
                modes: LevelModes { mode_word: 0x0503_0000 },
            },
        );
        levels.insert(
            "level_4".to_owned(),
            LevelData {
                title: "Level 4".to_owned(),
                description: "Try going around a plane with more obstacles.".to_owned(),
                turn_limit: Some(10),
                modes: LevelModes { mode_word: 0x0503_0000 },
            },
        );
        levels.insert(
            "level_5".to_owned(),
            LevelData {
                title: "Level 5".to_owned(),
                description: "Play against an opponent that shoots back.".to_owned(),
                turn_limit: None,
                modes: LevelModes { mode_word: 0x0503_0000 },
            },
        );
        levels.insert(
            "level_6".to_owned(),
            LevelData {
                title: "Level 6".to_owned(),
                description: "You must hit these targets in a single shot to destroy them.".to_owned(),
                turn_limit: Some(6),
                modes: LevelModes { mode_word: 0x0503_0000 },
            },
        );
        levels.insert(
            "level_7".to_owned(),
            LevelData {
                title: "Level 7".to_owned(),
                description: "Destroy your target in your first try.".to_owned(),
                turn_limit: Some(1),
                modes: LevelModes { mode_word: 0x0503_0000 },
            },
        );
        levels.insert(
            "level_8".to_owned(),
            LevelData {
                title: "Level 8".to_owned(),
                description: "Hit all targets in a single shot to destroy them.".to_owned(),
                turn_limit: Some(6),
                modes: LevelModes { mode_word: 0x0503_0000 },
            },
        );
        levels.insert(
            "level_9".to_owned(),
            LevelData {
                title: "Level 9".to_owned(),
                description: "Play against a smarter opponent.".to_owned(),
                turn_limit: None,
                modes: LevelModes { mode_word: 0x0503_0000 },
            },
        );
        levels.insert(
            "level_10".to_owned(),
            LevelData {
                title: "Level 10".to_owned(),
                description: "Hit all targets in a single shot to destroy them. The finer grid lines are gone.".to_owned(),
                turn_limit: Some(4),
                modes: LevelModes { mode_word: 0x0502_0000 },
            },
        );
        levels.insert(
            "level_11".to_owned(),
            LevelData {
                title: "Level 11".to_owned(),
                description: "Play against an opponent on a plane with fewer grid lines. You and the opponent are also firing simultaneously.".to_owned(),
                turn_limit: None,
                modes: LevelModes { mode_word: 0x0502_0100 },
            },
        );
        levels.insert(
            "level_12".to_owned(),
            LevelData {
                title: "Level 12".to_owned(),
                description: "Most grid lines are gone. Try hitting a target.".to_owned(),
                turn_limit: Some(5),
                modes: LevelModes { mode_word: 0x0501_0000 },
            },
        );
        levels.insert(
            "level_13".to_owned(),
            LevelData {
                title: "Level 13".to_owned(),
                description: "Destroy two targets in a single shot.".to_owned(),
                turn_limit: Some(5),
                modes: LevelModes { mode_word: 0x0501_0000 },
            },
        );
        levels.insert(
            "level_14".to_owned(),
            LevelData {
                title: "Level 14".to_owned(),
                description: "Play against an opponent with almost no grids.".to_owned(),
                turn_limit: None,
                modes: LevelModes { mode_word: 0x0501_0100 },
            },
        );
        levels.insert(
            "level_15".to_owned(),
            LevelData {
                title: "Level 15".to_owned(),
                description: "The main axes are gone. The opponent is smarter than ever.".to_owned(),
                turn_limit: None,
                modes: LevelModes { mode_word: 0x0500_0000 },
            },
        );
        levels.insert(
            "level_16".to_owned(),
            LevelData {
                title: "Level 16".to_owned(),
                description: "You are now writting a differential equation instead of a function. Write a differential equation in terms of x and y. Your shot will be the solution to the differential equation using the position of the soldier that shot it as the initial condition.".to_owned(),
                turn_limit: None,
                modes: LevelModes { mode_word: 0x0503_0001 },
            },
        );
        levels.insert(
            "level_17".to_owned(),
            LevelData {
                title: "Level 17".to_owned(),
                description: "You must hit both targets in a single shot with a differential equation to destroy them.".to_owned(),
                turn_limit: Some(6),
                modes: LevelModes { mode_word: 0x0503_0001 },
            },
        );
        levels.insert(
            "level_18".to_owned(),
            LevelData {
                title: "Level 18".to_owned(),
                description: "Fight an opponent with differential equations.".to_owned(),
                turn_limit: None,
                modes: LevelModes { mode_word: 0x0503_0001 },
            },
        );
        levels.insert(
            "level_19".to_owned(),
            LevelData {
                title: "Level 19".to_owned(),
                description: "Fight an opponent with differential equations with less grid lines.".to_owned(),
                turn_limit: None,
                modes: LevelModes { mode_word: 0x0501_0001 },
            },
        );
        levels.insert(
            "level_20".to_owned(),
            LevelData {
                title: "Level 20".to_owned(),
                description: "Fight an opponent with differential equations and no grid lines.".to_owned(),
                turn_limit: None,
                modes: LevelModes { mode_word: 0x0500_0001 },
            },
        );
        Self { levels }
    }

    /// Looks up preview popup metadata by level key (`"level_0"` .. `"level_20"`).
    pub fn get_level_data(&self, key: &str) -> Option<&LevelData> {
        let key = key.to_owned();
        self.levels.get(&key)
    }
}

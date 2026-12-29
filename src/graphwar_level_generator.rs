//! Generates level terrain obstacles, places soldier and target entities on
//! team-specific board halves, and validates cross-team path reachability.

use std::cell::RefCell;
use std::rc::{Rc, Weak};
use vector2d::Vector2D;

pub use crate::graphwar_campaign_control::ObstacleMode;
use crate::graphwar_event_queue::GraphwarEventQueue;
pub use crate::graphwar_level_manager::LEVEL_COUNT;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_path_calculator::GraphwarPathCalculator;
use crate::graphwar_plane_pos_manager::{GraphwarPlanePosManager, PosDef};
use crate::graphwar_soldier_manager::GraphwarSoldierManager;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};

/// Circular terrain obstacle in board coordinates.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Obstacle {
    pub x: f64,
    pub y: f64,
    pub r: f64,
}

/// Coordinates terrain generation, entity placement retries, and connectivity checks.
#[repr(C)]
pub struct GraphwarLevelGenerator {
    pub modules: Weak<RefCell<GraphwarModuleContainer>>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
}

impl GraphwarLevelGenerator {
    /// Generates a level using custom `terrain` and `accept` callbacks while buffering events.
    ///
    /// For each generated terrain, up to 5 entity placement attempts are tried before clearing
    /// the event buffer and regenerating terrain. Soldiers are placed first, followed by targets.
    /// Once all entities fit and `accept()` returns `true`, buffered events are flushed.
    pub fn generate_level_custom(
        &self,
        mut terrain: Box<dyn FnMut() + '_>,
        mut accept: Box<dyn FnMut() -> bool + '_>,
    ) {
        #[cfg(all(test, not(feature = "player-build")))]
        if crate::graphwar_level_manager::tests::drive_layout(&self.modules, &mut *accept) {
            return;
        }
        self.event_queue.borrow_mut().set_buffering(true);
        'terrain: loop {
            self.event_queue.borrow_mut().clear_buffer();
            terrain();
            for _ in 0..5 {
                self.clear_positions();
                if self.place_soldiers() || self.place_targets() {
                    continue;
                }
                if accept() {
                    break 'terrain;
                }
            }
        }
        self.event_queue.borrow_mut().send_buffer();
        self.event_queue.borrow_mut().set_buffering(false);
    }

    /// Checks cross-team reachability and balances equally sized teams.
    pub fn generate_level(&self) {
        let terrain = Box::new(|| Self::generate_terrain(self.modules.clone(), 5));
        let modules = self.modules.clone();
        let accept = Box::new(|| Self::check_layout(modules.clone()));
        self.generate_level_custom(terrain, accept);
    }

    fn check_layout(modules: Weak<RefCell<GraphwarModuleContainer>>) -> bool {
        let calculator = GraphwarPathCalculator { modules: modules.clone() };
        let paths = calculator.calculate_paths();
        #[cfg(all(test, not(feature = "player-build")))]
        let paths = generation_flow_tests::path_rows(&calculator.modules, paths);

        let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(&modules).unwrap();
        let soldier_manager = soldier_manager.borrow();
        let team_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(&modules).unwrap();

        let mut team1 = Vec::new();
        let mut team2 = Vec::new();

        for &id in soldier_manager.get_all_soldiers() {
            match team_manager.borrow().get_team(id) {
                Some(GraphwarTeam::Team1) => team1.push(id),
                Some(GraphwarTeam::Team2) => team2.push(id),
                None => (),
            }
        }

        let mut valid = true;
        for (&id, path) in &paths {
            match team_manager.borrow().get_team(id) {
                Some(GraphwarTeam::Team1) => {
                    if team2.iter().any(|other| !path.iter().any(|id| id == other)) {
                        valid = false;
                        break;
                    }
                }
                Some(GraphwarTeam::Team2) => {
                    if team1.iter().any(|other| !path.iter().any(|id| id == other)) {
                        valid = false;
                        break;
                    }
                }
                None => (),
            }
        }

        if team1.len() == team2.len() {
            // Count directed pairs, including a soldier reaching itself.
            let count = |ids: &[u32]| {
                let mut total = 0u32;
                for source in ids {
                    if let Some(path) = paths.get(source) {
                        for target in ids {
                            if path.iter().any(|id| id == target) {
                                total = total.wrapping_add(1);
                            }
                        }
                    }
                }
                total
            };
            let a = count(&team1);
            let b = count(&team2);
            valid &= a.abs_diff(b) <= a.max(b) / 100;
        }
        valid
    }

    fn clear_positions(&self) {
        let pos_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(&self.modules).unwrap();
        pos_manager.borrow_mut().clear_positions();
    }

    /// Generates a terrain with at least `min_count` obstacles.
    pub fn generate_terrain(modules: Weak<RefCell<GraphwarModuleContainer>>, min_count: i32) {
        let obstacle_manager = GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(&modules).unwrap();
        obstacle_manager.borrow_mut().generate_obstacles(min_count);
    }

    fn place_soldiers(&self) -> bool {
        let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(&self.modules).unwrap();
        let soldier_manager = soldier_manager.borrow();

        for &entity_id in soldier_manager.get_all_soldiers() {
            if self.place_entity(entity_id) {
                return true;
            }
        }
        false
    }

    fn place_targets(&self) -> bool {
        let target_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTargetManager>(&self.modules).unwrap();
        let target_manager = target_manager.borrow();

        for &entity_id in target_manager.get_all_targets() {
            if self.place_entity(entity_id) {
                return true;
            }
        }
        false
    }

    /// Returns true only when the layout needs another placement pass.
    pub fn place_entity(&self, entity_id: u32) -> bool {
        use rand::Rng;
        #[cfg(feature = "player-build")]
        use rand::thread_rng;
        #[cfg(not(feature = "player-build"))]
        let thread_rng = crate::_scaffold::server_scope::level_stream(&self.event_queue);

        let team_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(&self.modules).unwrap();
        let pos_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(&self.modules).unwrap();

        if let Some(team) = team_manager.borrow().get_team(entity_id) {
            for _ in 0..PLACE_ENTITY_MAX_TRIES {
                let mut pos_x = thread_rng().gen::<f64>() * 23.0 + 1.0;
                let u = thread_rng().gen::<f64>();
                let pos_y = (u + u) * 14.0 - 14.0;

                if team == GraphwarTeam::Team1 {
                    pos_x = -pos_x;
                }

                if !self.position_too_close(pos_x, pos_y)
                    && !self.is_blocked(pos_x, pos_y)
                {
                    let position = PosDef {
                        pos_x,
                        pos_y,
                        radius: PLACE_ENTITY_RADIUS,
                    };
                    pos_manager.borrow_mut().set_position(entity_id, position);
                    return false;
                }
            }
            return true;
        }
        false
    }

    fn position_too_close(&self, x: f64, y: f64) -> bool {
        let pos_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(&self.modules).unwrap();

        for entity_id in pos_manager.borrow().get_all_positions() {
            if let Some(obj_pos) = pos_manager.borrow().get_position(entity_id) {
                let d = Vector2D::new(obj_pos.pos_x - x, obj_pos.pos_y - y).length();
                if d < obj_pos.radius + PLACE_ENTITY_GAP_HALF + PLACE_ENTITY_GAP_BIG {
                    return true;
                }
            }
        }
        false
    }

    fn is_blocked(&self, x: f64, y: f64) -> bool {
        let obstacle_manager = GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(&self.modules).unwrap();
        let obstacle_manager = obstacle_manager.borrow();
        placement_blocked(|xy| obstacle_manager.is_obstacle(xy), x, y)
    }
}

/// Default collision radius assigned to entities placed by [`GraphwarLevelGenerator::place_entity`].
pub const PLACE_ENTITY_RADIUS: f64 = 0.5;

/// Maximum random placement attempts per entity before aborting the layout pass.
pub const PLACE_ENTITY_MAX_TRIES: u32 = 100;

/// New entity radius term added to an existing entity's radius during clearance checks.
pub const PLACE_ENTITY_GAP_HALF: f64 = 0.5;

/// Minimum extra separation margin required between placed entities.
pub const PLACE_ENTITY_GAP_BIG: f64 = 2.0;

/// Multiplier `1/16` applied to `i * PI` (`i = 0, 2, ..., 30`) for the 16 radial obstacle probes.
pub const PLACE_ENTITY_ANGLE_STEP: f64 = 0.0625;

/// Exclusive loop bound for the radial angle counter (`i` steps by 2 from `0` to `30`).
pub const PLACE_ENTITY_ANGLE_LIMIT: i32 = 32;

/// Probes 16 radial directions around `(x, y)` at distances `0.25`, `0.5`, and `1.0`.
/// Returns `true` if any probe hits an obstacle (the center point itself is not probed).
fn placement_blocked(
    mut occupied: impl FnMut(&Vector2D<f64>) -> bool,
    x: f64,
    y: f64,
) -> bool {
    let center = Vector2D::new(x, y);
    let mut i: i32 = 0;
    while i != PLACE_ENTITY_ANGLE_LIMIT {
        let ang = (i as f64) * std::f64::consts::PI * PLACE_ENTITY_ANGLE_STEP;
        let (sin, cos) = ang.sin_cos();
        let direction = Vector2D::new(cos, sin);
        let half = direction * 0.5;
        let middle = center + half;
        let near = center + half * 0.5;
        let far = center + direction;
        if occupied(&near) || occupied(&middle) || occupied(&far) {
            return true;
        }
        i += 2;
    }
    false
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_level_generator__generation_flow_tests.rs"]
mod generation_flow_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_level_generator__tests.rs"]
mod tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_level_generator__place_entity_tests.rs"]
mod place_entity_tests;

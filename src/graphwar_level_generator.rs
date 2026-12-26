//! Generates level terrain obstacles, places soldier and target entities on
//! team-specific board halves, and validates cross-team path reachability.

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::_scaffold::function_math::sin_cos_turn;
#[cfg(not(feature = "player-build"))]
pub use crate::_scaffold::level_catalog::{
    generate, generate_center, obstacles_from_seed, params_for_level, place_entity_x_abs,
    place_entity_y, ObstacleParams, LEVEL_OBSTACLE_PARAMS, TWO_M53,
};
pub use crate::graphwar_campaign_control::ObstacleMode;
use crate::graphwar_event_queue::GraphwarEventQueue;
pub use crate::graphwar_level_manager::LEVEL_COUNT;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::{GraphwarTeam, TeamTable};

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
    pub container: Weak<RefCell<GraphwarModuleContainer>>,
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
        self.event_queue.borrow_mut().set_buffering(true);
        loop {
            self.event_queue.borrow_mut().clear_buffer();
            terrain();
            'layout: for _ in 0..5 {
                {
                    let positions = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(
                        &self.container,
                    ).unwrap();
                    positions.borrow_mut().data.lock().unwrap().positions.clear();
                }

                // Visit each roster in hash order and release it before the next stage.
                for &id in GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container)
                    .unwrap().borrow().get_all_soldiers()
                {
                    if self.place_entity(id) {
                        continue 'layout;
                    }
                }
                for &id in GraphwarModuleContainer::get_module_wk::<GraphwarTargetManager>(&self.container)
                    .unwrap().borrow().get_all_targets()
                {
                    if self.place_entity(id) {
                        continue 'layout;
                    }
                }
                if accept() {
                    let mut queue = self.event_queue.borrow_mut();
                    queue.send_buffer();
                    queue.set_buffering(false);
                    return;
                }
            }
        }
    }

    /// Checks cross-team reachability and balances equally sized teams.
    pub fn generate_level(&self) {
        use crate::graphwar_path_calculator::GraphwarPathCalculator;

        let container = self.container.clone();
        self.generate_level_custom(
            Box::new(|| Self::generate_terrain(self.container.clone(), 5)),
            Box::new(|| {
                let modules = container.clone();
                let calculator = modules.clone();
                let paths = GraphwarPathCalculator::calculate_paths(&calculator);
                #[cfg(all(test, not(feature = "player-build")))]
                let paths = generation_flow_tests::path_rows(&calculator, paths);

                let soldiers = GraphwarModuleContainer::get_module_wk::<SoldierTable>(&modules).unwrap();
                let soldiers = soldiers.borrow();
                let teams = GraphwarModuleContainer::get_module_wk::<TeamTable>(&modules).unwrap();
                let mut team1 = Vec::new();
                let mut team2 = Vec::new();
                for &id in soldiers.get_all_soldiers() {
                    match teams.borrow().get_team(id) {
                        Some(GraphwarTeam::Team1) => team1.push(id),
                        Some(GraphwarTeam::Team2) => team2.push(id),
                        None => (),
                    }
                }

                let mut valid = true;
                for (&id, reachable) in &paths {
                    let teams = teams.borrow();
                    let opponents = match teams.get_team(id) {
                        Some(GraphwarTeam::Team1) => &team2,
                        Some(GraphwarTeam::Team2) => &team1,
                        None => continue,
                    };
                    if opponents.iter().any(|other| !reachable.contains(other)) {
                        valid = false;
                        break;
                    }
                }

                if team1.len() == team2.len() {
                    // Count directed pairs, including each reachable soldier itself.
                    let count = |ids: &[u32]| -> u32 {
                        ids.iter()
                            .filter_map(|id| paths.get(id))
                            .map(|row| ids.iter().filter(|id| row.contains(id)).count() as u32)
                            .fold(0, u32::wrapping_add)
                    };
                    let a = count(&team1);
                    let b = count(&team2);
                    valid &= a.abs_diff(b) <= a.max(b) / 100;
                }
                valid
            }),
        )
    }

    /// Populates `GraphwarObstacleManager` with scattered obstacles having at least `min_count` entries.
    pub fn generate_terrain(
        container: Weak<RefCell<GraphwarModuleContainer>>,
        min_count: i32,
    ) {
        let obstacles = GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(
            &container,
        ).unwrap();
        obstacles.borrow_mut().generate_obstacles(min_count);
    }

    /// Attempts up to 100 random candidate positions for `id` on its team's half of the board.
    ///
    /// Entities without a team assignment are skipped immediately (returning `false`).
    /// Returns `false` once a valid non-overlapping, unobstructed position is recorded,
    /// or `true` if all 100 placement attempts fail (signaling the caller to retry the layout).
    pub fn place_entity(&self, id: u32) -> bool {
        use rand::Rng;
        #[cfg(feature = "player-build")]
        use rand::thread_rng;
        #[cfg(not(feature = "player-build"))]
        let thread_rng = crate::_scaffold::server_scope::level_stream(&self.event_queue);

        let teams = GraphwarModuleContainer::get_module_wk::<TeamTable>(&self.container).unwrap();
        let positions = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(
            &self.container,
        ).unwrap();
        let teams = teams.borrow();
        let Some(team) = teams.get_team(id) else {
            return false;
        };
        for _ in 0..PLACE_ENTITY_MAX_TRIES {
            let mut x = thread_rng().gen::<f64>() * 23.0 + 1.0;
            let u = thread_rng().gen::<f64>();
            let y = (u + u) * 14.0 - 14.0;
            if team == GraphwarTeam::Team1 {
                x = -x;
            }

            {
                let current = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(
                    &self.container,
                ).unwrap();
                if position_too_close(&current, x, y) {
                    continue;
                }
            }
            {
                let obstacles = GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(
                    &self.container,
                ).unwrap();
                let obstacles = obstacles.borrow();
                if placement_blocked(|xy| obstacles.is_obstacle(&xy.into()), x, y) {
                    continue;
                }
            }

            positions.borrow_mut().set_position(id, [x, y, PLACE_ENTITY_RADIUS].into());
            return false;
        }
        true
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

/// Returns `true` if `(x, y)` lies closer than `other.radius + 0.5 + 2.0` to any existing entity.
fn position_too_close(positions: &RefCell<GraphwarPlanePosManager>, x: f64, y: f64) -> bool {
    for other in positions.borrow().get_all_positions() {
        let Some(p) = positions.borrow().get_position(other) else { continue };
        let d = entity_distance(p.pos_x - x, p.pos_y - y);
        if d < p.radius + PLACE_ENTITY_GAP_HALF + PLACE_ENTITY_GAP_BIG {
            return true;
        }
    }
    false
}

/// Probes 16 radial directions around `(x, y)` at distances `0.25`, `0.5`, and `1.0`.
/// Returns `true` if any probe hits an obstacle (the center point itself is not probed).
fn placement_blocked(mut occupied: impl FnMut([f64; 2]) -> bool, x: f64, y: f64) -> bool {
    let mut i: i32 = 0;
    while i != PLACE_ENTITY_ANGLE_LIMIT {
        let ang = (i as f64) * std::f64::consts::PI * PLACE_ENTITY_ANGLE_STEP;
        let (sin, cos) = sin_cos_turn(ang);
        for k in [0.25_f64, 0.5, 1.0] {
            let (ox, oy) = probe_offset(cos, sin, k);
            if occupied([x + ox, y + oy]) {
                return true;
            }
        }
        i += 2;
    }
    false
}

/// Computes Euclidean distance as `sqrt(dx * dx + dy * dy)` matching direct squared-sum evaluation.
pub fn entity_distance(dx: f64, dy: f64) -> f64 {
    (dx * dx + dy * dy).sqrt()
}

/// Computes the radial probe offset `k * (cos, sin)` for `k` in `{1.0, 0.5, 0.25}` via successive halving.
pub fn probe_offset(cos: f64, sin: f64, k: f64) -> (f64, f64) {
    match k {
        1.0 => (cos, sin),
        0.5 => (0.5 * cos, 0.5 * sin),
        0.25 => {
            let (hx, hy) = (0.5 * cos, 0.5 * sin);
            (0.5 * hx, 0.5 * hy)
        }
        _ => unreachable!("place_entity only uses probe radii 1.0, 0.5, and 0.25"),
    }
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

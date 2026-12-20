//! Generates level terrain obstacles, places soldier and target entities on
//! team-specific board halves, and validates cross-team path reachability.

use crate::_scaffold::function_math::sin_cos_turn;
use std::cell::RefCell;
use std::rc::{Rc, Weak};

#[cfg(all(test, not(feature = "player-build")))]
use crate::_scaffold::rng::normal;
#[cfg(all(test, not(feature = "player-build")))]
use crate::graphwar_event as ge;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::_scaffold::rng::ChaCha12;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_team_manager::{GraphwarTeam, TeamTable};

/// Circular terrain obstacle in board coordinates.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Obstacle {
    pub x: f64,
    pub y: f64,
    pub r: f64,
}

/// Generates a scattered obstacle layout with at least `min_count` obstacles.
pub fn generate(next: &mut dyn FnMut() -> u64, min_count: i32) -> Vec<Obstacle> {
    GraphwarObstacleManager::scatter(next, min_count).collect()
}

/// Generates a single obstacle centered at the origin with radius in `[3.0, 8.0)`.
pub fn generate_center(next: &mut dyn FnMut() -> u64) -> Vec<Obstacle> {
    vec![Obstacle {
        x: 0.0,
        y: 0.0,
        r: center_radius(next),
    }]
}

pub(crate) fn center_radius(next: &mut dyn FnMut() -> u64) -> f64 {
    let u = ((next() >> 11) as f64) * (1.0 / 9007_199_254_740_992.0);
    u * 5.0 + 3.0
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
        next: &mut dyn FnMut() -> u64,
        mut terrain: Box<dyn FnMut(&mut dyn FnMut() -> u64) + '_>,
        mut accept: Box<dyn FnMut() -> bool + '_>,
    ) {
        self.event_queue.borrow_mut().set_buffering(true);
        loop {
            self.event_queue.borrow_mut().clear_buffer();
            terrain(next);
            'layout: for _ in 0..5 {
                let positions = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(
                    &self.container,
                ).unwrap();
                positions.borrow().data.lock().unwrap().positions.clear();

                // Hash-table iteration order determines RNG consumption per entity.
                let soldiers = GraphwarModuleContainer::get_module_wk::<SoldierTable>(
                    &self.container,
                ).unwrap();
                for &id in soldiers.borrow().get_all_soldiers() {
                    if self.place_entity(id, next) {
                        continue 'layout;
                    }
                }
                let targets = GraphwarModuleContainer::get_module_wk::<GraphwarTargetManager>(
                    &self.container,
                ).unwrap();
                for &id in targets.borrow().get_all_targets() {
                    if self.place_entity(id, next) {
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

    /// Generates a standard multiplayer/skirmish level with scattered terrain (`min_count = 5`)
    /// and balanced cross-team reachability validation.
    pub fn generate_level(&self) {
        #[cfg(not(feature = "player-build"))]
        if let Some(rng) = crate::_scaffold::server_scope::generator(&self.event_queue) {
            return self.generate_level_with_rng(&mut || rng.borrow_mut().next_u64());
        }
        self.generate_level_with_rng(&mut rand::random);
    }

    /// Generates a standard level drawing random words from `next`.
    pub fn generate_level_with_rng(&self, next: &mut dyn FnMut() -> u64) {
        let terrain = Box::new(|next: &mut dyn FnMut() -> u64| {
            Self::generate_terrain(self.container.clone(), 5, next)
        });
        let container = self.container.clone();
        self.generate_level_custom(
            next,
            terrain,
            Box::new(|| {
                let paths = crate::graphwar_path_calculator::GraphwarPathCalculator::calculate_paths(
                    &container,
                );
                let soldiers = GraphwarModuleContainer::get_module_wk::<SoldierTable>(
                    &container,
                ).unwrap();
                let teams = GraphwarModuleContainer::get_module_wk::<TeamTable>(
                    &container,
                ).unwrap();
                let ids: Vec<_> = soldiers.borrow().get_all_soldiers().copied().collect();
                let teams = teams.borrow();
                Self::accept_level_paths(&ids, &teams, &paths)
            }),
        )
    }

    // Validates that every teamed entity can reach all opposing soldiers, and for equal-sized
    // teams checks that intra-team directed reachability counts differ by at most 1%.
    fn accept_level_paths(
        soldiers: &[u32],
        teams: &TeamTable,
        paths: &std::collections::HashMap<u32, Vec<u32>>,
    ) -> bool {
        let team1: Vec<_> = soldiers.iter().copied()
            .filter(|&id| teams.get_team(id) == Some(GraphwarTeam::Team1)).collect();
        let team2: Vec<_> = soldiers.iter().copied()
            .filter(|&id| teams.get_team(id) == Some(GraphwarTeam::Team2)).collect();
        for (&id, reachable) in paths {
            let opponents = match teams.get_team(id) {
                Some(GraphwarTeam::Team1) => &team2,
                Some(GraphwarTeam::Team2) => &team1,
                None => continue,
            };
            if opponents.iter().any(|other| !reachable.contains(other)) {
                return false;
            }
        }
        if team1.len() == team2.len() {
            let count = |ids: &[u32]| -> u32 {
                ids.iter().filter_map(|id| paths.get(id))
                    .map(|reachable| ids.iter().filter(|id| reachable.contains(id)).count() as u32)
                    .fold(0u32, u32::wrapping_add)
            };
            let a = count(&team1);
            let b = count(&team2);
            if a.abs_diff(b) > a.max(b) / 100 {
                return false;
            }
        }
        true
    }

    /// Populates `GraphwarObstacleManager` with scattered obstacles having at least `min_count` entries.
    pub fn generate_terrain(
        container: Weak<RefCell<GraphwarModuleContainer>>,
        min_count: i32,
        next: &mut dyn FnMut() -> u64,
    ) {
        let obstacles = GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(
            &container,
        ).unwrap();
        obstacles.borrow_mut().generate_obstacles(next, min_count);
    }

    /// Attempts up to 100 random candidate positions for `id` on its team's half of the board.
    ///
    /// Entities without a team assignment are skipped immediately (returning `false`).
    /// Returns `false` once a valid non-overlapping, unobstructed position is recorded,
    /// or `true` if all 100 placement attempts fail (signaling the caller to retry the layout).
    pub fn place_entity(&self, id: u32, next: &mut dyn FnMut() -> u64) -> bool {
        let teams = GraphwarModuleContainer::get_module_wk::<TeamTable>(&self.container).unwrap();
        let positions = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(
            &self.container,
        ).unwrap();
        let Some(team) = teams.borrow().get_team(id) else {
            return false;
        };
        let mut tries: u32 = 0;
        loop {
            if tries == PLACE_ENTITY_MAX_TRIES {
                return true;
            }
            tries += 1;

            let mut x = place_entity_x_abs(next);
            let y = place_entity_y(next);
            if team == GraphwarTeam::Team1 {
                x = -x;
            }

            let current = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(
                &self.container,
            ).unwrap();
            if position_too_close(&current.borrow(), x, y) {
                continue;
            }

            let obstacles = GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(
                &self.container,
            ).unwrap();
            let obstacles = obstacles.borrow();
            if placement_blocked(|xy| obstacles.is_obstacle(xy), x, y) {
                continue;
            }

            positions.borrow().set_position(id, [x, y, PLACE_ENTITY_RADIUS].into());
            return false;
        }
    }
}

/// Scale factor `2^-53` converting a 53-bit integer into a uniform `[0.0, 1.0)` `f64`.
pub const TWO_M53: f64 = f64::from_bits(0x3ca0_0000_0000_0000);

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
fn position_too_close(positions: &GraphwarPlanePosManager, x: f64, y: f64) -> bool {
    for other in positions.get_all_positions() {
        let Some(p) = positions.get_position(other) else { continue };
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

/// Samples an unsigned horizontal coordinate `|x| = u * 23.0 + 1.0` in `[1.0, 24.0)`.
pub fn place_entity_x_abs(next: &mut dyn FnMut() -> u64) -> f64 {
    let t = ((next() >> 11) as f64) * TWO_M53;
    t * 23.0 + 1.0
}

/// Samples a vertical coordinate `y = (u + u) * 14.0 + (-14.0)` in `[-14.0, 14.0)`.
pub fn place_entity_y(next: &mut dyn FnMut() -> u64) -> f64 {
    let t = ((next() >> 11) as f64) * TWO_M53;
    (t + t) * 14.0 + (-14.0)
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

/// Obstacle generation preset used across the 21 campaign levels.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ObstacleMode {
    /// Empty terrain with zero obstacles.
    None,
    /// Single obstacle at `(0.0, 0.0)` with radius in `[3.0, 8.0)`.
    Center,
    /// Randomly scattered obstacles clamped to a minimum count.
    Scatter,
}

/// Obstacle preset and minimum scatter count for a campaign level.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ObstacleParams {
    pub mode: ObstacleMode,
    /// Minimum obstacle count for [`ObstacleMode::Scatter`]; `0` for other modes.
    pub min_count: i32,
}

/// Obstacle generation parameters for all 21 campaign levels (`level_0` through `level_20`).
pub const LEVEL_OBSTACLE_PARAMS: [ObstacleParams; 21] = [
    ObstacleParams { mode: ObstacleMode::None, min_count: 0 },
    ObstacleParams { mode: ObstacleMode::None, min_count: 0 },
    ObstacleParams { mode: ObstacleMode::Center, min_count: 0 },
    ObstacleParams { mode: ObstacleMode::Center, min_count: 0 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 15 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 5 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 6 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 5 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 5 },
    ObstacleParams { mode: ObstacleMode::Center, min_count: 0 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 5 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    ObstacleParams { mode: ObstacleMode::None, min_count: 0 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 10 },
    ObstacleParams { mode: ObstacleMode::Scatter, min_count: 15 },
];

/// Total number of campaign levels.
pub const LEVEL_COUNT: usize = LEVEL_OBSTACLE_PARAMS.len();

/// Expands a 64-bit seed into a 32-byte ChaCha key using SplitMix64.
fn seed_key(seed: u64) -> [u8; 32] {
    let mut out = [0u8; 32];
    let mut s = seed;
    for chunk in out.chunks_mut(8) {
        s = s.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = s;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^= z >> 31;
        chunk.copy_from_slice(&z.to_le_bytes());
    }
    out
}

/// Returns the obstacle parameters for `level_index`, or `None` if out of range.
pub fn params_for_level(level_index: usize) -> Option<ObstacleParams> {
    LEVEL_OBSTACLE_PARAMS.get(level_index).copied()
}

/// Deterministically generates campaign obstacles for `(level_index, seed)`.
pub fn obstacles_from_seed(level_index: usize, seed: u64) -> Option<Vec<Obstacle>> {
    let params = params_for_level(level_index)?;
    let mut rng = ChaCha12::from_seed(&seed_key(seed));
    let mut next = || rng.next_u64();
    let out = match params.mode {
        ObstacleMode::None => Vec::new(),
        ObstacleMode::Center => generate_center(&mut next),
        ObstacleMode::Scatter => generate(&mut next, params.min_count),
    };
    Some(out)
}

#[cfg(test)]
fn test_generator(
    teams: &TeamTable,
    positions: &Rc<RefCell<GraphwarPlanePosManager>>,
    obstacles: &Rc<RefCell<GraphwarObstacleManager>>,
    soldiers: &[u32],
    targets: &[u32],
) -> (Rc<RefCell<GraphwarModuleContainer>>, GraphwarLevelGenerator) {
    let mut container = GraphwarModuleContainer::new();
    let mut sm = SoldierTable::default();
    let mut tm = GraphwarTargetManager::default();
    for &id in soldiers { sm.set_silent(id, 7); }
    for &id in targets { tm.add_target(id); }
    container.add_module(Rc::new(RefCell::new(sm)));
    container.add_module(Rc::new(RefCell::new(tm)));
    container.add_module(Rc::new(RefCell::new(TeamTable { data: teams.data.clone(), ..TeamTable::default() })));
    container.add_module(positions.clone());
    container.add_module(obstacles.clone());
    let event_queue = positions.borrow().event_queue.clone();
    let container = Rc::new(RefCell::new(container));
    let generator = GraphwarLevelGenerator { container: Rc::downgrade(&container), event_queue };
    (container, generator)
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

//! Board connectivity path probing used during level generation validation.

// Re-exported for offline sampling utilities.
#[cfg(not(feature = "player-build"))]
pub use crate::_scaffold::sampler::calculate;
pub use crate::graphwar_mode_manager::FunctionMode as Mode;
pub use crate::graphwar_shot_calculator::point_budget;

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
struct V32(i32, i32);

/// Stateless reachability calculator used to validate generated level layouts.
#[derive(Debug, Default, Clone, Copy)]
pub struct GraphwarPathCalculator;

impl GraphwarPathCalculator {
    /// Computes the list of reachable entity IDs for every positioned entity.
    ///
    /// Entities are mapped onto a half-unit grid using truncation toward zero
    /// (`((2.0 * x) as i32, (2.0 * y) as i32)`). From each entity's cell, a LIFO
    /// traversal probes obstacle occupancy at cell centers `(gx * 0.5 + 0.25, gy * 0.5 + 0.25)`.
    /// Unblocked cells expand vertically in both directions and horizontally away from
    /// (or along) the origin column (`x >= origin.x` for right, `x <= origin.x` for left),
    /// preventing horizontal backtracking. Occupants on visited cells, including blocked
    /// boundary cells and the starting entity itself, are recorded.
    pub fn calculate_paths(
        container: &std::rc::Weak<
            std::cell::RefCell<crate::graphwar_module_container::GraphwarModuleContainer>,
        >,
    ) -> std::collections::HashMap<u32, Vec<u32>> {
        use crate::graphwar_module_container::GraphwarModuleContainer;
        use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
        use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
        use std::collections::{HashMap, HashSet};
        let positions =
            GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(container).unwrap();
        let mut result = HashMap::new();
        for id in positions.borrow().get_all_positions() {
            let mut reachable = Vec::new();
            {
                let positions =
                    GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(container)
                        .unwrap();
                let obstacles =
                    GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(container)
                        .unwrap();
                let mut occupants = HashMap::new();
                for other in positions.borrow().get_all_positions() {
                    if let Some(p) = positions.borrow().get_position(other) {
                        let cell = V32((p.pos_x + p.pos_x) as i32, (p.pos_y + p.pos_y) as i32);
                        occupants.insert(cell, other);
                    }
                }
                let mut stack = Vec::new();
                let mut seen = HashSet::new();
                let mut vertical = Vec::new();
                vertical.push((0, 1));
                vertical.push((0, -1));
                let p = positions.borrow().get_position(id).unwrap();
                let origin = V32((p.pos_x + p.pos_x) as i32, (p.pos_y + p.pos_y) as i32);
                seen.insert(origin);
                stack.push(origin);

                while let Some(cell @ V32(x, y)) = stack.pop() {
                    let center = [x as f64 * 0.5 + 0.25, y as f64 * 0.5 + 0.25];
                    if !obstacles.borrow().is_obstacle(&center.into()) {
                        let mut visit = |next| {
                            if !seen.contains(&next) {
                                seen.insert(next);
                                stack.push(next);
                            }
                        };
                        for &(dx, dy) in &vertical {
                            visit(V32(x.wrapping_add(dx), y.wrapping_add(dy)));
                        }
                        if x >= origin.0 {
                            visit(V32(x.wrapping_add(1), y));
                        }
                        if x <= origin.0 {
                            visit(V32(x.wrapping_sub(1), y));
                        }
                    }
                    if let Some(&other) = occupants.get(&cell) {
                        reachable.push(other);
                    }
                }
            }
            result.insert(id, reachable);
        }
        result
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_path_calculator__path_grid_tests.rs"]
mod path_grid_tests;

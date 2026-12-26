//! Board connectivity path probing used during level generation validation.

// Re-exported for offline sampling utilities.
#[cfg(not(feature = "player-build"))]
pub use crate::_scaffold::sampler::calculate;
pub use crate::graphwar_mode_manager::FunctionMode as Mode;
pub use crate::graphwar_shot_calculator::point_budget;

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
        container: &std::rc::Weak<std::cell::RefCell<crate::graphwar_module_container::GraphwarModuleContainer>>,
    ) -> std::collections::HashMap<u32, Vec<u32>> {
        use crate::graphwar_module_container::GraphwarModuleContainer;
        use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
        use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
        use std::collections::{HashMap, HashSet};
        let mut result = HashMap::new();
        let positions = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(container)
            .unwrap();
        for id in positions.borrow().get_all_positions() {
            let position_handle =
                GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(container).unwrap();
            let obstacle_handle =
                GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(container).unwrap();
            let positions = position_handle.borrow();
            let obstacles = obstacle_handle.borrow();
            let mut occupants = HashMap::new();
            for other in positions.get_all_positions() {
                if let Some(p) = positions.get_position(other) {
                    occupants.insert(((p.pos_x + p.pos_x) as i32, (p.pos_y + p.pos_y) as i32), other);
                }
            }
            let p = positions.get_position(id).expect("calculate_paths: missing position");
            let origin = ((p.pos_x + p.pos_x) as i32, (p.pos_y + p.pos_y) as i32);
            let mut seen = HashSet::from([origin]);
            let mut stack = vec![origin];
            let mut reachable = Vec::new();
            while let Some((x, y)) = stack.pop() {
                if !obstacles.is_obstacle([x as f64 * 0.5 + 0.25, y as f64 * 0.5 + 0.25]) {
                    let mut push = |cell| {
                        if seen.insert(cell) {
                            stack.push(cell);
                        }
                    };
                    push((x, y.wrapping_add(1)));
                    push((x, y.wrapping_sub(1)));
                    if x >= origin.0 {
                        push((x.wrapping_add(1), y));
                    }
                    if x <= origin.0 {
                        push((x.wrapping_sub(1), y));
                    }
                }
                if let Some(&other) = occupants.get(&(x, y)) {
                    reachable.push(other);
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

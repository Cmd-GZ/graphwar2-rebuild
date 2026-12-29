//! Reachability on the half-unit grid used during level generation.

use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::rc::Weak;
use vector2d::Vector2D;

pub use crate::graphwar_mode_manager::FunctionMode as Mode;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
pub use crate::graphwar_shot_calculator::point_budget;

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
struct V32(i32, i32);

/// Computes reachability for a candidate layout.
#[derive(Debug, Default, Clone)]
pub struct GraphwarPathCalculator {
    pub modules: Weak<RefCell<GraphwarModuleContainer>>,
}

impl GraphwarPathCalculator {
    /// Returns the occupants reachable from each positioned entity.
    pub fn calculate_paths(&self) -> HashMap<u32, Vec<u32>> {
        let pos_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(&self.modules).unwrap();

        let mut paths = HashMap::new();

        for entity_id in pos_manager.borrow().get_all_positions() {
            let path = self.calculate_path(entity_id);
            paths.insert(entity_id, path);
        }

        paths
    }

    /// Search vertically and away from the starting column, without doubling back.
    fn calculate_path(&self, entity_id: u32) -> Vec<u32> {
        let pos_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(&self.modules).unwrap();
        let obstacle_manager = GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(&self.modules).unwrap();

        let mut reachable = Vec::new();
        let mut occupants = HashMap::new();

        for target_entity_id in pos_manager.borrow().get_all_positions() {
            if let Some(pos_def) = pos_manager.borrow().get_position(target_entity_id) {
                let cell = V32(
                    (pos_def.pos_x + pos_def.pos_x) as i32,
                    (pos_def.pos_y + pos_def.pos_y) as i32,
                );
                occupants.insert(cell, target_entity_id);
            }
        }

        let mut stack = Vec::new();
        let mut seen = HashSet::new();

        let mut vertical = Vec::new();
        vertical.push(Vector2D::new(0, 1));
        vertical.push(Vector2D::new(0, -1));

        let start_pos = pos_manager.borrow().get_position(entity_id).unwrap();
        let origin = V32(
            (start_pos.pos_x + start_pos.pos_x) as i32,
            (start_pos.pos_y + start_pos.pos_y) as i32,
        );
        seen.insert(origin);
        stack.push(origin);

        while let Some(current_position) = stack.pop() {
            let V32(x, y) = current_position;
            if !Self::is_obstacle(current_position, &obstacle_manager.borrow()) {
                let mut visit = |next| {
                    if !seen.contains(&next) {
                        seen.insert(next);
                        stack.push(next);
                    }
                };

                for delta in &vertical {
                    visit(V32(x.wrapping_add(delta.x), y.wrapping_add(delta.y)));
                }
                if x >= origin.0 {
                    visit(V32(x.wrapping_add(1), y));
                }
                if x <= origin.0 {
                    visit(V32(x.wrapping_sub(1), y));
                }
            }

            // Occupants count even when their cell blocks further expansion.
            if let Some(&target) = occupants.get(&current_position) {
                reachable.push(target);
            }
        }
        reachable
    }

    fn is_obstacle(V32(x, y): V32, obstacle_manager: &GraphwarObstacleManager) -> bool {
        let center = Vector2D::new(x as f64 * 0.5 + 0.25, y as f64 * 0.5 + 0.25);
        obstacle_manager.is_obstacle(&center)
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_path_calculator__path_grid_tests.rs"]
mod path_grid_tests;

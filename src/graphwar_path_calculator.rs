//! 关卡连通性探查。Linux 0x467530 和 Android 0x3dca1c 均从位置与障碍表建格。
//! 曲线采样在 `graphwar_shot_calculator::GraphwarShotCalculator::calculate_function`。
//! 归属和双架构调用记录见 docs/06 §39。

// 为旧版离线工具保留导入路径。
pub use crate::_scaffold::sampler::calculate;
pub use crate::graphwar_mode_manager::FunctionMode as Mode;
pub use crate::graphwar_shot_calculator::point_budget;

/// 原版关卡验收用的路径探查器；无持久状态。
#[derive(Debug, Default, Clone, Copy)]
pub struct GraphwarPathCalculator;

impl GraphwarPathCalculator {
    /// 计算 `实体 id → 可探查到的实体 id 列表`。
    ///
    /// **观测**：Linux `0x467530`（FDE 到 `0x468a47`），arm64 `0x3dca1c`。
    /// 两平台均先 `get_all_positions`，逐 id `get_position`，以
    /// `((x+x) as i32, (y+y) as i32)` 建 `HashMap<(i32,i32),u32>`。
    /// **不是 floor**：负坐标也向零截断；同格覆盖，最后一个 id 留在格表。
    /// 每个起点重新建格表，遍历顺序沿用位置管理器的散列序（同格胜出 id
    /// 跨进程不确定，未固定原版哈希种子，**未知**）。
    ///
    /// 探查是 `Vec::pop` 的 LIFO（x86 `0x467ba4`），入栈即标记访问。
    /// 先依次压 `(0,1)`、`(0,-1)`；仅当 `x >= 起点.x` 压右邻格，
    /// `x <= 起点.x` 压左邻格（x86 `0x467ec0` / `0x46810c`）。因此
    /// 离开起点列后**不能横向折返**，不能替换成普通四向 BFS。
    /// 障碍探针是格中心 `(gx*0.5+0.25, gy*0.5+0.25)`，只采一点，
    /// 不采边/圆周。边界由 `is_obstacle` 的界外命中终止；无障碍时通常为
    /// 100×60 个可扩展格，**不是**另有一个固定尺寸网格数组。
    ///
    /// **观测**：实体记录在障碍判断/扩展之后（x86 `0x468360`），所以
    /// 被挡的边界格也能记录实体；含起点自己。返回为 48 B HashMap，值为
    /// Vec<u32>（x86 `0x467b22` 的入表及 `0x46860e` 的返回拷贝）。
    /// 0x467554 经容器 Weak 取位置表。每个起点再经 0x467680 / 0x46769b
    /// 读取位置与障碍管理器。默认开局的路径表在 0x468639 取样，
    /// 见 `tools/level_generator_oracle.py`。其他拓扑的合成用例为回归保护。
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

#[cfg(test)]
mod path_grid_tests {
    use super::GraphwarPathCalculator;
    use crate::graphwar_event_queue::GraphwarEventQueue;
    use crate::graphwar_obstacle_manager::ObstacleTable;
    use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
    use std::{cell::RefCell, rc::Rc};

    fn positions(points: &[(u32, f64, f64)]) -> Rc<RefCell<GraphwarPlanePosManager>> {
        let positions = GraphwarPlanePosManager::with_queue(Rc::new(RefCell::new(GraphwarEventQueue::new())));
        for &(id, x, y) in points {
            positions.borrow().set_position(id, [x, y, 0.5].into());
        }
        positions
    }

    fn test_paths(
        positions: &Rc<RefCell<GraphwarPlanePosManager>>,
        probe: &ObstacleTable,
    ) -> std::collections::HashMap<u32, Vec<u32>> {
        let modules = Rc::new(RefCell::new(crate::graphwar_module_container::GraphwarModuleContainer::new()));
        modules.borrow_mut().add_module(positions.clone());
        modules.borrow_mut().add_module(probe.manager.clone());
        GraphwarPathCalculator::calculate_paths(&Rc::downgrade(&modules))
    }

    #[test]
    fn empty_board_reaches_all_entities_including_self() {
        let p = positions(&[(1, -23.5, -14.0), (2, 23.0, 13.0), (3, 0.0, 0.0)]);
        let paths = test_paths(&p, &ObstacleTable::new());
        assert_eq!(paths.len(), 3);
        for mut reachable in paths.into_values() {
            reachable.sort_unstable();
            assert_eq!(reachable, [1, 2, 3]);
        }
    }

    #[test]
    fn full_height_wall_and_a_gap() {
        let p = positions(&[(1, -2.0, 0.0), (2, 2.0, 0.0)]);
        let probe = ObstacleTable::new();
        let obstacles = probe.manager.borrow();
        for row in -30..30 {
            obstacles.add_obstacle([0.25, row as f64 * 0.5 + 0.25], 0.3);
        }
        let paths = test_paths(&p, &probe);
        assert_eq!(paths[&1], [1]);
        assert_eq!(paths[&2], [2]);
        obstacles.destroy_obstacle([0.25, 4.25], 0.4);
        let paths = test_paths(&p, &probe);
        assert!(paths[&1].contains(&2));
        assert!(paths[&2].contains(&1));
    }

    #[test]
    fn lifo_order_and_obstructed_frontier_are_preserved() {
        let p = positions(&[(1, 0.1, 0.1), (2, -0.6, 0.1), (3, 0.6, 0.1),
                            (4, 0.1, -0.6), (5, 0.1, 0.6)]);
        let probe = ObstacleTable::new();
        let obstacles = probe.manager.borrow();
        obstacles.add_obstacle([0.0, 0.0], 100.0);
        obstacles.destroy_obstacle([0.25, 0.25], 0.15);
        let paths = test_paths(&p, &probe);
        // 原版先推上、下、右、左，后进先出。被挡格仍登记实体。
        assert_eq!(paths[&1], [1, 2, 3, 4, 5]);
        assert_eq!(paths[&2], [2]);
    }

    #[test]
    fn horizontal_backtracking_is_not_general_connectivity() {
        let p = positions(&[(1, 0.1, 0.1), (2, 0.6, 2.1)]);
        let probe = ObstacleTable::new();
        let obstacles = probe.manager.borrow();
        obstacles.add_obstacle([0.0, 0.0], 100.0);
        // 普通四向连通，但到终点必须先右行两格、上行、再左行。
        for (x, y) in [(0, 0), (1, 0), (2, 0), (2, 1), (2, 2), (2, 3), (2, 4), (1, 4)] {
            obstacles.destroy_obstacle([x as f64 * 0.5 + 0.25, y as f64 * 0.5 + 0.25], 0.15);
        }
        let paths = test_paths(&p, &probe);
        assert!(!paths[&1].contains(&2));
    }

    #[test]
    fn negative_coordinates_truncate_and_same_cell_overwrites() {
        let p = positions(&[(7, -0.1, -0.1), (8, 0.1, 0.1)]);
        let probe = ObstacleTable::new();
        let obstacles = probe.manager.borrow();
        obstacles.add_obstacle([0.0, 0.0], 100.0);
        let order = p.borrow().get_all_positions();
        let winner = *order.last().unwrap();
        let paths = test_paths(&p, &probe);
        assert_eq!(paths[&7], [winner]);
        assert_eq!(paths[&8], [winner]);
    }
}

    use super::GraphwarPathCalculator;
    use crate::graphwar_event_queue::GraphwarEventQueue;
    use crate::_scaffold::obstacle_probe::ObstacleTable;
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
        GraphwarPathCalculator { modules: Rc::downgrade(&modules) }.calculate_paths()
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

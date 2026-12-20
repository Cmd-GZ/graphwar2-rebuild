    use super::*;
    use crate::_scaffold::rng::ChaCha12;
    use crate::graphwar_event as ge;
    use crate::_scaffold::server_scope::ServerScope;
    use crate::{events::Event, graphwar_event_queue::GraphwarEventQueue};
    use std::{cell::RefCell, rc::Rc};

    pub(super) fn test_generator(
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

    fn positions() -> Rc<RefCell<GraphwarPlanePosManager>> {
        GraphwarPlanePosManager::with_queue(Rc::new(RefCell::new(GraphwarEventQueue::new())))
    }

    #[test]
    fn custom_success_places_soldiers_then_targets_and_flushes_once() {
        let p = positions();
        p.borrow().set_position(99, [0.0, 0.0, 0.5].into());
        let mut teams = TeamTable::default();
        teams.add_to_team(1, GraphwarTeam::Team1);
        teams.add_to_team(2, GraphwarTeam::Team2);
        let probe = crate::graphwar_obstacle_manager::ObstacleTable::with_queue(p.borrow().event_queue.clone());
        let mut rng = ChaCha12::from_seed(&[7; 32]);
        let (_world, generator) = test_generator(&teams, &p, &probe.manager, &[1], &[2]);
        let scope = ServerScope::with_level_words(&generator.event_queue, move || rng.next_u64());
        scope.during(|| generator.generate_level_custom(
            Box::new(|| probe.manager.borrow().clear_obstacles()),
            Box::new(|| {
                let p = p.borrow();
                assert!(p.get_position(99).is_none());
                assert!(p.get_position(1).unwrap().pos_x < 0.0);
                assert!(p.get_position(2).unwrap().pos_x > 0.0);
                let queue = p.event_queue.borrow();
                assert!(queue.is_buffering());
                assert_eq!(queue.len(), 1);
                assert_eq!(queue.staged_len(), 3);
                true
            }),
        ));
        let manager = p.borrow();
        let mut queue = manager.event_queue.borrow_mut();
        assert!(!queue.is_buffering());
        assert_eq!(queue.staged_len(), 0);
        use crate::graphwar_event::GraphwarEvent;
        assert_eq!(queue.get_event(), Some(GraphwarEvent::PosInfo(ge::PosInfoEvent {
            entity_id: 99, pos_x: 0.0, pos_y: 0.0, radius: 0.5,
        })));
        assert_eq!(queue.get_event(), Some(GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {})));
        for entity_id in [1, 2] {
            let [pos_x, pos_y, radius] = <[_; 3]>::from(manager.get_position(entity_id).unwrap());
            assert_eq!(queue.get_event(), Some(GraphwarEvent::PosInfo(ge::PosInfoEvent {
                entity_id, pos_x, pos_y, radius,
            })));
        }
        assert!(queue.is_empty());
    }

    #[test]
    fn rejected_connectivity_repositions_without_regenerating_terrain() {
        let p = positions();
        let mut teams = TeamTable::default();
        teams.add_to_team(1, GraphwarTeam::Team1);
        let probe = crate::graphwar_obstacle_manager::ObstacleTable::with_queue(p.borrow().event_queue.clone());
        let mut rng = ChaCha12::from_seed(&[9; 32]);
        let mut terrain_calls = 0;
        let mut candidates = Vec::new();
        let (_world, generator) = test_generator(&teams, &p, &probe.manager, &[1], &[]);
        let scope = ServerScope::with_level_words(&generator.event_queue, move || rng.next_u64());
        scope.during(|| generator.generate_level_custom(
            Box::new(|| { terrain_calls += 1; probe.manager.borrow().clear_obstacles(); }),
            Box::new(|| {
                let p = p.borrow();
                assert_eq!(p.get_all_positions().len(), 1);
                candidates.push(<[f64; 3]>::from(p.get_position(1).unwrap()));
                candidates.len() == 3
            }),
        ));
        assert_eq!(terrain_calls, 1);
        assert_ne!(candidates[0], candidates[1]);
        // 原版同一地形内不清失败布局的缓冲。
        let manager = p.borrow();
        let mut queue = manager.event_queue.borrow_mut();
        use crate::graphwar_event::GraphwarEvent;
        assert_eq!(queue.get_event(), Some(GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {})));
        for [pos_x, pos_y, radius] in candidates {
            assert_eq!(queue.get_event(), Some(GraphwarEvent::PosInfo(ge::PosInfoEvent {
                entity_id: 1, pos_x, pos_y, radius,
            })));
        }
        assert!(queue.is_empty());
    }

    #[test]
    fn fifth_rejected_layout_regenerates_and_discards_old_events() {
        let p = positions();
        let probe = crate::graphwar_obstacle_manager::ObstacleTable::with_queue(p.borrow().event_queue.clone());
        let mut terrain_calls = 0;
        let mut accepted_calls = 0;
        let (_world, generator) = test_generator(&TeamTable::default(), &p, &probe.manager, &[], &[]);
        let scope = ServerScope::with_level_words(&generator.event_queue, || panic!("unexpected placement"));
        scope.during(|| generator.generate_level_custom(
            Box::new(|| { terrain_calls += 1; probe.manager.borrow().clear_obstacles(); }),
            Box::new(|| { accepted_calls += 1; accepted_calls == 6 }),
        ));
        assert_eq!((terrain_calls, accepted_calls), (2, 6));
        let batch = p.borrow().event_queue.borrow_mut().drain_tags();
        assert_eq!(batch, [Event::ClearObstacles]);
    }

    #[test]
    fn placement_failure_skips_acceptance_and_event_batch_is_replaced() {
        let p = positions();
        let mut teams = TeamTable::default();
        teams.add_to_team(1, GraphwarTeam::Team1);
        let probe = crate::graphwar_obstacle_manager::ObstacleTable::with_queue(p.borrow().event_queue.clone());
        let mut terrain_calls = 0;
        let mut accept_calls = 0;
        let half = 1u64 << 63;
        let (_world, generator) = test_generator(&teams, &p, &probe.manager, &[1], &[]);
        let scope = ServerScope::with_level_words(&generator.event_queue, move || half);
        scope.during(|| generator.generate_level_custom(
            Box::new(|| {
                let o = probe.manager.borrow();
                terrain_calls += 1;
                o.clear_obstacles();
                if terrain_calls == 1 { o.add_obstacle([0.0, 0.0], 100.0); }
            }),
            Box::new(|| { accept_calls += 1; true }),
        ));
        assert_eq!((terrain_calls, accept_calls), (2, 1));
        assert_eq!(scope.level_draws(), vec![1; 5 * 100 * 2 + 2]);
        let batch = p.borrow().event_queue.borrow_mut().drain_tags();
        assert_eq!(batch, [Event::ClearObstacles, Event::PosInfo]);
    }

    type Paths = std::collections::HashMap<u32, Vec<u32>>;

    struct LayoutProbe {
        slots: std::collections::VecDeque<Paths>,
        positions: Vec<usize>,
        queue: Rc<RefCell<GraphwarEventQueue>>,
        weak: usize,
    }

    thread_local! {
        static LAYOUT: RefCell<Option<LayoutProbe>> = const { RefCell::new(None) };
    }

    pub(super) fn path_rows(container: &Weak<RefCell<GraphwarModuleContainer>>, real: Paths) -> Paths {
        LAYOUT.with_borrow_mut(|probe| {
            let Some(probe) = probe else { return real };
            assert_eq!(container.weak_count(), probe.weak + 3);
            let queue = probe.queue.borrow();
            assert!(queue.is_buffering());
            probe.positions.push(queue.staged_positions());
            probe.slots.pop_front().expect("unexpected layout retry")
        })
    }

    fn layouts(
        soldiers: &[u32],
        targets: &[u32],
        teams: &TeamTable,
        slots: Vec<Paths>,
    ) -> Vec<usize> {
        let p = positions();
        let obstacles = crate::graphwar_obstacle_manager::ObstacleTable::with_queue(p.borrow().event_queue.clone());
        let (world, generator) = test_generator(teams, &p, &obstacles.manager, soldiers, targets);
        let queue = generator.event_queue.clone();
        let weak = Rc::weak_count(&world);
        assert!(LAYOUT.replace(Some(LayoutProbe {
            slots: slots.into(), positions: Vec::new(), queue: queue.clone(), weak,
        })).is_none());
        let mut rng = ChaCha12::from_seed(&[13; 32]);
        let scope = ServerScope::with_level_words(&queue, move || rng.next_u64());
        scope.during(|| generator.generate_level());
        let seen = LAYOUT.take().unwrap().positions;
        assert_eq!(Rc::weak_count(&world), weak);
        let mut queue = queue.borrow_mut();
        assert!(!queue.is_buffering());
        assert_eq!(queue.staged_len(), 0);
        let batch = queue.drain_tags();
        assert_eq!(batch.iter().filter(|&&t| t == Event::ClearObstacles).count(), 1);
        assert_eq!(batch.iter().filter(|&&t| t == Event::PosInfo).count(), *seen.last().unwrap());
        seen
    }

    fn first_layout(soldiers: &[u32], teams: &TeamTable, paths: &Paths) -> bool {
        // An empty table accepts the second layout after a rejected first attempt.
        layouts(soldiers, &[], teams, vec![paths.clone(), Paths::new()]).len() == 1
    }

    #[test]
    fn ordinary_layout_matches_linux_for_missing_rows_and_balance_thresholds() {
        #[derive(serde::Deserialize)]
        struct Case {
            name: String,
            soldiers: Vec<u32>,
            teams: std::collections::HashMap<u32, u8>,
            paths: Paths,
            accept: bool,
        }

        let mut checked = 0;
        for line in include_str!("../../fixtures/level_balance.jsonl").lines() {
            let row: serde_json::Value = serde_json::from_str(line).unwrap();
            if row.get("paths").is_none() { continue; }
            let case: Case = serde_json::from_str(line).unwrap();
            let mut teams = TeamTable::default();
            for (id, team) in case.teams {
                teams.add_to_team(id, match team {
                    0 => GraphwarTeam::Team1, 1 => GraphwarTeam::Team2, _ => unreachable!(),
                });
            }
            assert_eq!(first_layout(&case.soldiers, &teams, &case.paths), case.accept, "{}", case.name);
            checked += 1;
        }
        assert_eq!(checked, 20);
    }

    #[test]
    fn ordinary_generation_retries_when_a_target_cannot_reach_an_opposing_soldier() {
        #[derive(serde::Deserialize)]
        struct Case {
            name: String,
            reject: usize,
            staged: Vec<usize>,
        }

        let mut teams = TeamTable::default();
        teams.add_to_team(172, GraphwarTeam::Team1);
        teams.add_to_team(175, GraphwarTeam::Team2);
        let mut checked = 0;
        for line in include_str!("../../fixtures/level_balance.jsonl").lines() {
            let row: serde_json::Value = serde_json::from_str(line).unwrap();
            if row.get("reject").is_none() { continue; }
            let case: Case = serde_json::from_str(line).unwrap();
            let mut slots = vec![Paths::from([(172, vec![172]), (175, vec![175])]); case.reject];
            slots.push(Paths::from([(172, vec![172]), (175, vec![175, 172])]));
            assert_eq!(layouts(&[172], &[175], &teams, slots), case.staged, "{}", case.name);
            checked += 1;
        }
        assert_eq!(checked, 5);
    }

    #[test]
    fn default_checks_all_opponents_and_equal_team_internal_balance() {
        use std::collections::HashMap;
        let mut teams = TeamTable::default();
        for id in [1, 2] { teams.add_to_team(id, GraphwarTeam::Team1); }
        for id in [3, 4] { teams.add_to_team(id, GraphwarTeam::Team2); }
        let mut paths = HashMap::from([
            (1, vec![1, 2, 3, 4]), (2, vec![1, 2, 3, 4]),
            (3, vec![1, 2, 3, 4]), (4, vec![1, 2, 3, 4]),
        ]);
        assert!(first_layout(&[1, 2, 3, 4], &teams, &paths));
        paths.get_mut(&1).unwrap().retain(|&id| id != 2);
        assert!(!first_layout(&[1, 2, 3, 4], &teams, &paths));
        paths.get_mut(&3).unwrap().retain(|&id| id != 4);
        assert!(first_layout(&[1, 2, 3, 4], &teams, &paths));
        paths.get_mut(&1).unwrap().retain(|&id| id != 3);
        assert!(!first_layout(&[1, 2, 3, 4], &teams, &paths));
    }

    #[test]
    fn default_generation_runs_both_callbacks() {
        let p = positions();
        let mut teams = TeamTable::default();
        teams.add_to_team(1, GraphwarTeam::Team1);
        teams.add_to_team(2, GraphwarTeam::Team2);
        let probe = crate::graphwar_obstacle_manager::ObstacleTable::with_queue(p.borrow().event_queue.clone());
        let mut rng = ChaCha12::from_seed(&[13; 32]);
        let (world, generator) = test_generator(&teams, &p, &probe.manager, &[1, 2], &[]);
        let before = Rc::weak_count(&world);
        let counts = Rc::new(RefCell::new(Vec::new()));
        let weak_counts = counts.clone();
        let observed = world.clone();
        let scope = ServerScope::with_level_words(&generator.event_queue, move || {
            // 0x474807..0x47486a。地形返回后释放按值传入的 Weak，
            // 验收闭包借用的那一份要保留到生成器返回。
            let current = Rc::weak_count(&observed);
            let mut weak_counts = weak_counts.borrow_mut();
            if weak_counts.last() != Some(&current) {
                weak_counts.push(current);
            }
            rng.next_u64()
        });
        scope.during(|| generator.generate_level());
        assert!(counts.borrow().starts_with(&[before + 2, before + 1]));
        assert_eq!(Rc::weak_count(&world), before);
        let batch = p.borrow().event_queue.borrow_mut().drain_tags();
        assert_eq!(batch[0], Event::ClearObstacles);
        assert!(batch.iter().filter(|&&ev| ev == Event::AddObstacle).count() >= 5);
        let paths = crate::graphwar_path_calculator::GraphwarPathCalculator::calculate_paths(
            &generator.container,
        );
        assert!(paths[&1].contains(&2) && paths[&2].contains(&1));
        assert!(p.borrow().event_queue.borrow().is_empty());
    }

    #[test]
    fn owned_callbacks_drop_after_flush_in_reverse_order() {
        struct Capture<'a>(
            &'a RefCell<Vec<&'static str>>,
            &'static str,
            &'a RefCell<GraphwarEventQueue>,
        );
        impl Drop for Capture<'_> {
            fn drop(&mut self) {
                assert!(!self.2.borrow().is_buffering());
                assert_eq!(self.2.borrow().staged_len(), 0);
                self.0.borrow_mut().push(self.1);
            }
        }
        let p = positions();
        let queue = p.borrow().event_queue.clone();
        let probe = crate::graphwar_obstacle_manager::ObstacleTable::with_queue(queue.clone());
        let (_world, generator) = test_generator(&TeamTable::default(), &p, &probe.manager, &[], &[]);
        let log = RefCell::new(Vec::new());
        let terrain = Capture(&log, "terrain", &queue);
        let layout = Capture(&log, "layout", &queue);
        let mut attempts = 0;
        let scope = ServerScope::with_level_words(&queue, || unreachable!());
        scope.during(|| generator.generate_level_custom(
            Box::new(move || {
                let _keep = &terrain;
                probe.manager.borrow().clear_obstacles();
            }),
            Box::new(move || {
                let _keep = &layout;
                attempts += 1;
                attempts == 6
            }),
        ));
        assert!(!queue.borrow().is_buffering());
        assert_eq!(*log.borrow(), ["layout", "terrain"]);
    }

    #[test]
    fn equal_team_balance_allows_one_percent_of_the_larger_count() {
        use std::collections::HashMap;
        let mut teams = TeamTable::default();
        let soldiers: Vec<u32> = (0..20).collect();
        for &id in &soldiers {
            teams.add_to_team(id, if id < 10 { GraphwarTeam::Team1 } else { GraphwarTeam::Team2 });
        }
        let mut paths: HashMap<_, _> = soldiers.iter().map(|&id| (id, soldiers.clone())).collect();
        paths.get_mut(&0).unwrap().retain(|&id| id != 1);
        // 两队队内有向可达对数为 99 / 100：abs=1 <= max/100=1。
        assert!(first_layout(&soldiers, &teams, &paths));
        paths.get_mut(&0).unwrap().retain(|&id| id != 2);
        assert!(!first_layout(&soldiers, &teams, &paths));
    }

    #[test]
    fn placement_borrows_one_roster_and_keeps_the_team_lookup_alive() {
        let p = positions();
        let queue = p.borrow().event_queue.clone();
        let probe = crate::graphwar_obstacle_manager::ObstacleTable::with_queue(queue.clone());
        let mut teams = TeamTable::default();
        teams.add_to_team(1, GraphwarTeam::Team1);
        teams.add_to_team(2, GraphwarTeam::Team2);
        let (world, generator) = test_generator(&teams, &p, &probe.manager, &[1], &[2]);
        let teams = world.borrow().get_module::<TeamTable>().unwrap();
        let soldiers = world.borrow().get_module::<SoldierTable>().unwrap();
        let targets = world.borrow().get_module::<GraphwarTargetManager>().unwrap();
        let state = Rc::new(move || {
            let owners = [
                Rc::strong_count(&teams), Rc::strong_count(&p),
                Rc::strong_count(&soldiers), Rc::strong_count(&targets),
            ];
            let borrowed = [
                teams.try_borrow_mut().is_err(), p.try_borrow_mut().is_err(),
                soldiers.try_borrow_mut().is_err(), targets.try_borrow_mut().is_err(),
            ];
            (owners, borrowed)
        });
        let (base, unlocked) = state();
        assert_eq!(unlocked, [false; 4]);
        let observe = state.clone();
        let mut draw = 0;
        let scope = ServerScope::with_level_words(&queue, move || {
            let soldier = draw < 2;
            let (owners, borrowed) = observe();
            assert_eq!(std::array::from_fn::<_, 4, _>(|i| owners[i] - base[i]),
                [1, 1, usize::from(soldier), usize::from(!soldier)]);
            assert_eq!(borrowed, [true, false, soldier, !soldier]);
            draw += 1;
            1 << 63
        });
        scope.during(|| generator.generate_level_custom(
            Box::new(|| probe.manager.borrow_mut().clear_obstacles()),
            Box::new(|| {
                assert_eq!(state(), (base, unlocked));
                true
            }),
        ));
        assert_eq!(scope.level_draws(), [1; 4]);
        assert_eq!(state(), (base, unlocked));
    }

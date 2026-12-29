    use super::*;
    use crate::_scaffold::level_catalog::*;
    use crate::_scaffold::re_meta::graphwar_level_manager::{Role, FUNCTIONS};

    use crate::graphwar_game_server::GameServerData;
    use crate::graphwar_server_connection_handler::ServerListener;
    use std::io;
    use std::net::{SocketAddr, TcpStream};

    struct NoClients;

    impl ServerListener for NoClients {
        type Stream = TcpStream;

        fn local_addr(&self) -> io::Result<SocketAddr> {
            Ok(([127, 0, 0, 1], 0).into())
        }

        fn set_nonblocking(&self, _: bool) -> io::Result<()> {
            Ok(())
        }

        fn accept(&self) -> io::Result<(TcpStream, SocketAddr)> {
            panic!("terrain generation should not poll the listener")
        }
    }

    type Acceptance<'a> = &'a mut dyn FnMut() -> bool;
    type Driver = Box<dyn FnOnce(&Modules, Acceptance<'_>)>;
    type OnPosition = Box<dyn FnMut(&GraphwarPlanePosManager, u32)>;

    thread_local! {
        static DRIVER: RefCell<Option<Driver>> = const { RefCell::new(None) };
        static ON_POSITION: RefCell<Option<OnPosition>> = const { RefCell::new(None) };
    }

    pub(crate) fn drive_layout(
        container: &std::rc::Weak<RefCell<GraphwarModuleContainer>>,
        accept: Acceptance<'_>,
    ) -> bool {
        let Some(run) = DRIVER.take() else { return false };
        run(&container.upgrade().unwrap(), accept);
        true
    }

    pub(crate) fn position_read(manager: &GraphwarPlanePosManager, id: u32) {
        ON_POSITION.with_borrow_mut(|slot| {
            if let Some(observe) = slot {
                observe(manager, id);
            }
        });
    }

    fn module<M: 'static>(modules: &Modules) -> Rc<RefCell<M>> {
        modules.borrow().get_module().unwrap()
    }

    // Drive the real closure with the same managers and player IDs as the opening fixture.
    fn with_layout(level: usize, run: impl FnOnce(&Modules, Acceptance<'_>) + 'static) {
        struct Reset;
        impl Drop for Reset {
            fn drop(&mut self) {
                DRIVER.take();
                ON_POSITION.take();
            }
        }

        let _ids = crate::_scaffold::id_probe::IdProbe::install(2);
        let mut data = GameServerData::new(Default::default(), Default::default());
        data.assemble(|| Ok(NoClients), false).unwrap();
        data.event_handler.process_events();
        let state = module::<GraphwarGameStateManager>(&data.modules);
        assert_eq!(state.borrow_mut().request_new_player(8), Some(90));
        data.event_handler.process_events();

        let _reset = Reset;
        assert!(DRIVER.replace(Some(Box::new(run))).is_none());
        assert!(GraphwarLevelManager::setup_level(
            &format!("level_{level}"), 8, &data.modules, &data.event_queue, &mut data.event_handler,
        ));
        assert!(DRIVER.take().is_none());
    }

    #[test]
    fn target_layout_keeps_the_three_shared_borrows_through_position_queries() {
        for level in [0, 1, 16] {
            with_layout(level, |modules, check| {
                let targets = module::<GraphwarTargetManager>(modules);
                let soldiers = module::<GraphwarSoldierManager>(modules);
                let positions = module::<GraphwarPlanePosManager>(modules);
                let target = *targets.borrow().get_all_targets().next().unwrap();
                let shooter = *soldiers.borrow().get_all_soldiers().next().unwrap();
                positions.borrow().set_position(target, [16., 8., 0.5].into());
                positions.borrow().set_position(shooter, [-16., 0., 0.5].into());

                let seen = Rc::new(RefCell::new(Vec::new()));
                let trace = seen.clone();
                let registry = modules.clone();
                ON_POSITION.set(Some(Box::new(move |manager, id| {
                    let target_table = module::<GraphwarTargetManager>(&registry);
                    let soldier_table = module::<GraphwarSoldierManager>(&registry);
                    let pos_table = module::<GraphwarPlanePosManager>(&registry);
                    assert!(std::ptr::eq(manager, &*pos_table.borrow()));
                    assert!(target_table.try_borrow_mut().is_err());
                    assert!(soldier_table.try_borrow_mut().is_err());
                    assert!(pos_table.try_borrow_mut().is_err());
                    trace.borrow_mut().push(id);
                })));
                assert!(check());
                ON_POSITION.take();
                assert_eq!(*seen.borrow(), [target, shooter]);
                assert!(targets.try_borrow_mut().is_ok());
                assert!(soldiers.try_borrow_mut().is_ok());
                assert!(positions.try_borrow_mut().is_ok());
            });
        }
    }

    #[test]
    fn empty_multi_target_roster_still_checks_the_shooter_and_paths() {
        let layout = FixtureLayout { humans: &[7], targets: &[] };
        for leftmost in [false, true] {
            for (x, want) in [
                (-11.0, true),
                (f64::from_bits((-10.0_f64).to_bits() + 1), true),
                (-10.0, false),
                (0.0, false),
                (f64::NAN, false),
            ] {
                for row in [None, Some(true)] {
                    let mut queried = vec![];
                    let mut called = 0;
                    let actual = layout.connected(
                        leftmost,
                        |id| {
                            assert_eq!(id, 7);
                            [x, 0.]
                        },
                        || {
                            called += 1;
                            |id, goals: &[u32]| {
                                assert!(goals.is_empty());
                                queried.push(id);
                                row
                            }
                        },
                    );
                    assert_eq!((actual, called), (want, 1));
                    assert_eq!(queried, [7]);
                }
            }
        }

        use std::panic::{catch_unwind, AssertUnwindSafe};
        for level in [6, 8, 10, 13, 17] {
            with_layout(level, |modules, check| {
                let targets = module::<GraphwarTargetManager>(modules);
                let soldiers = module::<GraphwarSoldierManager>(modules);
                let positions = module::<GraphwarPlanePosManager>(modules);
                let field = module::<GraphwarObstacleManager>(modules);
                let ids: Vec<_> = targets.borrow().get_all_targets().copied().collect();
                assert!(!ids.is_empty());
                for entity_id in ids {
                    targets.borrow_mut().handle_entity_removed_event(
                        &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }),
                    );
                }
                let id = *soldiers.borrow().get_all_soldiers().next().unwrap();
                for x in [-11.0, f64::from_bits((-10.0_f64).to_bits() + 1), -10.0, 0.0, f64::NAN] {
                    positions.borrow().set_position(id, [x, 0., 0.5].into());
                    // Path calculation still reads the grid, even when x fails the cutoff.
                    let writer = field.borrow_mut();
                    assert!(catch_unwind(AssertUnwindSafe(&mut *check)).is_err());
                    drop(writer);
                    assert_eq!(check(), x < -10.0);
                }
            });
        }
    }

    #[test]
    fn barrier_requires_exclusive_registry_access_and_releases_the_obstacle_handle() {
        use std::panic::{catch_unwind, AssertUnwindSafe};
        with_layout(12, |modules, check| {
            let targets = module::<GraphwarTargetManager>(modules);
            let soldiers = module::<GraphwarSoldierManager>(modules);
            let positions = module::<GraphwarPlanePosManager>(modules);
            let field = module::<GraphwarObstacleManager>(modules);
            let target = *targets.borrow().get_all_targets().next().unwrap();
            let shooter = *soldiers.borrow().get_all_soldiers().next().unwrap();
            positions.borrow().set_position(target, [1., 0., 0.5].into());
            positions.borrow().set_position(shooter, [-1., 0., 0.5].into());
            let before = Rc::strong_count(&field);
            assert!(!check());
            let reader = modules.borrow();
            assert!(catch_unwind(AssertUnwindSafe(&mut *check)).is_err());
            drop(reader);
            let writer = field.borrow_mut();
            assert!(catch_unwind(AssertUnwindSafe(&mut *check)).is_err());
            drop(writer);
            assert!(!check());
            assert!(modules.try_borrow_mut().is_ok());
            assert_eq!(Rc::strong_count(&field), before);
        });
    }

    // Replay synthetic path responses and probe traces in the original iteration order.
    // The live callbacks are exercised independently through with_layout.
    struct FixtureLayout<'a> {
        humans: &'a [u32],
        targets: &'a [u32],
    }

    impl FixtureLayout<'_> {
        /// Checks whether `source` reaches all `goals` in `paths`, returning `None` if `source` has no row.
        fn reaches(
            paths: &std::collections::HashMap<u32, Vec<u32>>,
            source: u32,
            goals: &[u32],
        ) -> Option<bool> {
            paths
                .get(&source)
                .map(|row| goals.iter().all(|target| row.contains(target)))
        }

        fn slope(&self, mut position: impl FnMut(u32) -> [f64; 2]) -> bool {
            let b = position(self.targets[0]);
            let a = position(self.humans[0]);
            let slope = ((b[1] - a[1]) / (b[0] - a[0])).abs();
            0.1 < slope && slope < 2.0
        }

        fn barrier<O, P>(
            &self,
            rule: Barrier,
            mut position: impl FnMut(u32) -> [f64; 2],
            obstacles: impl FnOnce() -> O,
            paths: impl FnOnce() -> P,
        ) -> bool
        where
            O: FnMut(&Vector2D<f64>) -> bool,
            P: FnMut(u32, &[u32]) -> Option<bool>,
        {
            let shooter = self.humans[0];
            let target: Vector2D<f64> = position(self.targets[0]).into();
            let origin: Vector2D<f64> = position(shooter).into();
            let direction = (target - origin).normalise();
            let mut is_obstacle = obstacles();
            let step = direction * 0.05;
            let mut point = origin;
            let mut blocked = false;
            for _ in 0..1000 {
                point += step;
                blocked |= is_obstacle(&point);
                if (matches!(rule, Barrier::HitOnly) && blocked) || point.x > target.x {
                    break;
                }
            }
            if matches!(rule, Barrier::HitOnly) {
                return blocked;
            }
            let reached = paths()(shooter, &self.targets[..1]) == Some(true);
            let separated = match rule {
                Barrier::Beyond(dx) => origin.x < -dx && target.x > dx,
                _ => true,
            };
            blocked && reached && separated
        }

        fn connected<P>(
            &self,
            leftmost: bool,
            mut position: impl FnMut(u32) -> [f64; 2],
            paths: impl FnOnce() -> P,
        ) -> bool
        where
            P: FnMut(u32, &[u32]) -> Option<bool>,
        {
            let shooter = self.humans[0];
            let x = position(shooter)[0];
            let mut reaches = paths();
            let from_shooter = reaches(shooter, self.targets) != Some(false);
            let Some((&initial, rest)) = self.targets.split_first() else {
                return x < -10.0 && from_shooter;
            };
            let from_target = if leftmost {
                // Strict comparison preserves the first-seen target when x-coordinates tie.
                let mut first = initial;
                let mut left = position(first)[0];
                for &target in rest {
                    let tx = position(target)[0];
                    if left > tx {
                        first = target;
                        left = tx;
                    }
                }
                reaches(first, self.targets) != Some(false)
            } else {
                reaches(initial, self.targets) == Some(true)
            };
            x < -10.0 && from_shooter && from_target
        }

        fn versus(
            humans: &[u32],
            mut opponents: impl FnMut() -> Vec<u32>,
            mut reaches: impl FnMut(u32, &[u32]) -> Option<bool>,
        ) -> bool {
            let mut ok = true;
            for &source in humans {
                for target in &opponents() {
                    if reaches(source, std::slice::from_ref(target)) == Some(false) {
                        ok = false;
                        break;
                    }
                }
            }
            ok
        }
    }

    enum Barrier {
        HitOnly,
        Reachable,
        Beyond(f64),
    }

    // Keep the recorded iteration order for the path and position traces.
    fn fixture_accepts<P>(
        layout: &FixtureLayout<'_>,
        level: usize,
        opponents: impl FnMut() -> Vec<u32>,
        position: impl FnMut(u32) -> [f64; 2],
        mut is_obstacle: impl FnMut([f64; 2]) -> bool,
        paths: impl FnOnce() -> P,
    ) -> bool
    where
        P: FnMut(u32, &[u32]) -> Option<bool>,
    {
        let obstacles = || move |p: &Vector2D<f64>| is_obstacle([p.x, p.y]);
        match level {
            0 | 1 | 16 => layout.slope(position),
            2 => layout.barrier(Barrier::Reachable, position, obstacles, paths),
            3 => true,
            4 => layout.barrier(Barrier::Beyond(15.0), position, obstacles, paths),
            7 => layout.barrier(Barrier::Beyond(10.0), position, obstacles, paths),
            12 => layout.barrier(Barrier::HitOnly, position, obstacles, paths),
            6 | 17 => layout.connected(true, position, paths),
            8 | 10 | 13 => layout.connected(false, position, paths),
            5 | 9 | 11 | 14 | 15 | 18 | 19 | 20 => {
                FixtureLayout::versus(layout.humans, opponents, paths())
            }
            _ => unreachable!("invalid campaign index"),
        }
    }

    fn fixture_soldiers(humans: &[u32], bots: &[u32], bot: u32) -> RefCell<GraphwarSoldierManager> {
        let mut soldiers = GraphwarSoldierManager::default();
        for &id in humans {
            soldiers.set_silent(id, 90);
        }
        for &id in bots {
            soldiers.set_silent(id, bot);
        }
        RefCell::new(soldiers)
    }

    #[test]
    fn original_layout_callbacks_and_probe_sequences() {
        use crate::graphwar_event_handler::GraphwarEventHandler;
        use crate::graphwar_event_queue::GraphwarEventQueue;
        use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
        use serde_json::{json, Value};
        use std::cell::RefCell;
        use std::collections::HashMap;
        use std::rc::{Rc, Weak};
        let rows = include_str!("../../fixtures/campaign_layout_truth.jsonl");
        let mut count = 0;
        let mut versus_cases = 0;
        let mut opponent_queries = 0usize;
        for raw in rows.lines() {
            let row: Value = serde_json::from_str(raw).unwrap();
            let ids = |k: &str| serde_json::from_value::<Vec<u32>>(row[k].clone()).unwrap();
            let level = row["level"].as_u64().unwrap() as usize;
            let layout = FixtureLayout {
                humans: &ids("humans"),
                targets: &ids("targets"),
            };
            let bots = ids("bots");
            let bot = 91 + SETUPS[level].soldiers;
            let soldiers = fixture_soldiers(layout.humans, &bots, bot);
            for c in row["cases"].as_array().unwrap() {
                let name = format!("level_{level} {}", c["name"]);
                let coords: HashMap<u32, [f64; 2]> =
                    serde_json::from_value(c["coords"].clone()).unwrap();
                let paths: HashMap<u32, Vec<u32>> =
                    serde_json::from_value(c["paths"].clone()).unwrap();
                let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
                let mut handler = GraphwarEventHandler::new(queue.clone());
                let obstacles = GraphwarObstacleManager::new(&mut handler, queue, Weak::new());
                if let Some(circle) = c["circle"].as_array() {
                    let [x, y, r]: [f64; 3] = serde_json::from_value(json!(circle)).unwrap();
                    obstacles.borrow().add_obstacle([x, y], r);
                }
                let mut samples = 0;
                let mut hash = 0xcbf29ce484222325u64;
                let mut calls = 0;
                let mut lookups = Vec::new();
                let probe = |xy: [f64; 2]| {
                    samples += 1;
                    for b in xy.into_iter().flat_map(f64::to_le_bytes) {
                        hash = (hash ^ u64::from(b)).wrapping_mul(0x100000001b3);
                    }
                    obstacles.borrow().is_obstacle(&xy.into())
                };
                let find = |source, goals: &[u32]| {
                    if !paths.is_empty() {
                        lookups.push(source);
                    }
                    FixtureLayout::reaches(&paths, source, goals)
                };
                let mut positions = Vec::new();
                let accept = fixture_accepts(
                    &layout,
                    level,
                    || bots.clone(),
                    |id| {
                        positions.push(id);
                        coords[&id]
                    },
                    probe,
                    || {
                        calls += 1;
                        find
                    },
                );
                assert_eq!(json!(positions), c["positions"], "{name} positions");
                assert_eq!(json!([samples, hash]), c["samples"], "{name} probes");
                assert_eq!(json!(calls), c["calls"], "{name} path calls");
                assert_eq!(json!(lookups), c["lookups"], "{name} path lookups");
                assert_eq!(json!(accept), c["accept"], "{name} result");
                // tools/owner_queries.py observes one opposing lookup per
                // human in each versus sample, even for an empty path table.
                if matches!(level, 5 | 9 | 11 | 14 | 15 | 18 | 19 | 20) {
                    // The live table may iterate in a different order. Compare the
                    // verdict and query count separately from the recorded trace.
                    let soldiers = soldiers.borrow();
                    let humans = soldiers.get_soldiers_from_owner(90);
                    let mut queries = 0;
                    let accepted = FixtureLayout::versus(
                        &humans,
                        || {
                            queries += 1;
                            soldiers.get_soldiers_from_owner(bot)
                        },
                        |id, goals| FixtureLayout::reaches(&paths, id, goals),
                    );
                    assert_eq!(queries, layout.humans.len(), "{name} opponent queries");
                    assert_eq!(json!(accepted), c["accept"], "{name} versus");
                    versus_cases += 1;
                    opponent_queries += queries;
                }
                count += 1;
            }
        }
        assert_eq!(count, 592);
        assert_eq!((versus_cases, opponent_queries), (245, 977));
    }

    /// Replay every complete candidate at 0x46716a. This also covers terrain
    /// discarded at the next clear_buffer, absent from the eventual wire.
    #[test]
    fn original_layouts_before_and_after_terrain_retries() {
        use serde::Deserialize;
        use std::collections::HashMap;
        #[derive(Deserialize)]
        struct Opening {
            level: usize,
            roster: (Vec<u32>, Vec<u32>),
            rounds: Vec<Vec<Candidate>>,
        }
        #[derive(Deserialize)]
        struct Candidate {
            obstacles: Option<Vec<[f64; 3]>>,
            positions: Vec<(u32, f64, f64, f64)>,
            paths: Option<HashMap<u32, Vec<u32>>>,
            accept: bool,
        }
        let mut attempts = 0;
        let mut path_calls = 0;
        let mut versus_attempts = 0;
        for line in include_str!("../../fixtures/campaign_open_truth.jsonl").lines() {
            let raw: serde_json::Value = serde_json::from_str(line).unwrap();
            if raw.get("level").is_none() {
                continue;
            }
            let Opening {
                level,
                roster: (soldier_ids, targets),
                rounds,
            } = serde_json::from_value(raw).unwrap();
            let bot_player = 91 + SETUPS[level].soldiers;
            let (humans, bots): (Vec<_>, Vec<_>) =
                soldier_ids.into_iter().partition(|&id| id <= bot_player);
            let layout = FixtureLayout {
                humans: &humans,
                targets: &targets,
            };
            let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
            let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
            let mut handler = GraphwarEventHandler::new(queue.clone());
            let positions = GraphwarPlanePosManager::with_queue(queue.clone());
            let container = Rc::downgrade(&modules);
            let obstacles = GraphwarObstacleManager::new(&mut handler, queue, container.clone());
            modules.borrow_mut().add_module(positions.clone());
            modules.borrow_mut().add_module(obstacles.clone());
            for round in &rounds {
                obstacles.borrow().clear_obstacles();
                for &[x, y, r] in round[0].obstacles.as_ref().unwrap() {
                    obstacles.borrow().add_obstacle([x, y], r);
                }
                for candidate in round {
                    attempts += 1;
                    for &(id, x, y, r) in &candidate.positions {
                        positions.borrow().set_position(id, [x, y, r].into());
                    }
                    let mut called = false;
                    let accept = fixture_accepts(
                        &layout,
                        level,
                        || bots.clone(),
                        |id| {
                            let p = positions.borrow().get_position(id).unwrap();
                            let (x, y) = (p.pos_x, p.pos_y);
                            [x, y]
                        },
                        |xy| obstacles.borrow().is_obstacle(&xy.into()),
                        || {
                            called = true;
                            let paths = GraphwarPathCalculator { modules: container.clone() }.calculate_paths();
                            assert_eq!(
                                &paths,
                                candidate.paths.as_ref().unwrap(),
                                "level_{level} attempt {attempts}"
                            );
                            move |id, goals: &[u32]| FixtureLayout::reaches(&paths, id, goals)
                        },
                    );
                    assert_eq!(called, candidate.paths.is_some());
                    assert_eq!(accept, candidate.accept, "level_{level} attempt {attempts}");
                    if !bots.is_empty() {
                        versus_attempts += 1;
                    }
                    path_calls += usize::from(called);
                }
            }
            with_layout(level, move |modules, check| {
                let roster = module::<GraphwarTargetManager>(modules);
                let positions = module::<GraphwarPlanePosManager>(modules);
                let obstacles = module::<GraphwarObstacleManager>(modules);
                let actual: Vec<_> = roster.borrow().get_all_targets().copied().collect();
                assert_eq!(actual.len(), targets.len());
                // Random table iteration can change both the surviving single soldier and
                // target order. Match each role separately before loading the positions.
                let soldiers = module::<GraphwarSoldierManager>(modules);
                let mut remap: HashMap<_, _> = targets.into_iter().zip(actual).collect();
                for (player, recorded) in [(90, humans), (bot_player, bots)] {
                    let current = soldiers.borrow().get_soldiers_from_owner(player);
                    assert_eq!(current.len(), recorded.len(), "level_{level} roster");
                    for (old, new) in recorded.into_iter().zip(current) {
                        assert!(remap.insert(old, new).is_none());
                    }
                }
                for round in rounds {
                    obstacles.borrow().clear_obstacles();
                    for &[x, y, r] in round[0].obstacles.as_ref().unwrap() {
                        obstacles.borrow().add_obstacle([x, y], r);
                    }
                    for candidate in round {
                        positions.borrow().data.lock().unwrap().positions.clear();
                        for (id, x, y, r) in candidate.positions {
                            let id = remap[&id];
                            positions.borrow().set_position(id, [x, y, r].into());
                        }
                        assert_eq!(check(), candidate.accept, "level_{level} live candidate");
                    }
                }
            });
        }
        assert_eq!((attempts, path_calls), (105, 100));
        assert_eq!(versus_attempts, 8);
    }

    #[test]
    fn versus_rechecks_paths_and_soldier_ownership() {
        with_layout(5, |modules, check| {
            let soldiers = module::<GraphwarSoldierManager>(modules);
            let positions = module::<GraphwarPlanePosManager>(modules);
            let obstacles = module::<GraphwarObstacleManager>(modules);
            assert_eq!(soldiers.borrow().get_soldier_owner(95), Some(93));
            for (id, x, y) in [(91, -16., -8.), (92, -16., 8.), (94, 16., -8.), (95, 16., 8.)] {
                positions.borrow().set_position(id, [x, y, 0.5].into());
            }
            assert!(check());
            for y in [8., -8.] {
                obstacles.borrow().add_obstacle([16., y], 2.);
                assert!(!check());
                obstacles.borrow().clear_obstacles();
            }
            assert!(check());

            // Keep the blocked soldier in the grid while changing its owner.
            obstacles.borrow().add_obstacle([16., 8.], 2.);
            for (owner, expected) in [(93, false), (800, true), (93, false)] {
                soldiers.borrow_mut().set_silent(95, owner);
                assert_eq!(check(), expected);
            }
        });
    }

    #[test]
    fn functions_table_is_exactly_the_forty_anchors() {
        // 40 个、地址严格递增、四类都非空 —— 防的是"抄错一行"。
        assert_eq!(FUNCTIONS.len(), 40);
        for w in FUNCTIONS.windows(2) {
            assert!(w[0].addr < w[1].addr, "{:#x} 之后是 {:#x}", w[0].addr, w[1].addr);
        }
        for role in [
            Role::Dispatch,
            Role::StartArm,
            Role::ObstaclePreset,
            Role::SecondClosure,
        ] {
            assert!(FUNCTIONS.iter().any(|f| f.role == role), "{role:?} 一个都没有");
        }
        // 40 = 1 分派 + 13 开场臂 + 6 预设闭包 + 20 第二闭包。
        // 缺口是**有锚才登记**造成的，不是漏：
        //   * 散布式的 4 个预设形参（0x49fe80/0x4a12f0/0x4a2410/0x4a2da0）没有 Location 锚
        //     ⇒ 只有第 0/1/2/3/12/16 关的预设闭包出现在这 40 个里；
        //   * 第 3 关的第二闭包 0x49f360 也没有锚。
        let count = |r: Role| FUNCTIONS.iter().filter(|f| f.role == r).count();
        assert_eq!(count(Role::Dispatch), 1);
        assert_eq!(count(Role::StartArm), 13);
        assert_eq!(count(Role::ObstaclePreset), 6);
        assert_eq!(count(Role::SecondClosure), 20);
        // 预设闭包恰好是"无障碍 3 + 中心单障碍 3"
        let mut preset_levels: Vec<u8> = FUNCTIONS
            .iter()
            .filter(|f| f.role == Role::ObstaclePreset)
            .filter_map(|f| f.level)
            .collect();
        preset_levels.sort_unstable();
        assert_eq!(preset_levels, vec![0, 1, 2, 3, 12, 16]);
        // 第二闭包除第 3 关外每关一个
        let mut closure_levels: Vec<u8> = FUNCTIONS
            .iter()
            .filter(|f| f.role == Role::SecondClosure)
            .filter_map(|f| f.level)
            .collect();
        closure_levels.sort_unstable();
        let expected: Vec<u8> = (0..LEVEL_COUNT as u8).filter(|l| *l != 3).collect();
        assert_eq!(closure_levels, expected);
        // 每个登记项的 level 都与 SETUPS 里对应的地址一致（防"关号抄错"）
        for f in FUNCTIONS.iter().filter_map(|f| f.level.map(|l| (f, l))) {
            let (entry, lvl) = f;
            let setup = &SETUPS[lvl as usize];
            match entry.role {
                Role::StartArm => assert_eq!(entry.addr, setup.start_fn, "关 {lvl} 的开场臂"),
                Role::ObstaclePreset => {
                    assert_eq!(entry.addr, setup.preset_fn, "关 {lvl} 的预设闭包")
                }
                Role::SecondClosure => assert_eq!(entry.addr, setup.second_fn, "关 {lvl} 的第二闭包"),
                Role::Dispatch => unreachable!(),
            }
        }
    }

    /// 每个 `start_fn` 要么就是某个独立函数的入口，要么落在分派函数体内（内联的 8 关）。
    #[test]
    fn start_arms_are_either_standalone_or_inlined_in_the_dispatch() {
        let dispatch_start = 0x499740u32;
        let dispatch_end = 0x49e570u32; // 分派函数之后的第一个函数入口
        for (i, s) in SETUPS.iter().enumerate() {
            let standalone = FUNCTIONS
                .iter()
                .any(|f| f.role == Role::StartArm && f.addr == s.start_fn);
            let inlined = s.start_fn > dispatch_start && s.start_fn < dispatch_end;
            assert!(standalone || inlined, "关卡 {i} 的 start_fn {:#x} 两者都不是", s.start_fn);
        }
        // 独立臂恰好 13 个（21 - 内联的 8 个）
        let standalone = SETUPS
            .iter()
            .filter(|s| {
                FUNCTIONS
                    .iter()
                    .any(|f| f.role == Role::StartArm && f.addr == s.start_fn)
            })
            .count();
        assert_eq!(standalone, 13);
    }

    #[test]
    fn save_round_trip_and_no_trailing_newline() {
        for level in 0..=MAX_LEVEL_INDEX {
            let text = encode_save(level);
            assert_eq!(text, format!("level_{level}"));
            assert!(!text.ends_with('\n'), "存档不许带尾换行");
            assert!(!text.ends_with('\r'));
            assert!(text.len() == 7 || text.len() == 8, "长度只能 7 或 8：{text:?}");
            assert_eq!(decode_save(Some(&text)), level, "往返必须相等");
        }
        assert_eq!(encode_save(0).len(), 7);
        assert_eq!(encode_save(20).len(), 8);
    }

    /// `docs/10` 附录 A 的用户实测：`echo 'level_20' > campaign.save`（9 字节）后进度归零。
    #[test]
    fn trailing_newline_makes_the_progress_zero() {
        assert_eq!(parse_level_key("level_20\n"), None, "\\n 让 parse::<u32>() 失败");
        assert_eq!(decode_save(Some("level_20\n")), 0, "所以读出来是 0，不是 20");
        assert_eq!(decode_save(Some("level_20 ")), 0);
        assert_eq!(decode_save(Some("")), 0);
        assert_eq!(decode_save(None), 0, "文件打不开也是 0");
        // 对照：干净的行才解析得出
        assert_eq!(decode_save(Some("level_20")), 20);
    }

    #[test]
    fn parse_is_last_segment_after_underscore() {
        assert_eq!(parse_level_key("level_0"), Some(0));
        assert_eq!(parse_level_key("level_20"), Some(20));
        assert_eq!(parse_level_key("level_007"), Some(7));
        assert_eq!(parse_level_key("anything_weird_9"), Some(9));
        assert_eq!(parse_level_key("_5"), Some(5));
        assert_eq!(parse_level_key("level_"), None);
        assert_eq!(parse_level_key("level_-1"), None);
        assert_eq!(parse_level_key("level_4294967296"), None, "u32 溢出");
        assert_eq!(
            parse_level_key("level_+3"),
            Some(3),
            "u32 接受前导 +（Rust 标准库行为，原版是同一个 parse）"
        );
    }

    #[test]
    fn write_is_monotonic() {
        // 只增不减
        assert_eq!(save_action(Some("level_3"), "level_5"), SaveAction::Write);
        assert_eq!(save_action(Some("level_5"), "level_5"), SaveAction::Skip);
        assert_eq!(save_action(Some("level_5"), "level_3"), SaveAction::Skip);
        // 文件不存在 / 解析不出来 ⇒ 写
        assert_eq!(save_action(None, "level_0"), SaveAction::Write);
        assert_eq!(save_action(Some(""), "level_0"), SaveAction::Write);
        assert_eq!(save_action(Some("garbage"), "level_0"), SaveAction::Write);
        // 新串坏、旧值好 ⇒ 不写（不用坏串覆盖好存档）
        assert_eq!(save_action(Some("level_3"), "level_9\n"), SaveAction::Skip);
        // save_level 是同一判定的封装
        assert_eq!(save_level(None, 0), Some("level_0".to_string()));
        assert_eq!(save_level(Some("level_7"), 3), None);
    }

    #[test]
    fn refresh_index_is_new_value_plus_one_clamped_to_20() {
        assert_eq!(refresh_index(0), 1);
        assert_eq!(refresh_index(19), 20);
        assert_eq!(refresh_index(20), 20, "cmp ebp, 0x14 的钳位");
        assert_eq!(refresh_index(u32::MAX), MAX_LEVEL_INDEX);
    }

    #[test]
    fn unlock_is_inclusive_and_bounded() {
        assert!(is_unlocked(0, 0));
        assert!(!is_unlocked(0, 1));
        assert!(is_unlocked(20, 20));
        assert!(!is_unlocked(20, 21));
    }

    #[test]
    fn linux_terrain_handles_and_obstacle_bits() {
        use crate::_scaffold::server_scope::ServerScope;
        use std::panic::{catch_unwind, AssertUnwindSafe};

        #[derive(serde::Deserialize)]
        struct Terrain {
            level: Option<u8>,
            floor: Option<i32>,
            words: Vec<u64>,
            groups: Vec<(String, String)>,
            events: Vec<Vec<u64>>,
        }

        let mut cases = 0;
        for line in include_str!("../../fixtures/level_sampling.jsonl").lines() {
            let Terrain { level, floor, words, groups, events } = serde_json::from_str(line).unwrap();
            let mut data = GameServerData::new(Default::default(), Default::default());
            data.assemble(|| Ok(NoClients), false).unwrap();
            data.event_handler.process_events();
            let queue = &data.event_queue;
            let modules = &data.modules;
            let manager = modules.borrow().get_module::<GraphwarObstacleManager>().unwrap();
            if level.is_some() {
                let state = modules.borrow().get_module::<GraphwarGameStateManager>().unwrap();
                assert!(state.borrow_mut().request_new_player(8).is_some());
                data.event_handler.process_events();
            }

            let mut stream = words.into_iter();
            let expected = stream.len();
            let observed = manager.clone();
            let owners = Rc::strong_count(&manager);
            let scope = ServerScope::with_level_words(queue, move || {
                assert_eq!(Rc::strong_count(&observed), owners + 1);
                // Scattered terrain keeps the manager borrowed. The center draw is between borrows.
                assert_eq!(observed.try_borrow().is_err(), floor.is_some());
                assert_eq!(observed.try_borrow_mut().is_err(), floor.is_some());
                stream.next().expect("extra terrain draw")
            });
            scope.during(|| match (level, floor) {
                (Some(index @ (0 | 1 | 2 | 3 | 12 | 16)), None) => {
                    // Run the actual setup callback. Stop at the position reset immediately
                    // after terrain generation, before the first placement draw.
                    let positions = modules.borrow().get_module::<GraphwarPlanePosManager>().unwrap();
                    let _held = positions.borrow();
                    let result = catch_unwind(AssertUnwindSafe(|| {
                        GraphwarLevelManager::setup_level(
                            &format!("level_{index}"), 8, modules, queue, &mut data.event_handler,
                        )
                    }));
                    let panic = result.expect_err("position reset must require exclusive access");
                    assert_eq!(panic.downcast_ref::<String>().map(String::as_str), Some("RefCell already borrowed"));
                    assert!(queue.borrow().is_buffering());
                    assert_eq!(queue.borrow().staged_len(), events.len());
                    use ge::Event::{AxisModeInfo, FunctionModeInfo, TimeModeInfo, TurnLimitInfo};
                    let pending = match index {
                        0 => vec![TimeModeInfo],
                        12 => vec![AxisModeInfo, TimeModeInfo, TurnLimitInfo],
                        16 => vec![TimeModeInfo, FunctionModeInfo],
                        _ => vec![TimeModeInfo, TurnLimitInfo],
                    };
                    assert_eq!(queue.borrow_mut().drain_tags(), pending);
                    queue.borrow_mut().send_buffer();
                }
                (None, Some(min)) => GraphwarLevelGenerator::generate_terrain(Rc::downgrade(modules), min),
                _ => panic!("unexpected preset {line}"),
            });
            assert_eq!(Rc::strong_count(&manager), owners);
            assert!(manager.try_borrow_mut().is_ok());
            let sizes = scope.level_draws();
            assert_eq!(sizes.iter().sum::<usize>(), expected);
            assert_eq!(sizes, groups.iter().map(|(_, path)| path.len()).collect::<Vec<_>>());
            let actual = queue.borrow_mut().drain_entries().into_iter().map(|event| match event {
                GraphwarEvent::ClearObstacles(_) => vec![39],
                GraphwarEvent::AddObstacle(ge::AddObstacleEvent { pos_x, pos_y, radius }) => {
                    vec![40, pos_x.to_bits(), pos_y.to_bits(), radius.to_bits()]
                }
                _ => panic!("unexpected terrain event"),
            }).collect::<Vec<_>>();
            assert_eq!(actual, events, "{line}");
            cases += 1;
        }
        assert_eq!(cases, 16);
    }

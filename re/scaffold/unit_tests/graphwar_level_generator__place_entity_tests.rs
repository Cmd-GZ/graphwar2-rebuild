    use super::*;
    use crate::graphwar_event_queue::GraphwarEventQueue;
    use std::cell::RefCell;
    use std::rc::Rc;

    /// 固定 draw 序列 + 调用计数（计数用来证明"一次随机数都没取"这类结论）。
    struct Draws {
        vals: Vec<u64>,
        i: usize,
        calls: usize,
    }

    impl Draws {
        fn new(vals: &[u64]) -> Self {
            Self { vals: vals.to_vec(), i: 0, calls: 0 }
        }
        /// 序列用完就一直重复最后一个（模拟"每轮取两个"的无限流）。
        fn next(&mut self) -> u64 {
            self.calls += 1;
            let v = *self.vals.get(self.i).or_else(|| self.vals.last()).expect("空序列");
            self.i += 1;
            v
        }
    }

    fn pull(d: &mut Draws) -> u64 {
        d.next()
    }

    fn place(
        teams: &TeamTable,
        positions: &Rc<RefCell<GraphwarPlanePosManager>>,
        obstacles: &Rc<RefCell<GraphwarObstacleManager>>,
        id: u32,
        next: &mut dyn FnMut() -> u64,
    ) -> bool {
        let (_world, generator) = test_generator(teams, positions, obstacles, &[], &[]);
        generator.place_entity(id, next)
    }

    fn pos_mgr() -> Rc<RefCell<GraphwarPlanePosManager>> {
        GraphwarPlanePosManager::with_queue(Rc::new(RefCell::new(GraphwarEventQueue::new())))
    }

    /// `t = 0.5` 的那个 draw：`(x >> 11) as f64 * 2^-53 == 0.5` ⇔ `x = 2^52 << 11 = 2^63`。
    ///
    /// 由 `0x465b4b shr r14,0xb` + `0x465b57 mulsd 2^-53` 两条指令推出，不是试出来的。
    const DRAW_HALF: u64 = 1 << 63;

    /// 上面那个 draw 代入两条公式后的**手算值**（常数见 [`TWO_M53`] 等）：
    /// `|x| = 0.5 * 23 + 1 = 12.5`；`y = (0.5+0.5) * 14 + (-14.0) = 0.0`。
    const X_ABS_HALF: f64 = 12.5;
    const Y_HALF: f64 = 0.0;

    // ------------------------------------------------------------------
    // 1. 常数位型（`.rodata` / 立即数，逐位）
    // ------------------------------------------------------------------
    #[test]
    fn constants_match_the_binary_bit_for_bit() {
        // [0x19f578] = 0x3ca0000000000000 = 2^-53
        assert_eq!(TWO_M53.to_bits(), 0x3ca0_0000_0000_0000, "[0x19f578] 必须是 2^-53");
        // 0x465f6d movabs 0x3fe0000000000000
        assert_eq!(PLACE_ENTITY_RADIUS.to_bits(), 0x3fe0_0000_0000_0000, "落点半径 = 0.5");
        // [0x19f6d0] = 0x3fe0000000000000
        assert_eq!(PLACE_ENTITY_GAP_HALF.to_bits(), 0x3fe0_0000_0000_0000, "[0x19f6d0] = 0.5");
        // [0x19f190] = 0x4000000000000000
        assert_eq!(PLACE_ENTITY_GAP_BIG.to_bits(), 0x4000_0000_0000_0000, "[0x19f190] = 2.0");
        // [0x19fb60] = 0x3fb0000000000000
        assert_eq!(PLACE_ENTITY_ANGLE_STEP.to_bits(), 0x3fb0_0000_0000_0000, "[0x19fb60] = 0.0625");
        // 0x465b10 cmp eax,0x64 / 0x465ebc cmp r15d,0x20
        assert_eq!(PLACE_ENTITY_MAX_TRIES, 0x64, "0x465b10 的上界是 100");
        assert_eq!(PLACE_ENTITY_ANGLE_LIMIT, 0x20, "0x465ebc 的上界是 32（16 个角度 × 步长 2）");
        // [0x19fdc8] 低 8 字节 = 0x400921fb54442d18（π）；`f64::consts::PI` 必须是同一个位型
        assert_eq!(std::f64::consts::PI.to_bits(), 0x4009_21fb_5444_2d18, "[0x19fdc8] = π");
    }

    // ------------------------------------------------------------------
    // 2. 两个坐标公式的端点（手算，来自常数）
    // ------------------------------------------------------------------
    #[test]
    fn x_abs_is_one_plus_t_times_23() {
        // t = 0 ⇒ 0*23 + 1 = 1.0（下界）
        assert_eq!(place_entity_x_abs(&mut || 0u64), 1.0);
        // t = 0.5 ⇒ 12.5
        assert_eq!(place_entity_x_abs(&mut || DRAW_HALF), X_ABS_HALF);
        // t = (2^53-1)*2^-53 = 1 - 2^-53 ⇒ 23*(1-2^-53)+1（上确界，取不到 24.0）
        let t_max = ((u64::MAX >> 11) as f64) * TWO_M53;
        let expected = t_max * 23.0 + 1.0;
        assert_eq!(place_entity_x_abs(&mut || u64::MAX), expected);
        assert!(expected < 24.0, "上界 24.0 取不到（t < 1）");
        assert!(expected > 23.999_999_999_999_99, "但必须逼近 24.0");
    }

    #[test]
    fn y_is_centered_on_zero() {
        // t = 0 ⇒ (0+0)*14 + (-14.0) = -14.0（下界，**负号**来自 0xc02c000000000000）
        assert_eq!(place_entity_y(&mut || 0u64), -14.0);
        assert_eq!(place_entity_y(&mut || DRAW_HALF), Y_HALF);
        // t → 1 ⇒ 28 - 14.0 = 14.0（上确界）
        let t_max = ((u64::MAX >> 11) as f64) * TWO_M53;
        let expected = (t_max + t_max) * 14.0 + (-14.0);
        assert_eq!(place_entity_y(&mut || u64::MAX), expected);
        assert!((expected - 14.0).abs() < 1e-9, "上界逼近 14.0，实测 {expected}");
    }

    // ------------------------------------------------------------------
    // 3. 距离 / 探针缩放（`0x887090` / `0x465e4c..0x465e78`）
    // ------------------------------------------------------------------
    #[test]
    fn entity_distance_is_the_naive_square_root() {
        // 3-4-5
        assert_eq!(entity_distance(3.0, 4.0), 5.0);
        assert_eq!(entity_distance(-3.0, 4.0), 5.0);
        // 大值上**不**做 hypot 的溢出保护：1e200 平方溢出成 inf ⇒ sqrt(inf) = inf。
        // libm `hypot(1e200,1e200)` 会给 ≈1.414e200，两者不同 ⇒ 这条同时是"不是 hypot"的负对照。
        assert!(entity_distance(1e200, 1e200).is_infinite(), "朴素 sqrt 在 1e200 处必须溢出成 inf");
        assert!(1e200f64.hypot(1e200).is_finite(), "对照：hypot 不溢出");
    }

    #[test]
    fn probe_scales_are_one_half_and_quarter() {
        assert_eq!(probe_offset(1.0, 0.0, 1.0), (1.0, 0.0));
        assert_eq!(probe_offset(1.0, 0.0, 0.5), (0.5, 0.0));
        assert_eq!(probe_offset(1.0, 0.0, 0.25), (0.25, 0.0));
        assert_eq!(probe_offset(0.0, 1.0, 0.25), (0.0, 0.25));
    }

    // ------------------------------------------------------------------
    // 4. 三条出口
    // ------------------------------------------------------------------
    #[test]
    fn missing_team_returns_false_and_draws_nothing() {
        // 0x465ae9 cmp al,2 / 0x465aeb je 0x465f8e：队表里没有这个 id ⇒ 直接 false
        let teams = TeamTable::default();
        let pos = pos_mgr();
        let probe = crate::graphwar_obstacle_manager::ObstacleTable::new();
        let obs = &probe.manager;
        let mut d = Draws::new(&[DRAW_HALF]);
        let ok = place(&teams, &pos, obs, 7, &mut || pull(&mut d));
        assert!(!ok, "get_team=空 ⇒ 返回 false（0x465aeb je 0x465f8e 那条出口）");
        assert_eq!(d.calls, 0, "这条出口一次随机数都不取（0x465af1 之前就跳走了）");
        assert!(pos.borrow().get_all_positions().is_empty(), "也不许写位置表");
    }

    #[test]
    fn team1_gets_negative_x_and_team2_positive() {
        // 0x465bd3 test r13b,r13b / 0x465bde xorpd [0x19e690]（符号位）⇒ 只有 team==Team1(=0) 才取负
        for (team, want_x) in [(GraphwarTeam::Team1, -X_ABS_HALF), (GraphwarTeam::Team2, X_ABS_HALF)] {
            let mut teams = TeamTable::default();
            teams.add_to_team(7, team);
            let pos = pos_mgr();
            let probe = crate::graphwar_obstacle_manager::ObstacleTable::new();
            let obs = &probe.manager;
            let mut d = Draws::new(&[DRAW_HALF, DRAW_HALF]);
            let gave_up = place(&teams, &pos, obs, 7, &mut || pull(&mut d));
            assert!(!gave_up, "{team:?}：空表 + 空障碍 ⇒ 第一次就该落点成功（返回 false）");
            assert_eq!(d.calls, 2, "{team:?}：一次成功只取 2 个随机数（先 x 后 y）");
            let p = pos.borrow().get_position(7).expect("必须写进位置表");
            assert_eq!(p.pos_x, want_x, "{team:?}：x 的符号由队伍决定");
            assert_eq!(p.pos_y, Y_HALF, "{team:?}：y 与队伍无关");
            assert_eq!(p.radius, PLACE_ENTITY_RADIUS, "第三位 = 0x465f6d 的 movabs 0.5");
        }
    }

    #[test]
    fn too_close_retries_all_hundred_and_gives_up() {
        // 0x465cf9 ucomisd / 0x465cfd jbe：距离 < radius+0.5+2.0 ⇒ 整轮重试
        let mut teams = TeamTable::default();
        teams.add_to_team(7, GraphwarTeam::Team1);
        let pos = pos_mgr();
        // 先在落点 (-12.5, 0.0) 附近放一个 radius=0.5 的实体：距离 1.0 < 0.5+0.5+2.0=3.0 ⇒ 太近
        pos.borrow().set_position(1, [-13.5, Y_HALF, 0.5].into());
        let probe = crate::graphwar_obstacle_manager::ObstacleTable::new();
        let obs = &probe.manager;
        let mut d = Draws::new(&[DRAW_HALF, DRAW_HALF]); // 序列用完会一直重复 ⇒ 每轮都是同一个落点
        let gave_up = place(&teams, &pos, obs, 7, &mut || pull(&mut d));
        assert!(gave_up, "每次都被判太近 ⇒ 100 轮后返回 true（0x465f2b mov bl,1）");
        assert_eq!(d.calls, 2 * PLACE_ENTITY_MAX_TRIES as usize, "100 轮 × 每轮 2 个随机数");
        assert!(pos.borrow().get_position(7).is_none(), "放弃时不许写位置表");
    }

    #[test]
    fn far_enough_position_is_accepted() {
        // 同一个落点，但把既有实体挪到距离 4.5 > 3.0 的地方 ⇒ 通过
        let mut teams = TeamTable::default();
        teams.add_to_team(7, GraphwarTeam::Team1);
        let pos = pos_mgr();
        pos.borrow().set_position(1, [-8.0, Y_HALF, 0.5].into()); // dx = 4.5, dy = 0
        let probe = crate::graphwar_obstacle_manager::ObstacleTable::new();
        let obs = &probe.manager;
        let mut d = Draws::new(&[DRAW_HALF, DRAW_HALF]);
        let gave_up = place(&teams, &pos, obs, 7, &mut || pull(&mut d));
        assert!(!gave_up);
        let p = pos.borrow().get_position(7).expect("必须落点");
        assert_eq!((p.pos_x, p.pos_y), (-X_ABS_HALF, Y_HALF));
    }

    #[test]
    fn obstacle_on_a_probe_point_blocks_but_one_outside_the_ring_does_not() {
        // 基点 = (-12.5, 0.0)（Team1 + DRAW_HALF）
        // 0x465e03..0x465e10 角度 = i*π*0.0625，i=0 ⇒ (cos,sin)=(1,0)
        // ⇒ 三个探针在 (-12.25,0.0) / (-12.0,0.0) / (-11.5,0.0)（k=0.25/0.5/1.0）
        // 距离基点最近的**不**探到的位置：|Δ| > 1.0
        let mut teams = TeamTable::default();
        teams.add_to_team(7, GraphwarTeam::Team1);

        // (a) 障碍压在 k=1.0 那个探针上（Δx=+1.0）⇒ 被挡 ⇒ 100 轮后放弃
        let probe = crate::graphwar_obstacle_manager::ObstacleTable::new();
        let obs = &probe.manager;
        obs.borrow().add_obstacle([-11.5, Y_HALF], 0.1);
        let pos = pos_mgr();
        let mut d = Draws::new(&[DRAW_HALF, DRAW_HALF]);
        let gave_up =
            place(&teams, &pos, obs, 7, &mut || pull(&mut d));
        assert!(gave_up, "探针 (x+1.0, y) 上有障碍 ⇒ 每一轮都被挡 ⇒ 放弃");

        // (b) 障碍在 Δx=+1.5（超出 1.0 的探针环）⇒ 16 个角度 × 3 个探针都不碰它 ⇒ 通过
        let probe = crate::graphwar_obstacle_manager::ObstacleTable::new();
        let obs2 = &probe.manager;
        obs2.borrow().add_obstacle([-11.0, Y_HALF], 0.1);
        let pos2 = pos_mgr();
        let mut d2 = Draws::new(&[DRAW_HALF, DRAW_HALF]);
        let gave_up2 =
            place(&teams, &pos2, obs2, 7, &mut || pull(&mut d2));
        assert!(!gave_up2, "障碍在探针环之外 ⇒ 不该被挡");
        assert!(pos2.borrow().get_position(7).is_some());
    }

    #[test]
    fn original_placement_bits_probe_order_and_retries() {
        use crate::graphwar_event::GraphwarEvent;

        #[derive(serde::Deserialize)]
        struct Scenario {
            case: String,
            team: Option<u8>,
            before: Option<[f64; 3]>,
            obstacle: Option<[f64; 3]>,
            trials: Vec<(usize, [u64; 2], Vec<[u64; 2]>)>,
            gave_up: bool,
            events: Vec<Vec<u64>>,
        }

        #[derive(serde::Deserialize)]
        struct WindowsPlacement {
            case: String,
            attempts: usize,
            probes: usize,
            changes: Vec<(usize, usize, [u64; 2], [u64; 2])>,
        }

        let mut windows = include_str!("../../fixtures/windows_placement_deltas.jsonl")
            .lines()
            .map(|line| serde_json::from_str::<WindowsPlacement>(line).unwrap());
        for line in include_str!("../../fixtures/level_generator_truth.jsonl").lines() {
            let mut row: Scenario = serde_json::from_str(line).unwrap();
            let name = &row.case;
            // PE 0xd63d0 takes the same retries and writes the same PosInfo.
            // Only probe coordinates with independent DLL evidence can vary.
            let pe = windows.next().unwrap();
            assert_eq!(name, &pe.case);
            assert_eq!(pe.attempts, row.trials.iter().map(|t| t.0).sum::<usize>());
            assert_eq!(pe.probes, row.trials.iter().map(|t| t.0 * t.2.len()).sum::<usize>());
            for (trial, index, linux, win) in pe.changes {
                let xy = &mut row.trials[trial].2[index];
                assert_eq!(*xy, linux);
                assert_ne!(linux, win);
                if cfg!(all(target_os = "windows", target_arch = "x86_64")) {
                    *xy = win;
                }
            }
            let mut teams = TeamTable::default();
            if let Some(team) = row.team {
                teams.add_to_team(7, if team == 0 { GraphwarTeam::Team1 } else { GraphwarTeam::Team2 });
            }
            let pos = pos_mgr();
            let queue = pos.borrow().event_queue.clone();
            let probe = crate::graphwar_obstacle_manager::ObstacleTable::with_queue(queue.clone());
            if let Some(p) = row.before {
                pos.borrow().set_position(19, p.into());
            }
            if let Some([x, y, r]) = row.obstacle {
                probe.manager.borrow().add_obstacle([x, y], r);
            }
            queue.borrow_mut().clear();
            let mut draws = Vec::new();
            for (repeat, [w1, w2], probes) in &row.trials {
                for _ in 0..*repeat {
                    draws.extend([*w1, *w2]);
                }
                let mut x = place_entity_x_abs(&mut || *w1);
                if row.team == Some(0) { x = -x; }
                let y = place_entity_y(&mut || *w2);
                let mut actual = Vec::new();
                if !position_too_close(&pos.borrow(), x, y) {
                    placement_blocked(|xy| {
                        actual.push(xy.map(f64::to_bits));
                        probe.manager.borrow().is_obstacle(xy)
                    }, x, y);
                }
                assert_eq!(&actual, probes, "probe coordinates in {name}");
            }
            let mut draws = draws.into_iter();
            let gave_up = place(&teams, &pos, &probe.manager, 7, &mut || {
                draws.next().unwrap_or_else(|| panic!("extra draw in {name}"))
            });
            assert_eq!(gave_up, row.gave_up, "{name}");
            assert_eq!(draws.len(), 0, "unconsumed draws in {name}");
            let mut events = Vec::new();
            for ev in queue.borrow_mut().drain_entries() {
                let GraphwarEvent::PosInfo(ge::PosInfoEvent {
                    entity_id,
                    pos_x,
                    pos_y,
                    radius,
                }) = ev
                else {
                    panic!("unexpected event in {name}")
                };
                events.push(vec![26, u64::from(entity_id), pos_x.to_bits(), pos_y.to_bits(), radius.to_bits()]);
            }
            assert_eq!(events, row.events, "PosInfo in {name}");
            let actual = pos.borrow().get_position(7).map(|p| <[f64; 3]>::from(p).map(f64::to_bits));
            assert_eq!(actual, row.events.first().map(|e| [e[2], e[3], e[4]]), "{name}");
        }
        assert!(windows.next().is_none());
    }

    #[test]
    fn bottom_edge_is_legal_but_top_rounds_to_the_outside_row() {
        let mut teams = TeamTable::default();
        teams.add_to_team(7, GraphwarTeam::Team2);
        let probe = crate::graphwar_obstacle_manager::ObstacleTable::new();
        let pos = pos_mgr();
        assert!(!place(&teams, &pos, &probe.manager, 7, &mut || 0));
        assert_eq!(pos.borrow().get_position(7), Some([1.0, -14.0, 0.5].into()));
        let pos = pos_mgr();
        let mut top = [0, u64::MAX].into_iter().cycle();
        assert!(place(&teams, &pos, &probe.manager, 7, &mut || top.next().unwrap()));
        assert!(pos.borrow().get_position(7).is_none());
    }

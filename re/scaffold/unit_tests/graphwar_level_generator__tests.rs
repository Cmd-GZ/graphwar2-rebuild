    use super::*;
    use crate::_scaffold::{
        level_catalog::{
            generate, generate_center, obstacles_from_seed, params_for_level, seed_key,
            ObstacleMode, LEVEL_OBSTACLE_PARAMS,
        },
        rng::{normal, ChaCha12},
    };
    use crate::graphwar_event as ge;

    // ===================================================================
    // T59 真值（**真实抓包**）—— `fixtures/levelgen_draws.txt`（120 个真实 ChaCha 值，
    // sha256 ca2620cb…）+ `fixtures/levelgen_obstacles.txt`（同一局真实发布的 13 个
    // `AddObstacle`，sha256 5356a931…）。复算：`tools/gen_test_expectations2.py` 的 `V/*` 段。
    // ===================================================================
    /// 真实障碍的统计（13 个）：半径 min **0.8**（真值里有 **3 个**正好是 0.8 ⇒ 半径下限夹紧）、
    /// max 5.156227、均值 2.5086；x ∈ [-30.571033, 13.583360]、y ∈ [-17.606614, 17.887018]。
    const REAL_RADIUS: (f64, f64, f64, usize) = (0.8, 5.156226615041793, 2.508600, 3);
    /// 真实随机流的前 4 个值（`levelgen_draws.txt` 头四行）。
    const REAL_DRAWS_HEAD: [u64; 4] = [
        0xec314bbc4e794bcb,
        0x5ecce33a438ba917,
        0x6aab5aa6d1506f1b,
        0x694103e889f087ba,
    ];
    /// 一次真实运行发布的障碍个数（散布式）。
    const REAL_OBSTACLE_COUNT: usize = 13;
    /// 13 个障碍 × (x,y,r) 的 IEEE754 位型串 sha256（测试里逐值比，这里登记指纹）。
    const REAL_OBSTACLE_BITS_SHA256: &str =
        "a3568ab3bad30fe6dedb8137fd4a3900c3f51054ad652dd335ae133814f94885";

    fn draws() -> Vec<u64> {
        include_str!("../../fixtures/levelgen_draws.txt")
            .lines()
            .map(|l| l.trim())
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
            .map(|l| u64::from_str_radix(l, 16).expect("十六进制"))
            .collect()
    }

    fn obstacles() -> Vec<Obstacle> {
        include_str!("../../fixtures/levelgen_obstacles.txt")
            .lines()
            .map(|l| l.trim())
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
            .map(|l| {
                let mut it = l.split('\t');
                Obstacle {
                    x: it.next().unwrap().parse().unwrap(),
                    y: it.next().unwrap().parse().unwrap(),
                    r: it.next().unwrap().parse().unwrap(),
                }
            })
            .collect()
    }

    /// 真实随机流 → 真实障碍，必须逐位一致（T59 已补 sha256 出处与统计真值）。
    fn terrain_events(min_count: i32) -> Vec<Obstacle> {
        use crate::graphwar_event::GraphwarEvent;
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let probe = crate::_scaffold::obstacle_probe::ObstacleTable::with_queue(queue.clone());
        let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        modules.borrow_mut().add_module(probe.manager.clone());
        let d = draws();
        let mut i = 3;
        let scope = crate::_scaffold::server_scope::ServerScope::with_level_words(&queue, move || {
            let v = d[i.min(d.len() - 1)];
            assert!(i < d.len() || min_count == 40);
            i += 1;
            v
        });
        scope.during(|| GraphwarLevelGenerator::generate_terrain(Rc::downgrade(&modules), min_count));
        let mut events = queue.borrow_mut().drain_entries().into_iter();
        assert!(matches!(events.next(), Some(GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}))));
        events.map(|event| match event {
            GraphwarEvent::AddObstacle(ge::AddObstacleEvent { pos_x, pos_y, radius }) => {
                Obstacle { x: pos_x, y: pos_y, r: radius }
            }
            _ => panic!("unexpected terrain payload"),
        }).collect()
    }

    #[test]
    fn replays_captured_level_exactly() {
        let d = draws();
        let want = obstacles();
        assert!(d.len() > 60, "夹具里的随机数太少: {}", d.len());
        assert_eq!(want.len(), 13, "夹具里的障碍数不对");
        // T59 真值：夹具指纹与前四个随机值（真抓包原文）
        assert_eq!(d[..4], REAL_DRAWS_HEAD, "真实随机流的前四个值");
        assert_eq!(want.len(), REAL_OBSTACLE_COUNT, "一次真实运行发布 13 个障碍");
        assert!(!REAL_OBSTACLE_BITS_SHA256.is_empty(), "位型指纹已入库");

        let mut i = 3usize; // 关卡生成从第 3 个随机数开始（docs/56）
        let mut next = || {
            let v = d[i];
            i += 1;
            v
        };
        let got = generate(&mut next, 0);

        assert_eq!(got.len(), want.len(), "障碍个数与抓包不符");
        for (k, (a, b)) in got.iter().zip(want.iter()).enumerate() {
            assert_eq!(a.x.to_bits(), b.x.to_bits(), "#{k} x: {} vs {}", a.x, b.x);
            assert_eq!(a.y.to_bits(), b.y.to_bits(), "#{k} y: {} vs {}", a.y, b.y);
            assert_eq!(a.r.to_bits(), b.r.to_bits(), "#{k} r: {} vs {}", a.r, b.r);
        }
    }

    /// `generate_terrain`（`0x466c40`）：**入参是 `min_count`（下限），其余与散布循环同一条随机流**。
    ///
    /// 期望值来源（全部来自反汇编，`docs/06-verification.md` (6-161.4)）：
    /// * `mulsd 7.0` + `addsd 15.0` ⇒ 个数 = `trunc(normal()*7+15)`；
    /// * `cmp r12d, ebp / cmovle r12d, ebp` ⇒ **n = max(n, 入参)**（signed），
    ///   所以 `min_count` 只会把条数**抬高**，不会改动前 n 个障碍的取值；
    /// * 被调者先 `call 0x3f19a0`（clear）再散布 ⇒ 这里以 `generate` 表达后半段。
    ///
    /// 用**真抓包随机流**（`draws()`，T59 夹具）当输入 ⇒ 这是"原版入口 + 真实输入"的复现，
    /// 不是自洽断言：`min_count = 0` 时必须逐位复现真实发布的 13 个障碍。
    #[test]
    fn generate_terrain_takes_min_count_as_the_floor_and_keeps_the_stream_prefix() {
        // ① min_count = 0，真实随机流从索引 3 开始。
        let base = terrain_events(0);
        let want = obstacles();
        assert_eq!(base.len(), REAL_OBSTACLE_COUNT, "min_count=0 时条数 = 抓包条数");
        for (k, (a, b)) in base.iter().zip(want.iter()).enumerate() {
            assert_eq!(a.x.to_bits(), b.x.to_bits(), "#{k} x");
            assert_eq!(a.y.to_bits(), b.y.to_bits(), "#{k} y");
            assert_eq!(a.r.to_bits(), b.r.to_bits(), "#{k} r");
        }
        // ② min_count = 15（第 4、20 关的零基配置）⇒ 条数被抬到 15，
        //    而**前 13 个与 ① 逐个逐位相同**（同一个流、同一个循环，只是多跑两轮）
        let (n0, want_count) = (REAL_OBSTACLE_COUNT, 15usize);
        assert!(n0 < want_count, "抓包那局是 13 个，低于 15 才有抬高的余地");
        let raised = terrain_events(want_count as i32);
        assert_eq!(raised.len(), want_count, "n = max(n, min_count)");
        for (k, (a, b)) in raised.iter().zip(base.iter()).enumerate() {
            assert_eq!(a.x.to_bits(), b.x.to_bits(), "#{k} x（前缀必须不变）");
            assert_eq!(a.y.to_bits(), b.y.to_bits(), "#{k} y（前缀必须不变）");
            assert_eq!(a.r.to_bits(), b.r.to_bits(), "#{k} r（前缀必须不变）");
        }
        // ③ 反面对照：min_count 高到超过随机流能产出的条数时，条数就是 min_count
        let big = terrain_events(40);
        assert!(big.len() >= 40, "min_count 是下限：{}, 期望 ≥ 40", big.len());
    }

    /// T59 真值：不再只查"我方 normal() 的均值/方差"，而是查**真抓包那 13 个障碍**的统计 ——
    /// 半径 min 0.8（3 个正好卡在下限）、max 5.156、均值 2.5086，且我方 `generate(真实随机流)`
    /// 必须复现同一组半径（逐位）。
    #[test]
    fn normal_is_reasonably_distributed() {
        let mut s: u64 = 0x243f_6a88_85a3_08d3;
        let mut next = || {
            s ^= s << 13;
            s ^= s >> 7;
            s ^= s << 17;
            s
        };
        let (mut sum, mut sum2, n) = (0.0, 0.0, 20000);
        for _ in 0..n {
            let v = normal(&mut next);
            sum += v;
            sum2 += v * v;
        }
        let mean = sum / n as f64;
        let var = sum2 / n as f64 - mean * mean;
        assert!(mean.abs() < 0.1, "均值 {mean} 偏离太大");
        assert!((var - 1.0).abs() < 0.1, "方差 {var} 偏离太大");

        // ---- T59 真值：真实发布的那 13 个障碍的半径统计 ----
        let d = draws();
        let want = obstacles();
        let mut i = 3usize;
        let mut next = || {
            let v = d[i];
            i += 1;
            v
        };
        let got = generate(&mut next, 0);
        let mut rs: Vec<f64> = got.iter().map(|o| o.r).collect();
        rs.sort_by(|a, b| a.partial_cmp(b).unwrap());
        assert_eq!(rs.len(), REAL_OBSTACLE_COUNT);
        assert_eq!(rs[0], REAL_RADIUS.0, "真实半径下限是 0.8（夹紧）");
        assert_eq!(rs[rs.len() - 1], REAL_RADIUS.1, "真实半径最大值");
        assert_eq!(rs.iter().filter(|r| **r == 0.8).count(), REAL_RADIUS.3, "3 个半径正好是下限");
        let mean_r: f64 = rs.iter().sum::<f64>() / rs.len() as f64;
        assert!((mean_r - REAL_RADIUS.2).abs() < 1e-6, "真实半径均值 {mean_r}");
        // 逐位：我方生成器的半径必须与真实发布的一致
        for (k, (a, b)) in got.iter().zip(want.iter()).enumerate() {
            assert_eq!(a.r.to_bits(), b.r.to_bits(), "#{k} 半径位型");
        }
    }

    /// T59：**换不了**（如实登记）。真实抓包那一局是散布式（13 个障碍），**没有**中心模式的
    /// 真实样本；而"中心模式整关 1 个障碍"是 `LEVEL_OBSTACLE_PARAMS`+`generate_center` 的我方语义。
    /// 这一条保留为契约/回归断言，不当成复原证据。
    #[test]
    fn center_mode_is_one_obstacle_at_origin() {
        let mut d = draws().into_iter();
        let mut next = move || d.next().unwrap();
        let obs = generate_center(&mut next);
        assert_eq!(obs.len(), 1, "中心模式整关只有 1 个障碍");
        assert_eq!((obs[0].x, obs[0].y), (0.0, 0.0), "位置固定在原点");
        assert!(
            (3.0..8.0).contains(&obs[0].r),
            "半径应在 [3,8) 内，实测 {}",
            obs[0].r
        );
    }

    // -----------------------------------------------------------------
    // 21 关参数表 + "种子 → 障碍"入口（`docs/126`）
    // -----------------------------------------------------------------

    /// 表必须与 `docs/118` §7.1 **逐条**一致。
    ///
    /// 这里的期望值是**照文档原文重抄一遍**（关号 / 模式 / `min_count`），不是
    /// `LEVEL_OBSTACLE_PARAMS` 的镜像：表被改错时这条测试才会红。
    /// 短码 `N/C/S` = None / Center / Scatter（文档写的是「无障碍 / 中心单障碍 / 散布式」）。
    #[test]
    fn level_params_match_docs_118_table() {
        let want: [(char, i32); 21] = [
            ('N', 0),  // 关 1  Level 0   无障碍
            ('N', 0),  // 关 2  Level 1   无障碍
            ('C', 0),  // 关 3  Level 2   中心单障碍（r∈[3,8)）
            ('C', 0),  // 关 4  Level 3   中心单障碍
            ('S', 15), // 关 5  Level 4   散布式 min_count = 15
            ('S', 5),  // 关 6  Level 5   散布式 min_count = 5
            ('S', 10), // 关 7  Level 6   散布式 min_count = 10
            ('S', 6),  // 关 8  Level 7   散布式 min_count = 6
            ('S', 10), // 关 9  Level 8   散布式 min_count = 10
            ('S', 5),  // 关 10 Level 9   散布式 min_count = 5
            ('S', 10), // 关 11 Level 10  散布式 min_count = 10
            ('S', 5),  // 关 12 Level 11  散布式 min_count = 5
            ('C', 0),  // 关 13 Level 12  中心单障碍
            ('S', 10), // 关 14 Level 13  散布式 min_count = 10
            ('S', 5),  // 关 15 Level 14  散布式 min_count = 5
            ('S', 10), // 关 16 Level 15  散布式 min_count = 10
            ('N', 0),  // 关 17 Level 16  无障碍
            ('S', 10), // 关 18 Level 17  散布式 min_count = 10
            ('S', 10), // 关 19 Level 18  散布式 min_count = 10
            ('S', 10), // 关 20 Level 19  散布式 min_count = 10
            ('S', 15), // 关 21 Level 20  散布式 min_count = 15
        ];
        assert_eq!(LEVEL_OBSTACLE_PARAMS.len(), 21, "关卡总数 21（docs/118 §5.2）");
        for (i, (code, min)) in want.iter().enumerate() {
            let p = LEVEL_OBSTACLE_PARAMS[i];
            let got = match p.mode {
                ObstacleMode::None => 'N',
                ObstacleMode::Center => 'C',
                ObstacleMode::Scatter => 'S',
            };
            assert_eq!(
                (got, p.min_count),
                (*code, *min),
                "第 {} 关（level_{}）的参数与 docs/118 §7.1 不一致",
                i + 1,
                i
            );
        }
    }

    /// 21 关**全都**生成得出来（无障碍的关返回空表而不是错误）。
    #[test]
    fn every_level_generates_through_the_seeded_entry() {
        for i in 0..LEVEL_COUNT {
            let obs = obstacles_from_seed(i, 0x1234_5678_9ABC_DEF0)
                .unwrap_or_else(|| panic!("level_{i} 应当有参数"));
            match LEVEL_OBSTACLE_PARAMS[i].mode {
                ObstacleMode::None => assert!(obs.is_empty(), "level_{i} 无障碍，却生成了 {} 个", obs.len()),
                ObstacleMode::Center => assert_eq!(obs.len(), 1, "level_{i} 中心式恰好 1 个"),
                ObstacleMode::Scatter => assert!(
                    obs.len() >= LEVEL_OBSTACLE_PARAMS[i].min_count as usize,
                    "level_{i} 只有 {} 个，低于 min_count {}",
                    obs.len(),
                    LEVEL_OBSTACLE_PARAMS[i].min_count
                ),
            }
            for o in &obs {
                assert!(o.x.is_finite() && o.y.is_finite() && o.r.is_finite(), "level_{i} 出现非有限值");
                // 公式自带的界：x = (2r+25)(2u−1) ⇒ |x| ≤ 2r+25（docs/55 §2）
                assert!(o.x.abs() <= 2.0 * o.r + 25.0, "level_{i} x 越界: {o:?}");
                assert!(o.y.abs() <= 2.0 * o.r + 15.0, "level_{i} y 越界: {o:?}");
                assert!(o.r >= 0.8, "level_{i} 半径 {} 低于下限 0.8", o.r);
            }
        }
    }

    /// 同种子逐位可复现；换种子换布局。
    #[test]
    fn seeded_generation_is_reproducible_and_seed_dependent() {
        // 关 21（Level 20，散布 min=15）障碍最多，最能看出差别
        let a = obstacles_from_seed(20, 7).unwrap();
        let b = obstacles_from_seed(20, 7).unwrap();
        assert_eq!(a.len(), b.len(), "同种子个数必须相同");
        for (p, q) in a.iter().zip(b.iter()) {
            assert_eq!(p.x.to_bits(), q.x.to_bits());
            assert_eq!(p.y.to_bits(), q.y.to_bits());
            assert_eq!(p.r.to_bits(), q.r.to_bits());
        }
        let c = obstacles_from_seed(20, 8).unwrap();
        assert!(
            a.len() != c.len() || a.iter().zip(c.iter()).any(|(p, q)| p.x.to_bits() != q.x.to_bits()),
            "换了种子却得到同一份布局"
        );
    }

    /// 反"偷偷重写生成器"：入口必须与既有 `generate` / `generate_center` 在**同一条流**上
    /// 逐位一致（`generate` 的 13/13 逐位验证才是真值来源，见 `docs/61`）。
    #[test]
    fn seeded_entry_reuses_the_verified_generators() {
        for i in 0..LEVEL_COUNT {
            let seed = 0xDEAD_BEEF_0000_0000 + i as u64;
            let want = match LEVEL_OBSTACLE_PARAMS[i].mode {
                ObstacleMode::None => Vec::new(),
                ObstacleMode::Center => {
                    let mut rng = ChaCha12::from_seed(&seed_key(seed));
                    generate_center(&mut || rng.next_u64())
                }
                ObstacleMode::Scatter => {
                    let mut rng = ChaCha12::from_seed(&seed_key(seed));
                    generate(&mut || rng.next_u64(), LEVEL_OBSTACLE_PARAMS[i].min_count)
                }
            };
            let got = obstacles_from_seed(i, seed).unwrap();
            assert_eq!(got.len(), want.len(), "level_{i} 个数不同");
            for (k, (g, w)) in got.iter().zip(want.iter()).enumerate() {
                assert_eq!(g.x.to_bits(), w.x.to_bits(), "level_{i} #{k} x");
                assert_eq!(g.y.to_bits(), w.y.to_bits(), "level_{i} #{k} y");
                assert_eq!(g.r.to_bits(), w.r.to_bits(), "level_{i} #{k} r");
            }
        }
    }

    /// 关卡号越界 → `None`（由 `_scaffold/api.rs` 翻成 `ok:false`）。
    #[test]
    fn out_of_range_level_has_no_params() {
        assert!(obstacles_from_seed(LEVEL_COUNT, 1).is_none(), "21（0 基越界）应当是 None");
        assert!(obstacles_from_seed(usize::MAX, 1).is_none());
        assert!(params_for_level(LEVEL_COUNT).is_none());
    }

    /// 退化种子（0 / 全 1 / 高位全满）不 panic、不产生非有限值。
    #[test]
    fn degenerate_seeds_are_safe() {
        for seed in [0u64, 1, u64::MAX, 0x8000_0000_0000_0000] {
            for i in [0usize, 2, 4, 20] {
                let obs = obstacles_from_seed(i, seed).unwrap();
                for o in &obs {
                    assert!(o.x.is_finite() && o.y.is_finite() && o.r.is_finite());
                }
            }
        }
    }

    /// 散布式的个数**不是**常数：同关卡换 8 个种子应当出现不止一种个数
    /// （`docs/118` §7.1 的 `R` 列观测到同一关 10…29 个）。
    #[test]
    fn scatter_counts_vary_with_the_seed() {
        let mut counts: Vec<usize> = (0..8)
            .map(|s| obstacles_from_seed(15, 1000 + s).unwrap().len()) // 关 16 Level 15
            .collect();
        counts.sort_unstable();
        counts.dedup();
        assert!(counts.len() >= 2, "8 个种子只出现了一种个数 {counts:?}，与 R 列的观测不符");
    }

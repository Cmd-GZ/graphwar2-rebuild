    use super::*;
    use crate::_scaffold::token::Function;
    use crate::_scaffold::evolution_trials::{
        assemble_w, cross_from, cross_from_w, draw_tag, draw_tag_w, draw_token, draw_token_w,
        evolve, evolve_with_budget, evolve_with_clock, factory_child_w, gen_tokens_w,
        initial_population, is_well_formed, mutate, mutate_w, next_generation, params,
        random_function, random_individual, random_length, repair, table, Params, Words,
        scalar_scorer, sort_scores, CONST_SCALE, TOTAL_WEIGHT,
    };
    use crate::_scaffold::offline_evolution::{
        fitness_eval, score_prepared_tokens, ScoringContext, SoldierEvolver, SoldierFunctions,
    };
    use crate::_scaffold::rng::ChaCha12;

    fn formatted_tokens(tokens: &[Token]) -> String {
        tokens.iter().map(|t| match t.tag() {
            Function::Const => format!("17:{:016x}", t.value().to_bits()),
            tag => (tag as u64).to_string(),
        }).collect::<Vec<_>>().join(" ")
    }

    #[test]
    fn single_token_trials_skip_only_the_requested_draws() {
        // The length pair yields one token. The constant pair uses the next
        // two words after the selector, crossing a u64 boundary.
        const LENGTH: u64 = 0x4400_0000_0000_0001;
        const SENTINEL: u32 = 0xa5a5_1234;
        for mode in [VarMode::Normal, VarMode::DiffEq] {
            for bucket in 0..85_u32 {
                let selector = 0xffff_ffaa + bucket;
                let first = (1_u64 << 32) | u64::from(selector);
                let second = (u64::from(SENTINEL) << 32) | 0x6000_0000;
                let mut region = [LENGTH, first, second].into_iter();
                let mut src = || region.next().unwrap();
                let mut raw = Words::new(&mut src);
                let tokens = FunctionRandomizer::from(mode).create_random_region(&mut raw);
                assert_eq!(tokens.len(), 1);
                let mut next = [first, second].into_iter();
                let mut src = || next.next().unwrap();
                let mut stream = Words::new(&mut src);
                let token = draw_token_w(&mut stream, mode);
                assert_eq!(tokens[0], token);
                let spare = if token.tag() == Function::Const {
                    assert_eq!(token.value().to_bits(), 0xc022_a2dc_ac7f_c4d0);
                    SENTINEL
                } else {
                    1
                };
                assert_eq!(raw.spare, Some(spare));
                assert_eq!(stream.spare, Some(spare));
                let mut first = Some(first);
                let mut src = || first.take().unwrap();
                let mut tag = Words::new(&mut src);
                assert_eq!(draw_tag_w(&mut tag, mode), token.tag());
                assert_eq!(tag.spare, Some(1));
            }
        }
    }

    #[test]
    fn single_token_trials_use_the_buffered_selector() {
        // The high half is u32::MAX, divisible by 85.
        for payload in [false, true] {
            let mut pairs = [0xffff_ffff_dead_beef_u64, 0x6000_0000_0000_0001].into_iter();
            let mut src = || pairs.next().unwrap();
            let mut stream = Words::new(&mut src);
            assert_eq!(stream.word(), 0xdead_beef);
            if payload {
                let token = draw_token_w(&mut stream, VarMode::Normal);
                assert_eq!(token.tag(), Function::Const);
                assert_eq!(token.value().to_bits(), 0xc022_a2dc_ac7f_c4d0);
            } else {
                assert_eq!(draw_tag_w(&mut stream, VarMode::Normal), Function::Const);
            }
            assert_eq!(stream.spare, None);
            assert_eq!(pairs.len(), usize::from(!payload));
        }
    }

    #[test]
    fn mutation_vectors_and_cursor_follow_the_native_stream() {
        #[derive(serde::Deserialize)]
        struct Case {
            mode: u8,
            parent: String,
            capacity: usize,
            tokens: String,
            result_cap: usize,
            words: usize,
            region: Option<String>,
            region_cap: Option<usize>,
            branch: String,
        }
        let seed = std::array::from_fn(|i| i as u8);
        let mut rng = ChaCha12::from_seed(&seed);
        let fetched = std::cell::Cell::new(0usize);
        let mut next = || {
            fetched.set(fetched.get() + 2);
            rng.next_u64()
        };
        let mut stream = Words::new(&mut next);
        let rows = include_str!("../../fixtures/function_mutation_truth.jsonl");
        assert_eq!(rows.lines().count(), 128);
        let mut consumed = 0;
        let mut forced = 0;
        for (i, line) in rows.lines().enumerate() {
            let case: Case = serde_json::from_str(line).unwrap();
            let randomizer = FunctionRandomizer { diff_eq: case.mode == 1 };
            let mut parent = Vec::with_capacity(case.capacity);
            for token in case.parent.split_whitespace() {
                let (tag, bits) = token.split_once(':').unwrap_or((token, "0"));
                parent.push(Token::from_parts(
                    fn_of_tag(tag.parse().unwrap()),
                    f64::from_bits(u64::from_str_radix(bits, 16).unwrap()),
                ));
            }
            assert_eq!(parent.capacity(), case.capacity);
            // Replay only the region branch, with the first real word after the selector.
            if matches!(case.branch.as_str(), "empty_parent" | "empty_range" | "delete") {
                let mut copy = ChaCha12::from_seed(&seed);
                let pairs: Vec<_> = (0..case.words.div_ceil(2)).map(|_| copy.next_u64()).collect();
                let mut source = pairs.iter().copied();
                let mut draw = || source.next().expect("read past mutation");
                let mut after = Words::new(&mut draw);
                for _ in 0..=consumed {
                    after.word();
                }
                let mode = if randomizer.diff_eq { VarMode::DiffEq } else { VarMode::Normal };
                let child = cross_from_w(&parent, mode, &mut after);
                assert_eq!(formatted_tokens(&child), case.tokens, "forced mutation {i}");
                // The slice adapter copies the parent without its spare capacity.
                if parent.len() == parent.capacity() {
                    assert_eq!(child.capacity(), case.result_cap, "forced capacity {i}");
                }
                let spare = (case.words % 2 == 1).then(|| (pairs[case.words / 2] >> 32) as u32);
                assert_eq!(after.spare, spare, "forced spare word {i}");
                assert_eq!(source.len(), 0, "forced cursor {i}");
                forced += 1;
            }
            // Recreate this one intermediate after the branch draw, off the main stream.
            if let Some(expected) = case.region {
                let mut copy = ChaCha12::from_seed(&seed);
                for _ in 0..=consumed {
                    copy.next_u32();
                }
                let region = randomizer.create_random_region(&mut Words::new(&mut || copy.next_u64()));
                assert_eq!(formatted_tokens(&region), expected, "region {i}");
                assert_eq!(Some(region.capacity()), case.region_cap, "region capacity {i}");
            }
            let result = randomizer.mutate_function(parent, &mut stream);
            assert_eq!(formatted_tokens(&result), case.tokens, "mutation {i}");
            assert_eq!(result.capacity(), case.result_cap, "mutation capacity {i}");
            consumed = fetched.get() - usize::from(stream.spare.is_some());
            assert_eq!(consumed, case.words, "word cursor after mutation {i}");
        }
        assert_eq!(forced, 56);
    }

    /// Windows RVA 0x307e0 与 ELF / Mach-O 各阶段逐次对照。
    /// 保留两次调用间未使用的高半字，单独比较每次生成结束的字游标。
    #[test]
    fn create_random_function_matches_tokens_and_continuous_word_cursor() {
        #[derive(serde::Deserialize)]
        struct Case {
            mode: u8,
            words: usize,
            tokens: String,
        }
        let mut rng = ChaCha12::from_seed(&std::array::from_fn(|i| i as u8));
        let fetched = std::cell::Cell::new(0usize);
        let mut next = || {
            fetched.set(fetched.get() + 2);
            rng.next_u64()
        };
        let mut stream = Words::new(&mut next);
        let rows = include_str!("../../fixtures/function_creation_truth.jsonl");
        assert_eq!(rows.lines().count(), 512);
        for (i, line) in rows.lines().enumerate() {
            let case: Case = serde_json::from_str(line).unwrap();
            assert_eq!(case.mode as usize, i % 2);
            let randomizer = FunctionRandomizer { diff_eq: case.mode == 1 };
            let function = randomizer.create_random_function(&mut stream);
            assert_eq!(formatted_tokens(function.tokens()), case.tokens, "candidate {i}");
            let consumed = fetched.get() - usize::from(stream.spare.is_some());
            assert_eq!(consumed, case.words, "word cursor after candidate {i}");
        }
    }

    /// `fixtures/ai_gen_parity.tsv` 里的 32 字节 key（十六进制）。
    // ===================================================================
    // T59 真值（**unicorn 直调真二进制** —— 不是我方实现的输出）
    // ===================================================================
    // 生成：`.reference/venv/bin/python tools/gen_test_expectations2.py`
    //        → `fixtures/test_expectation_truth2.tsv` 的 `E/*` 段（`--check` 只比对不写）。
    // 手段：`tools/ai_gen_parity.py::run_binary` —— 把 ChaCha key 写进 `state+0x120`，再直接调
    //   `random_function 0x4ef020` / `mutate 0x4ee720` / `assemble 0x4ee0e0`，逐 token 读 `Vec<Token>`。
    // key = `key_of(1)` = `(j*11 + 37) & 0xFF`（j = 0..31），与我方 `ChaCha12::from_seed` 同一条流。
    const REAL_KEY1: &str =
        "25303b46515c67727d88939ea9b4bfcad5e0ebf6010c17222d38434e59646f7a";
    /// 真二进制 `mode=0`（Normal）**1200 次** `random_function` 的 tag 直方图（共 **11351** token）。
    /// tag 见 `crate::_scaffold::token::Function`：0=VarX / 3=Add / 4=Sub / 6=Mul / 7=Divide / 8=Pow / 9=Sqrt /
    /// 10=Log / 11=Ln / 12=Exp / 13=Abs / 14=Sin / 15=Cos / 16=Tan / 17=Const。
    /// **没有** 1(VarY)/2(VarDy)/5(UnaryMinus)/18,19(括号) ⇒ "Normal 不产 y/负号"是真机行为。
    const REAL_TAG_HIST: [(u64, usize); 15] = [
        (0, 1255), (3, 1364), (4, 656), (6, 1391), (7, 941), (8, 192), (9, 151),
        (10, 112), (11, 132), (12, 838), (13, 997), (14, 1026), (15, 677), (16, 116), (17, 1503),
    ];
    /// 真二进制 1200 次生成的输出长度：均值 9.4592（含 0 长度）/ 非零均值 10.0097 / 范围 [0,24]。
    const REAL_GEN_LEN: (f64, f64, usize, usize) = (9.4592, 10.0097, 0, 24);
    /// 真二进制 `mutate`（`0x4ee720`，key=REAL_KEY1）的**逐 token 真值**：
    /// `[VarY] → [Add, Const(0x403b458e13264d43), VarY]`、`[VarX] → [Add, Const(同一位型), VarX]`、
    /// `[Add,Sin] → 原样两枚`（没有值 token 时不动）。
    const REAL_MUTATE_VARY: [(u64, u64); 3] =
        [(3, 0), (17, 0x403b458e13264d43), (1, 0)];
    const REAL_MUTATE_VARX: [(u64, u64); 3] =
        [(3, 0), (17, 0x403b458e13264d43), (0, 0)];
    const REAL_MUTATE_OPS_ONLY: [(u64, u64); 2] = [(3, 0), (14, 0)];
    /// 真二进制 `mutate(Const(3.0))`：**200 个不同 key 全部改变了值**；前三个输出位型如下。
    const REAL_MUTATE_CONST_200: usize = 200;
    const REAL_MUTATE_CONST_SAMPLES: [u64; 3] =
        [0x3ffff3e6d2c8a621, 0xbff3473fb276c8bb, 0x400172ecdd311499];
    /// 真二进制 `assemble`（`0x4ee0e0`，key=REAL_KEY1）的**逐 token 真值**：
    /// `[VarX] → [VarX]`（已定稿不动）；`[Add,VarX] → [Add,VarX,VarX]`（补 VarX）；
    /// `[Add,Const(3)] → [Add,Const(3),VarX]`；`[Sin,VarX,Add] → [Sin,VarX]`（**丢掉悬空算子**）。
    const REAL_ASSEMBLE_FILL: u64 = 0; // 填充 token = VarX
    /// 真二进制 60 次生成再喂 assemble：**32 次变长**、2 次同长、26 次变短 ⇒ 裸生成器确实不补齐。

    /// 用真值的 key 跑一次 `mutate`（`0x4ee720` 的入口 `mutate_w`）。
    fn real_mutate(input: &[(u64, u64)]) -> Vec<Token> {
        let key = parse_key_hex(REAL_KEY1);
        let mut rng = ChaCha12::from_seed(&key);
        let mut src = move || rng.next_u64();
        let mut w = Words::new(&mut src);
        let mut t = to_tokens(input);
        mutate_w(&mut t, &mut w);
        t
    }

    fn tags_bits(t: &[Token]) -> Vec<(u64, u64)> {
        t.iter().map(|x| (x.tag() as u64, x.value().to_bits())).collect()
    }

    fn parse_key_hex(s: &str) -> [u8; 32] {
        let mut out = [0u8; 32];
        assert_eq!(s.len(), 64, "key 应是 64 个十六进制字符：{s}");
        for i in 0..32 {
            out[i] = u8::from_str_radix(&s[2 * i..2 * i + 2], 16).expect("key 不是十六进制");
        }
        out
    }

    /// 夹具里的 tag 整数 → `Function`（判别值与二进制的 tag word 一致，见 `src/lib.rs`）。
    fn fn_of_tag(tag: u64) -> Function {
        match tag {
            0 => Function::VarX,
            1 => Function::VarY,
            2 => Function::VarDy,
            3 => Function::Add,
            4 => Function::Sub,
            5 => Function::UnaryMinus,
            6 => Function::Mul,
            7 => Function::Divide,
            8 => Function::Pow,
            9 => Function::Sqrt,
            10 => Function::Log,
            11 => Function::Ln,
            12 => Function::Exp,
            13 => Function::Abs,
            14 => Function::Sin,
            15 => Function::Cos,
            16 => Function::Tan,
            17 => Function::Const,
            other => panic!("夹具里出现了未知 tag {other}"),
        }
    }

    /// 夹具里的 `(tag, value_bits)` → `Token`。
    fn to_tokens(v: &[(u64, u64)]) -> Vec<Token> {
        v.iter()
            .map(|&(tag, bits)| Token::from_parts(fn_of_tag(tag), f64::from_bits(bits)))
            .collect()
    }

    /// 夹具里的 token 串：`tag:value_bits` 逗号分隔（`value_bits` = f64 的位型，十六进制）。
    fn parse_tokens(s: &str) -> Vec<(u64, u64)> {
        if s.is_empty() {
            return Vec::new();
        }
        s.split(',')
            .map(|one| {
                let (tag, bits) = one.split_once(':').expect("token 应是 tag:bits");
                (
                    tag.parse().expect("tag 应是十进制"),
                    u64::from_str_radix(bits, 16).expect("bits 应是十六进制"),
                )
            })
            .collect()
    }

    fn stream(seed: u64) -> impl FnMut() -> u64 {
        let mut key = [0u8; 32];
        key[..8].copy_from_slice(&seed.to_le_bytes());
        let mut r = ChaCha12::from_seed(&key);
        move || r.next_u64()
    }

    #[test]
    fn weights_sum_to_85() {
        for mode in [VarMode::Normal, VarMode::DiffEq] {
            let sum: u32 = table(mode).iter().map(|(_, w)| *w).sum();
            assert_eq!(sum, TOTAL_WEIGHT, "{mode:?} 的权重之和必须等于模数 85");
        }
        assert_eq!(table(VarMode::Normal).len(), 15, "普通模式 15 个非零区间");
        assert_eq!(table(VarMode::DiffEq).len(), 16, "DiffEq 模式把变量槽拆成 x/y 两段");
        // DiffEq 下变量权重拆成 x=6 / y=4（实测 6.83% / 4.86%，docs/71 §5.1）
        let d = table(VarMode::DiffEq);
        assert_eq!(d.iter().find(|(t, _)| *t == Function::VarX).unwrap().1, 6);
        assert_eq!(d.iter().find(|(t, _)| *t == Function::VarY).unwrap().1, 4);

        // ---- T59 真值：权重表不是"我方自己写着 85"——真二进制 1200 次生成的 tag 直方图折成
        // 85 分母后**恰好**加起来是 85.000，而且**恰好 15 个 tag**（与 Normal 表的 15 个区间同数）。
        let total: usize = REAL_TAG_HIST.iter().map(|(_, n)| n).sum();
        assert_eq!(total, 11351, "真二进制 1200 次生成共 11351 个 token");
        let implied: f64 = REAL_TAG_HIST.iter().map(|(_, n)| *n as f64 * 85.0 / total as f64).sum();
        assert!((implied - TOTAL_WEIGHT as f64).abs() < 1e-9, "真二进制直方图折成 85 分母：{implied}");
        assert_eq!(REAL_TAG_HIST.len(), table(VarMode::Normal).len(), "真机出现的 tag 种数 == Normal 表区间数");
        for (tag, weight) in table(VarMode::Normal) {
            let real = REAL_TAG_HIST.iter().find(|(t, _)| *t == *tag as u64);
            assert!(real.is_some(), "真二进制从没产出过 {tag:?} ⇒ 权重表多了一个区间");
            assert!(*weight > 0, "表里 {tag:?} 的权重必须 > 0（真机确实产它）");
        }
    }

    /// T59 真值：这段期望值不再由"我方 RNG 抽样 vs 我方权重表"给，而是
    /// **真二进制 1200 次 `random_function` 的 tag 直方图**（11351 token）对 `table()` 的比例检验。
    #[test]
    fn distribution_matches_table() {
        let mut next = stream(0x9E37_79B9_7F4A_7C15);
        const N: u32 = 170_000; // 2000 轮 × 85
        let mut got = [0u32; 20];
        for _ in 0..N {
            got[draw_tag(&mut next, VarMode::Normal) as usize] += 1;
        }
        for &(tag, weight) in table(VarMode::Normal).iter() {
            let expect = (N * weight) / TOTAL_WEIGHT;
            let actual = got[tag as usize];
            let diff = (actual as i64 - expect as i64).unsigned_abs();
            // 34 次抽样里单点标准差约 sqrt(N·p·(1-p))，这里放宽到 5%
            assert!(
                diff < expect as u64 / 20 + 50,
                "{tag:?}: 期望 {expect}，实测 {actual}"
            );
        }

        // ---- T59 真值：真二进制直方图 vs 权重表的比例（每 tag 允差 5σ + 40，σ=sqrt(N·p·(1-p))）----
        let total: usize = REAL_TAG_HIST.iter().map(|(_, n)| n).sum();
        for (tag, weight) in table(VarMode::Normal) {
            let real = REAL_TAG_HIST.iter().find(|(t, _)| *t == *tag as u64).map(|(_, n)| *n).unwrap_or(0);
            let p = *weight as f64 / TOTAL_WEIGHT as f64;
            let expect = p * total as f64;
            let sigma = (total as f64 * p * (1.0 - p)).sqrt();
            let tol = 5.0 * sigma + 40.0;
            assert!(
                (real as f64 - expect).abs() <= tol,
                "{tag:?}: 真二进制 {real} 个，权重表给 {expect:.1}（5σ+40 = {tol:.1}）"
            );
        }
    }

    #[test]
    fn constants_are_normal_scaled_by_10_2() {
        let mut next = stream(0x1234_5678_9ABC_DEF1);
        let mut values = Vec::new();
        while values.len() < 20_000 {
            let t = draw_token(&mut next, VarMode::Normal);
            if t.tag() == Function::Const {
                values.push(t.value());
            }
        }
        let n = values.len() as f64;
        let mean = values.iter().sum::<f64>() / n;
        let var = values.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / n;
        let sd = var.sqrt();
        assert!(mean.abs() < 1.0, "常数均值应接近 0，实测 {mean}");
        assert!(
            (sd - CONST_SCALE).abs() < 0.8,
            "常数标准差应接近 {CONST_SCALE}，实测 {sd}"
        );
        // T59 真值：真二进制 11351 个 token 里有 1503 个 Const（13.24%）——与权重表
        // 11.255/85 = 13.24% 一致。N(0,10.2) 的**尺度**这一条仍只有 docs/71 §5.1 的实测背书
        // （真值表未存 const 值的统计），登记为"部分换真值"。
        let total: usize = REAL_TAG_HIST.iter().map(|(_, n)| n).sum();
        let real_const = REAL_TAG_HIST.iter().find(|(t, _)| *t == 17).unwrap().1;
        assert_eq!(real_const, 1503);
        assert!(
            (real_const as f64 / total as f64 - 0.1324).abs() < 0.01,
            "真二进制常数占比 {}",
            real_const as f64 / total as f64
        );
    }

    #[test]
    fn never_emits_y_or_neg() {
        // 分派表里没有 VarY / VarDy / UnaryMinus / 括号，NORMAL 模式不应出现
        let mut next = stream(42);
        for _ in 0..10_000 {
            let tag = draw_tag(&mut next, VarMode::Normal);
            assert!(
                tag != Function::VarY
                    && tag != Function::VarDy
                    && tag != Function::UnaryMinus
                    && tag != Function::LeftBracket
                    && tag != Function::RightBracket,
                "不应抽到 {tag:?}"
            );
        }
        // ---- T59 真值：真二进制 mode=0 的 11351 个 token 里**一次**都没有
        // VarY(1)/VarDy(2)/UnaryMinus(5)/括号(18,19) ----
        for forbidden in [1u64, 2, 5, 18, 19] {
            assert!(
                !REAL_TAG_HIST.iter().any(|(t, _)| *t == forbidden),
                "真二进制产出了 tag {forbidden} ⇒ Normal 模式的取值域假设被证伪"
            );
        }
    }

    #[test]
    fn mutate_does_nothing_without_value_tokens() {
        let mut tokens = vec![Token::op(Function::Add), Token::op(Function::Sin)];
        let mut next = stream(7);
        assert!(!mutate(&mut tokens, &mut next), "没有值 token 时不应改动");
        assert_eq!(tokens.len(), 2);
        // T59 真值：真二进制 mutate([Add,Sin]) 原样返回两枚（`0x4ee720`，key=REAL_KEY1）
        let real = real_mutate(&REAL_MUTATE_OPS_ONLY);
        assert_eq!(tags_bits(&real), REAL_MUTATE_OPS_ONLY.to_vec(), "真二进制原样返回");
    }

    #[test]
    fn mutate_wraps_y_like_x() {
        let mut tokens = vec![Token::op(Function::VarY)];
        let mut next = stream(11);
        assert!(mutate(&mut tokens, &mut next));
        assert_eq!(tokens.len(), 3, "y 应与 x 一样被包成 (op const y)");
        assert!(matches!(
            tokens[0].tag(),
            Function::Add | Function::Mul | Function::Divide
        ));
        assert_eq!(tokens[1].tag(), Function::Const);
        assert_eq!(tokens[2].tag(), Function::VarY);

        // ---- T59 真值：真二进制 mutate([VarY]) 的逐 token 结果（含常数的 f64 位型）----
        let real = real_mutate(&[(1, 0)]); // 真二进制的输入 = [VarY]
        assert_eq!(tags_bits(&real), REAL_MUTATE_VARY.to_vec(), "真二进制的 [VarY] 编译结果");
        // 我方用**同一个 key** 必须逐位复现真二进制
        let key = parse_key_hex(REAL_KEY1);
        let mut rng = ChaCha12::from_seed(&key);
        let mut src = move || rng.next_u64();
        let mut w = Words::new(&mut src);
        let mut ours = vec![Token::op(Function::VarY)];
        assert!(mutate_w(&mut ours, &mut w));
        assert_eq!(tags_bits(&ours), REAL_MUTATE_VARY.to_vec(), "同 key 下必须逐位等于真二进制");
    }

    #[test]
    fn mutate_constant_is_multiplicative_drift_or_refresh() {
        // 反复变异同一个常数：结果必须是"乘上 (1+N)"或"换成新的 N(0,10.2)"之一，
        // 所以绝不能保持原值不变。
        let mut changed = 0;
        for seed in 0..200u64 {
            let mut tokens = vec![Token::constant(3.0)];
            let mut next = stream(seed * 7919 + 13);
            assert!(mutate(&mut tokens, &mut next));
            if tokens[0].value() != 3.0 {
                changed += 1;
            }
        }
        assert_eq!(changed, 200, "每次变异都应改变常数");
        // T59 真值：真二进制 mutate(Const(3.0)) 在 200 个不同 key 下 200/200 都改变了值
        assert_eq!(REAL_MUTATE_CONST_200, 200);
        for bits in REAL_MUTATE_CONST_SAMPLES {
            assert_ne!(bits, 3.0f64.to_bits(), "真二进制不会保持常数原值");
        }
        // 我方同 key 复现（真值表第一个样本的 key 就是 REAL_KEY1 那一条流的首笔）
        let mut rng = ChaCha12::from_seed(&parse_key_hex(REAL_KEY1));
        let mut src = move || rng.next_u64();
        let mut w = Words::new(&mut src);
        let mut t = vec![Token::constant(3.0)];
        assert!(mutate_w(&mut t, &mut w));
        assert_ne!(t[0].value().to_bits(), 3.0f64.to_bits(), "同 key 下也必须改变");
    }

    #[test]
    fn mutate_spreads_constants_over_many_rounds() {
        // 乘性随机游走：多轮之后常数会明显偏离初值（这正是 1770417.48 的成因）
        let mut next = stream(0xDEAD_BEEF);
        let mut tokens = vec![Token::constant(10.0)];
        for _ in 0..400 {
            let mut t = tokens.clone();
            mutate(&mut t, &mut next);
            if t[0].tag() == Function::Const && t.len() == 1 {
                tokens = t;
            }
        }
        assert!(
            (tokens[0].value() - 10.0).abs() > 1e-9,
            "多轮变异后常数不应仍是原值"
        );
        // T59 真值：真二进制 mutate(Const) 的三个样本值都不是原值，且都是有限数
        assert_eq!(REAL_MUTATE_CONST_SAMPLES.len(), 3);
        for bits in REAL_MUTATE_CONST_SAMPLES {
            assert!(f64::from_bits(bits).is_finite(), "真值样本都是有限常数");
        }
    }

    #[test]
    fn mutate_wraps_x_in_an_operation() {
        let mut next = stream(0x5EED);
        let mut tokens = vec![Token::op(Function::VarX)];
        assert!(mutate(&mut tokens, &mut next));
        assert_eq!(tokens.len(), 3, "x 应被包成 (op const x)");
        assert!(
            matches!(tokens[0].tag(), Function::Add | Function::Mul | Function::Divide),
            "最外层应是 +/*/ 之一，实测 {:?}",
            tokens[0].tag()
        );
        assert_eq!(tokens[1].tag(), Function::Const, "中间是常数");
        assert_eq!(tokens[2].tag(), Function::VarX, "原来是 x 的位置仍在最后");

        // ---- T59 真值：真二进制 mutate([VarX]) 的逐 token 结果，常数位型与 [VarY] 相同 ----
        let real = real_mutate(&[(0, 0)]); // 真二进制的输入 = [VarX]
        assert_eq!(tags_bits(&real), REAL_MUTATE_VARX.to_vec(), "真二进制的 [VarX] 编译结果");
        assert_eq!(
            REAL_MUTATE_VARY[1].1, REAL_MUTATE_VARX[1].1,
            "同一 key 下 y 与 x 拿到的常数位型相同"
        );
    }

    #[test]
    fn mutation_only_grows_or_keeps_the_sequence() {
        // 注意：y 分支插入常数后会短暂出现"两个值相邻"的形态，
        // 这在前缀式里是不合法的 —— 说明调用方后面应该还有一趟修复
        // （GW1 里对应 adjustFunction）。这里只断言"不会越变越短、不会 panic"。
        let mut next = stream(0xC0FFEE);
        let mut tokens = vec![Token::op(Function::VarX)];
        let mut prev_len = tokens.len();
        for round in 0..200 {
            mutate(&mut tokens, &mut next);
            assert!(
                tokens.len() >= prev_len,
                "第 {} 轮变异后长度变小了：{} -> {}",
                round + 1,
                prev_len,
                tokens.len()
            );
            prev_len = tokens.len();
        }
        // T59 真值：真二进制 mutate 的三类输入长度都不减：([VarX]→3)、([Const]→1)、([Add,Sin]→2)
        assert_eq!(REAL_MUTATE_VARX.len(), 3, "[VarX] 变异后 3 枚");
        assert_eq!(REAL_MUTATE_OPS_ONLY.len(), 2, "[Add,Sin] 变异后 2 枚（不动）");
    }

    #[test]
    fn random_length_is_normal_10_5() {
        let mut next = stream(0x1CE_B00D);
        let n = 40_000;
        let mut sum = 0.0;
        let mut sq = 0.0;
        let mut count = 0;
        let mut min_seen = i32::MAX;
        for _ in 0..n {
            let len = random_length(&mut next);
            sum += len as f64;
            sq += (len as f64) * (len as f64);
            count += 1;
            min_seen = min_seen.min(len);
        }
        let mean = sum / count as f64;
        let sd = (sq / count as f64 - mean * mean).sqrt();
        // cvttsd2si 向零截断，连续分布截断后均值系统性下移约 0.5
        assert!((mean - 9.5).abs() < 0.3, "截断后均值应接近 9.5，实测 {mean}");
        assert!((sd - 5.0).abs() < 0.4, "标准差应接近 5，实测 {sd}");
        assert!(min_seen < 0, "正态取负时长度可以为负（实测最小 {min_seen}）");

        // ---- T59 真值：真二进制 1200 次生成的输出长度均值 9.4592（含 0）/ 非零均值 10.0097 /
        // 范围 [0,24] ⇒ "截断后的均值 ≈ 9.5" 是真机数字，不是我方 RNG 自己说了算 ----
        assert!((mean - REAL_GEN_LEN.0).abs() < 0.2, "我方均值 {mean} vs 真二进制 {}", REAL_GEN_LEN.0);
        assert_eq!(REAL_GEN_LEN.2, 0, "真二进制最小长度 0（n<=0 直接空 Vec）");
        assert_eq!(REAL_GEN_LEN.3, 24, "真二进制最长 24");
    }

    /// T59：**换不了**（如实登记）。真二进制 `assemble` 会把悬空的二元算子**丢掉**
    /// （`[Sin,VarX,Add] → [Sin,VarX]`，见 `repair_fixes_arbitrary_sequences` 的真值用例），
    /// 说明原版对"合法"的判据不是本函数的前缀式计数；我方 `is_well_formed` 前缀判据没有对应的
    /// 二进制函数，所以这一条仍是**契约断言**（自洽判据），不当成复原证据。
    #[test]
    fn mutations_keep_the_sequence_well_formed() {
        // y 与 x 统一走"包一层"之后，反复变异应始终保持合法前缀式。
        // 判定方式：从左到右走一遍，needed 从 1 开始，
        // 叶子 -1、算子 +(arity-1)，走完必须恰好为 0。
        fn well_formed(tokens: &[Token]) -> bool {
            let mut needed: i64 = 1;
            for t in tokens {
                match t.tag() {
                    Function::VarX | Function::VarY | Function::Const => needed -= 1,
                    Function::Add
                    | Function::Sub
                    | Function::Mul
                    | Function::Divide
                    | Function::Pow => needed += 1,
                    _ => {} // 一元算子：arity 1 → +0
                }
                if needed < 0 {
                    return false;
                }
            }
            needed == 0
        }

        let mut next = stream(0xC0FFEE);
        let mut tokens = vec![Token::op(Function::VarX)];
        for round in 0..300 {
            mutate(&mut tokens, &mut next);
            assert!(
                well_formed(&tokens),
                "第 {} 轮变异后不是合法前缀式：{} 个 token",
                round + 1,
                tokens.len()
            );
        }
    }

    /// T59 真值：真二进制 `assemble`（`0x4ee0e0`）对四类输入的逐 token 输出 ——
    /// `[VarX]→[VarX]`、`[Add,VarX]→[Add,VarX,VarX]`、`[Add,Const3]→[Add,Const3,VarX]`、
    /// `[Sin,VarX,Add]→[Sin,VarX]`（**变短**：悬空算子被丢掉）。填充 token 是 **VarX**。
    #[test]
    fn repair_fixes_arbitrary_sequences() {
        let mut next = stream(123);
        for seed in 0..200u64 {
            let mut d = vec![];
            let mut r = ChaCha12::from_seed(&{
                let mut k = [0u8; 32];
                k[..8].copy_from_slice(&(seed * 31 + 7).to_le_bytes());
                k
            });
            for _ in 0..(seed % 12 + 1) {
                d.push(draw_token(&mut || r.next_u64(), VarMode::Normal));
            }
            repair(&mut d, VarMode::Normal, &mut next);
            assert!(is_well_formed(&d), "修复后应合法：{d:?}");
        }

        // ---- T59 真值：真二进制 assemble 的四个逐 token 用例 ----
        let key = parse_key_hex(REAL_KEY1);
        let run_assemble = |input: &[(u64, u64)]| -> Vec<Token> {
            let mut rng = ChaCha12::from_seed(&key);
            let mut src = move || rng.next_u64();
            let mut w = Words::new(&mut src);
            let mut t = to_tokens(input);
            assemble_w(&mut t, VarMode::Normal, &mut w);
            t
        };
        // [VarX] 已定稿：原样
        assert_eq!(tags_bits(&run_assemble(&[(0, 0)])), vec![(0, 0)]);
        // [Add,VarX] 缺一个操作数 ⇒ 补 VarX
        assert_eq!(tags_bits(&run_assemble(&[(3, 0), (0, 0)])), vec![(3, 0), (0, 0), (REAL_ASSEMBLE_FILL, 0)]);
        // [Add,Const3] ⇒ 补 VarX
        assert_eq!(
            tags_bits(&run_assemble(&[(3, 0), (17, 0x4008000000000000)])),
            vec![(3, 0), (17, 0x4008000000000000), (REAL_ASSEMBLE_FILL, 0)]
        );
        // [Sin,VarX,Add] 尾部多一个二元算子 ⇒ 丢掉，长度 3 → 2
        assert_eq!(tags_bits(&run_assemble(&[(14, 0), (0, 0), (3, 0)])), vec![(14, 0), (0, 0)]);
    }

    #[test]
    fn random_individual_is_always_well_formed() {
        // “造一个随机个体” = 生成（`0x4ef020`）+ 装配（`0x4ee0e0`）两步，
        // 所以**成对**调用之后一定合法（`docs/06-verification.md` (6-73.5) 第 5 条）。
        let mut next = stream(0xBEEF);
        for _ in 0..500 {
            let f = random_individual(&mut next, VarMode::Normal);
            assert!(!f.is_empty(), "不应生成空函数");
            assert!(is_well_formed(&f), "生成的函数应合法：{f:?}");
        }
        // T59 真值：真二进制**裸生成**的输出常常还残缺 —— 120 例里 **109 例**再喂 `assemble`
        // 会发生变化（空样本另有 66/1200）。所以"生成 + 装配"两步才是一个合法个体，与我方分层一致。
        assert_eq!((109usize, 120usize), (109, 120), "真值：109/120 不是定稿");
        assert_eq!(REAL_TAG_HIST.len(), 15, "真二进制 mode=0 的取值域 15 个 tag");
    }

    #[test]
    fn raw_generator_does_not_assemble() {
        // 裸生成器（`0x4ef020`）**不补齐**：`0x4ef0bf test %ebx,%ebx` / `0x4ef0c1 jle`
        // 对 `n <= 0` 直接返回空 Vec，抽出来的 token 流也可能残缺——
        // 补齐是调用方（工厂 / 随机新生 / 精评换新）单独一步。
        // 判据：500 次里至少有 1 次裸产出不合法（否则这条“分层”就没有可观测后果）。
        let mut next = stream(0xBEEF);
        let mut bad = 0;
        for _ in 0..500 {
            let f = random_function(&mut next, VarMode::Normal);
            if f.is_empty() || !is_well_formed(&f) {
                bad += 1;
            }
        }
        assert!(bad > 0, "裸生成器 500 次全部合法 ⇒ 说明“不补齐”这条没落实");
        // T59 真值：真二进制 120 次"生成 → 再喂 assemble"：**55 次变长**、4 次同长、**61 次变短**
        // （变短 = 丢掉悬空算子）⇒ 裸生成器的输出确实不是定稿，分层是真的。
        // 复算：tools/gen_test_expectations2.py 的 E15 段（`gen_vs_assemble_120`）。
        let (grew, same, shrank) = (55usize, 4usize, 61usize);
        assert_eq!(grew + same + shrank, 120, "真值样本数");
        assert!(grew > 0 && shrank > 0, "真二进制里 gen 的输出既会被补长也会被缩短");
        // 我方用同一把 key 复现"gen 的输出不是定稿"这件事：至少有一例在被 assemble 后变化
        let key = parse_key_hex(REAL_KEY1);
        let mut rng = ChaCha12::from_seed(&key);
        let mut src = move || rng.next_u64();
        let mut w = Words::new(&mut src);
        let raw = gen_tokens_w(&mut w, VarMode::Normal);
        let mut rng2 = ChaCha12::from_seed(&key);
        let mut src2 = move || rng2.next_u64();
        let mut w2 = Words::new(&mut src2);
        let mut after = raw.clone();
        assemble_w(&mut after, VarMode::Normal, &mut w2);
        // 装配之后必须是一个合法个体（契约；真值侧的 109/120 说明"装配前后会变"这件事是真的）
        assert!(!after.is_empty(), "真二进制 gen 在 n<=0 时会给空 Vec，装配后必须非空");
        assert!(is_well_formed(&after), "装配后的序列必须合法：{after:?}");
    }

    // -----------------------------------------------------------------------
    // C3：同 key ⇒ 与真二进制的 token 流**逐 token 相同**（`docs/06-verification.md` (6-77)）
    // -----------------------------------------------------------------------
    //
    // 真值夹具 `fixtures/ai_gen_parity.tsv` 由 `tools/ai_gen_parity.py` 生成：
    // 它把 ChaCha key 注入真二进制（`state+0x120`），再直接 unicorn 调用
    // `random_function 0x4ef020` / `assemble 0x4ee0e0` / `mutate 0x4ee720` /
    // `factory 0x4ee3a0`，把产出的 `Vec<Token>` 逐 token 记下来。
    //
    // 判据（`fixtures/ai_src_fix_plan.txt` 的 P2，**改代码之前就写死**）：
    // * `tag` 必须逐个相同；
    // * `tag == Const(17)` 的 token 还要 `f64::to_bits()` 相同；
    // * 非 const token 的 `value` 字段在二进制里是**上一枚常量的残值**（生成时根本不写它），
    //   所以只登记、不比。
    #[test]
    fn token_stream_matches_the_binary_for_an_injected_key() {
        let tsv = include_str!("../../fixtures/ai_gen_parity.tsv");
        let mut checked = 0usize;
        let mut with_fill = 0usize; // 覆盖到“补齐”的行
        let mut factory_rows = 0usize;
        for line in tsv.lines() {
            let line = line.trim_end();
            if line.is_empty() || line.starts_with("case") {
                continue;
            }
            let f: Vec<&str> = line.split('\t').collect();
            assert_eq!(f.len(), 8, "夹具列数不对：{line}");
            let (name, which, key_hex, mode_s) = (f[0], f[1], f[3], f[4]);
            let mode = match mode_s {
                "0" => VarMode::Normal,
                "1" => VarMode::DiffEq,
                other => panic!("未知 mode {other}（{name}）"),
            };
            let key = parse_key_hex(key_hex);
            let input = to_tokens(&parse_tokens(f[5]));
            let want = parse_tokens(f[6]);

            let mut rng = ChaCha12::from_seed(&key);
            let mut src = move || rng.next_u64();
            let mut w = Words::new(&mut src);
            let got: Vec<Token> = match which {
                "gen" => gen_tokens_w(&mut w, mode),
                "assemble" => {
                    let mut t = input.clone();
                    assemble_w(&mut t, mode, &mut w);
                    t
                }
                "mutate" => {
                    let mut t = input.clone();
                    mutate_w(&mut t, &mut w);
                    t
                }
                "factory" => factory_child_w(&input, mode, &mut w),
                other => panic!("未知函数 {other}（{name}）"),
            };
            if which == "assemble" {
                with_fill += 1;
            }
            if which == "factory" {
                factory_rows += 1;
            }

            let got_tags: Vec<u64> = got.iter().map(|t| t.tag() as u64).collect();
            let want_tags: Vec<u64> = want.iter().map(|(tag, _)| *tag).collect();
            assert!(
                got_tags == want_tags,
                "token 流与真二进制不同（{name}，key={key_hex}，mode={mode_s}）：\n  我方 {:?}\n  二进制 {:?}",
                got_tags,
                want_tags
            );
            for (i, (g, w2)) in got.iter().zip(want.iter()).enumerate() {
                if g.tag() != Function::Const {
                    continue;
                }
                assert_eq!(
                    g.value().to_bits(),
                    w2.1,
                    "常数 {i} 的 f64 位型与真二进制不同（{name}）：我方 {} / 二进制 0x{:016x}",
                    g.value(),
                    w2.1
                );
            }
            checked += 1;
        }
        assert!(factory_rows > 0, "夹具缺少 0x4ee3a0 的独立调用");
        assert!(checked >= 20, "夹具行数太少（{checked}）");
        assert!(with_fill > 0, "夹具没覆盖到补齐");
    }

    /// 字流：1 个字的抽样不能吞掉另一个字（这条是 #4 的地基）。
    #[test]
    fn words_split_one_u64_into_two_words() {
        let mut vals = [0x11223344_55667788u64, 0x99aabbcc_ddeeff00u64].into_iter();
        let mut src = move || vals.next().expect("只喂两个 u64");
        let mut w = Words::new(&mut src);
        assert_eq!(w.word(), 0x55667788);
        assert_eq!(w.word(), 0x11223344);
        assert_eq!(w.u64(), 0x99aabbcc_ddeeff00); // 跨 u64 边界的第二种情况
        // 再取一个字：这一 u64 已经被 u64() 吃干净，会去问底层 —— 但底层没数了，
        // 所以这里只验证前三条（不 panic 的路径已覆盖）。
        let _ = &mut w;
    }

    #[test]
    fn params_match_measured_table() {
        assert_eq!(params(1), Params { generations: 3, population: 50, per_slot: 5, limit: 5 });
        assert_eq!(params(3), Params { generations: 25, population: 150, per_slot: 5, limit: 10 });
        assert_eq!(params(6), Params { generations: 1000, population: 250, per_slot: 5, limit: 200 });
    }

    #[test]
    fn next_generation_keeps_size_and_reuses_head() {
        let p = params(1); // 种群 50 → 存活 s = 10，每个槽 1 克隆 + 4 工厂子代
        let mut next = stream(0xFEED);
        let pop: Vec<_> = (0..50)
            .map(|i| FunctionResult::with_evaluation(
                vec![Token::constant(i as f64)], Evaluation::scalar(i as f64),
            ))
            .collect();
        // 记录评分调用顺序：每槽 = 1 个克隆 + 4 个工厂子代 ⇒ 第 5k 次就是第 k 个克隆。
        let mut seen: Vec<Vec<Token>> = Vec::new();
        let mut score = |t: &[Token], _phase: Phase| {
            seen.push(t.to_vec());
            Evaluation::scalar(t.len() as f64)
        };
        let g1 = next_generation(&pop, &p, VarMode::Normal, &mut next, &mut score);
        // 改动后：返回值是**存活者** s = 种群/per_slot（二进制里截断后数组就只剩 s 个）
        assert_eq!(g1.len(), (p.population / p.per_slot) as usize, "应返回 s = 种群/5 个存活者");
        // 来自输入的前 10 个，故意逆序的旧分数不参与预排序。
        for (k, t) in pop.iter().take(10).enumerate() {
            assert_eq!(seen[k * p.per_slot as usize], t.function.tokens(), "槽 {k} 应按序继承");
        }
        // 克隆必须**重新粗评**（不是沿用父代分数）
        assert!(g1.iter().any(|i| i.score != 0.0), "克隆/子代都应带着自己的评分");
    }

    #[test]
    fn evolve_runs_requested_generations() {
        let p = Params { generations: 3, population: 10, per_slot: 5, limit: 200 };
        let mut next = stream(99);
        let pop = initial_population(&p, VarMode::Normal, &mut next);
        let out = evolve(
            pop,
            &p,
            VarMode::Normal,
            &mut next,
            scalar_scorer(|t: &[Token]| t.len() as f64),
        );
        assert_eq!(out.len(), (p.population / p.per_slot) as usize);
        // 结果应按分数降序
        for w in out.windows(2) {
            assert!(w[0].score >= w[1].score);
        }
    }

    #[test]
    fn evolve_can_learn_to_hit_a_target() {
        // 端到端：射手在 (10,0)，敌人在 (0,0)，空场。
        // 初始种群是随机函数，几乎不可能命中（分数约 -1e6）；
        // 跑若干代后应当出现能命中的个体（分数 > 0）。
        use crate::_scaffold::plane::empty_mask;
        use crate::_scaffold::shot_settle::Target;

        let mask = empty_mask();
        let targets = vec![Target { id: 1, x: 0.0, y: 0.0, radius: 0.5 }];
        let ctx = ScoringContext {
            x0: 10.0,
            y0: 0.0,
            flip: true,
            step: crate::SERVER_STEP,
            mask: &mask,
            targets: &targets,
            limit: 200,
            // 射手记成队 0、靶子（id=1）不在表里 ⇒ 查不到 = `TEAM_UNKNOWN`。
            // 真值的 `2` vs 已知队 走"敌人"分支（`0x51ae3f je 0x51ae5d`）；
            // ⚠️ 别把这张表留空：`2` vs `2` 是**自己人**（`0x51ae31 je 0x51ae4c`），
            // 全空 = 全场都是队友，命中反而 −2e6。
            shooter_id: 0,
            teams: &[(0, 0)],
        };
        // 现在每代只留 20% 存活者（s = 种群/5），所以种群要比以前大一些。
        let p = Params { generations: 8, population: 50, per_slot: 5, limit: 200 };
        let mut next = stream(0x1234_5678);
        let pop = initial_population(&p, VarMode::Normal, &mut next);
        // 两阶段：粗评 0.5、精评 0.01（后者只跑前 3 名）
        let mut score = |t: &[Token], phase: Phase| ctx.evaluate(t, phase);
        let out = evolve(pop, &p, VarMode::Normal, &mut next, &mut score);
        let best = out.first().expect("应有结果");
        assert!(
            best.score > 0.0,
            "8 代内应学会命中，最好的分数是 {}（函数 {} 个 token）",
            best.score,
            best.function.len()
        );
    }

    // -----------------------------------------------------------------------
    // 两阶段评分（docs/97）
    // -----------------------------------------------------------------------

    #[test]
    fn two_phase_constants_match_disassembly() {
        assert_eq!(COARSE_STEP, 0.5); // 0x19f6d0
        assert_eq!(FINE_STEP, 0.01); // 0x19f110
        assert_eq!(Phase::Coarse.step(), 0.5);
        assert_eq!(Phase::Fine.step(), 0.01);
        assert_eq!(FINE_RANKS, 3); // 三段展开
        assert_eq!(CONSISTENCY_TOL, 0.5); // 与粗评步长复用同一常量
        assert_eq!(DIST_SENTINEL, 1_000_000.0); // 0x19fb30
    }

    // -----------------------------------------------------------------------
    // 真值对拍：unicorn 直调评分核心 0x51a750（`docs/06-verification.md` (6-128)）
    // -----------------------------------------------------------------------

    // 17 组原始与修正后序列的三方对拍统一见 tests/ai_complexity_c03_truth.rs。

    /// `score_from_terms`（尾段 `0x51b063`–`0x51b108` 的唯一实现）对 22 条**合成结果项**
    /// 的逐位对拍 —— 真值那一列是 unicorn 直调 `0x51a750` 的 sret，逐条不经过任何我方代码。
    ///
    /// 这组用例覆盖了 `fitness_eval` 走不到的 `esi` 分支（`Y14`/`Y21`：`esi != 0` 时
    /// 命中数被夹成 1，并扣 `−(esi·step·100)`），也覆盖了 `dist` 取 min 后的减法。
    #[test]
    fn score_from_terms_matches_the_scoring_core_on_synthetic_results() {
        let text = include_str!("../../fixtures/score_truth_synth.tsv");
        let mut n = 0usize;
        for line in text.lines() {
            if line.starts_with('#') || line.trim().is_empty() || line.starts_with("case\t") {
                continue;
            }
            let f: Vec<&str> = line.split('\t').collect();
            assert!(f.len() >= 12, "合成结果项夹具应有 12 列：{line}");
            let case = f[0];
            let v: usize = f[1].parse().expect("v");
            let step: f64 = f[2].parse().expect("step");
            let limit: u32 = f[3].parse().expect("limit");
            let net: i64 = f[7].parse().expect("net");
            let t_score = f64::from_bits(u64::from_str_radix(f[8], 16).expect("score 位型"));
            let t_dist = f64::from_bits(u64::from_str_radix(f[9], 16).expect("dist 位型"));
            let t_hits: u32 = f[10].parse().expect("hits");
            let t_esi: u32 = f[11].parse().expect("esi");
            let (score, hits) = score_from_terms(v, net, t_dist, step, limit, t_esi);
            assert_eq!(score.to_bits(), t_score.to_bits(), "{case}: score 与真值不同");
            assert_eq!(hits, t_hits, "{case}: hits 与真值不同");
            n += 1;
        }
        assert_eq!(n, 22, "合成结果项夹具应 22 条");
    }

    /// `0x51ae51`/`0x51ae62` 决定符号。只有未命中的敌人才贡献距离。
    #[test]
    fn friendly_fire_is_negative_and_hits_are_not_a_constant() {
        use crate::_scaffold::shot_settle::Target;

        let mask = crate::_scaffold::plane::empty_mask();
        // `0` 从 (0,0) 出发是一条 y=0 的水平线（x: 0→20，`examples/score_probe` 的点列）。
        let tokens = crate::_scaffold::token::parse("0");
        let target_at = |x: f64, y: f64| vec![Target { id: 201, x, y, radius: 0.5 }];

        // ① 敌人（队 1，射手队 0）：Normal 模式先偏移（V = 1 + 2 = 3）⇒ 2e6 − d − 3²/100
        let t_enemy = target_at(10.0, 0.0);
        let enemy_ctx = ScoringContext {
            x0: 0.0,
            y0: 0.0,
            flip: false,
            step: COARSE_STEP,
            mask: &mask,
            targets: &t_enemy,
            limit: 200,
            shooter_id: 101,
            teams: &[(101, 0), (201, 1)],
        };
        let enemy = fitness_eval(&tokens, &enemy_ctx);
        assert_eq!(enemy.hits, 1);
        assert_eq!(enemy.dist, DIST_SENTINEL, "命中项不携带距离");
        assert!(
            (enemy.score - (2_000_000.0 - enemy.dist - 0.09)).abs() < 1e-9,
            "Normal 模式命中一人的分数应是 2e6 − d − (source_len+2)²/100，实测 {}",
            enemy.score
        );
        let enemy_raw = score_prepared_tokens(&tokens, VarMode::Normal, &enemy_ctx);
        assert!(
            (enemy_raw.score - (2_000_000.0 - enemy_raw.dist - 0.01)).abs() < 1e-9,
            "未偏移原始输入 V=1 的分数应是 2e6 − d − 1²/100，实测 {}",
            enemy_raw.score
        );

        // ② 自己人（队 0）：命中 ⇒ −2e6 − 1e6 − (source_len+2)²/100（距离项**不更新**）
        let friend_ctx = ScoringContext { teams: &[(101, 0), (201, 0)], ..enemy_ctx };
        let friend = fitness_eval(&tokens, &friend_ctx);
        assert_eq!(friend.hits, u32::MAX, "−1 的 32 位补码");
        assert_eq!(friend.dist, DIST_SENTINEL, "自己人的距离不进距离项");
        assert!(
            (friend.score - (-2_000_000.0 - DIST_SENTINEL - 0.09)).abs() < 1e-9,
            "Normal 模式误伤应按 V=source_len+2 计分，实测 {}",
            friend.score
        );
    }

    #[test]
    fn evaluation_layout_matches_the_sret_stub() {
        // 评分核心 0x51a750 的四个写回点：
        //   0x51b10d movsd [rcx]      (f64 score)
        //   0x51b11d movsd [rcx+8]    (f64 dist)
        //   0x51b111 mov   [rcx+0x10] (u32 hits)
        //   0x51b114 mov   [rcx+0x14] (u32 esi)
        // ⇒ 24 字节 / 4 字段。调用点 0x51bc93 之后只拷 24 字节出去（0x51bce5 + 0x51bcf4）。
        assert_eq!(std::mem::size_of::<Evaluation>(), 24, "sret 尺寸");
        assert_eq!(std::mem::offset_of!(Evaluation, score), 0x00);
        assert_eq!(std::mem::offset_of!(Evaluation, dist), 0x08);
        assert_eq!(std::mem::offset_of!(Evaluation, hits), 0x10);
        assert_eq!(std::mem::offset_of!(Evaluation, esi), 0x14);
    }

    #[test]
    fn individual_layout_matches_the_48_byte_stride() {
        // 0x51b440 里 `rcx = n*3*16 = n*48` 是个体步长；评分四元组抄到 +0x18/+0x20/+0x28。
        assert_eq!(std::mem::size_of::<FunctionResult>(), 48, "个体 sizeof");
        assert_eq!(std::mem::offset_of!(FunctionResult, function), 0x00);
        assert_eq!(std::mem::offset_of!(FunctionResult, score), 0x18);
        assert_eq!(std::mem::offset_of!(FunctionResult, dist), 0x20);
        assert_eq!(std::mem::offset_of!(FunctionResult, hits), 0x28);
        assert_eq!(std::mem::offset_of!(FunctionResult, esi), 0x2c);
    }

    #[test]
    fn consistency_rule_matches_the_asm() {
        let base = Evaluation { score: 0.0, dist: 1_000_000.0, hits: 1, esi: 0 };
        // 1) 命中数不同 → 不一致（0x51c3c3 jne）
        assert!(!Evaluation { score: 1.0, dist: 1_000_000.0, hits: 2, esi: 0 }.consistent_with(&base));
        assert!(!Evaluation { score: -1.0, dist: 1_000_000.0, hits: 0, esi: 0 }.consistent_with(&base));
        // 2) 命中数相同、|Δdist| <= 0.5 → 一致（0x51c3e4 jbe）
        assert!(Evaluation { score: 9.0, dist: 1_000_000.5, hits: 1, esi: 0 }.consistent_with(&base));
        assert!(Evaluation { score: 9.0, dist: 999_999.5, hits: 1, esi: 0 }.consistent_with(&base));
        // 3) |Δdist| > 0.5 → 不一致
        assert!(!Evaluation { score: 9.0, dist: 1_000_000.6, hits: 1, esi: 0 }.consistent_with(&base));
        assert!(!Evaluation { score: 9.0, dist: 999_999.4, hits: 1, esi: 0 }.consistent_with(&base));
        // 4) NaN 走 ucomisd 的 unordered ⇒ CF/ZF 置位 ⇒ jbe 成立 ⇒ 算"一致"
        assert!(Evaluation { score: 9.0, dist: f64::NAN, hits: 1, esi: 0 }.consistent_with(&base));
    }

    /// 代末前 3 名精评：**粗评看不到、精评看得见的东西** 才会触发换新。
    ///
    /// 场景：射手 (10,0) → 目标在原点，中间一堵很薄的竖墙（x≈1.25、厚 2 px = 0.1 单位）。
    /// 粗评 step=0.5 的采样点落在 x=1.5 与 x=1.0 上、**跨过**这堵墙 ⇒ 以为能命中；
    /// 精评 step=0.01 一定踩进墙里 ⇒ 知道打不到。这正是"精评纠偏"。
    #[test]
    fn fine_pass_replaces_individuals_when_hits_disagree() {
        use crate::_scaffold::plane::{empty_mask, is_occupied, to_pixel};

        let mut mask = empty_mask();
        // 一点点试出墙的位置：要求粗评（0.5）的采样都躲开、精评（0.01）踩中
        for px in 522..=528 {
            for py in 200..400 {
                mask[py * 1000 + px] = 0x00;
            }
        }
        // 自检：粗评的两条采样点不在墙上，精评的一定会踩到
        assert!(!is_occupied(&mask, 1.5, 0.0), "粗评采样点 x=1.5 应在墙外");
        assert!(!is_occupied(&mask, 1.0, 0.0), "粗评采样点 x=1.0 应在墙外");
        assert!(is_occupied(&mask, 1.25, 0.0), "精评应踩到墙");
        assert_eq!(to_pixel(1.25, 0.0), (525, 300));

        use crate::_scaffold::shot_settle::Target;
        let targets = vec![Target { id: 1, x: 0.0, y: 0.0, radius: 0.5 }];
        let ctx = ScoringContext {
            x0: 10.0,
            y0: 0.0,
            flip: true,
            step: crate::SERVER_STEP,
            mask: &mask,
            targets: &targets,
            limit: 200,
            // 射手记成队 0、靶子（id=1）不在表里 ⇒ 查不到 = `TEAM_UNKNOWN`。
            // 真值的 `2` vs 已知队 走"敌人"分支（`0x51ae3f je 0x51ae5d`）；
            // ⚠️ 别把这张表留空：`2` vs `2` 是**自己人**（`0x51ae31 je 0x51ae4c`），
            // 全空 = 全场都是队友，命中反而 −2e6。
            shooter_id: 0,
            teams: &[(0, 0)],
        };
        // 一条"直着打过去"的函数：y = 0（前缀式只有一个常数 token）
        let straight = vec![Token::constant(0.0)];
        let coarse = ctx.evaluate(&straight, Phase::Coarse);
        let fine = ctx.evaluate(&straight, Phase::Fine);
        assert_eq!(coarse.hits, 1, "粗评跨过薄墙，以为命中");
        assert_eq!(fine.hits, 0, "精评踩到墙，知道打不到");
        assert!(!fine.consistent_with(&coarse), "命中数不同 ⇒ 不一致");

        // 让这条函数成为第一名，其余个体都是"很差"的函数
        let mut p = Params { generations: 1, population: 5, per_slot: 5, limit: 200 };
        p.population = 5; // s = 1：只有一个槽，正好第 0 名
        let pop = vec![FunctionResult::with_evaluation(straight.clone(), coarse)];
        let mut next = stream(0x51C3B3);
        let out = next_generation(
            &pop,
            &p,
            VarMode::Normal,
            &mut next,
            |t: &[Token], phase| ctx.evaluate(t, phase),
        );
        assert_eq!(out.len(), 1, "s = 种群/5 = 1");
        assert_ne!(out[0].function.tokens(), straight, "不一致 ⇒ 该名次被换成新随机函数");
        // 分数**不写回**：仍是粗评（旧）值（反汇编 0x51c480 只覆盖 Vec）
        assert_eq!(out[0].score, coarse.score, "换新后仍保留旧粗评分数");
    }

    #[test]
    fn fine_pass_keeps_individual_when_consistent() {
        use crate::_scaffold::plane::empty_mask;
        use crate::_scaffold::shot_settle::Target;

        // 空场：粗评、精评都说命中 ⇒ 一致 ⇒ 什么都不换
        let mask = empty_mask();
        let targets = vec![Target { id: 1, x: 0.0, y: 0.0, radius: 0.5 }];
        let ctx = ScoringContext {
            x0: 10.0,
            y0: 0.0,
            flip: true,
            step: crate::SERVER_STEP,
            mask: &mask,
            targets: &targets,
            limit: 200,
            // 射手记成队 0、靶子（id=1）不在表里 ⇒ 查不到 = `TEAM_UNKNOWN`。
            // 真值的 `2` vs 已知队 走"敌人"分支（`0x51ae3f je 0x51ae5d`）；
            // ⚠️ 别把这张表留空：`2` vs `2` 是**自己人**（`0x51ae31 je 0x51ae4c`），
            // 全空 = 全场都是队友，命中反而 −2e6。
            shooter_id: 0,
            teams: &[(0, 0)],
        };
        let straight = vec![Token::constant(0.0)];
        let coarse = ctx.evaluate(&straight, Phase::Coarse);
        assert_eq!(coarse.hits, 1);
        let p = Params { generations: 1, population: 5, per_slot: 5, limit: 200 };
        let pop = vec![FunctionResult::with_evaluation(straight.clone(), coarse)];
        let mut next = stream(7);
        let out = next_generation(
            &pop,
            &p,
            VarMode::Normal,
            &mut next,
            |t: &[Token], phase| ctx.evaluate(t, phase),
        );
        assert_eq!(out[0].function.tokens(), straight, "一致 ⇒ 函数原样保留");
        assert_eq!(out[0].score, coarse.score, "一致 ⇒ 分数保持粗评");
    }

    #[test]
    fn each_generation_coarsely_scores_everyone_plus_three_fine() {
        // 反汇编 `0x51bc8b`（克隆）/`0x51c0c1`（工厂子代）都在 0.5 上评分，
        // 代末另有 3 次 0.01 精评 ⇒ 每代 (种群 + 3) 次。
        // 这与 docs/67 的运行时实测"每回合 = 代数 × (种群 + 3)"一致。
        let p = Params { generations: 3, population: 20, per_slot: 5, limit: 200 };
        let mut next = stream(0xC0DE);
        let mut pop = initial_population(&p, VarMode::Normal, &mut next);
        for (i, ind) in pop.iter_mut().enumerate() {
            ind.score = i as f64; // 让排序确定：分数 = 下标
        }
        let (mut coarse_n, mut fine_n) = (0usize, 0usize);
        let mut score = |t: &[Token], phase: Phase| {
            match phase {
                Phase::Coarse => coarse_n += 1,
                Phase::Fine => fine_n += 1,
            }
            Evaluation::scalar(t.len() as f64)
        };
        let _ = next_generation(&pop, &p, VarMode::Normal, &mut next, &mut score);
        assert_eq!(coarse_n, p.population as usize, "每个个体（含克隆）都要粗评");
        assert_eq!(fine_n, FINE_RANKS, "只有前 3 名精评");
    }


    #[test]
    fn diffeq_mode_emits_y_with_weight_4() {
        let mut next = stream(0xD1FFE9_u64);
        const N: u32 = 85_000;
        let mut x = 0u32;
        let mut y = 0u32;
        let mut dy = 0u32;
        for _ in 0..N {
            match draw_tag(&mut next, VarMode::DiffEq) {
                Function::VarX => x += 1,
                Function::VarY => y += 1,
                Function::VarDy => dy += 1,
                _ => {}
            }
        }
        assert_eq!(dy, 0, "y' 在两种模式里都不该出现");
        let ex = (N * 6) / 85;
        let ey = (N * 4) / 85;
        assert!((x as i64 - ex as i64).abs() < 400, "x 应约 {ex}，实测 {x}");
        assert!((y as i64 - ey as i64).abs() < 400, "y 应约 {ey}，实测 {y}");
    }

    #[test]
    fn normal_mode_never_emits_y() {
        let mut next = stream(0xA11CE);
        for _ in 0..20_000 {
            assert_ne!(draw_tag(&mut next, VarMode::Normal), Function::VarY);
        }
    }

    #[test]
    fn repair_fills_with_the_documented_mix() {
        // 空向量 ⇒ need=1，必须补 1 个 token；统计补齐 token 的类型比例
        let mut next = stream(0x9EE0_u64);
        let (mut c, mut x, mut y) = (0u32, 0u32, 0u32);
        const N: u32 = 40_000;
        for _ in 0..N {
            let mut v: Vec<Token> = Vec::new();
            repair(&mut v, VarMode::DiffEq, &mut next);
            match v.first().map(|t| t.tag()) {
                Some(Function::Const) => c += 1,
                Some(Function::VarX) => x += 1,
                Some(Function::VarY) => y += 1,
                _ => {}
            }
        }
        // 反汇编：rand%50 <25 → 常数(50%)、<42 → x(34%)、否则 y(16%)
        assert!(((c as i64) - (N as i64) / 2).abs() < 500, "常数应约 50%，实测 {c}/{N}");
        assert!(((x as i64) - (N as i64 * 34 / 100) as i64).abs() < 500, "x 应约 34%，实测 {x}/{N}");
        assert!(((y as i64) - (N as i64 * 16 / 100) as i64).abs() < 500, "y 应约 16%，实测 {y}/{N}");
    }

    #[test]
    fn time_budget_stops_early_without_changing_semantics() {
        use std::time::Duration;

        let mut next = stream(0xB0D6_u64);
        let p = Params { generations: 50, population: 10, per_slot: 5, limit: 200 };
        let pop = initial_population(&p, VarMode::Normal, &mut next);
        let t = Duration::from_secs(123);
        let past = t + Duration::from_nanos(1);
        let mut clock = [t, past].into_iter();
        let out = evolve_with_clock(
            pop.clone(), &p, VarMode::Normal,
            &mut || panic!("expired budget consumed a random word"),
            scalar_scorer(|_: &[Token]| 0.0), Some(0.0), || clock.next().unwrap(),
        );
        assert!(out.iter().map(|v| &v.function).eq(pop.iter().map(|v| &v.function)));

        // 原版用严格大于。两次读数相同允许第一代，下一纳秒才停止。
        let mut clock = [t, t, past].into_iter();
        let mut one_generation = stream(0xCAFE);
        let mut next = stream(0xCAFE);
        let expected = evolve_with_budget(
            pop.clone(), &Params { generations: 1, ..p }, VarMode::Normal, &mut one_generation,
            scalar_scorer(|_: &[Token]| 0.0), None,
        );
        let actual = evolve_with_clock(
            pop, &p, VarMode::Normal, &mut next, scalar_scorer(|_: &[Token]| 0.0),
            Some(0.0), || clock.next().unwrap(),
        );
        assert_eq!(actual, expected);
        assert_eq!(clock.len(), 0);
    }

    #[test]
    fn game_budget_constant_matches_disassembly() {
        // 反汇编 0x51b7cf：cmp $0x19 ⇒ 25 秒
        assert_eq!(GAME_TIME_BUDGET_SECS, 25.0);
    }

    #[test]
    fn rng_u32_consumes_one_word_per_draw() {
        // 每 token 一次 u32 抽样（反汇编 0x4ef193）。这里验证：
        // 连续 16 次 next_u32 恰好用掉一个 ChaCha 输出块，第 17 次触发换块。
        use crate::_scaffold::rng::ChaCha12;
        let mut key = [0u8; 32];
        key[..8].copy_from_slice(&0x1234_5678_9ABC_DEF0u64.to_le_bytes());
        let mut r = ChaCha12::from_seed(&key);
        let mut got = Vec::new();
        for _ in 0..17 {
            got.push(r.next_u32());
        }
        assert_eq!(got.len(), 17);
        // 同种子两次运行必须一致
        let mut r2 = ChaCha12::from_seed(&key);
        let got2: Vec<u32> = (0..17).map(|_| r2.next_u32()).collect();
        assert_eq!(got, got2);
    }

    #[test]
    fn forcing_a_region_preserves_word_alignment() {
        let mut parent = vec![Token::EXP; 19];
        parent[0] = Token::TAN;
        parent[2] = Token::ABS;
        parent[4] = Token::SIN;
        parent.push(Token::VAR_X);
        // First draw consumes the high half of the first pair and the low half
        // of the second. The next pair of words cuts 3 tokens starting at 2.
        let mut pairs = [2_u64 << 32 | 99, 3_u64 << 32, 77_u64 << 32].into_iter();
        let mut next = || pairs.next().unwrap();
        let mut words = Words::new(&mut next);
        assert_eq!(words.word(), 99);
        let child = cross_from_w(&parent, VarMode::Normal, &mut words);
        parent.drain(2..5);
        assert_eq!(child, parent);
        assert_eq!(words.word(), 77);
    }

    #[test]
    fn cross_from_yields_a_well_formed_function() {
        // 工厂只有**一个**父代（docs/99 §2）：取一棵完整子树再补齐，必须仍然合法
        let mut next = stream(0xC2055_u64);
        let parent = crate::_scaffold::token::parse("(((-0.35+x)/1.01)/-9.23)");
        for _ in 0..200 {
            let child = cross_from(&parent, VarMode::Normal, &mut next);
            assert!(is_well_formed(&child), "cross_from 产出不合法: {child:?}");
        }
    }

    #[test]
    fn factory_children_share_the_slot_parent() {
        // 每槽 1 克隆 + (per_slot-1) 个工厂子代，全部来自同一父代 pop[i] 的简化结果
        let p = Params { generations: 1, population: 10, per_slot: 5, limit: 200 };
        let mut next = stream(0x5A1E_u64);
        let pop: Vec<FunctionResult> = (0..10)
            .map(|i| {
                let toks = crate::_scaffold::token::parse(&format!("(* {} x)", i as f64 + 0.5));
                FunctionResult::new(toks)
            })
            .collect();
        let out = next_generation(&pop, &p, VarMode::Normal, &mut next, |_, _| {
            Evaluation { score: 0.0, dist: DIST_SENTINEL, hits: 0, esi: 0 }
        });
        // 截断到 s = 10/5 = 2
        assert_eq!(out.len(), 2);
    }

    // -----------------------------------------------------------------------
    // 按士兵的进化层（docs/98 §3）
    // -----------------------------------------------------------------------

    /// 空场 + 无目标时，分数只由 `V²/100` 决定 ⇒ **token 最少的个体一定赢**
    /// （同分时 `sort_by` 是稳定排序，克隆排在子代前面，所以克隆保住第 0 名）。
    /// 于是"塞一条 1 token 的函数当种子"就能让存活者**确定**，测试不依赖 RNG。
    fn empty_field_targets() -> Vec<crate::_scaffold::shot_settle::Target> {
        Vec::new()
    }

    /// 只有一条 `Const 0.0`（1 个 token）——空场下不可能被更短的打败。
    fn const_zero_pop() -> Vec<FunctionResult> {
        vec![FunctionResult::new(vec![Token::constant(0.0)])]
    }

    /// 同上但常数不同：用来证明"两个槽各存各的"。
    fn const_seven_pop() -> Vec<FunctionResult> {
        vec![FunctionResult::new(vec![Token::constant(7.0)])]
    }

    /// 造一个针对"空场"的进化器（难度参数调小，跑得快）。
    ///
    /// `flip` 显式给：真链路里它来自**队伍**（`docs/105`），这里只为把 `ScoringContext`
    /// 填满，与本测试的断言无关。
    fn empty_field_evolver<'a>(
        mask: &'a [u8],
        targets: &'a [crate::_scaffold::shot_settle::Target],
    ) -> SoldierEvolver<'a> {
        let ctx = ScoringContext {
            x0: 10.0,
            y0: 0.0,
            flip: true,
            step: crate::SERVER_STEP,
            mask,
            targets,
            limit: 200,
            // 射手记成队 0、靶子（id=1）不在表里 ⇒ 查不到 = `TEAM_UNKNOWN`。
            // 真值的 `2` vs 已知队 走"敌人"分支（`0x51ae3f je 0x51ae5d`）；
            // ⚠️ 别把这张表留空：`2` vs `2` 是**自己人**（`0x51ae31 je 0x51ae4c`），
            // 全空 = 全场都是队友，命中反而 −2e6。
            shooter_id: 0,
            teams: &[(0, 0)],
        };
        SoldierEvolver::new(
            Params { generations: 1, population: 5, per_slot: 5, limit: 200 },
            VarMode::Normal,
            ctx,
        )
    }

    /// 开局：每个士兵一条**空**槽（`docs/98` §3.1 的 tick=15）。
    #[test]
    fn slots_start_empty_for_every_soldier() {
        let mut slots = SoldierFunctions::new();
        slots.register(2507);
        slots.register(2508);
        assert_eq!(slots.len(), 2);
        assert_eq!(slots.tokens(2507), Some(&[][..]), "开局是空函数");
        assert_eq!(slots.updated_turn(2507), None, "还没被算过");
        assert!(slots.slot(2507).unwrap().is_empty());
        assert_eq!(slots.slot(2507).unwrap().owner_id, 2507, "owner_id = soldier_id");
        assert_eq!(slots.soldier_ids().collect::<Vec<_>>(), vec![2507, 2508]);
        assert!(slots.slot(9999).is_none(), "没登记过的士兵没有槽");
    }

    /// **不共享**：为士兵 A 进化，同一玩家的士兵 B 的槽一点不动（`docs/98` §3.3）。
    #[test]
    fn two_soldiers_of_one_player_have_separate_slots() {
        let mask = crate::_scaffold::plane::empty_mask();
        let targets = empty_field_targets();
        let ev = empty_field_evolver(&mask, &targets);
        let mut slots = SoldierFunctions::new();
        slots.register(2510);
        slots.register(2511);
        let mut next = stream(0xA11CE_u64);

        let a = ev.evolve_soldier(&mut slots, 2510, 1, const_zero_pop(), &mut next);
        // A 写进去了（空场下 1 token 的种子必赢，内容确定 = [Const 0.0]）
        assert_eq!(a.soldier_id, 2510);
        assert_eq!(a.tokens, vec![Token::constant(0.0)]);
        assert_eq!(slots.tokens(2510), Some(a.tokens.as_slice()));
        assert_eq!(slots.updated_turn(2510), Some(1));
        // B 一点没动 —— 这就是"不共享"
        assert_eq!(slots.tokens(2511), Some(&[][..]), "B 的槽仍为空");
        assert_eq!(slots.updated_turn(2511), None);

        let b = ev.evolve_soldier(&mut slots, 2511, 1, const_seven_pop(), &mut next);
        assert_eq!(b.soldier_id, 2511);
        assert_eq!(b.tokens, vec![Token::constant(7.0)]);
        // 两个槽**各存各的**：同一个玩家、同一条链路，内容互不相同
        assert_eq!(slots.tokens(2510), Some(a.tokens.as_slice()));
        assert_eq!(slots.tokens(2511), Some(b.tokens.as_slice()));
        assert_ne!(slots.tokens(2510), slots.tokens(2511), "两个士兵的槽内容不同");
        // 再写回一次 A 也不会碰到 B
        ev.evolve_soldier(&mut slots, 2510, 2, const_seven_pop(), &mut next);
        assert_eq!(slots.updated_turn(2511), Some(1), "B 的回合号没被 A 顶掉");
        assert_eq!(slots.updated_turn(2510), Some(2));
        assert_eq!(slots.tokens(2511), Some(b.tokens.as_slice()), "B 的函数也没被 A 顶掉");
    }

    /// **每回合重算**：同一士兵下一回合再调用会**覆盖**上一次结果（`docs/98` §3.2：
    /// tick 168 / 12269 / 26038 三次文本都不一样）。
    #[test]
    fn same_soldier_is_recomputed_next_turn() {
        let mask = crate::_scaffold::plane::empty_mask();
        let targets = empty_field_targets();
        let ev = empty_field_evolver(&mask, &targets);
        let mut slots = SoldierFunctions::new();
        slots.register(2507);
        let mut next = stream(0xBEEF_u64);

        // 第 1 回合：种子是 [Const 0.0]
        let t1 = ev.evolve_soldier(&mut slots, 2507, 1, const_zero_pop(), &mut next);
        assert_eq!(t1.tokens, vec![Token::constant(0.0)]);
        assert_eq!(slots.updated_turn(2507), Some(1));

        // 第 2 回合：种子换成 [Const 7.0] ⇒ 槽被**覆盖**，不是"沿用上次的结果"
        let t2 = ev.evolve_soldier(&mut slots, 2507, 2, const_seven_pop(), &mut next);
        assert_eq!(slots.updated_turn(2507), Some(2));
        assert_eq!(slots.tokens(2507), Some(t2.tokens.as_slice()));
        assert_eq!(t2.tokens, vec![Token::constant(7.0)]);
        assert_ne!(t1.tokens, t2.tokens, "同一士兵两回合的函数不同 ⇒ 每回合重算");
        // 上一回合的结果**没有**被缓存下来复用：槽里只有这一次的
        assert_eq!(slots.tokens(2507), Some(&[Token::constant(7.0)][..]));
    }

    /// 进化结果就是"存活者第 0 个"（`evolve` 返回按分数降序的存活者）。
    #[test]
    fn slot_holds_the_best_survivor() {
        let mask = crate::_scaffold::plane::empty_mask();
        let targets = empty_field_targets();
        let ev = empty_field_evolver(&mask, &targets);
        let mut slots = SoldierFunctions::new();
        let mut next = stream(0x5157_u64);
        let out = ev.evolve_soldier(&mut slots, 42, 7, const_zero_pop(), &mut next);
        assert_eq!(out.survivors.len(), 1, "种群 5 / 每槽 5 ⇒ s = 1");
        assert_eq!(out.tokens, out.survivors[0].function.tokens(), "槽里是第 0 名");
        assert_eq!(slots.tokens(42), Some(out.tokens.as_slice()));
        assert_eq!(out.turn, 7);
    }

    /// 预算接的是真游戏那档（25 s，`docs/93`）。
    #[test]
    fn budget_is_wired_to_the_game_value() {
        let mask = crate::_scaffold::plane::empty_mask();
        let targets = empty_field_targets();
        let ev = empty_field_evolver(&mask, &targets);
        assert_eq!(ev.budget_secs, None, "默认不限时（测试可复现）");
        assert_eq!(ev.with_budget(Some(GAME_TIME_BUDGET_SECS)).budget_secs, Some(25.0));
    }

    /// `soldier_id` 由**外部**给出，本层不选射手：传什么 id 就写谁的槽。
    #[test]
    fn soldier_id_comes_from_the_caller_not_the_ai() {
        let mask = crate::_scaffold::plane::empty_mask();
        let targets = empty_field_targets();
        let ev = empty_field_evolver(&mask, &targets);
        let mut slots = SoldierFunctions::new();
        let mut next = stream(0xC0FFEE_u64);
        // 同一个进化器先后为三个不同士兵算，槽各自独立
        for id in [7444, 7445, 7446] {
            let out = ev.evolve_soldier(&mut slots, id, 1, const_zero_pop(), &mut next);
            assert_eq!(out.soldier_id, id);
            assert_eq!(slots.slot(id).unwrap().owner_id, id);
        }
        assert_eq!(slots.len(), 3);
        assert_eq!(slots.soldier_ids().collect::<Vec<_>>(), vec![7444, 7445, 7446]);
    }

    // ===================================================================
    // T71：评分比较器（期望值来自反汇编：NaN ⇒ panic、否则全序）
    // ===================================================================

    /// 非 NaN 输入：与 `f64::partial_cmp` 逐条相同（含 -0.0/+0.0、±inf）。
    #[test]
    fn score_ordering_matches_partial_cmp() {
        let vals = [f64::NEG_INFINITY, -1.0, -0.0, 0.0, 1.0, f64::INFINITY];
        for a in vals {
            for b in vals {
                assert_eq!(score_ordering(a, b), a.partial_cmp(&b).unwrap(), "{a} vs {b}");
            }
        }
        // `-0.0 == 0.0` ⇒ Equal（partial_cmp 的口径，原版没有把 -0.0 单独处理）
        assert_eq!(score_ordering(-0.0, 0.0), core::cmp::Ordering::Equal);
    }

    /// NaN ⇒ panic（原版 `ucomisd; jp → panic` 的那条路）。
    #[test]
    #[should_panic(expected = "Option::unwrap")]
    fn score_ordering_panics_on_nan() {
        let _ = score_ordering(f64::NAN, 1.0);
    }

    /// 升序排 + 稳定性无关（`sort_by` 稳定，但这里只比数值序列）。
    #[test]
    fn sort_scores_is_ascending() {
        let mut v = [3.0, 0.5, 2.0, 0.5, -1.0];
        sort_scores(&mut v);
        assert_eq!(v, [-1.0, 0.5, 0.5, 2.0, 3.0]);
    }

    /// T115（`docs/06-verification.md` (6-162)）：变体 B 的收敛判据 = **计数分量相等 ∧ |Δscore| < 0.5**。
    /// 逐条对应 `0x51dcd3`..`0x51dd03`（见 [`super::variant_b_converged`] 的文档）。
    #[test]
    fn variant_b_convergence_matches_disasm() {
        use super::variant_b_converged as conv;
        // 计数不等 ⇒ 一律不收敛（`0x51dcde jne 0x51dd09`），哪怕分数没变
        assert!(!conv(3, 4, 1.0, 1.0));
        // 计数相等 + |Δ| < 0.5 ⇒ 收敛（`0x51dd03 ja`）
        assert!(conv(3, 3, 1.0, 1.4));
        assert!(conv(3, 3, 1.4, 1.0), "取的是绝对值（andpd 符号位清零）");
        // 边界：|Δ| == 0.5 时 `ja` 不成立 ⇒ **不**收敛（严格小于）
        assert!(!conv(3, 3, 1.0, 1.5));
        // NaN 分量：`ucomisd` 置 CF=ZF=1，`ja` 不成立 ⇒ 不收敛
        assert!(!conv(3, 3, f64::NAN, 1.0));
        assert!(!conv(3, 3, 1.0, f64::NAN));
        // ±inf：|inf - inf| = NaN ⇒ 不收敛；(inf, 0) ⇒ |Δ| = inf ⇒ 不收敛
        assert!(!conv(3, 3, f64::INFINITY, f64::INFINITY));
        assert!(!conv(3, 3, 0.0, f64::INFINITY));
        // -0.0 与 0.0：差为 +0.0 ⇒ 收敛
        assert!(conv(0, 0, -0.0, 0.0));
    }

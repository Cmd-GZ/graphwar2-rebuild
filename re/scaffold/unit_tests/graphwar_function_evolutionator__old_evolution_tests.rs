    use super::*;
    use crate::_scaffold::token::Function;
    use crate::_scaffold::evolution_trials::{factory_child_w, is_well_formed, Params, Words};
    use crate::{_scaffold::{rng::ChaCha12, token::parse}, math_function::MathFunction};
    use std::time::Duration;

    fn config(generations: u32, population: u32) -> Params {
        Params { generations, population, per_slot: 5, limit: 10 }
    }

    #[test]
    fn initialization_distinguishes_missing_from_empty_and_simplifies_at_return() {
        let zero = Evaluation { score: 0.0, dist: 0.0, hits: 0, esi: 0 };
        for input in [Some(Vec::new()), Some(parse("2+3"))] {
            let expected = MathFunction::simplify_recursive(input.as_ref().unwrap(), &mut 0);
            let out = GraphwarFunctionEvolutionator::calculate_functions_old_with_score(
                input.map(MathFunction::from_tokens), &config(0, 40), VarMode::DiffEq, (0.0, 0.0), false,
                &mut || panic!("Some must not initialize randomly"), &mut || Duration::ZERO,
                |_, _| panic!("zero generations must not score"),
            );
            assert_eq!(out, [FunctionResult::with_evaluation(expected, zero)]);
        }
        let mut rng = ChaCha12::from_seed(&[7; 32]);
        let mut draws = 0;
        let out = GraphwarFunctionEvolutionator::calculate_functions_old_with_score(
            None, &config(0, 40), VarMode::Normal, (0.0, 0.0), false,
            &mut || { draws += 1; rng.next_u64() }, &mut || Duration::ZERO,
            |_, _| panic!("zero generations must not score"),
        );
        assert_eq!(out.len(), 1);
        assert!(draws > 0 && is_well_formed(out[0].function.tokens()));
        assert_eq!(out[0].evaluation(), zero);
    }

    #[test]
    fn normal_strips_old_offset_then_uses_unrounded_mirrored_correction() {
        let mut phases = Vec::new();
        let out = GraphwarFunctionEvolutionator::calculate_functions_old_with_score(
            Some(MathFunction::from_text("x+7")), &config(1, 1), VarMode::Normal, (2.0, 3.1256789), true,
            &mut || panic!("one incumbent consumes no RNG"), &mut || Duration::ZERO,
            |prepared, phase| {
                let tokens = prepared.tokens();
                phases.push(phase.step());
                assert_eq!(tokens, [Token::op(Function::Add), Token::op(Function::VarX),
                    // 两个 f64 相减的舍入值；不是十进制 5.1256789 的最近数。
                    Token::constant(5.1256789000000005)]);
                // 精评的 score 故意不同；判据只比较 hits/dist，且不写回精评四元组。
                Evaluation { score: if phase == Phase::Coarse { 10.0 } else { -999.0 },
                    dist: 4.0, hits: 2, esi: 3 }
            },
        );
        assert_eq!(phases, [0.5, 0.01]);
        assert_eq!(out[0].function.tokens(), parse("x"));
        assert_eq!(out[0].evaluation(), Evaluation { score: 10.0, dist: 4.0, hits: 2, esi: 3 });
    }

    #[test]
    fn stable_sort_and_fine_rejection_select_next_candidate() {
        let mut rng = ChaCha12::from_seed(&[11; 32]);
        let mut coarse = Vec::new();
        let mut fine_calls = 0;
        let out = GraphwarFunctionEvolutionator::calculate_functions_old_with_score(
            Some(MathFunction::from_text("x")), &config(1, 3), VarMode::DiffEq, (0.0, 0.0), false,
            &mut || rng.next_u64(), &mut || Duration::ZERO,
            |prepared, phase| {
                let tokens = prepared.tokens();
                match phase {
                    Phase::Coarse => {
                        coarse.push(tokens.to_vec());
                        Evaluation { score: if coarse.len() == 1 { -1.0 } else { 100.0 },
                            dist: 2.0, hits: 1, esi: 0 }
                    }
                    Phase::Fine => {
                        assert_eq!(tokens, coarse[fine_calls + 1]);
                        fine_calls += 1;
                        // 并列的槽 1 先被精评；0.5 边界拒绝，然后槽 2 通过。
                        Evaluation { score: -1000.0, dist: if fine_calls == 1 { 2.5 } else { 2.25 },
                            hits: 1, esi: 0 }
                    }
                }
            },
        );
        assert_eq!(fine_calls, 2);
        assert_eq!(out[0].score, 100.0);
        assert_eq!(out[0].dist, 2.0);
        let expected = MathFunction::simplify_recursive(&coarse[2], &mut 0);
        assert_eq!(out[0].function.tokens().len(), expected.len());
        for (a, b) in out[0].function.tokens().iter().zip(expected) {
            assert_eq!(a.tag(), b.tag());
            assert_eq!(a.value().to_bits(), b.value().to_bits());
        }
    }

    #[test]
    fn all_fine_failures_keep_incumbent_and_continue_next_generation() {
        let mut coarse_calls = 0;
        let mut fine_calls = 0;
        let out = GraphwarFunctionEvolutionator::calculate_functions_old_with_score(
            Some(MathFunction::from_text("x")), &config(3, 1), VarMode::DiffEq, (0.0, 0.0), false,
            &mut || panic!("no mutation slots"), &mut || Duration::ZERO,
            |_, phase| match phase {
                Phase::Coarse => { coarse_calls += 1;
                    Evaluation { score: 5.0, dist: 2.0, hits: 0, esi: 0 } }
                Phase::Fine => { fine_calls += 1;
                    Evaluation { score: 5.0, dist: 2.0, hits: 1, esi: 0 } }
            },
        );
        assert_eq!((coarse_calls, fine_calls), (3, 3));
        assert_eq!(out[0].function.tokens(), parse("x"));
        assert_eq!(out[0].evaluation(), Evaluation { score: 0.0, dist: 0.0, hits: 0, esi: 0 });
    }

    #[test]
    fn exact_25_seconds_is_allowed_one_nanosecond_more_stops_next_generation() {
        let mut clock = [Duration::from_secs(100), Duration::from_secs(125),
                         Duration::new(125, 1)].into_iter();
        let mut scores = 0;
        let out = GraphwarFunctionEvolutionator::calculate_functions_old_with_score(
            Some(MathFunction::from_text("x")), &config(3, 1), VarMode::DiffEq, (0.0, 0.0), false,
            &mut || panic!("no mutation slots"), &mut || clock.next().unwrap(),
            |_, _| { scores += 1; Evaluation::scalar(4.0) },
        );
        assert_eq!(scores, 2);
        assert_eq!(out[0].score, 4.0);
        let mut clock = [Duration::ZERO, Duration::from_secs(26)].into_iter();
        let out = GraphwarFunctionEvolutionator::calculate_functions_old_with_score(
            Some(MathFunction::from_text("2+3")), &config(3, 1), VarMode::DiffEq, (0.0, 0.0), false,
            &mut || panic!("no mutation slots"), &mut || clock.next().unwrap(),
            |_, _| panic!("budget checked before scoring"),
        );
        assert_eq!(out[0].function.tokens(), [Token::constant(5.0)]);
        assert_eq!(out[0].dist, 0.0);
    }

    #[test]
    fn all_mutation_bands_run_deterministically_and_remain_well_formed() {
        let run = || {
            let mut rng = ChaCha12::from_seed(&[27; 32]);
            let mut coarse_calls = 0;
            let mut fine_calls = 0;
            let out = GraphwarFunctionEvolutionator::calculate_functions_old_with_score(
                Some(MathFunction::from_text("x+2*3")), &config(2, 40), VarMode::DiffEq, (0.0, 0.0), false,
                &mut || rng.next_u64(), &mut || Duration::ZERO,
                |prepared, phase| {
                    let tokens = prepared.tokens();
                    assert!(is_well_formed(tokens));
                    match phase {
                        Phase::Coarse => coarse_calls += 1,
                        Phase::Fine => fine_calls += 1,
                    }
                    Evaluation { score: -(tokens.len() as f64), dist: 1.0, hits: 0, esi: 0 }
                },
            );
            (out, coarse_calls, fine_calls)
        };
        let first = run();
        assert_eq!(first, run());
        assert_eq!((first.1, first.2), (80, 2));
        assert_eq!(first.0.len(), 1);
    }

    #[test]
    fn mutation_subsegment_matches_existing_machine_code_fixture() {
        // 现有夹具由 ai_gen_parity 的 unicorn 原版调用生成；不改夹具来迁就实现。
        use Function::*;
        let tags = [VarX, VarY, VarDy, Add, Sub, UnaryMinus, Mul, Divide, Pow,
                    Sqrt, Log, Ln, Exp, Abs, Sin, Cos, Tan, Const];
        let decode = |text: &str| -> Vec<Token> {
            text.split(',').filter(|s| !s.is_empty()).map(|entry| {
                let (tag, bits) = entry.split_once(':').unwrap();
                Token::from_parts(
                    tags[tag.parse::<usize>().unwrap()],
                    f64::from_bits(u64::from_str_radix(bits, 16).unwrap()),
                )
            }).collect()
        };
        let mut checked = 0;
        for line in include_str!("../../fixtures/ai_gen_parity.tsv").lines().skip(1) {
            let fields: Vec<_> = line.split('\t').collect();
            if fields[1] != "factory" { continue; }
            let mut key = [0u8; 32];
            for (i, byte) in key.iter_mut().enumerate() {
                *byte = u8::from_str_radix(&fields[3][i * 2..i * 2 + 2], 16).unwrap();
            }
            let mut rng = ChaCha12::from_seed(&key);
            let mut next = || rng.next_u64();
            let mode = if fields[4] == "0" { VarMode::Normal } else { VarMode::DiffEq };
            let got = factory_child_w(&decode(fields[5]), mode, &mut Words::new(&mut next));
            let expected = decode(fields[6]);
            assert_eq!(got.len(), expected.len(), "{} length", fields[0]);
            for (a, b) in got.iter().zip(expected) {
                assert_eq!(a.tag(), b.tag(), "{} tag", fields[0]);
                if a.tag() == Const {
                    assert_eq!(a.value().to_bits(), b.value().to_bits(), "{} constant", fields[0]);
                }
            }
            checked += 1;
        }
        assert_eq!(checked, 40);
    }

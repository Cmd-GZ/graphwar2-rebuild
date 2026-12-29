    //! `create_random_region` / `mutate_fine_tune` / `mutate_function` 的控制流（随机源注入）。
    use super::*;
    use crate::_scaffold::token::Function::{self, *};
    use crate::_scaffold::evolution_trials::Draws;

    #[test]
    fn region_length_comes_from_normal_10_5_and_truncates() {
        let mut rng = Draws::new(&[11, 11], &[], &[2.9]);
        let randomizer = FunctionRandomizer::default();
        let toks = randomizer.create_random_region(&mut rng);
        assert_eq!(rng.requested, [(10., 5.)]);
        assert_eq!(toks, [Token::op(Function::VarX); 2]);
        for len in [0.9, -3.] {
            assert!(randomizer.create_random_region(&mut Draws::new(&[], &[], &[len])).is_empty());
        }
    }

    #[test]
    fn region_buckets_cover_all_85_values() {
        use crate::_scaffold::evolution_trials::table;
        use crate::graphwar_function_evolutionator::VarMode;
        for (diff_eq, mode) in [(false, VarMode::Normal), (true, VarMode::DiffEq)] {
            let mut r = 0;
            for &(want, n) in table(mode) {
                for _ in 0..n {
                    let mut rng = Draws::new(&[r + 85], &[], &[1., 7.5]);
                    let toks = FunctionRandomizer { diff_eq }.create_random_region(&mut rng);
                    assert_eq!(toks.len(), 1);
                    assert_eq!(toks[0].tag(), want, "r={r}");
                    if want == Function::Const {
                        assert_eq!(toks[0].value(), 7.5);
                        assert_eq!(rng.requested[1], (0., 10.2));
                    }
                    r += 1;
                }
            }
            assert_eq!(r, 85);
        }
    }

    #[test]
    fn fine_tune_without_leaves_is_identity() {
        let ops = vec![Token::op(Add), Token::op(Sin)];
        let out = FunctionRandomizer::mutate_fine_tune(ops.clone(), &mut Draws::default());
        assert_eq!(out, ops);
    }

    #[test]
    fn fine_tune_const_scales_or_replaces() {
        for (word, sample, expected, sigma) in [(0, 0.5, 3., 1.), (1 << 31, -4.25, -4.25, 10.2)] {
            let mut rng = Draws::new(&[word], &[0], &[sample]);
            let out = FunctionRandomizer::mutate_fine_tune(vec![Token::constant(2.)], &mut rng);
            assert_eq!(out, [Token::constant(expected)]);
            assert_eq!(rng.requested, [(0., sigma)]);
        }
    }

    #[test]
    fn fine_tune_picks_the_kth_leaf() {
        let t = vec![Token::op(VarX), Token::op(Add), Token::constant(1.), Token::constant(5.)];
        let out = FunctionRandomizer::mutate_fine_tune(t, &mut Draws::new(&[0], &[5], &[1.]));
        assert_eq!(out[3], Token::constant(10.));
        assert_eq!(out[2], Token::constant(1.));
    }

    #[test]
    fn fine_tune_variable_inserts_op_then_const_before_it() {
        let sign = 1 << 31;
        for (op, words) in [(Add, vec![0]), (Divide, vec![sign, 0]), (Mul, vec![sign, sign])] {
            for variable in [VarX, VarY] {
                let mut rng = Draws::new(&words, &[0], &[3.5]);
                let out = FunctionRandomizer::mutate_fine_tune(vec![Token::op(variable)], &mut rng);
                assert_eq!(out, [Token::op(op), Token::constant(3.5), Token::op(variable)]);
                assert_eq!(rng.requested, [(0., 10.2)]);
            }
        }
    }

    #[test]
    fn mutate_function_sign_bit_set_delegates_to_fine_tune() {
        let mut rng = Draws::new(&[1 << 31, 0], &[0], &[0.5]);
        let out = FunctionRandomizer::default().mutate_function(vec![Token::constant(2.)], &mut rng);
        assert_eq!(out, [Token::constant(3.)]);
    }

    #[test]
    fn mutate_function_splices_a_random_region_when_short() {
        // [+, 1, x] 在 [1,1) 插入 x 后只保留第一棵完整表达式。
        let parent = vec![Token::op(Add), Token::constant(1.), Token::op(VarX)];
        let mut rng = Draws::new(&[0, 11], &[1, 0], &[1.]);
        let out = FunctionRandomizer::default().mutate_function(parent, &mut rng);
        assert_eq!(out, [Token::op(Add), Token::op(VarX), Token::constant(1.)]);
        assert_eq!(rng.indices.len(), 0);
    }

    #[test]
    fn mutate_function_long_input_just_deletes_a_slice() {
        let mut parent = vec![Token::op(Sin); 19];
        parent.push(Token::op(VarX));
        let mut rng = Draws::new(&[0], &[2, 3], &[]);
        let out = FunctionRandomizer::default().mutate_function(parent, &mut rng);
        assert_eq!(out.len(), 17);
        assert_eq!(out.last(), Some(&Token::op(VarX)));
    }

    #[test]
    fn mutate_function_empty_input_becomes_the_region() {
        let mut rng = Draws::new(&[0, 21, 30, 30], &[], &[1.]);
        let out = FunctionRandomizer::default().mutate_function(Vec::new(), &mut rng);
        assert_eq!(out, [Token::op(Add), Token::op(VarX), Token::op(VarX)]);
    }

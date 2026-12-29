    use super::*;
    use crate::_scaffold::token::Function::{self, *};
    use crate::_scaffold::token::{const_text, to_text, try_to_text};

    fn t(tag: Function) -> Token {
        Token::op(tag)
    }

    #[test]
    fn to_string_recursive_matches_the_real_function() {
        let cases: Vec<(Vec<Token>, &str, usize)> = vec![
            (vec![t(VarX)], "x", 1),
            (vec![t(Add), t(VarX), Token::constant(3.0)], "(x+3.00)", 3),
            (vec![t(Sin), t(VarX)], "sin(x)", 2),
            (vec![t(UnaryMinus), t(VarX)], "-x", 2),
            (vec![Token::constant(3.14159)], "3.14", 1),
            (vec![t(Mul), Token::constant(2.0), t(VarX)], "(2.00*x)", 3),
            (vec![t(Add), t(VarX)], "(x+)", 2),
            (
                vec![t(Add), t(VarX), Token::constant(3.0), Token::constant(4.0)],
                "(x+3.00)",
                3,
            ),
        ];
        for (tokens, want, want_pos) in cases {
            let f = MathFunction::from_tokens(tokens.clone());
            let mut pos = 0usize;
            let out = f.to_string_recursive(&mut pos);
            assert_eq!(out, want, "token stream {tokens:?}");
            assert_eq!(pos, want_pos, "cursor must advance past subexpression ({tokens:?})");
        }
    }

    #[test]
    fn to_string_recursive_starts_at_the_given_pos() {
        let f =
            MathFunction::from_tokens(vec![t(Sin), t(VarX), t(Add), t(VarY), Token::constant(1.0)]);
        let mut pos = 2usize;
        let out = f.to_string_recursive(&mut pos);
        assert_eq!(out, "(y+1.00)");
        assert_eq!(pos, 5);
    }

    #[test]
    fn leaves_and_functions() {
        assert_eq!(to_text(&[t(VarX)]), "x");
        assert_eq!(to_text(&[t(VarY)]), "y");
        assert_eq!(to_text(&[t(VarDy)]), "y'");
        assert_eq!(to_text(&[t(Sin), t(VarX)]), "sin(x)");
        assert_eq!(to_text(&[t(Tan), t(Sin), t(VarX)]), "tan(sin(x))");
        assert_eq!(to_text(&[t(Sqrt), t(Abs), t(VarX)]), "sqrt(abs(x))");
        let toks = [t(Sqrt), t(Add), t(VarX), Token::constant(1.0)];
        assert_eq!(to_text(&toks), "sqrt((x+1.00))");
    }

    #[test]
    fn binary_ops_are_always_parenthesised() {
        let toks = [
            t(Add),
            t(Mul),
            Token::constant(2.0),
            t(VarX),
            Token::constant(1.0),
        ];
        assert_eq!(to_text(&toks), "((2.00*x)+1.00)");
        let toks = [
            t(Pow),
            t(Pow),
            t(VarX),
            Token::constant(2.0),
            Token::constant(3.0),
        ];
        assert_eq!(to_text(&toks), "((x^2.00)^3.00)");
    }

    #[test]
    fn unary_minus_has_no_parentheses() {
        assert_eq!(to_text(&[t(UnaryMinus), t(VarX)]), "-x");
        assert_eq!(to_text(&[t(UnaryMinus), t(UnaryMinus), t(VarX)]), "--x");
        let toks = [t(Mul), t(UnaryMinus), Token::constant(1.06), t(VarX)];
        assert_eq!(to_text(&toks), "(-1.06*x)");
    }

    #[test]
    fn constants_use_two_decimals() {
        assert_eq!(const_text(0.0), "0.00");
        assert_eq!(const_text(-0.0), "-0.00");
        assert_eq!(const_text(1.0), "1.00");
        assert_eq!(const_text(0.5), "0.50");
        assert_eq!(const_text(12.3456), "12.35");
        assert_eq!(const_text(f64::NAN), "NaN");
        assert_eq!(const_text(f64::INFINITY), "inf");
        assert_eq!(const_text(f64::NEG_INFINITY), "-inf");
        assert_eq!(const_text(crate::PI), "3.14");
        assert_eq!(const_text(crate::E), "2.72");
    }

    #[test]
    fn missing_operands_become_empty_text() {
        assert_eq!(to_text(&[]), "");
        assert_eq!(to_text(&[t(Sin)]), "sin()");
        assert_eq!(to_text(&[t(Add), t(VarX)]), "(x+)");
        assert_eq!(to_text(&[t(UnaryMinus)]), "-");
    }

    #[test]
    fn brackets_are_reported_not_panicked() {
        let toks = [t(VarX), t(LeftBracket), t(RightBracket)];
        assert_eq!(to_text(&toks), "x");
        assert_eq!(try_to_text(&toks).as_deref(), Some("x"));
        assert_eq!(try_to_text(&[t(LeftBracket)]), None);
        assert_eq!(to_text(&[t(LeftBracket)]), "");
    }

    #[test]
    fn extra_tokens_are_left_unconsumed() {
        assert_eq!(to_text(&[t(VarX), t(VarY)]), "x");
    }

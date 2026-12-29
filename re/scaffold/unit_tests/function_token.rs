    use crate::{_scaffold::token::Function, Token};

    #[test]
    fn numbers_become_const_tokens() {
        assert_eq!(Token::new("0.5"), Some(Token::constant(0.5)));
        assert_eq!(Token::new("12"), Some(Token::constant(12.0)));
        // 原版正则允许 ".5"（`[0-9]*` 可以为空）
        assert_eq!(Token::new(".5"), Some(Token::constant(0.5)));
    }

    #[test]
    fn single_char_tokens_match_the_jump_table() {
        for (s, f) in [
            ("x", Function::VarX),
            ("y", Function::VarY),
            ("+", Function::Add),
            ("-", Function::Sub),
            ("*", Function::Mul),
            ("/", Function::Divide),
            ("^", Function::Pow),
            ("(", Function::LeftBracket),
            (")", Function::RightBracket),
        ] {
            assert_eq!(Token::new(s), Some(Token::op(f)), "token {s:?}");
        }
    }

    #[test]
    fn brackets_are_tags_18_and_19() {
        // 这两个值决定 polish_notation_converter 的深度计数
        assert_eq!(Function::LeftBracket as u64, 18);
        assert_eq!(Function::RightBracket as u64, 19);
        assert_eq!(Token::new("(").unwrap().tag() as u64, 18);
        assert_eq!(Token::new(")").unwrap().tag() as u64, 19);
    }

    #[test]
    fn word_tokens() {
        for (s, f) in [
            ("sqrt", Function::Sqrt),
            ("log", Function::Log),
            ("ln", Function::Ln),
            ("exp", Function::Exp),
            ("abs", Function::Abs),
            ("sin", Function::Sin),
            ("cos", Function::Cos),
            ("tan", Function::Tan),
            ("y'", Function::VarDy),
        ] {
            assert_eq!(Token::new(s), Some(Token::op(f)), "token {s:?}");
        }
    }

    #[test]
    fn n_and_e_are_constants_not_functions() {
        assert_eq!(Token::new("n"), Some(Token::constant(std::f64::consts::PI)));
        assert_eq!(Token::new("e"), Some(Token::constant(std::f64::consts::E)));
    }

    #[test]
    fn caret_alias_maps_to_pow() {
        assert_eq!(
            Token::new("\u{02c6}"),
            Some(Token::op(Function::Pow))
        );
    }

    #[test]
    fn unknown_fragment_is_none() {
        assert_eq!(Token::new("%"), None);
        assert_eq!(Token::new("sinx"), None);
    }

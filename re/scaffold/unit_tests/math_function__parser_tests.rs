    use super::*;
    use crate::_scaffold::token::Function::*;
    use crate::_scaffold::token::parse;

    /// Tokenize normalized input without unary-minus rewriting or implicit multiplication.
    fn lex(text: &str) -> Vec<Token> {
        let mut text = text.to_owned();
        normalize(&mut text);
        Regex::new(TOKEN_PATTERN)
            .expect("original token regex")
            .find_iter(&text)
            .filter_map(|m| FunctionToken::new(m.as_str()))
            .collect()
    }

    #[derive(serde::Deserialize)]
    #[serde(untagged)]
    enum Truth {
        Pattern { pattern: String },
        Fragment { fragment: String, token: String },
        Expression {
            text: String,
            matched: Vec<String>,
            raw: String,
            infix: String,
            prefix: String,
        },
        Cursor { tags: Vec<usize>, start: usize, end: usize, result: String },
    }

    fn encode(tokens: &[Token]) -> String {
        tokens.iter().map(|t| match t.tag() {
            Const => format!("17:{:016x}", t.value().to_bits()),
            tag => (tag as u64).to_string(),
        }).collect::<Vec<_>>().join(" ")
    }

    /// 同时校验片段、改写与选根，避免错误在最后一步相互抵消。
    #[test]
    fn native_parser_stages_and_eval_positions() {
        use std::panic::{catch_unwind, AssertUnwindSafe};
        let mut pairs = std::collections::HashSet::new();
        let cases = include_str!("../../fixtures/math_function_truth.jsonl");
        for line in cases.lines() {
            match serde_json::from_str::<Truth>(line).unwrap() {
                Truth::Pattern { pattern } => assert_eq!(TOKEN_PATTERN, pattern),
                Truth::Fragment { fragment, token } => {
                    let got = FunctionToken::new(&fragment)
                        .map(|v| encode(&[v]))
                        .unwrap_or_else(|| "20".to_owned());
                    assert_eq!(got, token, "{fragment:?}");
                }
                Truth::Expression { text, matched, raw, infix: expected, prefix } => {
                    let mut normalized = text.clone();
                    normalize(&mut normalized);
                    let regex = Regex::new(TOKEN_PATTERN).unwrap();
                    let parts: Vec<_> = regex.find_iter(&normalized).map(|m| m.as_str()).collect();
                    assert_eq!(parts, matched, "{text:?}");
                    let tokens = lex(&text);
                    assert_eq!(encode(&tokens), raw, "{text:?}");
                    pairs.extend(tokens.windows(2).map(|w| (w[0].tag() as u64, w[1].tag() as u64)));
                    let regular = MathFunction::create_regular_notation_tokens(text.clone());
                    assert_eq!(encode(&regular), expected, "{text:?}");
                    let converted = PolishNotationConverter::to_polish_notation(regular);
                    assert_eq!(encode(&converted), prefix, "{text:?}");
                    let function = MathFunction::new(text.clone());
                    assert_eq!(encode(function.tokens()), prefix, "{text:?}");
                    assert_eq!(parse(&text), function.tokens(), "{text:?}");
                }
                Truth::Cursor { tags, start, end, result } => {
                    let table = [
                        VarX, VarY, VarDy, Add, Sub, UnaryMinus, Mul, Divide, Pow, Sqrt,
                        Log, Ln, Exp, Abs, Sin, Cos, Tan, Const, LeftBracket, RightBracket,
                    ];
                    let tokens: Vec<_> = tags.iter().map(|&t| match table[t] {
                        Const => Token::constant(2.0),
                        tag => Token::op(tag),
                    }).collect();
                    let function = MathFunction::from_tokens(tokens);
                    let mut pos = start;
                    let value = catch_unwind(AssertUnwindSafe(|| {
                        function.evaluate_recursive(3.0, -2.0, 0.5, &mut pos)
                    }));
                    let output = match value {
                        Ok(y) => format!("{:016x}", y.to_bits()),
                        Err(payload) => {
                            let expected = format!("Invalid token {:?}", function.tokens()[pos - 1]);
                            assert_eq!(payload.downcast_ref::<String>(), Some(&expected));
                            "panic".to_owned()
                        }
                    };
                    assert_eq!((pos, output), (end, result), "{line}");
                }
            }
        }
        // 单词构造不产生 tag 5。余下 19 种原始 tag 的全部有序对都有真值。
        assert_eq!(pairs.len(), 19 * 19);
        assert!(pairs.iter().all(|&(a, b)| a != 5 && b != 5));
        assert_eq!(std::mem::size_of::<FunctionToken>(), 16);
        assert_eq!(std::mem::size_of::<MathFunction>(), 24);
        assert_eq!(std::mem::size_of::<PolishNotationConverter>(), 48);
    }

    fn tags(text: &str) -> Vec<u32> {
        parse(text).iter().map(|t| t.tag() as u32).collect()
    }

    /// 括号**平衡**的文本：解析结果与"遇到 `)` 就收工"的老实现完全一样。
    #[test]
    fn balanced_texts_are_unaffected() {
        assert_eq!(tags("x"), vec![0]);
        assert_eq!(tags("(x+1)(x-1)"), vec![6, 3, 0, 17, 4, 0, 17]);
        assert_eq!(tags("sin(x)"), vec![14, 0]);
        assert_eq!(tags("(((x)))"), vec![0]);
        assert_eq!(tags("2+(x))"), vec![3, 17, 0]);
    }

    /// 无主的 `)` 会降低右侧深度，后续词元照常参与选根（真解析器 `0x4ed670` 的实测值，
    /// `docs/06-verification.md` (6-24)；13 条全集见 `tests/parse_stray_paren.rs`）。
    #[test]
    fn unmatched_close_reduces_depth() {
        assert_eq!(tags("x)"), vec![0]);
        assert_eq!(tags("x)+1"), vec![3, 0, 17]);
        assert_eq!(tags("(x)+1)"), vec![3, 0, 17]);
        assert_eq!(tags("x)+2"), vec![3, 0, 17]);
        assert_eq!(tags("sin(x))"), vec![14, 0]);
        // 右括号之后仍可插入乘号（真解析器：`x)2 -> [MUL, VAR_X, CONST]`）
        assert_eq!(tags("x)2"), vec![6, 0, 17]);
        assert_eq!(tags("sin(x))2"), vec![6, 14, 0, 17]);
        assert_eq!(tags("x)*2"), vec![6, 0, 17]);
        assert_eq!(tags("x)+"), vec![3, 0, 17]);
        assert_eq!(tags("x))"), vec![0]);
        // 负深度处的 `^` 作用在**整条式子**上（是整条子表达式结束，不是最近一个乘子结束）
        assert_eq!(tags("x)^2"), vec![8, 0, 17]);
        assert_eq!(tags("x+2)3"), vec![6, 3, 0, 17, 17]);
        assert_eq!(tags(")"), Vec::<u32>::new());
        assert_eq!(tags("()"), Vec::<u32>::new());
        assert_eq!(tags("(x"), vec![0]);
    }

    /// 真语料里的那一例（`1782675382#0`）：老实现只解析出第一项（12 个 token），
    /// 真解析器给 27 个 token 的 `SUB(ADD(…), CONST)`。
    #[test]
    fn unbalanced_real_corpus_text_keeps_the_tail() {
        let text = "14/(1+exp(100*(x-19)^2)))+24/(1+exp(100*(x-24)^2)) - 4.323";
        let toks = parse(text);
        assert_eq!(toks.len(), 27, "括号不平衡时不该截断");
        assert_eq!(toks[0].tag(), Sub, "根是 SUB");
        assert_eq!(toks[1].tag(), Add, "左子是 ADD");
        assert_eq!(toks.last().unwrap().tag(), Const);
        assert_eq!(toks.last().unwrap().value(), 4.323);
    }

    /// **函数链后面紧跟 `-`：整条链被丢掉，`-` 当一元负号**（`docs/03` §3）。
    ///
    /// 每条都是真二进制 `0x4ed670` 的直调观测（`tools/parse_matrix.py`，同一批也钉在
    /// `fixtures/parse_matrix_truth.tsv`）。旧实现把函数当成"缺操作数的节点"留着，
    /// 于是 `sin-x` 给 `SUB(SIN, X)` —— 那是错的。
    #[test]
    fn func_chain_before_minus_is_dropped() {
        assert_eq!(tags("sin-x"), vec![5, 0]); // NEG, VAR_X
        assert_eq!(tags("sin-x^2"), vec![5, 8, 0, 17]); // NEG, POW, X, 2（负号比 ^ 松）
        assert_eq!(tags("logtan-.5"), vec![5, 17]); // 链上 log/tan 一起丢
        assert_eq!(tags("2sin-3"), vec![6, 17, 5, 17]); // MUL, 2, NEG, 3
        assert_eq!(tags("sin-sin"), vec![5, 14]); // 右边的 sin 没操作数、照样留
        assert_eq!(tags("-sin-x"), vec![5, 5, 0]);
        // 两个幂同级。右侧幂当根，左段中的负号只消费 x。
        assert_eq!(tags("2^sin-x^2"), vec![8, 8, 17, 5, 0, 17]);
        // `+` `*` `^` 不触发丢弃
        assert_eq!(tags("sin+2"), vec![3, 14, 17]);
        assert_eq!(tags("sin*-x"), vec![6, 14, 5, 0]);
        assert_eq!(tags("sin^2(x)"), vec![6, 8, 14, 17, 0]);
        assert_eq!(tags("sin"), vec![14]);
        assert_eq!(tags("sin+"), vec![3, 14, 17]);
    }

    /// **`+` / `-` 缺左操作数都补 `CONST 0`**；一元负号**只**在操作数位置产生。
    ///
    /// 旧实现在 `expr()` 里把"左缺的 `-`"翻成一元负号，于是 `)-1e3` 给 `NEG(...)`；
    /// 真二进制是 `SUB(CONST 0, ...)`（真值同 `fixtures/parse_matrix_truth.tsv`）。
    #[test]
    fn missing_left_operand_of_minus_is_zero() {
        assert_eq!(tags(")-1e3"), vec![4, 17, 6, 6, 17, 17, 17]);
        assert_eq!(tags(")-x"), vec![4, 17, 0]);
        assert_eq!(tags("x)+"), vec![3, 0, 17]); // `+` 那条不变
    }

    /// **小写化只折叠 ASCII 大写**（真解析器 `0x4ed7a3`–`0x4ed7ba`），
    /// 不是 Rust 的 `str::to_lowercase()`（全 Unicode）。
    ///
    /// 唯一可观测差别是 `Π`（U+03A0）：Unicode 折叠会把它变成 `π` → `n` → CONST π；
    /// 真解析器不动它 ⇒ 未匹配字符、被跳过。`π` 本身两条路一样（都是 CONST π）。
    #[test]
    fn lowercasing_is_ascii_only() {
        assert_eq!(tags("\u{03a0}"), Vec::<u32>::new()); // 空 token 串
        assert_eq!(tags("\u{03a0}x"), vec![0]);
        assert_eq!(tags("\u{03c0}\u{03a0}"), vec![17]);
        assert_eq!(tags("\u{03c0}"), vec![17]);
        assert_eq!(tags("PI"), vec![17]); // ASCII 折照旧
        assert_eq!(tags("SIN(X)"), vec![14, 0]);
    }

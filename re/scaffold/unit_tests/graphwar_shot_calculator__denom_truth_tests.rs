    //! T108：`fixtures/denom_drawers_math_truth.tsv` 的**值级对拍**。
    //!
    //! 真值来源：Linux x86-64 `libgraphwarrust.so` 的**真机器码**在 unicorn 下直跑
    //! （`tools/crossarch_emu.py::X86` → `.reference/analysis-repo/analysis/gwemu.py`，
    //! 真 glibc libm）—— **不是**本实现的输出，也不是 `cargo test` 自证。
    //! 生成/复算：`.reference/venv/bin/python tools/denom_drawers_truth.py`（`--check` 只比对）。
    //!
    //! 覆盖（预注册 `fixtures/denom_drawers_math_plan.txt` §3）：
    //!  * `S1` = `calculate_function`（`0x3c2530`）20 组：点数 + 整条点数组 FNV + 首/末点逐位；
    //!  * `S2S3` = `calculate_corrected_function`（`0x3c5c50`）+ `calculate_function_offset_str`
    //!    （`0x3c5f70`）33 组：两条返回的 `String` **逐字节**（长度 + 内容）相同；
    //!  * `S2S3-extra` = 本轮读反汇编后**新发现**的行为（未闭合 `(` 补 `)`；`-0.0`/`±inf` 边界）
    //!    11 组，标注为"不在预注册输入集内"。
    use super::*;
    use crate::_scaffold::token::Function;
    use crate::Token;

    const TRUTH: &str = include_str!("../../fixtures/denom_drawers_math_truth.tsv");

    // ---------------------------------------------------------------- TSV 读
    fn table() -> (Vec<&'static str>, Vec<Vec<&'static str>>) {
        let mut cols: Vec<&'static str> = Vec::new();
        let mut rows: Vec<Vec<&'static str>> = Vec::new();
        for line in TRUTH.lines() {
            let line = line.trim_end_matches('\r');
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let f: Vec<&'static str> = line.split('\t').collect();
            if cols.is_empty() {
                cols = f;
            } else {
                rows.push(f);
            }
        }
        assert!(!cols.is_empty(), "真值表没有表头 —— 夹具坏了");
        (cols, rows)
    }

    fn col(cols: &[&'static str], name: &str) -> usize {
        cols.iter()
            .position(|c| *c == name)
            .unwrap_or_else(|| panic!("真值表缺列 {name}"))
    }

    fn get<'a>(row: &[&'a str], i: usize) -> &'a str {
        row.get(i).copied().unwrap_or("")
    }

    // ---------------------------------------------------------------- 工具
    fn bits(h: &str) -> f64 {
        f64::from_bits(u64::from_str_radix(h.trim(), 16).expect("f64 位模式"))
    }

    fn fnv1a64(bytes: &[u8]) -> u64 {
        let mut h: u64 = 0xCBF2_9CE4_8422_2325;
        for b in bytes {
            h = (h ^ (*b as u64)).wrapping_mul(0x100_0000_01B3);
        }
        h
    }

    fn points_bytes(pts: &[Vector2D<f64>]) -> Vec<u8> {
        let mut v = Vec::with_capacity(pts.len() * 16);
        for point in pts {
            v.extend_from_slice(&point.x.to_le_bytes());
            v.extend_from_slice(&point.y.to_le_bytes());
        }
        v
    }

    fn hex_encode(b: &[u8]) -> String {
        b.iter().map(|x| format!("{x:02x}")).collect()
    }

    fn hex_decode(s: &str) -> Vec<u8> {
        let s = s.trim();
        assert!(s.len() % 2 == 0, "十六进制长度不是偶数: {s:?}");
        (0..s.len())
            .step_by(2)
            .map(|i| u8::from_str_radix(&s[i..i + 2], 16).expect("hex"))
            .collect()
    }

    /// token tag -> `Function`（原程序 tag 编号，见 `src/lib.rs::Function` 的 `repr(u64)`）。
    fn tag_fn(t: u64) -> Function {
        match t {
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
            18 => Function::LeftBracket,
            19 => Function::RightBracket,
            other => panic!("未知 token tag {other}"),
        }
    }

    /// `tag:valuebits;...` -> token 列表（空串 = 空 token 流）。
    fn parse_tokens(field: &str) -> Vec<Token> {
        if field.is_empty() {
            return Vec::new();
        }
        field
            .split(';')
            .map(|t| {
                let (tag, val) = t.split_once(':').expect("tag:value");
                Token::from_parts(tag_fn(u64::from_str_radix(tag, 10).expect("tag")), bits(val))
            })
            .collect()
    }

    // ---------------------------------------------------------------- ① 采样器
    /// `calculate_function`（`0x3c2530`）20 组值级对拍。
    ///
    /// 空 token 也进入求值器。初始 y 为 0 时 V1-06/07/08 与常量 0 的 V1-01 同轨。
    #[test]
    fn calculate_function_matches_real_machine_code() {
        let (cols, rows) = table();
        let c_sec = col(&cols, "section");
        let c_case = col(&cols, "case");
        let t_tok = col(&cols, "tokens");
        let t_x = col(&cols, "x");
        let t_y = col(&cols, "y");
        let t_step = col(&cols, "step");
        let t_flip = col(&cols, "flip");
        let t_mode = col(&cols, "mode");
        let t_n = col(&cols, "n");
        let t_fnv = col(&cols, "fnv");
        let t_first = col(&cols, "first");
        let t_last = col(&cols, "last");

        let mut checked = 0;
        for row in &rows {
            if get(row, c_sec) != "S1" {
                continue;
            }
            let case = get(row, c_case);
            let toks = parse_tokens(get(row, t_tok));
            let mode = if get(row, t_mode) == "1" { FunctionMode::DiffEqFunction } else { FunctionMode::NormalFunction };
            let flip = get(row, t_flip) != "0";
            let pts = GraphwarShotCalculator::calculate_function(
                &crate::math_function::MathFunction::from_tokens(toks),
                flip,
                mode,
                bits(get(row, t_x)),
                bits(get(row, t_y)),
                bits(get(row, t_step)),
            );
            let want_n: usize = get(row, t_n).parse().expect("n");
            assert_eq!(pts.len(), want_n, "{case}: 点数与真采样器 0x3c2530 不一致");
            let want_fnv = u64::from_str_radix(get(row, t_fnv), 16).expect("fnv");
            assert_eq!(
                fnv1a64(&points_bytes(&pts)),
                want_fnv,
                "{case}: 整条点数组与真机器码不一致（逐位判据）"
            );
            if want_n > 0 {
                let pt = |field: &str| -> (f64, f64) {
                    let (a, b) = field.split_once(',').expect("x,y");
                    (bits(a), bits(b))
                };
                let (fx, fy) = pt(get(row, t_first));
                assert_eq!(
                    (pts[0].x.to_bits(), pts[0].y.to_bits()),
                    (fx.to_bits(), fy.to_bits()),
                    "{case}: 首点与真机器码不一致"
                );
                let (lx, ly) = pt(get(row, t_last));
                assert_eq!(
                    (pts[pts.len() - 1].x.to_bits(), pts[pts.len() - 1].y.to_bits()),
                    (lx.to_bits(), ly.to_bits()),
                    "{case}: 末点与真机器码不一致"
                );
            }
            checked += 1;
        }
        assert_eq!(checked, 20, "S1 真值行数变了（预注册 §3.1 是 20 组）");
    }

    // ---------------------------------------------------------------- ② 修正量外壳
    /// `calculate_corrected_function`（`0x3c5c50`）+ `calculate_function_offset_str`
    /// （`0x3c5f70`）44 组的**逐字节**对拍（`S2S3` 33 + `S2S3-extra` 11）。
    #[test]
    fn corrected_function_matches_real_machine_code() {
        let (cols, rows) = table();
        let c_sec = col(&cols, "section");
        let c_case = col(&cols, "case");
        let t_text = col(&cols, "texts");
        let t_x = col(&cols, "x");
        let t_y = col(&cols, "y");
        let t_flag = col(&cols, "flag");
        let t_clen = col(&cols, "corr_len");
        let t_chex = col(&cols, "corr_hex");
        let t_olen = col(&cols, "off_len");
        let t_ohex = col(&cols, "off_hex");

        let (mut n_main, mut n_extra) = (0, 0);
        for row in &rows {
            let sec = get(row, c_sec);
            if sec != "S2S3" && sec != "S2S3-extra" {
                continue;
            }
            let case = get(row, c_case);
            let text = String::from_utf8(hex_decode(get(row, t_text))).expect("UTF-8");
            let x0 = bits(get(row, t_x));
            let y0 = bits(get(row, t_y));
            // 第 4 参在真二进制里按 **bool** 解释（`r8b`；`flag=0x100` 的低字节是 0 ⇒ 不 flip，
            // 见 V2-14/V2-15）—— 不是 mode。
            let flip = (get(row, t_flag).parse::<u32>().expect("flag") & 0xff) != 0;

            let start = PosDef::from([x0, y0, 0.0]);
            let corr = GraphwarShotCalculator::calculate_corrected_function(&text, &start, flip);
            let off = GraphwarShotCalculator::calculate_function_offset_str(&text, &start, flip);

            assert_eq!(
                corr.as_bytes().len(),
                get(row, t_clen).parse::<usize>().expect("corr_len"),
                "{case}: corrected 文本长度与真二进制不一致"
            );
            assert_eq!(
                hex_encode(corr.as_bytes()),
                get(row, t_chex),
                "{case}: corrected 文本逐字节与真二进制不一致（{:?}）",
                corr
            );
            assert_eq!(
                off.as_bytes().len(),
                get(row, t_olen).parse::<usize>().expect("off_len"),
                "{case}: offset 文本长度与真二进制不一致"
            );
            assert_eq!(
                hex_encode(off.as_bytes()),
                get(row, t_ohex),
                "{case}: offset 文本逐字节与真二进制不一致（{:?}）",
                off
            );
            if sec == "S2S3" {
                n_main += 1;
            } else {
                n_extra += 1;
            }
        }
        assert_eq!(n_main, 33, "S2S3 真值行数变了（预注册 §3.2 是 33 组）");
        assert_eq!(n_extra, 11, "S2S3-extra 行数变了（本轮追加 11 组）");
    }

    /// 可读版：真二进制给的三条关键行为（值取自 `fixtures/denom_drawers_math_truth.tsv`）。
    #[test]
    fn corrected_function_quirks_from_real_binary() {
        let start = |x, y| PosDef::from([x, y, 0.0]);
        // ① 原文**逐字**保留（大写/空格都不规范化）：`X^3`, `x ^ 3`, `x^3   `（V2-08/07/09）
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("X^3", &start(1.0, 0.0), false),
            "X^3 - 1.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("x ^ 3", &start(1.0, 0.0), false),
            "x ^ 3 - 1.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("x^3   ", &start(1.0, 0.0), false),
            "x^3    - 1.000"
        );
        // ② 未闭合的 `(` 会被补 `)`，多余的 `)` 原样留着（V3-01/02/03/05/06/07）
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("(x", &start(1.0, 2.0), false),
            "(x) + 1.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("((x", &start(1.0, 2.0), false),
            "((x)) + 1.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("x)", &start(1.0, 2.0), false),
            "x) + 1.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("(()", &start(1.0, 2.0), false),
            "(()) + 2.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("x(", &start(1.0, 2.0), false),
            "x() + 2.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_corrected_function("))x((", &start(1.0, 2.0), false),
            "))x(()) + 2.000"
        );
        // ③ 边界：`c = -0.0` 走 `+` 分支但把 `-0.0` 原样格式化（V3-08）；
        //    `±inf` 打印 `inf`（V3-09/10）；NaN 走 `+`（V2-21）
        assert_eq!(
            GraphwarShotCalculator::calculate_function_offset_str("0", &start(1.0, -0.0), false),
            " + -0.000"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_function_offset_str("x", &start(1e308, -1e308), false),
            " - inf"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_function_offset_str("x", &start(-1e308, 1e308), false),
            " + inf"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_function_offset_str("sqrt(-1)", &start(1.0, 0.0), false),
            " + NaN"
        );
        // ④ 第 4 参是 **bool**，不是 mode：低字节 0 的 0x100 ⇒ 不反向（V2-14 真值是 `+ 2.402`）
        assert_eq!(
            GraphwarShotCalculator::calculate_function_offset_str("sin(x)", &start(2.5, 3.0), false),
            " + 2.402"
        );
        assert_eq!(
            GraphwarShotCalculator::calculate_function_offset_str("sin(x)", &start(2.5, 3.0), true),
            " + 3.598"
        );
        // ⑤ 旧 API 也跟着修好了（之前只 `format!("{}{}")`，不补括号）
        assert_eq!(crate::_scaffold::sampler::corrected_text("(x", 1.0, 2.0, false), "(x) + 1.000");
    }

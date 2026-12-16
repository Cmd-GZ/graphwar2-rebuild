    //! T115（`docs/06-verification.md` (6-162)）：**段级值级对拍**（预注册的 J4）。
    //!
    //! 真值来源：`0x3c2bc0` 里那三对像素换算的**真机器码**，在 unicorn 下**段内单步执行**
    //! 得到的出参（`tools/heavy2_seg_truth.py`，执行体 = `tools/crossarch_emu.py::X86`，
    //! 与 `docs/06` 那 88 条「逐位」结论**同一个执行体**）。
    //! 这里逐行回放，比的是 [`mask_pixel`] 与本实现 —— **不是**我方实现自证。
    //!
    //! 三段是同一套换算的三个副本（`docs/08` §11 登记的三对），所以同一输入必须同结果：
    //!
    //! | 段 | 指令范围 | 出参寄存器 |
    //! |---|---|---|
    //! | `PX_A` | `0x3c37ee..0x3c3863` | `eax`=col, `ecx`=row |
    //! | `PX_B` | `0x3c39b6..0x3c3a29` | `edi`=col, `r8d`=row |
    //! | `PX_C` | `0x3c4eab..0x3c4f1e` | `edi`=col, `r10d`=row |
    use super::mask_pixel;

    const TRUTH: &str = include_str!("../../fixtures/f3_heavy2_segtruth.tsv");

    fn rows() -> Vec<(String, u64, u64, i32, i32)> {
        let mut out = Vec::new();
        let mut header = true;
        for line in TRUTH.lines() {
            let line = line.trim_end_matches('\r');
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            if header {
                header = false; // 表头
                continue;
            }
            let f: Vec<&str> = line.split('\t').collect();
            assert_eq!(f.len(), 6, "真值表列数不对：{line}");
            out.push((
                f[0].to_string(),
                u64::from_str_radix(f[2], 16).expect("x_bits"),
                u64::from_str_radix(f[3], 16).expect("y_bits"),
                // 出参寄存器值按 u32 存（`-inf` 饱和成 `-2147483648` = `0x80000000`），
                // 回放时按 32 位**位模式**转 i32，不做符号解释。
                f[4].parse::<u32>().expect("col") as i32,
                f[5].parse::<u32>().expect("row") as i32,
            ));
        }
        assert!(!out.is_empty(), "真值表是空的 —— 夹具坏了");
        out
    }

    /// 三段 × 100 例（含 ±0 / ±inf / NaN / 次正规 / 1 ulp 邻域）逐例逐位相等。
    #[test]
    fn pixel_conversion_matches_real_machine_code() {
        let rs = rows();
        let mut n = 0;
        for (seg, xb, yb, col, row) in rs {
            let x = f64::from_bits(xb);
            let y = f64::from_bits(yb);
            let got = mask_pixel(x, y);
            assert_eq!(
                got, (col, row),
                "seg={seg} x={x:?} y={y:?}（位模式 {xb:016x}/{yb:016x}）\
                 真机器码给 ({col},{row})，我方给 {got:?}"
            );
            n += 1;
        }
        assert_eq!(n, 300, "真值表应 300 行（3 段 × 100 例），实际 {n}");
    }

    /// 三副本必须给出**同一结果**（`docs/08` §11 说这是同一套换算抄了三遍）。
    /// 真值表里三段的用例集相同，所以按 (x,y) 分组后必须 3 条一致。
    #[test]
    fn three_copies_agree() {
        use std::collections::HashMap;
        let mut g: HashMap<(u64, u64), Vec<i32>> = HashMap::new();
        for (seg, xb, yb, col, row) in rows() {
            let _ = seg;
            let e = g.entry((xb, yb)).or_default();
            e.push(col);
            e.push(row);
        }
        for (k, v) in g {
            assert_eq!(v.len(), 6, "同一输入应来自 3 段 = 6 个数，实际 {v:?}");
            let (c, r) = (v[0], v[1]);
            for i in (2..6).step_by(2) {
                assert_eq!((v[i], v[i + 1]), (c, r), "输入 {k:016x?} 三段不一致：{v:?}");
            }
        }
    }

    /// 负对照（真值侧）：`20.0 * x + 500.0` 与真值**必须**有差 —— 这是"不能简化运算顺序"的实测依据。
    /// 预注册负对照实测：`x = 24.949999999999996`（`0x3c37ee` 那一段）真值 **999**，`20x+500` 给 **998**。
    #[test]
    fn naive_twenty_times_x_is_actually_different() {
        // 预注册负对照点名的输入（`tools/heavy2_seg_truth.py --controls` 的 负2 实测那一例）
        let x = 24.949999999999996_f64;
        let truth = mask_pixel(x, 0.0).0;
        let naive = (20.0 * x + 500.0) as i32;
        assert_eq!(truth, 999, "真值必须来自 `1000*x/50+500`");
        assert_eq!(naive, 998, "`20*x+500` 少一次舍入，差 1 格");
        assert_ne!(truth, naive);
    }

    //! T129（`docs/06-verification.md` (6-176)）：T115 遗留 6 段里**能值级对拍**的部分 —— 逐行回放
    //! `fixtures/f3_heavy2_rest_truth.tsv`。
    //!
    //! 真值不是我方实现自证：夹具由 `tools/heavy2_rest_truth.py` 把**真机器码**装进 unicorn
    //! 逐例执行得到（正/负对照 C1–C4 见该脚本 `--controls`）。
    //!
    //! 这里断言的是**位模式全等**（f64 走 `to_bits()`），不是"数值接近"。
    use super::*;
    use crate::_scaffold::re_meta::graphwar_shot_calculator::{
        hashbrown_find_u32, s11_moves_result_vec, s7_append_bytes, s9_takes_bypass,
        shot_binary_search_max_steps, shot_bucket_skip, shot_record_iterations,
        shot_reduction_iterations, shot_result_gate, sip13_hash_u32, Probe, SHOT_RECORD_STRIDE,
    };

    const TSV: &str = include_str!("../../fixtures/f3_heavy2_rest_truth.tsv");

    struct Row {
        target: String,
        case: u64,
        i1: u64,
        i2: u64,
        i3: u64,
        i4: String,
        i5: String,
        o1: u64,
        o2: u64,
    }

    fn rows() -> Vec<Row> {
        let mut out = Vec::new();
        for line in TSV.lines() {
            if line.starts_with('#') || line.starts_with("target\t") || line.is_empty() {
                continue;
            }
            let f: Vec<&str> = line.split('\t').collect();
            assert_eq!(f.len(), 9, "夹具列数应为 9，实际 {}：{line}", f.len());
            out.push(Row {
                target: f[0].to_string(),
                case: u64::from_str_radix(f[1], 10).unwrap(),
                i1: u64::from_str_radix(f[2], 16).unwrap(),
                i2: u64::from_str_radix(f[3], 16).unwrap(),
                i3: u64::from_str_radix(f[4], 16).unwrap(),
                i4: f[5].to_string(),
                i5: f[6].to_string(),
                o1: u64::from_str_radix(f[7], 16).unwrap(),
                o2: u64::from_str_radix(f[8], 16).unwrap(),
            });
        }
        out
    }

    fn hex_bytes(s: &str) -> Vec<u8> {
        (0..s.len() / 2)
            .map(|i| u8::from_str_radix(&s[i * 2..i * 2 + 2], 16).unwrap())
            .collect()
    }

    fn hex_u32s(s: &str) -> Vec<u32> {
        let b = hex_bytes(s);
        b.chunks_exact(4)
            .map(|c| u32::from_le_bytes([c[0], c[1], c[2], c[3]]))
            .collect()
    }

    /// 两份**同一算法**的真机器码（S10 内联那份 + out-of-line 那份）都必须与本函数逐值相等。
    #[test]
    fn sip13_matches_real_machine_code() {
        let mut n = 0;
        for r in rows() {
            if r.target != "SIP13_INLINE" && r.target != "SIP13_CALL" {
                continue;
            }
            let got = sip13_hash_u32(r.i1, r.i2, r.i3 as u32);
            assert_eq!(
                got, r.o1,
                "{} case {}: k0={:#x} k1={:#x} v={} 真机器码 {:#018x}，我方 {:#018x}",
                r.target, r.case, r.i1, r.i2, r.i3, r.o1, got
            );
            n += 1;
        }
        assert_eq!(n, 120, "SipHash 夹具应 120 行（内联 60 + out-of-line 60），实际 {n}");
    }

    /// S12 与 S13 的探测：命中下标 / 未命中 / 无空槽三种结局逐例相等。
    #[test]
    fn hashbrown_probe_matches_real_machine_code() {
        let mut n_hit = 0;
        let mut n_miss = 0;
        let mut n_spin = 0;
        let mut n = 0;
        for r in rows() {
            if r.target != "HB_PROBE_S12" && r.target != "HB_PROBE_S13" {
                continue;
            }
            let mask = r.i3 as usize;
            let ctrl_raw = hex_bytes(&r.i4);
            // hashbrown 的 ctrl 数组有 `bucket_mask + 1 + Group::WIDTH` 字节（尾部镜像前 16 字节）
            let mut ctrl = ctrl_raw.clone();
            ctrl.extend_from_slice(&ctrl_raw[..16]);
            let buckets = hex_u32s(&r.i5);
            assert_eq!(buckets.len(), mask + 1, "桶数应 = mask+1");
            let max_groups = (mask + 1) / 16 + 2;
            let got = hashbrown_find_u32(r.i1, mask, &ctrl, &buckets, r.i2 as u32, max_groups);
            let (code, idx) = match got {
                Probe::Hit(i) => (1u64, i as u64),
                Probe::Miss => (0u64, 0xFFFF_FFFFu64),
                Probe::NoEmptySlot => (2u64, 0xFFFF_FFFFu64),
            };
            assert_eq!(
                (code, idx),
                (r.o2, r.o1),
                "{} case {}: hash={:#x} key={:#x} mask={} 真机器码 (o2={}, o1={:#x})，我方 (o2={}, o1={:#x})",
                r.target, r.case, r.i1, r.i2, mask, r.o2, r.o1, code, idx
            );
            match code {
                1 => n_hit += 1,
                0 => n_miss += 1,
                _ => n_spin += 1,
            }
            n += 1;
        }
        assert_eq!(n, 22, "探测夹具应 22 行（11 例 × 2 个实例），实际 {n}");
        // 造表时有 4 个命中用例（T1 两个 + T2 两个），×2 个实例 = 8；其余是未命中 / 无空槽
        assert_eq!((n_hit, n_miss, n_spin), (8, 12, 2),
                   "三种结局的样本数应与造表一致（hit=8 miss=12 spin=2）");
    }

    /// C 相那个两参数距离函数的**行为** = `sqrt(a*a + b*b)`；与真机器码逐位相等。
    #[test]
    fn sqrt_sumsq_matches_real_machine_code() {
        let mut n = 0;
        for r in rows() {
            if r.target != "SQRT_SUMSQ" {
                continue;
            }
            let a = f64::from_bits(r.i1);
            let b = f64::from_bits(r.i2);
            let got = sqrt_sumsq(a, b).to_bits();
            assert_eq!(
                got, r.o1,
                "SQRT_SUMSQ case {}: ({a:?},{b:?}) 真机器码 {:#018x}，我方 {:#018x}",
                r.case, r.o1, got
            );
            n += 1;
        }
        assert_eq!(n, 16, "距离函数夹具应 16 行，实际 {n}");
    }

    /// **负对照（最重要的那条）**：这个两参数函数**不是** `hypot`。
    ///
    /// 小值区分不了（(3,4) 两种都给 5）—— 所以"看起来像 hypot"的判据是**假**的。
    /// 溢出量级才分得开：真函数 `(1e200,1e200) = inf`，`hypot = 1.414e200`。
    #[test]
    fn distance_fn_is_not_hypot() {
        let naive = sqrt_sumsq(1e200, 1e200);
        assert!(naive.is_infinite(), "朴素 sqrt(a²+b²) 在 1e200 处必须溢出成 inf");
        // libm hypot 不溢出（这里用标准库 `hypot` 作对照；std 的 f64::hypot 即 libm）
        let h = 1e200f64.hypot(1e200);
        assert!(h.is_finite() && (h - 1.414213562373095e200).abs() < 1e186,
                "hypot 应给 1.414e200，实际 {h}");
        assert_ne!(naive.to_bits(), h.to_bits(), "两者位模式必须不同 ⇒ 原版不是 hypot");
        // 小值上两者相同：这就是当初误判成 hypot 的原因，写进断言防止别人重犯
        assert_eq!(sqrt_sumsq(3.0, 4.0).to_bits(), 3.0f64.hypot(4.0).to_bits());
    }

    /// S10 的迭代/上界：**结构**断言（观测档，数值由数据决定，无法端到端对拍）。
    #[test]
    fn s10_loop_bounds_from_structure() {
        // 外层：等值退出 ⇒ 只有 32 的整数倍才有确定次数
        assert_eq!(shot_record_iterations(0x1000, 0x1040), Some(2));
        assert_eq!(shot_record_iterations(0x1000, 0x1000), Some(0));
        assert_eq!(shot_record_iterations(0x1000, 0x1020 + 1), None,
                   "非 32 整数倍 ⇒ 原版用 je 比较，循环不终止（不是 bug，是这个函数的行为）");
        assert_eq!(SHOT_RECORD_STRIDE, 32);
        // C 相归约：恰好 len 次；二分：len<3 不二分
        assert_eq!(shot_reduction_iterations(0), 0);
        assert_eq!(shot_reduction_iterations(7), 7);
        assert_eq!(shot_binary_search_max_steps(0), 0);
        assert_eq!(shot_binary_search_max_steps(2), 0);
        assert_eq!(shot_binary_search_max_steps(3), 1);
        assert_eq!(shot_binary_search_max_steps(17), 4);
        // 早退谓词：同键 or 另一张表空
        assert!(shot_bucket_skip(7, 7, 5));
        assert!(shot_bucket_skip(7, 9, 0));
        assert!(!shot_bucket_skip(7, 9, 5));
        // S11 的闸是**无符号** ≥ 2
        assert!(!shot_result_gate(0));
        assert!(!shot_result_gate(1));
        assert!(shot_result_gate(2));
    }

    /// S7 / S9 / S11 的**结构**断言（观测档）。
    ///
    /// ⚠ 这三段**不能**值级对拍，理由逐条写在这里（预注册 §3 的 V5 之外的原因）：
    /// * S7 搬的是**指针/整段内存**（`memcpy(dst, src, n*32)`），没有数值结果；
    /// * S9 只有"换一组来源 + 跳转"，判据是一个 bool；
    /// * S11 只搬 `{cap,ptr,len}` 三个机器字 + 一次 `Lazy` 初始化。
    /// ⇒ 它们的断言**只能**是结构性的（步长/闸方向/字段宽度），拿"我方做同样的事"当真值就是自证。
    #[test]
    fn s7_s9_s11_structure() {
        // S7：整段 append 的字节数 = 条数 × 32（`shl rdi,5` / `shl rdx,5`）
        assert_eq!(std::mem::size_of::<FunctionResult>(), 32);
        assert_eq!(s7_append_bytes(0), 0);
        assert_eq!(s7_append_bytes(3), 96);
        // S9：旁路判据是 `config+0x3a == 0`
        assert!(s9_takes_bypass(false));
        assert!(!s9_takes_bypass(true));
        // S11：闸是**无符号** ≥ 2（不是 > 2，也不是 > 1 的有符号版本）
        assert_eq!(s11_moves_result_vec(1), false);
        assert_eq!(s11_moves_result_vec(2), true);
        assert_eq!(std::mem::size_of::<GraphwarShotResult>(), 32);
    }

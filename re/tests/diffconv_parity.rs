//! 对同一组输入比较内核和预测器的中间结果。两者共用几何与结算代码。
//! 固定样本另读一发真实的终点与爆炸位置，消息对照见独立的回放驱动。
//!
//! 默认核对冻结快照或 `GW2_REPLAY_DIR` 的五份样本，缺语料时标为 ignored。
//! 全量检查可运行以下命令。没有语料时须失败。
//!
//! ```text
//! GW2_PARITY_FULL=1 cargo test --release --offline --test diffconv_parity -- --nocapture
//! ```

use gw2_rebuild::_scaffold::diffconv::{parity_replay, Parity};
use gw2_rebuild::_scaffold::replaydiff::{split_batches, Msg, Replay};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

/// 固定样本：覆盖 Normal 单发自由飞行 / Normal 逐批单发撞障碍 / Normal 多发批（11 批）/
/// Normal 撞障碍但零死亡 / DiffEq（**现在也要求逐位相同**，见 `docs/06-verification.md` (6-33)）。
///
/// 名字与内容都来自只读语料；挑选依据见 `docs/06-verification.md` (6-30.5)（按 `batch_conv --json` 的
/// `shots` / `obs_destroy` / `obs_deaths` 三个字段筛的）。
const SAMPLE: &[&str] = &[
    "1782640359", // Normal 单发，打到靶子（SparkEffect）
    "1782640836", // Normal 两批各一发，撞障碍 + 有死亡
    "1782674519", // Normal 单发，撞障碍、零死亡
    "1793899173", // Normal 多发批 11 批（同时回合制）
    "1782760054", // DiffEq（Ode 轴：内核与收敛层都必须走 RK4）
];

fn report(tag: &str, p: &Parity) {
    println!("[{tag}] {}", p.summary());
    println!(
        "[{tag}] 挖洞点逐位相同 {} / {}；爆炸点相同 {} / {}",
        p.destroy_equal, p.destroy_compared, p.explosion_equal, p.explosion_compared
    );
    println!(
        "[{tag}] DiffEq 批 {} / {} 发：**在分母里**（内核开火路径已补 `Mode`，`docs/06-verification.md` (6-33)）",
        p.diff_eq_batches, p.diff_eq_shots
    );
    for m in &p.mismatches {
        println!(
            "[{tag}] ! {} 批 #{} 第 {} 发 · {}：C={} K={}",
            m.file, m.batch, m.shot, m.field, m.ours, m.kernel
        );
    }
}

fn compare(path: &Path, p: &mut Parity, frozen: Option<&BTreeMap<PathBuf, usize>>) -> usize {
    let replay = Replay::load(path)
        .unwrap_or_else(|e| panic!("cannot read or decode replay {}: {e}", path.display()));
    let n = replay.msgs.len();
    parity_replay(&replay, path, p, 8).unwrap_or_else(|e| panic!("{e}"));
    if let Some(counts) = frozen {
        assert_eq!(counts.get(path), Some(&n), "event count in {}", path.display());
    }
    n
}

/// **核心断言**：固定样本的 Normal 与 DiffEq 两轴都逐发对照。
#[test]
#[cfg_attr(not(gw2_corpus), ignore = "requires GW2_REPLAY_DIR or the frozen replay snapshot")]
fn conv_layer_matches_the_kernel_bit_for_bit_on_the_fixed_sample() {
    let dir = gw2_re::replay_corpus();
    let mut p = Parity::default();
    let frozen = gw2_re::frozen_replay_counts(&dir);
    for name in SAMPLE {
        let path = dir.join(name);
        assert!(path.is_file(), "missing replay {name}");
        let (files, shots) = (p.files, p.shots);
        compare(&path, &mut p, frozen.as_ref());
        assert_eq!(p.files, files + 1, "no complete settlement in {name}");
        assert!(p.shots > shots, "no shots compared in {name}");
    }
    if frozen.is_some() {
        assert_eq!((p.files, p.batches, p.shots), (5, 18, 32));
        assert_eq!((p.diff_eq_batches, p.diff_eq_shots), (3, 6));
        assert_eq!((p.destroy_compared, p.explosion_compared), (18, 32));
    }
    report("样本", &p);
    assert!(p.shots > 0, "样本里应当有 Normal 结算批（实际 0 发）");
    assert!(
        p.mismatches_total == 0,
        "两条路径必须逐位相同，实际 {} 处不一致（见上面的 ! 行）",
        p.mismatches_total
    );
    assert_eq!(
        p.shots_identical, p.shots,
        "五项逐位全同的发数必须等于参评发数"
    );
    // ---- T59：把"真报文"接进来（此前本文件是**纯 parity**：我方收敛层 vs 我方内核，
    // 两条路径一起错也绿）。下面直接从真回放里读那一发的真实 `FunctionPoints.end_x`，
    // 与我方内核算出来的停点逐位比 —— 这一半是**真值**，不再是自洽。
    //
    // 真值来源（观测，冻结语料）：`.reference/replays/gw2-replays-snapshot/replays/1782640359`
    // 第 0 批（tick 3422，单发，sha256 b4615ff7267f9ab657d9bc1907cb2a36ca28622951e4282764c12901898a75d2）；
    // 期望值 `end_x = 4.988566611566738` 是**回放原文里的那个值**，由
    // `tools/gen_test_expectations2.py` 的 `D01/D02` 段复算登记。
    let real = dir.join("1782640359");
    assert!(real.is_file(), "missing replay 1782640359");
    {
        let replay = Replay::load(&real).expect("真回放应能读");
        let batches = split_batches(&replay);
        assert_eq!(batches.len(), 1, "1782640359 只有 1 个结算批");
        assert_eq!(batches[0].shots.len(), 1, "该批只有 1 发");
        let real_end: Vec<f64> = replay.msgs[batches[0].start..]
            .iter()
            .filter(|m| m.kind == "FunctionPoints")
            .filter_map(|m| m.get_f64("end_x"))
            .collect();
        assert_eq!(real_end.len(), 1, "真报文里 1 条 FunctionPoints");
        assert_eq!(
            real_end[0].to_bits(),
            4.988566611566738_f64.to_bits(),
            "真回放里那一发的 end_x（逐位）"
        );
        // 真报文里"爆炸点 x == end_x"（同一发）—— 与 `docs/06` 的爆炸点规则一致
        let expl: Vec<f64> = replay.msgs[batches[0].start..]
            .iter()
            .filter(|m| m.kind == "EffectInfo" && m.get_str("effect_type").as_deref() == Some("ExplosionEffect"))
            .filter_map(|m| m.get_f64("pos_x"))
            .collect();
        assert_eq!(expl.len(), 1, "真报文里 1 条爆炸特效");
        assert_eq!(real_end[0].to_bits(), expl[0].to_bits(), "真报文：爆炸点 x == end_x（逐位）");
        assert!(Msg::parse_wire("{\"TickReply\":{\"current_tick\":5}}").is_ok());
    }

    // 正对照（反向）：这条轴确实在"比东西" —— 挖洞点必须真的被比到过，
    // 否则"逐位相同"可能只是"没比较"（§30.5 的正对照 ①②）。
    assert!(p.destroy_compared > 0, "样本里应当有撞障碍的批（挖洞点要真的被比过）");
    assert_eq!(p.destroy_equal, p.destroy_compared, "挖洞点也必须逐位相同");
    // DiffEq 批**真的进了分母**（2026-11-08 起）：既要被比到过，又要逐位相同。
    // 这两条是防空转的：`diff_eq_shots == 0` 说明样本里没有 DiffEq 局，
    // 那样"DiffEq 也逐位相同"就是一句没被检验的话（`docs/06-verification.md` (6-33.4)）。
    assert!(
        p.diff_eq_batches > 0,
        "样本里应当有一份 DiffEq 回放（`diff_eq_batches > 0`）"
    );
    assert!(
        p.diff_eq_shots > 0 && p.diff_eq_shots < p.shots,
        "DiffEq 发数必须 > 0 且小于总发数（实际 {} / {}）",
        p.diff_eq_shots,
        p.shots
    );
}

/// 全语料：`GW2_PARITY_FULL=1` 时跑（约 1080 批 / 1290 发；debug 下很慢，默认不跑）。
#[test]
#[cfg_attr(not(gw2_full_parity), ignore = "full replay parity requires GW2_PARITY_FULL=1")]
fn full_corpus_parity_matches_the_documented_command() {
    let dir = gw2_re::replay_corpus();
    let frozen = gw2_re::frozen_replay_counts(&dir);
    let paths = gw2_re::checked_replay_files(&dir, frozen.as_ref());
    let mut p = Parity::default();
    let (mut empty, mut no_window, mut no_shots, mut fired) = (0, 0, 0, 0);
    for path in &paths {
        let (files, shots) = (p.files, p.shots);
        let events = compare(path, &mut p, frozen.as_ref());
        if events == 0 {
            empty += 1;
        } else if p.files == files {
            no_window += 1;
        } else if p.shots == shots {
            no_shots += 1;
        } else {
            fired += 1;
        }
    }
    let label = if frozen.is_some() { "全语料" } else { "自备语料" };
    println!(
        "[{label}] 读入 {} 份，零事件 {empty}，非空无完整结算窗 {no_window}，有窗无发射 {no_shots}，有发射 {fired}",
        paths.len()
    );
    report(label, &p);
    assert!(p.shots > 0, "no replay shots compared");
    if frozen.is_some() {
        assert_eq!((empty, no_window, no_shots, fired), (2, 113, 4, 282));
        assert_eq!((p.files, p.batches, p.shots), (286, 1080, 1290));
        assert_eq!((p.diff_eq_batches, p.diff_eq_shots), (515, 550));
        assert_eq!((p.destroy_compared, p.explosion_compared), (349, 1290));
    }
    assert!(p.mismatches_total == 0, "全语料必须逐位相同");
    assert_eq!(p.shots_identical, p.shots);
    assert_eq!(p.destroy_equal, p.destroy_compared);
    assert_eq!(p.explosion_equal, p.explosion_compared);
}

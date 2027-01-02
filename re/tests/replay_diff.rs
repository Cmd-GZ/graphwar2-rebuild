//! 回放消息级对拍的验收（`re/docs/06-verification.md` §4、§562）。
//!
//! 四条硬要求（任务给的三条 + 一条自证）：
//!
//! 1. **一条完整回放**能从头跑到尾、不报错，并且逐批判定为一致；
//! 2. **人为构造一处字段差异** ⇒ 比对器必须**指名道姓**报出来（负样本）；
//! 3. **批内顺序**按声明口径处理：内容相同、顺序打乱 ⇒ 仍算内容命中，
//!    但顺序判定失败；跨批的顺序改动则必须算失败；
//! 4. 口径里声明排除的东西（tick / `effect_id` 绝对值 / 我方不产的消息）
//!    确实被排除 —— 否则"全绿"是假的。
//!
//! 本地语料取自冻结快照或 `GW2_REPLAY_DIR`（只读、不入库），
//! 所以本文件自带一份**合成回放**：它的结算批由我们自己的 `Match::fire` 生成，
//! 保证"期望值"与"我方预测"在构造上一致 —— 然后只改一个字节，看比对器抓不抓得到。

use gw2_rebuild::_scaffold::offline_match::Match;
use gw2_rebuild::_scaffold::replaydiff::{
    compare_batch, compare_msg, gz, run_dir, run_file, CorpusReport, DiffClass, Msg, Policy, Replay,
};
use gw2_rebuild::_scaffold::server::RoomState;
use gw2_rebuild::_scaffold::shot_settle::Target;

fn room() -> RoomState {
    RoomState {
        room_name: "Graphwar Game".into(),
        game_state: "Setup".into(),
        axis_mode: "EveryUnit".into(),
        function_mode: "NormalFunction".into(),
        turn_mode: "SequentialTurns".into(),
        time_mode: "Timer1m".into(),
    }
}

/// 合成回放的**前段**（开局的输入态）。这些全是我方的"输入"，不是预测目标。
const SETUP: &[&str] = &[
    r#"{"event":{"GameStateInfo":{"game_state":"Setup"}},"tick":1}"#,
    r#"{"event":{"TurnModeInfo":{"turn_mode":"SequentialTurns"}},"tick":1}"#,
    r#"{"event":{"AxisModeInfo":{"axis_mode":"EveryUnit"}},"tick":1}"#,
    r#"{"event":{"FunctionModeInfo":{"function_mode":"NormalFunction"}},"tick":1}"#,
    r#"{"event":{"TimeModeInfo":{"time_mode":"Timer1m"}},"tick":1}"#,
    r#"{"event":{"ClearObstacles":{}},"tick":2}"#,
    r#"{"event":{"AddObstacle":{"pos_x":0.0,"pos_y":5.0,"radius":2.0}},"tick":2}"#,
    r#"{"event":{"PlayerInfo":{"player_id":100,"connection_id":99}},"tick":2}"#,
    r#"{"event":{"TeamInfo":{"entity_id":100,"team":"Team1"}},"tick":2}"#,
    r#"{"event":{"SoldierInfo":{"soldier_id":101,"player_id":100}},"tick":2}"#,
    r#"{"event":{"TeamInfo":{"entity_id":101,"team":"Team1"}},"tick":2}"#,
    r#"{"event":{"SoldierInfo":{"soldier_id":201,"player_id":200}},"tick":2}"#,
    r#"{"event":{"TeamInfo":{"entity_id":201,"team":"Team2"}},"tick":2}"#,
    r#"{"event":{"PosInfo":{"entity_id":101,"pos_x":-10.0,"pos_y":-2.0,"radius":0.5}},"tick":2}"#,
    r#"{"event":{"PosInfo":{"entity_id":201,"pos_x":10.0,"pos_y":2.0,"radius":0.5}},"tick":2}"#,
    r#"{"event":{"LifeInfo":{"entity_id":101,"alive":true}},"tick":2}"#,
    r#"{"event":{"LifeInfo":{"entity_id":201,"alive":true}},"tick":2}"#,
    r#"{"event":{"FunctionInfo":{"owner_id":101,"function":"0.00","corrected_function":null}},"tick":3}"#,
    r#"{"event":{"TurnInfo":{"player_id":100,"soldier_id":101}},"tick":4}"#,
    r#"{"event":{"EndOfTurnInfo":{"end_of_turn_tick":3604,"time_mode":"Timer1m"}},"tick":4}"#,
    r#"{"event":{"GameStateInfo":{"game_state":"WaitingForFunctions"}},"tick":4}"#,
];

/// 用**我们自己的实现**生成一条开火报文链，包成回放的一批。
///
/// 这样"回放"与"预测"在构造上必然一致（同一份 `Match::fire`），
/// 于是任何差异都只可能来自我们接下来做的那一处人为改动。
fn fire_batch(owner: i64, text: &str, x0: f64, y0: f64, flip: bool, tick: i64) -> Vec<String> {
    let mut m = Match::new(
        room(),
        vec![(0.0, 5.0, 2.0)],
        vec![
            Target { id: 101, x: -10.0, y: -2.0, radius: 0.5 },
            Target { id: 201, x: 10.0, y: 2.0, radius: 0.5 },
        ],
        (tick, 0),
    );
    let mut out = vec![format!(
        r#"{{"event":{{"FunctionFire":{{"soldier_id":{owner}}}}},"tick":{tick}}}"#
    )];
    for w in m.fire(owner, text, x0, y0, flip, 0) {
        // 回放的记录域里没有这两条（见 `Policy::unobserved_kinds`），
        // 合成回放也不该有 —— 否则"合成语料"与"真语料"不是同一个形状。
        if w.contains("\"LifeQueuedDeath\"") || w.contains("\"QueueDestroyObstacle\"") {
            continue;
        }
        out.push(format!(r#"{{"event":{w},"tick":{tick}}}"#));
    }
    out
}

fn replay_text(window: &[String]) -> String {
    let mut lines: Vec<String> = SETUP.iter().map(|s| s.to_string()).collect();
    lines.extend(window.iter().cloned());
    lines.push(r#"{"event":{"TurnCountInfo":{"turn_count":1}},"tick":5000}"#.into());
    lines.join("\n") + "\n"
}

fn tmpdir() -> std::path::PathBuf {
    let d = std::path::PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join("replay_diff");
    std::fs::create_dir_all(&d).unwrap();
    d
}

fn write_replay(name: &str, text: &str) -> std::path::PathBuf {
    let p = tmpdir().join(name);
    std::fs::write(&p, text).unwrap();
    p
}

fn baseline_window() -> Vec<String> {
    fire_batch(101, "0.00", -10.0, -2.0, false, 3600)
}

// ---------------------------------------------------------------------------
// ① 一条完整回放跑通，且逐批一致
// ---------------------------------------------------------------------------

#[test]
fn corpus_counts_only_closed_scored_replays_as_clean() {
    let d = tmpdir().join("corpus_counts");
    std::fs::create_dir_all(&d).unwrap();
    let base = replay_text(&baseline_window());
    let start = r#"{"event":{"GameStateInfo":{"game_state":"CalculatingResults"}},"tick":5001}"#;
    let end = r#"{"event":{"GameStateInfo":{"game_state":"ExecutingResults"}},"tick":5002}"#;
    std::fs::write(d.join("clean"), &base).unwrap();
    std::fs::write(d.join("partial"), format!("{base}{start}\n")).unwrap();
    std::fs::write(d.join("empty"), replay_text(&[start.into(), end.into()])).unwrap();
    std::fs::write(d.join("no_shot"), replay_text(&[])).unwrap();
    std::fs::write(d.join("new_calculation"), replay_text(&[start.into(), start.into(), end.into()])).unwrap();
    for name in ["SHA256SUMS", "MANIFEST.tsv", "not_a_replay"] {
        std::fs::write(d.join(name), "not a JSON event\n").unwrap();
    }
    let report = run_dir(&d, &Policy::default(), 0);
    let totals = report.total();
    assert_eq!((totals.files, report.manifests, totals.files_with_error), (6, 2, 1));
    assert_eq!((totals.files_scored, totals.files_clean, totals.files_with_divergence), (2, 1, 0));
    assert_eq!((totals.batches, totals.empty_batches, totals.unclosed), (4, 2, 2));
    let p = report.files.iter().find(|f| f.name == "partial").unwrap();
    assert_eq!((p.scored_batches, p.unclosed), (1, 1));
}

#[test]
fn counter_only_failure_cannot_be_clean() {
    let p = write_replay("counter", &replay_text(&baseline_window()));
    let mut file = run_file(&p, &Policy::default(), 0);
    assert_eq!(file.counter_ok, 1);
    assert!(file.first.is_none());
    file.counter_ok = 0;
    let totals = CorpusReport { files: vec![file], ..Default::default() }.total();
    assert_eq!((totals.files_clean, totals.files_with_divergence), (0, 1));
}

#[test]
fn positional_and_named_coordinates_keep_negative_zero() {
    for wire in [
        r#"{"FunctionPoints":[519,-0,0,-0.0]}"#,
        r#"{"FunctionPoints":{"owner_id":519,"start_x":-0,"start_y":0,"end_x":-0.0}}"#,
    ] {
        let msg = Msg::parse_wire(wire).unwrap();
        assert_eq!(msg.get_f64("start_x").unwrap().to_bits(), (-0.0f64).to_bits());
        assert_eq!(msg.get_f64("start_y").unwrap().to_bits(), 0.0f64.to_bits());
        assert_eq!(msg.get_f64("end_x").unwrap().to_bits(), (-0.0f64).to_bits());
        assert_eq!(msg.canonical(), wire);
    }
}

#[test]
fn complete_replay_runs_and_matches() {
    let p = write_replay("clean", &replay_text(&baseline_window()));
    let rep = run_file(&p, &Policy::default(), 8);
    assert!(rep.error.is_none(), "不该报错: {:?}", rep.error);
    assert_eq!(rep.batches, 1, "应当切出 1 个结算批");
    assert_eq!(rep.scored_batches, 1);
    assert_eq!(rep.shots, 1);
    assert_eq!(rep.content_ok, 1, "内容应当命中；第一分歧 = {:?}", rep.first);
    assert_eq!(rep.order_ok, 1, "顺序应当命中；第一分歧 = {:?}", rep.first);
    assert_eq!(rep.kind_seq_ok, 1);
    assert!(rep.first.is_none(), "不该有分歧: {:?}", rep.first);
}

#[test]
fn replay_rows_require_one_event_and_one_integer_tick() {
    let good = r#"{"tick":0,"event":{"Example":{}}}"#;
    assert_eq!(Msg::parse_line(good).unwrap().tick, 0);
    for bad in [
        r#"{"event":{"Example":{}}}"#,
        r#"{"event":{"Example":{}},"tick":"0"}"#,
        r#"{"event":{"Example":{}},"tick":1,"tick":2}"#,
        r#"{"event":{"Example":{}},"event":{"Other":{}},"tick":0}"#,
        r#"{"event":{"Example":{}},"tick":01}"#,
        r#"{"event":{"Example":{}},"tick":0}{}"#,
    ] {
        let raw = format!("{good}\n{bad}\n");
        assert!(Replay::from_bytes(raw.as_bytes()).is_err(), "{bad}");
    }
}

#[test]
fn sequence_payloads_cannot_conceal_a_different_endpoint() {
    let policy = Policy::default();
    let before = Msg::parse_wire(r#"{"FunctionPoints":[519,0.0,1.0,2.0]}"#).unwrap();
    let after = Msg::parse_line(r#"{"event":{"FunctionPoints":[519,0.0,1.0,3.0]},"tick":12}"#).unwrap();
    let mapping = Msg::parse_line(
        r#"{"tick":12,"event":{"FunctionPoints":{"owner_id":519,"start_x":0.0,"start_y":1.0,"end_x":3.0}}}"#,
    ).unwrap();
    let diffs = compare_msg(&before, &after, &policy);
    assert_eq!(diffs.len(), 1);
    assert_eq!(diffs[0].path, "FunctionPoints.end_x");
    let verdict = compare_batch(&[before], std::slice::from_ref(&after), &policy, 5);
    assert!(!verdict.content_ok && !verdict.order_ok);
    assert_eq!((verdict.unproduced, verdict.unobserved), (0, 0));
    assert_eq!(after.body_raw, "[519,0.0,1.0,3.0]");
    assert!(compare_msg(&mapping, &after, &policy).is_empty());
    assert!(compare_batch(&[mapping], &[after], &policy, 5).content_ok);
}

#[test]
fn payload_shapes_preserve_spelling_and_optional_field_presence() {
    let policy = Policy::default();
    let text = r#"{"FunctionPoints":[519,0.0,1.0,3e0]}"#;
    let m = Msg::parse_wire(text).unwrap();
    assert_eq!(m.canonical(), text);
    assert_eq!(m.get("end_x").unwrap().raw, "3e0");
    let object = Msg::parse_wire(r#"{"TurnLimitInfo":{"extra":1,"turn_limit":null}}"#).unwrap();
    assert_eq!(object.body[0].name, "extra");
    let missing = Msg::parse_wire(r#"{"TurnLimitInfo":{}}"#).unwrap();
    let null = Msg::parse_wire(r#"{"TurnLimitInfo":[null]}"#).unwrap();
    assert!(!compare_msg(&missing, &null, &policy).is_empty());
    assert!(Msg::parse_wire(r#"{"ClearObstacles":[]}"#).is_ok());
    for bad in [
        r#"{"TurnLimitInfo":[]}"#, r#"{"TurnLimitInfo":[1,2]}"#, r#"{"Unknown":[]}"#,
        r#"{"ClearObstacles":null}"#, r#"{"FunctionPoints":false}"#,
    ] {
        assert!(Msg::parse_wire(bad).is_err(), "{bad}");
        let wrapped = format!(r#"{{"event":{bad},"tick":12}}"#);
        assert!(Msg::parse_line(&wrapped).is_err(), "{bad}");
    }
}

#[test]
fn typed_unit_enums_cover_nested_alternates_in_all_nine_fields() {
    use gw2_rebuild::graphwar_replay_reader::parse_event_line;

    let events: Vec<_> = include_str!("../fixtures/event_layout_truth.jsonl").lines().map(|line| {
        let row: serde_json::Value = serde_json::from_str(line).unwrap();
        Msg::parse_wire(row["event"].as_str().unwrap()).unwrap()
    }).collect();
    let enums: Vec<serde_json::Value> = include_str!("../fixtures/enum_codecs.jsonl")
        .lines().map(|line| serde_json::from_str(line).unwrap()).collect();
    let mut checked = 0;
    for (tag, key, ty) in [
        ("TeamInfo", "team", "GraphwarTeam"),
        ("GameStateInfo", "game_state", "GraphwarGameState"),
        ("EffectInfo", "effect_type", "EffectType"),
        ("EntityEffectInfo", "effect_type", "EffectType"),
        ("AxisModeInfo", "axis_mode", "AxisMode"),
        ("FunctionModeInfo", "function_mode", "FunctionMode"),
        ("TurnModeInfo", "turn_mode", "TurnMode"),
        ("TimeModeInfo", "time_mode", "TimeMode"),
        ("EndOfTurnInfo", "time_mode", "TimeMode"),
    ] {
        let schema = events.iter().find(|m| m.kind == tag).unwrap();
        let row = enums.iter().find(|r| r["kind"] == "enum" && r["name"] == ty).unwrap();
        for variant in row["variants"].as_array().unwrap() {
            let object = format!("{{{variant}:null}}");
            let mut fields = Vec::new();
            let mut values = Vec::new();
            for f in &schema.body {
                let raw = if f.name == key { &object } else { &f.val.raw };
                fields.push(format!(r#""{}":{}"#, f.name, raw));
                values.push(raw.as_str());
            }
            for body in [format!("{{{}}}", fields.join(",")), format!("[{}]", values.join(","))] {
                let line = format!(r#"{{"event":{{"{tag}":{body}}},"tick":1}}"#);
                let projected = Msg::parse_line(&line).unwrap();
                assert_eq!(projected.get_str(key).as_deref(), variant.as_str(), "{line}");
                assert_eq!(projected.get(key).unwrap().raw, object);
                let normalized = parse_event_line(&line).unwrap().to_json_line();
                assert_eq!(Msg::parse_line(&normalized).unwrap().get(key).unwrap().raw, variant.to_string());
                checked += 1;
            }
        }
    }
    assert_eq!(checked, 76);
}

#[test]
fn unit_enum_objects_keep_shot_direction_and_observed_effects() {
    use gw2_rebuild::_scaffold::replaydiff::split_batches;

    let replay = Replay::from_bytes(br#"{"event":{"TeamInfo":[519,{"Team2":null}]},"tick":100}
{"event":{"GameStateInfo":[{"CalculatingResults":null}]},"tick":101}
{"event":{"FunctionInfo":[519,"x",null]},"tick":102}
{"event":{"FunctionPoints":[519,1.0,2.0,3.0]},"tick":103}
{"event":{"FunctionActive":[519,169]},"tick":104}
{"event":{"EffectInfo":[7,3.0,4.0,{"ExplosionEffect":null},169]},"tick":105}
{"event":{"GameStateInfo":{"game_state":{"ExecutingResults":null}}},"tick":106}"#).unwrap();
    let batches = split_batches(&replay);
    assert_eq!(batches.len(), 1);
    assert_eq!(batches[0].shots.len(), 1);
    assert!(batches[0].shots[0].flip);
    let effect = &replay.msgs[5];
    let policy = Policy::default();
    let verdict = compare_batch(&[], std::slice::from_ref(effect), &policy, 5);
    assert_eq!(verdict.unproduced, 0);
    assert!(!verdict.content_ok);
    let flat = Msg::parse_wire(r#"{"EffectInfo":[7,3.0,4.0,"ExplosionEffect",169]}"#).unwrap();
    assert_eq!(effect.get_str("effect_type"), flat.get_str("effect_type"));
    let diffs = compare_msg(&flat, effect, &policy);
    assert_eq!(diffs.len(), 1);
    assert_eq!(diffs[0].path, "EffectInfo.effect_type");
}

#[test]
fn enum_object_recognition_stays_scoped_to_its_field_and_type() {
    for bad in [
        r#"{"TeamInfo":[519,{"DeathEffect":null}]}"#,
        r#"{"TeamInfo":[519,{"Team1":null,"Team2":null}]}"#,
        r#"{"TeamInfo":[519,{"Team2":false}]}"#,
        r#"{"Unknown":{"team":{"Team2":null}}}"#,
    ] {
        assert!(Msg::parse_wire(bad).unwrap().get_str("team").is_none(), "{bad}");
    }
    let msg = Msg::parse_wire(r#"{"FunctionInfo":[519,{"Team2":null},null]}"#).unwrap();
    assert!(msg.get_str("function").is_none());
}
#[test]
fn positional_replay_rows_follow_the_recorded_field_order() {
    use gw2_rebuild::graphwar_game_recorder::EventInfo;

    let mut seen = std::collections::BTreeSet::new();
    for row in include_str!("../fixtures/event_layout_truth.jsonl").lines() {
        let sample: serde_json::Value = serde_json::from_str(row).unwrap();
        let object = sample["event"].as_str().unwrap();
        let mapped = Msg::parse_wire(object).unwrap();
        assert!(seen.insert(mapped.kind.clone()));
        let fields = mapped.body.iter().map(|f| f.val.raw.as_str()).collect::<Vec<_>>().join(",");
        let wire = format!(r#"{{"{}":[{}]}}"#, mapped.kind, fields);
        let line = format!("[{wire},4294967295]");
        let event = Msg::parse_line(&line).unwrap();
        assert_eq!(event.tick, i64::from(u32::MAX));
        assert_eq!(event.kind, mapped.kind);
        assert_eq!(event.body, mapped.body, "{wire}");
        assert_eq!(event.canonical(), wire);
        let original = format!(r#"{{"event":{object},"tick":4294967295}}"#);
        let expected: EventInfo = serde_json::from_str(&original).unwrap();
        assert_eq!(serde_json::from_str::<EventInfo>(&line).unwrap(), expected, "{wire}");
    }
    assert_eq!(seen.len(), 74);
}

#[test]
fn replay_tick_is_unsigned_even_when_coordinates_are_floats() {
    use gw2_rebuild::graphwar_game_recorder::EventInfo;

    let event = r#"{"TeamInfo":[519,"Team2"]}"#;
    for tick in ["-1", "-0", "4294967296", "1.0", "0e0", "null", "true"] {
        for text in [format!("[{event},{tick}]"), format!(r#"{{"event":{event},"tick":{tick}}}"#)] {
            assert!(serde_json::from_str::<EventInfo>(&text).is_err(), "{text}");
            assert!(Msg::parse_line(&text).is_err(), "{text}");
        }
    }
    for text in ["[]".to_owned(), format!("[{event}]"), format!("[{event},1,2]"), format!("[1,{event}]")] {
        assert!(Msg::parse_line(&text).is_err(), "{text}");
    }
    let extra = format!(r#"{{"event":{event},"tick":0,"other":true}}"#);
    assert!(serde_json::from_str::<EventInfo>(&extra).is_ok());
    assert!(Msg::parse_line(&extra).is_err());
}

#[test]
fn plain_jsonl_and_gzip_both_load() {
    let text = replay_text(&baseline_window());
    let plain = Replay::from_bytes(text.as_bytes()).expect("裸 JSONL");
    assert!(!plain.gzipped);
    assert_eq!(plain.msgs.len(), text.lines().filter(|l| !l.trim().is_empty()).count());
}

// ---------------------------------------------------------------------------
// ② 人为构造一处字段差异 ⇒ 必须报出来（负样本）
// ---------------------------------------------------------------------------

#[test]
fn single_field_difference_is_reported() {
    let good = baseline_window();
    // 找 `FunctionPoints` 那条，把 end_x 改掉 0.25
    let mut bad = good.clone();
    let idx = bad
        .iter()
        .position(|l| l.contains("\"FunctionPoints\""))
        .expect("合成批里必须有 FunctionPoints");
    let needle = "\"end_x\":";
    let start = bad[idx].find(needle).expect("end_x 字段") + needle.len();
    let end = bad[idx][start..].find([',', '}']).expect("字段结束") + start;
    let original: f64 = bad[idx][start..end].parse().expect("end_x 应是数字");
    bad[idx].replace_range(start..end, &format!("{}", original + 0.25));

    let p = write_replay("bad_end_x", &replay_text(&bad));
    let rep = run_file(&p, &Policy::default(), 8);
    let first = rep.first.as_ref().expect("-0.25 的差异必须被抓到");
    assert_eq!(first.diff.path, "FunctionPoints.end_x", "要指名到字段");
    assert_eq!(rep.content_ok, 0, "内容不得判为命中");
    let ours: f64 = first.diff.ours.parse().unwrap();
    let obs: f64 = first.diff.observed.parse().unwrap();
    assert!((obs - ours - 0.25).abs() < 1e-12, "差异值要对得上: {ours} vs {obs}");

    let quiet = run_file(&p, &Policy::default(), 0);
    assert!(quiet.diff_counts.is_empty());
    assert_eq!(quiet.first.as_ref().unwrap().diff.path, first.diff.path);
    let totals = CorpusReport { files: vec![quiet], ..Default::default() }.total();
    assert_eq!((totals.files_clean, totals.files_with_divergence), (0, 1));
}

/// 数值**格式**差异（`10` vs `10.0`）要报成"数值格式"，而不是"值不同"。
#[test]
fn numeric_format_difference_is_classified_separately() {
    let policy = Policy::default();
    let a = Msg::parse_wire(r#"{"FunctionPoints":{"owner_id":1,"start_x":1.0,"start_y":2.0,"end_x":10.0}}"#).unwrap();
    let b = Msg::parse_wire(r#"{"FunctionPoints":{"owner_id":1,"start_x":1,"start_y":2,"end_x":10}}"#).unwrap();
    let d = compare_msg(&a, &b, &policy);
    assert_eq!(d.len(), 3, "三个浮点字段都应报出: {d:?}");
    for f in &d {
        assert!(
            matches!(f.class, gw2_rebuild::_scaffold::replaydiff::DiffClass::NumericFormat),
            "{} 应当是格式差异: {:?}",
            f.path,
            f.class
        );
    }
    // 反过来：真正的值差异不能算成格式
    let c = Msg::parse_wire(r#"{"FunctionPoints":{"owner_id":1,"start_x":1.0,"start_y":2.0,"end_x":10.5}}"#).unwrap();
    let d2 = compare_msg(&a, &c, &policy);
    assert!(d2.iter().all(|f| !matches!(f.class, gw2_rebuild::_scaffold::replaydiff::DiffClass::NumericFormat)));
}

/// 字段顺序也要算差异。
#[test]
fn field_order_difference_is_reported() {
    let policy = Policy::default();
    let a = Msg::parse_wire(r#"{"LifeQueuedDeath":{"entity_id":7,"tick":9}}"#).unwrap();
    let b = Msg::parse_wire(r#"{"LifeQueuedDeath":{"tick":9,"entity_id":7}}"#).unwrap();
    let d = compare_msg(&a, &b, &policy);
    assert!(
        d.iter().any(|f| matches!(f.class, gw2_rebuild::_scaffold::replaydiff::DiffClass::FieldOrder)),
        "字段顺序不同必须报 FieldOrder: {d:?}"
    );
}

// ---------------------------------------------------------------------------
// ③ 批内顺序：按口径判定
// ---------------------------------------------------------------------------

/// 同一批内把两条**同 kind** 的报文换序：内容（多重集）仍命中，顺序不算命中。
#[test]
fn order_inside_batch_is_multiset_by_declared_policy() {
    // 两发，用两条不同 owner 的 FunctionInfo 造一个"同 kind 块"
    let a = Msg::parse_wire(r#"{"FunctionInfo":{"owner_id":1,"function":"0.00","corrected_function":"0.00 + 1.000"}}"#).unwrap();
    let b = Msg::parse_wire(r#"{"FunctionInfo":{"owner_id":2,"function":"0.00","corrected_function":"0.00 + 2.000"}}"#).unwrap();
    let policy = Policy::default();
    let observed = vec![a.clone(), b.clone()];
    let ours_swapped = vec![b, a];
    let v = compare_batch(&ours_swapped, &observed, &policy, 8);
    assert!(v.content_ok, "批内顺序变动应保留多重集");
    assert!(!v.order_ok, "顺序不同必须如实报出来（只是不算内容失败）");
    assert!(v
        .diffs
        .iter()
        .any(|d| matches!(d.class, gw2_rebuild::_scaffold::replaydiff::DiffClass::MessageOrder)));
}

/// 明细数只限制报告长度。前一块仅有次序差，后一块才有实际内容差。
#[test]
fn diff_budget_never_hides_later_blocks() {
    let policy = Policy::default();
    let a = Msg::parse_wire(r#"{"FunctionInfo":{"owner_id":1}}"#).unwrap();
    let b = Msg::parse_wire(r#"{"FunctionInfo":{"owner_id":2}}"#).unwrap();
    let end = Msg::parse_wire(r#"{"FunctionPoints":{"end_x":-1.0}}"#).unwrap();
    let changed = Msg::parse_wire(r#"{"FunctionPoints":{"end_x":-1.5}}"#).unwrap();
    let observed = [a.clone(), b.clone(), end];
    let swapped = [b, a, changed];
    for limit in [0, 1, 16] {
        let v = compare_batch(&swapped, &observed, &policy, limit);
        assert!(!v.content_ok && !v.order_ok && v.kind_seq_ok);
        assert_eq!(v.diffs.len(), limit.min(2));
        assert!(matches!(v.first.as_ref().map(|d| &d.class), Some(DiffClass::MessageOrder)));
        let ok = compare_batch(&observed, &observed, &policy, limit);
        assert!(ok.content_ok && ok.order_ok && ok.diffs.is_empty() && ok.first.is_none());
    }
}

/// 跨批的顺序改动（把两批的内容互换）必须算**内容**失败，不能被多重集口径放过。
#[test]
fn order_across_batches_is_a_real_failure() {
    // 两批：第 2 批换一个函数（不同的 corrected 文本），然后把两批里的
    // 修正 `FunctionInfo` 交换 —— 这是**跨批**的顺序改动。
    let b1 = baseline_window();
    // 注意：**常数函数之间没有区别** —— 修正项 `c = y0 - f(x0)` 会把它们
    // 全部拉回射手那条水平线（`f(x)+c` 恒等于 y0）。所以要选一条真正不同的曲线。
    let b2 = fire_batch(101, "x/10", -10.0, -2.0, false, 3700);
    // 拼成"两批"的回放：setup + b1 + b2
    let mut lines: Vec<String> = SETUP.iter().map(|s| s.to_string()).collect();
    lines.extend(b1.iter().cloned());
    lines.extend(b2.iter().cloned());
    let two_batches = lines.join("\n") + "\n";
    let p_ok = write_replay("two_batches_ok", &two_batches);
    let rep_ok = run_file(&p_ok, &Policy::default(), 8);
    assert_eq!(rep_ok.batches, 2, "应当切出两批");
    assert_eq!(rep_ok.content_ok, 2, "两批都该命中: {:?}", rep_ok.first);

    // 交换两批里的 `FunctionInfo`（跨批顺序变化）
    let mut swapped = lines.clone();
    let corrected = |l: &String| l.contains("\"FunctionInfo\"") && !l.contains("\"corrected_function\":null");
    let i1 = swapped.iter().position(|l| corrected(l)).expect("合成批里应有修正后的 FunctionInfo");
    let i2 = swapped.iter().rposition(|l| corrected(l)).expect("两批各有一条");
    assert_ne!(i1, i2, "要交换的是两批里的两条");
    swapped.swap(i1, i2);
    let p_bad = write_replay("two_batches_swapped", &(swapped.join("\n") + "\n"));
    let rep_bad = run_file(&p_bad, &Policy::default(), 8);
    assert!(
        rep_bad.content_ok < 2,
        "跨批换序必须被算成失败（内容不再是多重集问题，而是输入与几何对不上）"
    );
    assert!(rep_bad.first.is_some(), "要给出一处具体分歧");

}

// ---------------------------------------------------------------------------
// ④ 口径里声明排除的东西，确实被排除
// ---------------------------------------------------------------------------

#[test]
fn declared_exclusions_are_really_excluded() {
    let policy = Policy::default();

    // (a) tick 字段：值不同 ⇒ 不算差异
    let a = Msg::parse_wire(r#"{"FunctionActive":{"owner_id":5,"active_tick":100}}"#).unwrap();
    let b = Msg::parse_wire(r#"{"FunctionActive":{"owner_id":5,"active_tick":999}}"#).unwrap();
    assert!(compare_msg(&a, &b, &policy).is_empty(), "tick 字段按口径不比");

    // (b) effect_id 绝对值：不比，但结构（严格递增）要比
    let c = Msg::parse_wire(r#"{"EffectInfo":{"effect_id":1,"pos_x":1.0,"pos_y":2.0,"effect_type":"ExplosionEffect","start_tick":7}}"#).unwrap();
    let d = Msg::parse_wire(r#"{"EffectInfo":{"effect_id":900,"pos_x":1.0,"pos_y":2.0,"effect_type":"ExplosionEffect","start_tick":7}}"#).unwrap();
    assert!(compare_msg(&c, &d, &policy).is_empty(), "effect_id 绝对值按口径不比");

    // (c) 「我方不产」的消息被排除并计数，而不是算成失败
    //
    // ⚠️ 2026-11-07：默认 `Policy` 的 `produced_effects` 已从 2 类放宽到 **4 类**
    // （`AshEffect` / `SparkEffect` 也属于我方产生的效果）。
    // 这一小段要测的是"排除机制"本身，所以**局部**收窄到只产 `ExplosionEffect`，
    // 不能再用全局默认值——否则测的是"我们现在产不产 Ash"，不是排除机制。
    let policy = Policy {
        produced_effects: &["ExplosionEffect"],
        ..policy.clone()
    };
    let obs = vec![
        Msg::parse_wire(r#"{"GameStateInfo":{"game_state":"CalculatingResults"}}"#).unwrap(),
        Msg::parse_wire(r#"{"EffectInfo":{"effect_id":5,"pos_x":1.0,"pos_y":2.0,"effect_type":"AshEffect","start_tick":7}}"#).unwrap(),
        Msg::parse_wire(r#"{"EffectInfo":{"effect_id":6,"pos_x":1.0,"pos_y":2.0,"effect_type":"ExplosionEffect","start_tick":7}}"#).unwrap(),
    ];
    let ours = vec![
        Msg::parse_wire(r#"{"GameStateInfo":{"game_state":"CalculatingResults"}}"#).unwrap(),
        Msg::parse_wire(r#"{"EffectInfo":{"effect_id":1,"pos_x":1.0,"pos_y":2.0,"effect_type":"ExplosionEffect","start_tick":7}}"#).unwrap(),
    ];
    let v = compare_batch(&ours, &obs, &policy, 8);
    assert_eq!(v.unproduced, 1, "AshEffect 应当记为「我方不产」，不是分歧");
    assert!(v.content_ok, "排除 AshEffect 之后内容应当命中");

    // (d) 「我方产出但回放不记」的也要排除并计数
    let obs2 = vec![Msg::parse_wire(r#"{"GameStateInfo":{"game_state":"CalculatingResults"}}"#).unwrap()];
    let ours2 = vec![
        Msg::parse_wire(r#"{"GameStateInfo":{"game_state":"CalculatingResults"}}"#).unwrap(),
        Msg::parse_wire(r#"{"LifeQueuedDeath":{"entity_id":7,"tick":9}}"#).unwrap(),
    ];
    let v2 = compare_batch(&ours2, &obs2, &policy, 8);
    assert_eq!(v2.unobserved, 1);
    assert!(v2.content_ok, "LifeQueuedDeath 回放里从来不存在，不能算分歧");
}

#[test]
fn identical_events_at_different_ticks_keep_their_multiplicity() {
    use gw2_rebuild::_scaffold::replaydiff::project_observed;

    let row = |event: &str, tick: u32, array: bool| {
        let line = if array {
            format!("[{event},{tick}]")
        } else {
            format!(r#"{{"event":{event},"tick":{tick}}}"#)
        };
        Msg::parse_line(&line).unwrap()
    };
    for event in [
        r#"{"FunctionInfo":{"owner_id":519,"function":"x","corrected_function":null}}"#,
        r#"{"FunctionInfo":[519,"x",null]}"#,
    ] {
        let ours = Msg::parse_wire(event).unwrap();
        for (left, right) in [(102, 102), (102, 103), (103, 102), (0, u32::MAX), (u32::MAX, 0)] {
            for shapes in 0..4 {
                let observed = [row(event, left, shapes & 1 != 0), row(event, right, shapes & 2 != 0)];
                for collapse_duplicates in [false, true] {
                    let policy = Policy { collapse_duplicates, ..Policy::default() };
                    let fold = collapse_duplicates && left == right;
                    assert_eq!(project_observed(&observed, &policy), observed[..2 - usize::from(fold)]);
                    for budget in [0, 8] {
                        let single = compare_batch(std::slice::from_ref(&ours), &observed, &policy, budget);
                        let both = compare_batch(&[ours.clone(), ours.clone()], &observed, &policy, budget);
                        assert_eq!((single.content_ok, single.order_ok), (fold, fold));
                        assert_eq!((both.content_ok, both.order_ok), (!fold, !fold));
                        assert_eq!(single.collapsed, usize::from(fold));
                        assert_eq!(both.collapsed, single.collapsed);
                        assert!(single.kind_seq_ok && both.kind_seq_ok);
                    }
                }
            }
        }
    }
}

#[test]
fn duplicate_runs_are_local_to_the_projected_sequence() {
    use gw2_rebuild::_scaffold::replaydiff::project_observed;

    let policy = Policy::default();
    let first = Msg::parse_line(r#"[{"FunctionInfo":[519,"x",null]},7]"#).unwrap();
    let excluded = Msg::parse_line(r#"[{"TeamInfo":[519,"Team1"]},7]"#).unwrap();
    assert!(policy.is_unproduced(&excluded));
    let named = Msg::parse_line(
        r#"[{"FunctionInfo":{"owner_id":519,"function":"x","corrected_function":null}},7]"#,
    ).unwrap();
    let later = Msg { tick: 8, ..first.clone() };
    // The excluded row disappears first. A different spelling, a new tick or
    // a later return to a previous tick all start a new run.
    let rows = [
        first.clone(), first.clone(), excluded, first.clone(), named.clone(),
        first.clone(), later.clone(), later.clone(), first.clone(),
    ];
    let expected = [first.clone(), named, first.clone(), later, first];
    assert_eq!(project_observed(&rows, &policy), expected);
    let v = compare_batch(&expected, &rows, &policy, 0);
    assert_eq!((v.unproduced, v.collapsed), (1, 3));
    assert!(v.content_ok && v.order_ok && v.kind_seq_ok);
}

/// 回放里同一 tick 的连续完全重复报文要折叠。
#[test]
fn consecutive_duplicate_messages_are_collapsed() {
    let policy = Policy::default();
    // 用我方**能产**的种类（`LifeInfo` 会被"我方不产"那条口径先排掉）
    let m = Msg::parse_wire(r#"{"GameStateInfo":{"game_state":"ExecutingResults"}}"#).unwrap();
    let obs = vec![m.clone(), m.clone()];
    let ours = vec![m];
    let v = compare_batch(&ours, &obs, &policy, 8);
    assert_eq!(v.collapsed, 1, "重复的一条应当被折叠计数");
}

// ---------------------------------------------------------------------------
// gzip 解码器（回放是 gzip；本 crate 零依赖，所以自带一个）
// ---------------------------------------------------------------------------

#[test]
fn gunzip_matches_a_real_dynamic_huffman_stream() {
    // 系统 gzip 压出来的 221 字节（三行 JSON），动态 Huffman 块
    const GZ: &[u8] = &[
        0x1f, 0x8b, 0x08, 0x00, 0x00, 0x00, 0x00, 0x00, 0x02, 0xff, 0xab, 0x56, 0x4a, 0x2d, 0x4b,
        0xcd, 0x2b, 0x51, 0xb2, 0xaa, 0x56, 0x72, 0x4f, 0xcc, 0x4d, 0x0d, 0x2e, 0x49, 0x2c, 0x49,
        0xf5, 0xcc, 0x4b, 0xcb, 0x07, 0x09, 0xa4, 0x03, 0x05, 0xe2, 0x8b, 0x41, 0x22, 0x4a, 0x56,
        0x4a, 0xc1, 0xa9, 0x25, 0xa5, 0x05, 0x4a, 0xb5, 0xb5, 0x3a, 0x4a, 0x25, 0x99, 0xc9, 0xd9,
        0x4a, 0x56, 0x86, 0xb5, 0x5c, 0xd5, 0x03, 0xaf, 0xd7, 0x39, 0x27, 0x35, 0xb1, 0xc8, 0x3f,
        0x09, 0xa8, 0x38, 0x39, 0x27, 0xb5, 0x18, 0x28, 0x82, 0x50, 0x68, 0x54, 0xcb, 0x05, 0x00,
        0x3c, 0x09, 0xdf, 0xd5, 0xdd, 0x00, 0x00, 0x00,
    ];
    let out = gz::gunzip(GZ).expect("动态 Huffman 流应当解得开");
    let text = String::from_utf8(out).unwrap();
    assert_eq!(text.lines().count(), 4);
    assert!(text.contains(r#""ClearObstacles":{}"#));
}

#[test]
fn gunzip_rejects_corrupted_streams() {
    // 改掉尾部 CRC：必须报错，而不是悄悄返回坏数据
    const GZ: &[u8] = &[
        0x1f, 0x8b, 0x08, 0x00, 0x00, 0x00, 0x00, 0x00, 0x02, 0xff, 0xab, 0x56, 0x4a, 0x2d, 0x4b,
        0xcd, 0x2b, 0x51, 0xb2, 0xaa, 0x56, 0x72, 0x4f, 0xcc, 0x4d, 0x0d, 0x2e, 0x49, 0x2c, 0x49,
        0xf5, 0xcc, 0x4b, 0xcb, 0x07, 0x09, 0xa4, 0x03, 0x05, 0xe2, 0x8b, 0x41, 0x22, 0x4a, 0x56,
        0x4a, 0xc1, 0xa9, 0x25, 0xa5, 0x05, 0x4a, 0xb5, 0xb5, 0x3a, 0x4a, 0x25, 0x99, 0xc9, 0xd9,
        0x4a, 0x56, 0x86, 0xb5, 0x5c, 0xd5, 0x03, 0xaf, 0xd7, 0x39, 0x27, 0x35, 0xb1, 0xc8, 0x3f,
        0x09, 0xa8, 0x38, 0x39, 0x27, 0xb5, 0x18, 0x28, 0x82, 0x50, 0x68, 0x54, 0xcb, 0x05, 0x00,
        0x3c, 0x09, 0xdf, 0xd5, 0xdd, 0x00, 0x00, 0x01,
    ];
    assert!(gz::gunzip(GZ).is_err(), "CRC 不对必须报错");
}

// ---------------------------------------------------------------------------
// 真实语料上的冒烟（**只读**、可跳过）
// ---------------------------------------------------------------------------

/// 若本机有真回放，取最小的 3 份非空回放跑一遍（只读）。
///
/// 缺少语料时由测试框架标记为忽略。显式运行时须有可读样本。
#[test]
#[cfg_attr(not(gw2_corpus), ignore = "requires GW2_REPLAY_DIR or the frozen replay snapshot")]
fn real_corpus_smoke_if_present() {
    let dir = gw2_re::replay_corpus();
    let mut sized = Vec::new();
    for entry in std::fs::read_dir(&dir).unwrap() {
        let path = entry.unwrap().path();
        if path.is_file()
            && !matches!(
                path.file_name().and_then(|v| v.to_str()),
                Some("SHA256SUMS" | "MANIFEST.tsv")
            )
        {
            sized.push((path.metadata().unwrap().len(), path));
        }
    }
    assert!(!sized.is_empty(), "empty replay corpus");
    sized.sort();
    let mut compared = 0;
    for (n, (_len, p)) in sized.iter().enumerate() {
        let r = Replay::load(p).unwrap_or_else(|e| panic!("第 {n} 份读不了: {e}"));
        assert!(r.gzipped, "真实回放应当是 gzip");
        if r.msgs.is_empty() {
            // 语料里确实有"空回放"（20 字节、解压 0 字节：开了局又立刻退出）
            eprintln!("note: {} 是空回放（0 事件）", p.display());
            continue;
        }
        let rep = run_file(p, &Policy::default(), 4);
        assert!(rep.error.is_none(), "{} 跑出错: {:?}", p.display(), rep.error);
        assert_eq!(rep.msgs, r.msgs.len());
        compared += 1;
        if compared == 3 {
            break;
        }
    }
    assert!(compared > 0, "no replay events compared");
}

/// Native samples ambiguous-a/b have identical received positions but
/// distinct corrections. Neither subsequent outputs nor another batch may
/// change the assignment made from setup.
#[test]
fn replay_placement_uses_one_setup_across_batches() {
    use gw2_rebuild::_scaffold::recording::PlacementPredictor;
    use gw2_rebuild::_scaffold::replaydiff::{Batch, ShotInput};
    let text = "sin(x+23.72311439353351)/(x+23.72311439353351)";
    let pos = r#"{"PosInfo":{"entity_id":101,"pos_x":-23.72311439353351,"pos_y":0.0324569185983119,"radius":0.5}}"#;
    let setup = Msg::parse_wire(pos).unwrap();
    let mut replay = Replay {
        msgs: vec![setup],
        ..Default::default()
    };
    // Even obviously inconsistent result data must not resolve the tie.
    for value in ["invented correction", "different correction"] {
        replay.msgs.push(Msg::parse_wire(&format!(
            r#"{{"FunctionInfo":{{"owner_id":101,"function":"{text}","corrected_function":"{value}"}}}}"#
        )).unwrap());
    }
    assert_eq!(PlacementPredictor::combinations(&replay, 1).unwrap(), 2);
    let make = |index| PlacementPredictor::with_variant(&replay, 1, Policy::default(), index);
    assert!(make(Some(2)).is_err());
    for (index, expected) in [(None, "NaN"), (Some(0), "NaN"), (Some(1), "0.968")] {
        let mut predictor = make(index).unwrap();
        for start in [1, 2] {
            let batch = Batch {
                start,
                end: start,
                tail_end: start + 1,
                shots: vec![ShotInput {
                    owner: 101,
                    x0: -23.72311439353351,
                    y0: 0.0324569185983119,
                    flip: false,
                    text: text.to_owned(),
                }],
            };
            let (messages, counts) = predictor.predict(&batch, start as i64 * 1000).unwrap();
            assert_eq!(counts, [[2, 1]]);
            let info = messages.iter().find(|m| m.kind == "FunctionInfo").unwrap();
            let correction = info.get_str("corrected_function").unwrap();
            assert!(correction.ends_with(expected), "{index:?} {correction}");
        }
    }

    // Out-of-range and non-finite inputs must not be silently coerced
    // to one of the generator's extrema.
    use gw2_rebuild::_scaffold::recording::placement_candidates;
    assert!(placement_candidates(0., false).is_empty());
    assert!(placement_candidates(15., true).is_empty());
    assert!(placement_candidates(f64::NAN, true).is_empty());
}

#[test]
fn counter_diag_reports_adjacent_pairs_skips_and_unreadable_fields() {
    use gw2_rebuild::_scaffold::replaydiff::analyze_side_counters;

    let policy = Policy::default();
    let eff = |id_raw: &str| {
        Msg::parse_wire(&format!(
            r#"{{"EffectInfo":{{"effect_id":{id_raw},"pos_x":1.0,"pos_y":2.0,"effect_type":"ExplosionEffect","start_tick":7}}}}"#
        ))
        .unwrap()
    };

    // 1. Single readable ID -> 0 valid adjacent pairs explicitly reported.
    let one = vec![eff("5")];
    let v_one = compare_batch(&one, &one, &policy, 8);
    assert!(v_one.counter_ok);
    assert_eq!(v_one.counter_diag.ours.effect_slots, 1);
    assert_eq!(v_one.counter_diag.ours.readable_count, 1);
    assert_eq!(v_one.counter_diag.ours.valid_adjacent_pairs, 0);
    assert_eq!(v_one.counter_diag.ours.contiguous_pairs, 0);
    assert!(v_one.counter_diag.ours.skips.is_empty());
    assert_eq!(v_one.counter_diag.ours.unreadable_fields, 0);

    // 2. Contiguous +1 sequence -> 2 valid adjacent pairs, 2 contiguous, 0 skips.
    let contig = vec![eff("10"), eff("11"), eff("12")];
    let v_contig = compare_batch(&contig, &contig, &policy, 8);
    assert!(v_contig.counter_ok);
    assert_eq!(v_contig.counter_diag.observed.valid_adjacent_pairs, 2);
    assert_eq!(v_contig.counter_diag.observed.contiguous_pairs, 2);
    assert!(v_contig.counter_diag.observed.skips.is_empty());

    // 3. Skipped ID (10 -> 13 -> 14) -> strictly increasing (counter_ok=true),
    //    but skip (10, 13) is explicitly surfaced alongside contiguous (13, 14).
    let skipped = vec![eff("10"), eff("13"), eff("14")];
    let v_skip = compare_batch(&contig, &skipped, &policy, 8);
    assert!(v_skip.counter_ok);
    assert_eq!(v_skip.counter_diag.observed.valid_adjacent_pairs, 2);
    assert_eq!(v_skip.counter_diag.observed.contiguous_pairs, 1);
    assert_eq!(v_skip.counter_diag.observed.skips, vec![(10, 13)]);
    assert_eq!(v_skip.counter_diag.observed.unreadable_fields, 0);

    // 4. Unreadable field ("bad", null, -0, or missing effect_id on EffectInfo)
    //    cannot silently inflate counter_ok or hide a jump/drop across the gap.
    let unread_jump = vec![eff("10"), eff("\"bad\""), eff("13")];
    let v_uj = compare_batch(&contig, &unread_jump, &policy, 8);
    assert!(!v_uj.counter_ok, "unreadable effect_id must fail counter_ok");
    assert_eq!(v_uj.counter_diag.observed.effect_slots, 3);
    assert_eq!(v_uj.counter_diag.observed.readable_count, 2);
    assert_eq!(v_uj.counter_diag.observed.valid_adjacent_pairs, 0);
    assert_eq!(v_uj.counter_diag.observed.unreadable_fields, 1);
    assert_eq!(v_uj.counter_diag.observed.unreadable_indices, vec![1]);
    assert_eq!(v_uj.counter_diag.observed.gap_skips, vec![(10, 13)]);

    let unread_drop = vec![eff("10"), eff("null"), eff("9")];
    let v_ud = compare_batch(&contig, &unread_drop, &policy, 8);
    assert!(!v_ud.counter_ok);
    assert_eq!(v_ud.counter_diag.observed.unreadable_fields, 1);
    assert_eq!(v_ud.counter_diag.observed.gap_non_monotonic, vec![(10, 9)]);

    let missing_field = Msg::parse_wire(
        r#"{"EffectInfo":{"pos_x":1.0,"pos_y":2.0,"effect_type":"ExplosionEffect","start_tick":7}}"#,
    )
    .unwrap();
    let neg_zero = eff("-0");
    let refs = [&missing_field, &neg_zero];
    let d_bad = analyze_side_counters(&refs);
    assert!(!d_bad.is_ok());
    assert_eq!(d_bad.unreadable_fields, 2);
    assert_eq!(d_bad.unreadable_indices, vec![0, 1]);

    // 5. Non-monotonic adjacent pair (equal with distinct payload so it is not duplicate-collapsed, and decreasing).
    let eff_at = |id_raw: &str, x: f64| {
        Msg::parse_wire(&format!(
            r#"{{"EffectInfo":{{"effect_id":{id_raw},"pos_x":{x:.1},"pos_y":2.0,"effect_type":"ExplosionEffect","start_tick":7}}}}"#
        ))
        .unwrap()
    };
    let nonmono = vec![eff_at("10", 1.0), eff_at("10", 2.0), eff_at("8", 3.0)];
    let v_nm = compare_batch(&contig, &nonmono, &policy, 8);
    assert!(!v_nm.counter_ok);
    assert_eq!(v_nm.counter_diag.observed.valid_adjacent_pairs, 2);
    assert_eq!(v_nm.counter_diag.observed.non_monotonic_pairs, vec![(10, 10), (10, 8)]);

    // 6. JSON round-trip check.
    let parsed: serde_json::Value = serde_json::from_str(&v_uj.counter_diag.to_json()).unwrap();
    assert_eq!(parsed["observed"]["unreadable_fields"], 1);
    assert_eq!(parsed["observed"]["unreadable_indices"], serde_json::json!([1]));
    assert_eq!(parsed["observed"]["gap_skips"], serde_json::json!([[10, 13]]));
}

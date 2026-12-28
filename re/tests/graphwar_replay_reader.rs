//! `graphwar_replay_reader` 的验收：**文件层**（目录名 + gzip + 逐行 JSON）。
//!
//! 玩家通过 Godot 文件接口读取 gzip。离线入口还可解析明文并返回诊断错误。
//! 二者共用 EventInfo 和逐行解析，空输入的返回类型各自检查。
//!
//! | 测试 | 钉住的东西 | 证据等级 |
//! |---|---|---|
//! | `replay_dir_is_the_literal` | `"user://replays/"` 15 字节、自带斜杠 | **逐位**（arm64 `.rodata 0x19bdef` + `mov w1,#0xf`） |
//! | `replay_file_does_not_double_the_slash` | 拼名不插分隔符 | **逐位**（同上） |
//! | `load_games_keeps_order` | 名字原序、保留空名 | **观测**（`0x3da200` 8 字节步长 + `Vec::from_iter`） |
//! | `load_game_parses_jsonl` | 每行 → `EventInfo{event,tick}` | **观测**（`0x3da714`） |
//! | `load_game_unzips` | gzip 进、文本出 | **观测**（`0x3da48c` GzDecoder） |
//! | `bad_line_is_skipped_not_fatal` | 坏行丢、其余保留 | **观测**（`0x3da684` drop 后回循环头） |
//! | `empty_is_an_error` | 离线接口返回 `Empty` | 仅研究接口 |
//! | `no_clock_in_this_layer` | 本层不推进 tick ⇒ 分工 (b) | **观测**（被调者里无时间函数） |
use gw2_rebuild::_scaffold;
use gw2_rebuild::_scaffold::replay_reader_model::*;
use gw2_rebuild::_scaffold::replay_store::{compress_replay, replay_path};
use gw2_rebuild::graphwar_game_recorder;
use gw2_rebuild::graphwar_replay_reader;

use graphwar_game_recorder::{EventInfo, GraphwarEvent};
use graphwar_replay_reader::*;

/// 一条与真实回放逐字同形的行（`docs/133` §2）。
const LINE_A: &str = r#"{"event":{"FunctionInfo":{"owner_id":635,"function":"(-0.35*(-11.40+x))","corrected_function":null}},"tick":1234}"#;
const LINE_B: &str = r#"{"event":{"Tick":{"current_tick":5}},"tick":1235}"#;

#[test]
fn replay_dir_is_the_literal() {
    assert_eq!(REPLAY_DIR, "user://replays/");
    assert_eq!(REPLAY_DIR.len(), REPLAY_DIR_LEN);
    assert!(REPLAY_DIR.ends_with('/'), "字面量自带结尾斜杠");
    assert_eq!(FILE_MODE_READ, 1);
}

#[test]
fn replay_file_does_not_double_the_slash() {
    assert_eq!(replay_file("1782642754"), "user://replays/1782642754");
    assert_eq!(replay_file(""), "user://replays/");
    // 与 recorder 侧同一口径
    assert_eq!(
        replay_path(1782642754),
        replay_file("1782642754")
    );
}

#[test]
fn load_games_keeps_order() {
    let names = load_games(vec!["1782640919", "1782642754"]);
    assert_eq!(names, vec!["1782640919", "1782642754"]);
    // 离线模型保留上游传入的空名。
    assert_eq!(load_games(vec!["", "a"]), vec!["", "a"]);
    assert!(load_games(Vec::<String>::new()).is_empty());
}

#[test]
fn load_game_parses_jsonl() {
    let text = format!("{LINE_A}\n{LINE_B}\n");
    let evs = load_game_at("user://replays/1782642754", text.as_bytes()).unwrap();
    assert_eq!(evs.len(), 2);
    assert_eq!(evs[0].tick, 1234);
    assert!(matches!(&evs[0].event, GraphwarEvent::FunctionInfo(e) if e.owner_id == 635));
    assert_eq!(evs[0].to_json_line(), LINE_A);
    assert_eq!(evs[1].tick, 1235);
    assert!(matches!(&evs[1].event, GraphwarEvent::Tick(e) if e.current_tick == 5));
    // 名字拼出来的路径不参与解析，但不该 panic
    assert_eq!(
        load_game_bytes("1782642754", text.as_bytes())
            .unwrap()
            .len(),
        2
    );
    assert_eq!(last_tick(&evs), Some(1235));
    assert_eq!(event_names(&evs), vec!["FunctionInfo", "Tick"]);
}

#[test]
fn load_game_unzips() {
    // 明文只走离线诊断入口。
    let text = format!("{LINE_A}\n");
    assert!(!_scaffold::replay_inflate::is_gzip(text.as_bytes()));
    let evs = load_game_at("p", text.as_bytes()).unwrap();
    assert_eq!(evs.len(), 1);

    let gz = gzip_stored(&text);
    assert!(_scaffold::replay_inflate::is_gzip(&gz));
    let evs = load_game_at("p", &gz).unwrap();
    assert_eq!(evs.len(), 1);
    assert!(matches!(&evs[0].event, GraphwarEvent::FunctionInfo(e) if e.owner_id == 635));
}

#[test]
fn bad_line_is_skipped_not_fatal() {
    let text = format!("{LINE_A}\nnot json\n{{\"event\":{{}},\"tick\":1}}\n{LINE_B}\n");
    let evs = load_game_at("p", text.as_bytes()).unwrap();
    assert_eq!(evs.len(), 2, "坏行丢掉，好行保留");
    assert_eq!(evs[0].tick, 1234);
    assert_eq!(evs[1].tick, 1235);
}

#[test]
fn replay_checkpoints_use_the_last_line_even_when_ticks_decrease() {
    use gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer;

    // replay_player_oracle.py checks these streams on both original constructors.
    for ticks in [&[50u32, 3][..], &[3, 50], &[50, 0], &[10, 70, 2]] {
        let lines = ticks
            .iter()
            .map(|t| format!(r#"{{"event":{{"GameNameInfo":{{"game_name":"a"}}}},"tick":{t}}}"#))
            .collect::<Vec<_>>()
            .join("\n");
        let events = load_game("1", &gzip_stored(&format!("{lines}\n")));
        assert!(events.iter().map(|e| e.tick).eq(ticks.iter().copied()));
        assert_eq!(last_tick(&events), ticks.iter().max().copied());
        let player = GraphwarReplayPlayer::new(events);
        let tail = *ticks.last().unwrap();
        assert_eq!(player.checkpoints, [tail]);
        assert_eq!(player.clip_checkpoints, [tail]);
    }
}

#[test]
fn empty_is_an_error() {
    assert_eq!(load_game_at("p", b""), Err(ReplayReadError::Empty));
    assert_eq!(load_game_at("p", b"garbage\n"), Err(ReplayReadError::Empty));
    assert_eq!(ReplayReadError::Empty.as_str(), "empty");
    assert_eq!(ReplayReadError::Io.as_str(), "io");
    assert_eq!(ReplayReadError::NotUtf8.as_str(), "not-utf8");
}

#[test]
fn no_clock_in_this_layer() {
    // 分工 (b)：本层只吐事件表，tick 完全由文件带来、原样返回。
    let text = format!("{LINE_A}\n{LINE_B}\n");
    let evs = load_game_at("p", text.as_bytes()).unwrap();
    let ticks: Vec<u32> = evs.iter().map(|e| e.tick).collect();
    assert_eq!(ticks, vec![1234, 1235], "tick 不重算、不排序");
    // 回放里 tick 有回退的真实情况（docs/133 §2.3）：本层不修
    let back = format!("{LINE_B}\n{LINE_A}\n");
    let evs = load_game_at("p", back.as_bytes()).unwrap();
    let ticks: Vec<u32> = evs.iter().map(|e| e.tick).collect();
    assert_eq!(ticks, vec![1235, 1234], "文件顺序即输出顺序");
}

#[test]
fn event_info_is_the_recorder_type() {
    // 返回类型就是 graphwar_game_recorder::EventInfo（arm64 的 drop_in_place 写的也是它）
    let evs: Vec<EventInfo> = load_game_at("p", format!("{LINE_A}\n").as_bytes()).unwrap();
    assert_eq!(evs[0].to_json_line().contains("\"tick\":1234"), true);
}

// 每个未压缩块最多 65535 字节。保留空正文的一块。
fn gzip_stored(text: &str) -> Vec<u8> {
    let mut gz = vec![0x1f, 0x8b, 0x08, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x03];
    let body = text.as_bytes();
    let mut tail = body;
    loop {
        let (block, next) = tail.split_at(tail.len().min(u16::MAX as usize));
        let len = block.len() as u16;
        gz.push(u8::from(next.is_empty()));
        gz.extend_from_slice(&len.to_le_bytes());
        gz.extend_from_slice(&(!len).to_le_bytes());
        gz.extend_from_slice(block);
        if next.is_empty() {
            break;
        }
        tail = next;
    }
    gz.extend_from_slice(&_scaffold::replaydiff::gz::crc32(body).to_le_bytes());
    gz.extend_from_slice(&(body.len() as u32).to_le_bytes()); // ISIZE
    gz
}

#[test]
fn gzip_model_returns_typed_events_in_file_order() {
    // 这里不打开实际文件。场景与回调另由 replay_click_pair.py 验收。
    let text = format!("{LINE_A}\n{LINE_B}\n");
    let evs: Vec<EventInfo> = load_game("1782642754", &gzip_stored(&text));
    assert_eq!(evs.len(), 2);
    assert!(matches!(&evs[0].event, GraphwarEvent::FunctionInfo(e) if e.owner_id == 635));
    assert_eq!(evs[0].tick, 1234);
    assert_eq!(evs[1].tick, 1235);
    // 离线的两条入口对这份有效 gzip 读到相同事件。
    assert_eq!(
        event_names(&evs),
        event_names(&load_game_bytes("1782642754", &gzip_stored(&text)).unwrap())
    );
}

#[test]
fn load_game_is_unconditionally_gzip() {
    // `0x3da48c bl GzDecoder::new` **没有** `is_gzip` 分支；`0x3da4f0 drop_in_place<std::io::Error>`
    // 之后直接返回初始空 Vec（`0x3da39c stp xzr, x8`）⇒ 明文输入**不是**"照读"，是**空表**。
    // 这正是原版 `load_game` 与对拍超集 `load_game_at` 的**唯一行为差异**（超集接受明文）。
    assert!(load_game("p", format!("{LINE_A}\n").as_bytes()).is_empty());
    assert!(load_game("p", b"").is_empty());
    assert!(load_game("p", b"not gzip at all").is_empty());
    // 非 UTF-8 解压结果亦同（`append_to_string` 只接受 UTF-8）
    let mut bad = vec![
        0x1f, 0x8b, 0x08, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x03, 0x01,
    ];
    bad.extend_from_slice(&3u16.to_le_bytes());
    bad.extend_from_slice(&(!3u16).to_le_bytes());
    bad.extend_from_slice(&[0xff, 0xfe, 0xfd]);
    bad.extend_from_slice(&_scaffold::replaydiff::gz::crc32(&[0xff, 0xfe, 0xfd]).to_le_bytes());
    bad.extend_from_slice(&3u32.to_le_bytes());
    assert!(load_game("p", &bad).is_empty());
}

#[test]
fn load_game_skips_bad_lines_and_keeps_order() {
    // `0x3da684 drop_in_place<Result<EventInfo, serde_json::Error>>` → `0x3da690` 回循环头：
    // 坏行丢、其余保留、顺序不动（`0x3da734 grow_one` 逐条 push）。
    let text = format!("not json\n{LINE_B}\n\n{LINE_A}\n");
    let evs = load_game("p", &gzip_stored(&text));
    let ticks: Vec<u32> = evs.iter().map(|e| e.tick).collect();
    assert_eq!(ticks, vec![1235, 1234]);
}

#[test]
fn original_io_constants_are_observed() {
    // 五个常数全部来自 arm64 立即数/`.rodata`（见各 const 的文档注释）
    assert_eq!(FILE_ACCESS_CLASS, "FileAccess");
    assert_eq!(FILE_ACCESS_CLASS.len(), 10, "0x3da428 mov w2,#0xa");
    assert_eq!(
        FILE_READ_CAP, 10_000_000,
        "0x989680 = mov w1,#0x9680 + movk #0x98,lsl16"
    );
    assert_eq!(
        GZ_READ_BUFFER, 0x8000,
        "0x3da464 mov w0,#0x8000 + alloc_zeroed"
    );
    assert_eq!(
        LINE_SEP, "\n",
        ".rodata 0x19bdfe = 0x0a，needle 长度 1（0x3da620 w3=#1）"
    );
    assert_eq!(
        EVENT_INFO_SIZE, 80,
        "0x3da668 mov w24,#0x50 + 0x3da73c madd 步长"
    );
    // 目录字面量 15 字节 = `0x3da3a8 mov w0,#0xf`
    assert_eq!(REPLAY_DIR_LEN, REPLAY_DIR.len());
}

#[test]
fn invalid_crc_and_unknown_event_are_rejected() {
    let mut gz = gzip_stored(LINE_A);
    let trailer = gz.len() - 8;
    gz[trailer..trailer + 4].fill(0);
    assert!(load_game("bad-crc", &gz).is_empty());
    assert!(parse_event_line(r#"{"event":{"TickInfo":{"current_tick":5}},"tick":1235}"#).is_none());
}

#[test]
fn first_gzip_member_must_fit_the_read_window() {
    // Compare equal file lengths with the last trailer byte inside or outside the cap.
    use std::io::Read;
    let cap = 10_000_000_usize;
    let blocks = (cap - 18).div_ceil(u16::MAX as usize + 5);
    let make = |size: usize| {
        let mut raw = "!".repeat(size - 18 - 5 * blocks - LINE_A.len() - 2);
        raw.push('\n');
        raw.push_str(LINE_A);
        raw.push('\n');
        let bytes = gzip_stored(&raw);
        assert_eq!(bytes.len(), size);
        let mut decoded = String::new();
        flate2::read::GzDecoder::new(bytes.as_slice())
            .read_to_string(&mut decoded)
            .unwrap();
        assert_eq!(decoded, raw);
        bytes
    };
    let mut exact = make(cap);
    assert_eq!(load_game("exact", &exact)[0].tick, 1234);
    exact.push(b'!');
    let too_long = make(cap + 1);
    assert_eq!(exact.len(), too_long.len());
    assert_eq!(load_game("extra", &exact)[0].tick, 1234);
    assert!(load_game("long", &too_long).is_empty());
    assert!(load_game("incomplete", &too_long[..cap]).is_empty());
}

#[test]
fn compressed_input_and_inflated_text_have_different_limits() {
    let mut text = "!".repeat(9_999_999);
    text.push('\n');
    text.push_str(LINE_B);
    let mut bytes = compress_replay(text.as_bytes());
    bytes.extend(gzip_stored(LINE_A));
    assert!(bytes.len() < FILE_READ_CAP as usize);
    let events = load_game("first", &bytes);
    assert_eq!(events.len(), 1);
    assert_eq!(events[0].tick, 1235);
    let mut empty = gzip_stored("");
    empty.extend(bytes);
    assert!(load_game("empty", &empty).is_empty());
}

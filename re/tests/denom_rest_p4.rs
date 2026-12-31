//! T109 P4–P5 落码的验收：campaign 文件层 2 条 + level_manager 1 条 + game_server 1 条
//! + function_input 1 条 + audio 的 2 个**真名**入口。
//!
//! 期望值来自 arm64 反汇编及双端原版关卡表的实际返回值。
//!
//! | 测试 | 钉住的东西 | 证据等级 |
//! |---|---|---|
//! | `current_level_reads_save` | 读 `campaign.save` → `level_<n>` → `n` | **观测**（`0x392fb8 bl get_level_as_int`） |
//! | `current_level_none_when_unreadable` | 打不开 ⇒ `None` | **观测**（`0x393060 mov w19,wzr`） |
//! | `save_current_level_decision` | 新 ≤ 旧不写 / 旧坏必写 / 新坏不写 | **观测**（`0x3932a0`/`0x3932b4` 两次 parse） |
//! | `level_data_matches_originals` | 键 = 按内容相等的字节串 | **观测**（`0x3fc7c0 bl memcmp`） |
//! | `level_data_layout` | 值宽度 64 | **观测**（双端实际返回指针距槽首 24 字节） |
//! | `server_port_once_only` | 只取一次 + 两个 u16 缓存 | **观测**（`0x482aa0` 哨兵 3 / `0x482a70` 标志） |
//! | `server_port_log_strings` | 41 字节原话 + `src/graphwar_game_server.rs:175` | **观测**（`.rodata 0x1a00f9` / `0x186a40`） |
//! | `clear_defers_the_literal_method_name` | `"clear"` 5 字节 | **观测**（`.rodata 0x19de23`） |
//! | `audio_real_names_match_the_aliases` | 真名入口与旧名别名同结果 | **逐位**（槽表 + 音量由 T58 定标） |

#![allow(dead_code)]

use gw2_rebuild::graphwar_audio_control::{RecordingAudioControl, SoundSlot};
use gw2_rebuild::_scaffold::campaign_model::{get_current_level, save_current_level};
use gw2_rebuild::graphwar_function_input::clear as finput_clear;
use gw2_rebuild::_scaffold::re_meta::graphwar_game_server::{
    LOG_FMT_FILE_LINE, SERVER_BIND_FAILED_PREFIX, PORT_CHANNEL_OFFSET, PORT_CHANNEL_SENTINEL, PORT_FLAG_OFFSET, PORT_VALUE_OFFSET,
};
use gw2_rebuild::graphwar_game_server::{
    GraphwarGameServer, SERVER_THREAD_DIED,
};
use gw2_rebuild::graphwar_level_manager::{GraphwarLevelManager, LevelData, LEVEL_DATA_SIZE};

#[test]
fn current_level_reads_save() {
    // 正常情况下文件内容是 `level_<n>`（0 基、无尾换行）
    assert_eq!(get_current_level(Some("level_0")), Some(0));
    assert_eq!(get_current_level(Some("level_7")), Some(7));
    assert_eq!(get_current_level(Some("level_20")), Some(20));
}

#[test]
fn current_level_none_when_unreadable() {
    // 0x392f4c 打开失败 ⇒ 0x393060 mov w19,wzr ⇒ Option 的 None
    assert_eq!(get_current_level(None), None);
    // 内容解析不出数字 ⇒ get_level_as_int 的 None（原版走 unwrap_failed，见模块文档）
    assert_eq!(get_current_level(Some("garbage")), None);
    // 多一个换行就解析失败 —— 这是原版 `parse::<u32>()` 不跳空白的直接后果
    assert_eq!(get_current_level(Some("level_20\n")), None);
}

#[test]
fn save_current_level_decision() {
    // 新 > 旧 ⇒ 写（true）
    assert!(save_current_level(Some("level_3"), "level_5"));
    // 新 <= 旧 ⇒ 不写
    assert!(!save_current_level(Some("level_5"), "level_5"));
    assert!(!save_current_level(Some("level_5"), "level_3"));
    // 旧值无效（文件不存在）⇒ 必写
    assert!(save_current_level(None, "level_0"));
    // 新串无效而旧值有效 ⇒ 不写（不拿坏串覆盖好存档）
    assert!(!save_current_level(Some("level_5"), "junk"));
}

#[test]
fn level_data_matches_originals() {
    use gw2_rebuild::_scaffold::replaydiff::gz::crc32;

    let manager = GraphwarLevelManager::new();
    let truth = include_str!("../fixtures/level_manager_truth.jsonl");
    assert_eq!(truth.lines().count(), 21);
    for (i, line) in truth.lines().enumerate() {
        let row: serde_json::Value = serde_json::from_str(line).unwrap();
        let key = row["key"].as_str().unwrap();
        assert_eq!(key, format!("level_{i}"));
        let level = manager.get_level_data(key).unwrap();
        assert_eq!(row["title"], level.title);
        assert_eq!(row["description_len"], level.description.len());
        assert_eq!(
            row["description_crc32"],
            crc32(level.description.as_bytes())
        );
        assert_eq!(row["turn_limit"], serde_json::json!(level.turn_limit));
        assert_eq!(row["mode_word"], level.modes.mode_word);
        let copy = key.to_owned();
        assert!(std::ptr::eq(manager.get_level_data(&copy).unwrap(), level));
    }
    for miss in ["", "level_", "Level_0", "level_00", "level_21", "level_0\0"] {
        assert!(manager.get_level_data(miss).is_none());
    }
}

#[cfg(target_pointer_width = "64")]
#[test]
fn level_data_layout() {
    use std::mem::{offset_of, size_of};

    assert_eq!(size_of::<GraphwarLevelManager>(), 48);
    assert_eq!(LEVEL_DATA_SIZE, 0x58 - 0x18);
    assert_eq!(size_of::<LevelData>(), LEVEL_DATA_SIZE);
    assert_eq!(offset_of!(LevelData, title), 0);
    assert_eq!(offset_of!(LevelData, description), 0x18);
    assert_eq!(offset_of!(LevelData, turn_limit), 0x30);
    assert_eq!(offset_of!(LevelData, modes), 0x38);
}

#[test]
fn server_port_once_only() {
    // 字段偏移与哨兵（全部来自指令立即数）
    assert_eq!(PORT_FLAG_OFFSET, 0x74);
    assert_eq!(PORT_VALUE_OFFSET, 0x76);
    assert_eq!(PORT_CHANNEL_OFFSET, 0x20);
    assert_eq!(PORT_CHANNEL_SENTINEL, 3);

    let mut server = GraphwarGameServer::new(None, false);
    assert_eq!(server.get_server_port(), None);
    assert_eq!(server.get_server_port(), None);

    let (tx, rx) = std::sync::mpsc::channel();
    server.port_rx = Some(rx);
    tx.send(Ok(27015)).unwrap();
    assert_eq!(server.get_server_port(), Some(27015));
    assert_eq!(server.cached_port, Some(27015));
    assert!(server.port_rx.is_none());
    assert_eq!(server.get_server_port(), Some(27015));

    let (tx, rx) = std::sync::mpsc::channel();
    drop(tx);
    let mut server = GraphwarGameServer::new(None, false);
    server.port_rx = Some(rx);
    assert_eq!(server.get_server_port(), None);
    assert_eq!(server.cached_port, None);
    assert!(server.port_rx.is_none());
}

#[test]
fn server_port_log_strings() {
    // 41 字节 = 0x482b00 mov w0,#0x29
    assert_eq!(
        SERVER_THREAD_DIED,
        "Server thread died before reporting port."
    );
    assert_eq!(SERVER_THREAD_DIED.len(), 41);
    assert_eq!(SERVER_THREAD_DIED.len(), 0x29);
    assert_eq!(SERVER_BIND_FAILED_PREFIX, "Server failed to bind: ");
    // 日志格式串里写着源码文件名与行号 —— 本模块第一条非 Location 的"源码级"证据
    assert_eq!(LOG_FMT_FILE_LINE, "src/graphwar_game_server.rs:175");
    let src = include_str!("../../src/graphwar_game_server.rs");
    let calls: Vec<_> = src.lines().enumerate()
        .filter(|(_, line)| line.contains("room_log!("))
        .map(|(i, line)| (i + 1, line.trim()))
        .collect();
    assert_eq!(calls, vec![
        (164, "room_log!(SERVER_JOIN_FAILED_MSG.to_owned());"),
        (175, r#"Ok(Err(err)) => room_log!(format!("Server failed to bind: {err}")),"#),
        (176, "Err(_) => room_log!(SERVER_THREAD_DIED.to_owned()),"),
        (336, "room_log!(SERVER_STOP_LOG_MSG.to_owned());"),
    ]);
}

#[test]
fn clear_defers_the_literal_method_name() {
    // .rodata 0x19de23 = "clear"，call_deferred 的长度实参 0x44db30 mov w2,#0x5
    assert_eq!(finput_clear(), "clear");
    assert_eq!(finput_clear().len(), 5);
}

#[test]
fn audio_real_names_match_the_aliases() {
    // 真名入口（0x4c46f4 / 0x4c488c）与旧名别名必须同语义
    let mut a = RecordingAudioControl::default();
    use gw2_rebuild::graphwar_event::{EntityRemovedEvent, GraphwarEvent, SoldierInfoEvent};
    a.soldier_info_event(&GraphwarEvent::SoldierInfo(SoldierInfoEvent {
        soldier_id: 111,
        player_id: 110,
    }));
    let pop = a.queue[0];
    assert_eq!(pop.slot, SoundSlot::Pop);
    assert_eq!(pop.value, 0);
    assert_eq!(SoundSlot::Pop.volume_db(), 0.0);
    assert_eq!(a.pending(), 1);

    let mut b = RecordingAudioControl::default();
    let pop2 = b.on_soldier_info();
    assert_eq!(pop2.slot, pop.slot, "别名与真名同槽");

    let mut c = RecordingAudioControl::default();
    c.entity_removed_event(&GraphwarEvent::EntityRemoved(EntityRemovedEvent {
        entity_id: 111,
    }));
    let unpop = c.queue[0];
    assert_eq!(unpop.slot, SoundSlot::Unpop);
    assert_eq!(unpop.value, 0);
    assert_eq!(SoundSlot::Unpop.volume_db(), -5.0);
    let mut d = RecordingAudioControl::default();
    assert_eq!(d.on_entity_removed().slot, unpop.slot);
}

#[test]
fn audio_callbacks_distinguish_checked_events_from_notifications() {
    use gw2_rebuild::graphwar_effect_manager::EffectType;
    use gw2_rebuild::graphwar_event::{EffectInfoEvent, GameStateInfoEvent, GraphwarEvent};
    use gw2_rebuild::graphwar_game_state_manager::GraphwarGameState;
    use std::panic::{catch_unwind, AssertUnwindSafe};

    // Linux audio_control_oracle.py::check_callbacks routes the same two mismatches.
    let state = GraphwarEvent::GameStateInfo(GameStateInfoEvent {
        game_state: GraphwarGameState::Connecting,
    });
    let effect = GraphwarEvent::EffectInfo(EffectInfoEvent {
        effect_id: 0,
        effect_type: EffectType::Explosion,
        start_tick: 0,
        pos_x: 0.0,
        pos_y: 0.0,
    });
    let mut audio = RecordingAudioControl::default();
    audio.soldier_info_event(&state);
    audio.entity_removed_event(&state);
    let queued = audio.queue.clone();
    assert_eq!(queued.len(), 2);
    assert_eq!(queued[0].slot, SoundSlot::Pop);
    assert_eq!(queued[1].slot, SoundSlot::Unpop);
    assert!(queued.iter().all(|s| s.value == 0 && !s.started));
    assert!(catch_unwind(AssertUnwindSafe(|| audio.effect_info_event(&state))).is_err());
    assert!(catch_unwind(AssertUnwindSafe(|| audio.game_state_event(&effect))).is_err());
    assert_eq!(audio.queue, queued);

    audio.game_state_event(&state);
    assert_eq!(audio.queue, queued);
    audio.game_state_event(&GraphwarEvent::GameStateInfo(GameStateInfoEvent {
        game_state: GraphwarGameState::Setup,
    }));
    assert!(audio.queue.is_empty());
}

//! The offline host exercises file, metadata and queue behavior only.
//! The live control is checked against the engine in replay_rows_scene.py.
//! `graphwar_replay_control` 的验收：**主线程每帧加载 1 份回放 + 点击回调发送事件流**。
//!
//! 取源方式：**真 crate 引用**（`use gw2_rebuild::…`）。
//!
//! 说明：本文件早期两条测试（`worker_loads_every_name_in_order`、`process_advances_only_when_playing`）
//! 断言的是被三平台反汇编否证的旧推断（「后台线程解析」与「60 tick/s 播放游标」）。
//! 现已同步更新为 Linux / Windows 2.0.60 / arm64 逐指令确认的真值行为（更多细粒度外部真值测试见
//! `tests/lobby_replay_control_truth.rs`）。
//!
//! | 测试 | 钉住的东西 | 证据等级 |
//! |---|---|---|
//! | `four_mode_buttons` | 四个按钮名 | **逐位**（`.rodata` 相邻字面量） |
//! | `entry_scene_and_label` | `res://replay_entry.tscn` / `ReplayName` / `GameName` / `PlayReplayButton` / `ReplaysContainer` | **逐位** |
//! | `update_clears_rows_and_queues_reversed_order` | `update` 释放旧行、清空并按 `games.iter().rev()` 压入 `VecDeque` | **观测**（Linux `0x4c6cc0` / Win `0x180175f30` / arm64 `0x4caeec`） |
//! | `play_replay_callback_reloads_and_sends_events` | `PlayReplayButton` 回调重读并发送到通道 | **观测**（Linux `0x4c69a0` / Win `0x180175c20` / arm64 `0x4cac88`） |
//! | `process_pops_one_replay_per_frame_on_main_thread` | `process` 主线程每帧只弹 1 份回放 | **观测**（Linux `0x4c6f40` / Win `0x180176190` / arm64 `0x4cb138`） |

#[path = "../scaffold/replay_control_harness.rs"]
mod replay;
use replay::{
    ReplayFiles, ReplayProcessStep, ReplayRowId, ReplayScreenHarness, ReplayScreenHost,
    ReplaySelection,
};

use std::collections::HashMap;

use gw2_rebuild::graphwar_game_recorder::{EventInfo, GraphwarEvent};
use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use gw2_rebuild::graphwar_replay_control::*;
use gw2_rebuild::graphwar_replay_reader::GraphwarReplayReader;
use gw2_rebuild::graphwar_turn_manager::TurnMode;

#[derive(Default)]
struct MiniReplayHost {
    games: Vec<String>,
    files: HashMap<String, LoadedGame>,
    freed: Vec<ReplayRowId>,
    instantiated: Vec<(ReplayRowId, String)>,
    callbacks: HashMap<String, ReplaySelection>,
    load_games_calls: usize,
    load_game_calls: Vec<String>,
    loaded_title: Option<*const u8>,
}

impl ReplayFiles for MiniReplayHost {
    fn load_games(&mut self, reader: &mut GraphwarReplayReader) {
        self.load_games_calls += 1;
        reader.games = self.games.clone();
    }

    fn load_game(
        &mut self,
        _reader: &GraphwarReplayReader,
        file_name: &str,
    ) -> LoadedGame {
        self.load_game_calls.push(file_name.to_string());
        let events = self.files.get(file_name).cloned().unwrap_or_default();
        self.loaded_title = events.iter().rev().find_map(|row| match &row.event {
            GraphwarEvent::GameNameInfo(info) => Some(info.game_name.as_ptr()),
            _ => None,
        });
        events
    }
}

impl ReplayScreenHost for MiniReplayHost {
    type Node = ReplayRowId;
    type Container = ReplayRowId;
    type Button = ReplayRowId;

    fn find_replays_container(&mut self, _root: &ReplayRowId) -> Option<ReplayRowId> {
        Some([3, 4])
    }

    fn time_mode_button(&mut self, row: &ReplayRowId) -> ReplayRowId {
        *row
    }

    fn queue_free_row(&mut self, &mut row_id: &mut ReplayRowId) {
        self.freed.push(row_id);
    }

    fn instantiate_replay_row(
        &mut self,
        container: &mut ReplayRowId,
        file_name: &str,
        selection: impl FnMut(&mut dyn ReplayFiles) -> bool + 'static,
    ) -> ReplayRowId {
        assert_eq!(*container, [3, 4]);
        let row_id = [self.callbacks.len() as u64 + 10, 11];
        let file_name = file_name.to_owned();
        self.callbacks.insert(file_name.clone(), Box::new(selection));
        self.instantiated.push((row_id, file_name));
        row_id
    }

    fn set_replay_name(&mut self, _row_id: &ReplayRowId, _text: &str) {}
    fn set_game_name(&mut self, _row_id: &ReplayRowId, _text: &str) {}
    fn set_axis_mode_icon(&mut self, _row_id: &ReplayRowId, _mode: AxisMode) {}
    fn set_function_mode_icon(&mut self, _row_id: &ReplayRowId, _mode: FunctionMode) {}
    fn set_turn_mode_icon(&mut self, _row_id: &ReplayRowId, _mode: TurnMode) {}

    fn time_mode_button_text(&self, _row_id: &ReplayRowId) -> String {
        String::new()
    }

    fn set_time_mode_icon(&mut self, _row_id: &mut ReplayRowId, _mode: TimeMode) {}
    fn clear_time_mode_icon_and_set_text(&mut self, _row_id: &mut ReplayRowId, _text: &str) {}
}

fn game_name_event(name: &str) -> EventInfo {
    EventInfo {
        event: GraphwarEvent::GameNameInfo(gw2_rebuild::graphwar_event::GameNameInfoEvent {
            game_name: name.to_owned(),
        }),
        tick: 2,
    }
}

#[test]
fn four_mode_buttons() {
    assert_eq!(MODE_BUTTONS.len(), 4);
    assert_eq!(MODE_BUTTONS[0], "AxisModeButton");
    assert_eq!(MODE_BUTTONS[1], "FunctionModeButton");
    assert_eq!(MODE_BUTTONS[2], "TurnModeButton");
    assert_eq!(MODE_BUTTONS[3], "TimeModeButton");
}

#[test]
fn entry_scene_and_label() {
    assert_eq!(ENTRY_SCENE, "res://replay_entry.tscn");
    assert_eq!(ENTRY_NAME_LABEL, "ReplayName");
    assert_eq!(ENTRY_GAME_NAME_LABEL, "GameName");
    assert_eq!(PLAY_REPLAY_BUTTON, "PlayReplayButton");
    assert_eq!(REPLAYS_CONTAINER, "ReplaysContainer");
    assert_eq!(SET_BUTTON_ICON, "set_button_icon");
    assert_eq!(TIMESTAMP_FORMAT, "%Y-%m-%d %H:%M:%S");
}

#[test]
fn update_clears_rows_and_queues_reversed_order() {
    let mut host = MiniReplayHost {
        games: vec!["1782640919".into(), "9".into()],
        files: HashMap::from([
            ("1782640919".into(), vec![game_name_event("A")]),
            ("9".into(), vec![game_name_event("B")]),
        ]),
        ..Default::default()
    };
    let (handle, _rx) = ReplayScreenHarness::new([1, 2], &mut host);
    let mut c = handle.borrow_mut();
    assert_eq!(c.update(&mut host), 0);
    // Reverse the directory list, even when that puts an older timestamp first.
    assert_eq!(c.reader().games, host.games);
    assert_eq!(c.pending_count(), 2);
    let queued: Vec<String> = c.pending_replays().iter().cloned().collect();
    assert_eq!(queued, vec!["9", "1782640919"]);

    // 加载 2 帧后两行都上屏；再次 `update` 必须 `queue_free` 旧行并重建队列
    assert!(matches!(
        c.process(&mut host),
        ReplayProcessStep::Added { .. }
    ));
    assert!(matches!(
        c.process(&mut host),
        ReplayProcessStep::Added { .. }
    ));
    assert_eq!(c.entry_count(), 2);
    assert_eq!(c.row_id_of("9"), Some(&host.instantiated[0].0));
    assert_eq!(c.row_id_of("1782640919"), Some(&host.instantiated[1].0));

    host.games = vec!["9".into()];
    let freed = c.update(&mut host);
    assert_eq!(freed, 2);
    assert_eq!(host.freed.len(), 2);
    assert_eq!(c.entry_count(), 0);
    assert_eq!(c.row_id_of("9"), None);
    assert_eq!(c.pending_count(), 1);
    assert_eq!(c.pending_replays().front().unwrap(), "9");
}

#[test]
fn play_replay_callback_reloads_and_sends_events() {
    let mut host = MiniReplayHost {
        games: vec!["1782640919".into(), "1782642754".into()],
        files: HashMap::from([
            ("1782640919".into(), vec![game_name_event("Match A")]),
            ("1782642754".into(), vec![game_name_event("Match B")]),
        ]),
        ..Default::default()
    };
    let (handle, rx) = ReplayScreenHarness::new([1, 2], &mut host);
    let mut c = handle.borrow_mut();
    c.update(&mut host);
    assert!(matches!(
        c.process(&mut host),
        ReplayProcessStep::Added { .. }
    ));

    let mut click = host.callbacks.remove("1782642754").unwrap();
    let loads_before = host.load_games_calls;
    let selected = host.files.get_mut("1782642754").unwrap();
    *selected = vec![game_name_event("Replacement")];
    assert!(click(&mut host));
    assert_eq!(host.load_games_calls, loads_before + 1);

    let received = rx.try_recv().expect("PlayReplayButton 回调应发送事件流");
    assert_eq!(received.len(), 1);
    assert_eq!(received[0], game_name_event("Replacement"));
    assert!(rx.try_recv().is_err());

    host.files.remove("1782642754");
    assert!(click(&mut host));
    assert!(rx.try_recv().unwrap().is_empty());
    drop(rx);
    assert!(!click(&mut host));
    assert_eq!(host.load_games_calls, loads_before + 3);
    assert_eq!(host.load_game_calls, ["1782642754"; 4]);
}

#[test]
fn process_pops_one_replay_per_frame_on_main_thread() {
    let mut host = MiniReplayHost {
        games: vec!["1700000001".into(), "1700000002".into()],
        files: HashMap::from([
            ("1700000001".into(), vec![game_name_event("G1")]),
            ("1700000002".into(), vec![game_name_event("Old"), game_name_event("G2")]),
        ]),
        ..Default::default()
    };
    let (handle, _rx) = ReplayScreenHarness::new([1, 2], &mut host);
    let mut c = handle.borrow_mut();
    // 队列为空时 `process` 不工作
    assert_eq!(c.process(&mut host), ReplayProcessStep::Idle);
    assert!(host.load_game_calls.is_empty());

    c.update(&mut host);
    // 第 1 帧只弹 1 份（逆序队首 1700000002）
    match c.process(&mut host) {
        ReplayProcessStep::Added { info, .. } => {
            assert_eq!(info.file_name, "1700000002");
            assert_eq!(info.game_name, "G2");
            assert_eq!(host.loaded_title, Some(info.game_name.as_ptr()));
        }
        other => panic!("expected Added, got {other:?}"),
    }
    assert_eq!(host.load_game_calls, vec!["1700000002"]);
    assert_eq!(c.pending_replays().len(), 1);

    // 第 2 帧弹第 2 份
    match c.process(&mut host) {
        ReplayProcessStep::Added { info, .. } => {
            assert_eq!(info.file_name, "1700000001");
            assert_eq!(info.game_name, "G1");
            assert_eq!(host.loaded_title, Some(info.game_name.as_ptr()));
        }
        other => panic!("expected Added, got {other:?}"),
    }
    assert_eq!(c.pending_replays().len(), 0);
    assert_eq!(c.process(&mut host), ReplayProcessStep::Idle);
}

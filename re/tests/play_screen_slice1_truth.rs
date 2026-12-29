//! Wave 2A PlayScreen Slice 1 外部真值验收测试：
//! 覆盖 `PlayScreenState`（`new` / `add_tie_icon` / `update_end_game_pop_up` /
//! `toggle_names` / `toggle_view_functions` / `enable/disable_replay_buttons` / `clear_state` /
//! `process` A–D 四段）与 `GraphwarAudioControl`（5 槽静态音量 / 静音双标志与 `MuteButton` /
//! `process` `humm` 音高调制 PCM 泵与 `EffectAudioData` 队列泵）。
//!
//! 离线界面用例只回归模型。实机控制器、时钟和图标的原版观测见验证文档 §184–186。

use gw2_rebuild::graphwar_game_state_manager::GraphwarGameResult;
use gw2_rebuild::graphwar_event as ge;
use std::collections::BTreeMap;

use gw2_rebuild::function_history_recorder::FunctionData;
use gw2_rebuild::graphwar_audio_control::{
    audio_asset_candidates, humm_phase_step, normalize_pcm, sample_humm_pcm_f32, sample_humm_pcm_i16,
    synthesize_humm_frames_f32, synthesize_humm_frames_i16, AudioControlHost, RecordingAudioControl,
    HummStreamState, SoundSlot, GAME_STATE_CLEAR, HUMM_RUNNING_NANOS, HUM_BUFFER_LENGTH,
    HUM_HEIGHT_DIVISOR, HUM_MIX_RATE, HUM_MOD_DEPTH, HUM_POINTS_PER_TICK, HUM_SLOPE_SCALE,
    HUM_TICKS_PER_SAMPLE, MUTE_BUTTON_NODE, MUTE_BUTTON_OFFSET, PCM_FULL_SCALE,
    SOUND_PARENT_OFFSET, TEXTURE_LOADER_OFFSET,
};
use gw2_rebuild::_scaffold::re_meta::graphwar_play_screen_control::{
    FN_ADD_TIE_ICON, FN_READY_LABELS, FUNCTION_EVENT_DIRTY_OFFSET, LAST_GAME_STATE_OFFSET,
    RCBOX_SIZE, REFRESH_TICK_OFFSET, SHOW_NAMES_OFFSET, STRUCT_SIZE, VIEW_FUNCTIONS_OFFSET,
    VIEW_FUNCTIONS_TOGGLE_DIRTY_OFFSET,
};
use gw2_rebuild::graphwar_play_screen_control::{
    compute_team_overview, end_game_banner_texts, format_timer_label, play_pause_is_paused,
    rgb_to_entry_color, y_button_disabled_for_function_mode, ButtonIconSink, ButtonSlot,
    EndGamePlayer, EndGamePopUpHost, PlayScreenState, IconTable, PlayPauseIcon,
    PlayScreenProcessHost, TeamOverview, TieIconSink, VictoryTextureKind, DEFAULT_ENTRY_COLOR,
    DIFF_EQ_FUNCTION_MODE, EMPTY_SET_ICON_PATH, INITIAL_LAST_GAME_STATE, RUNNING_TICK_NANOS,
    TIE_SLOT_CONTAINER, TIMER_BLANK_TEXT, VICTORY_SLOT_COUNT, VIEW_FUNCTIONS_LABEL_Z_INDEX,
    WAITING_FOR_FUNCTIONS_STATE,
};

// ---------------------------------------------------------------------------
// 1. 原版 144 B 布局常量与离线模型构造初值
// ---------------------------------------------------------------------------

#[test]
fn play_screen_control_layout_and_defaults_match_binary() {
    assert_eq!(STRUCT_SIZE, 0x90);
    assert_eq!(RCBOX_SIZE, 0xa8);
    assert_eq!(REFRESH_TICK_OFFSET, 0x00);
    assert_eq!(VIEW_FUNCTIONS_OFFSET, 0x88);
    assert_eq!(SHOW_NAMES_OFFSET, 0x89);
    assert_eq!(VIEW_FUNCTIONS_TOGGLE_DIRTY_OFFSET, 0x8a);
    assert_eq!(FUNCTION_EVENT_DIRTY_OFFSET, 0x8b);
    assert_eq!(LAST_GAME_STATE_OFFSET, 0x8c);
    assert_eq!(VIEW_FUNCTIONS_LABEL_Z_INDEX, 10);
    assert_eq!(INITIAL_LAST_GAME_STATE, 7);
    assert_eq!(FN_ADD_TIE_ICON, FN_READY_LABELS);
    assert_eq!(EMPTY_SET_ICON_PATH, "res://empty_set.svg");
    assert_eq!(TIE_SLOT_CONTAINER, "VictoryPlayerContainer1");
    assert_eq!(VICTORY_SLOT_COUNT, 10);

    let ctrl = PlayScreenState::default();
    assert_eq!(ctrl.refresh_tick, None);
    assert!(!ctrl.view_functions, "+0x88 初值 false");
    assert!(ctrl.show_names, "+0x89 初值 true");
    assert!(!ctrl.view_functions_toggle_dirty, "+0x8a 初值 false");
    assert!(!ctrl.function_event_dirty, "+0x8b 初值 false");
    assert_eq!(ctrl.last_game_state, 7, "+0x8c 初值 7");
}

// ---------------------------------------------------------------------------
// 2. add_tie_icon (0x3d9000) 更正验证
// ---------------------------------------------------------------------------

#[derive(Default)]
struct MockTieSink {
    lookups: Vec<String>,
    visible: Vec<(usize, bool)>,
    set_textures: Vec<(usize, u32)>,
    has_empty_set: bool,
}

impl TieIconSink for MockTieSink {
    type Node = usize;
    type Texture = u32;

    fn get_node_by_name_rec(&mut self, name: &str) -> Option<usize> {
        self.lookups.push(name.to_string());
        Some(self.lookups.len())
    }

    fn set_visible(&mut self, node: usize, visible: bool) {
        self.visible.push((node, visible));
    }

    fn empty_set_texture(&mut self) -> Option<u32> {
        self.has_empty_set.then_some(0x290)
    }

    fn call_set_texture(&mut self, node: usize, texture: u32) {
        self.set_textures.push((node, texture));
    }
}

#[test]
fn add_tie_icon_unhides_slot_one_and_sets_empty_set_on_skin_icon() {
    let ctrl = PlayScreenState::default();
    let mut sink = MockTieSink {
        has_empty_set: true,
        ..Default::default()
    };
    assert!(ctrl.add_tie_icon(&mut sink));
    assert_eq!(sink.lookups, vec!["VictoryPlayerContainer1", "SkinIcon"]);
    assert_eq!(sink.visible, vec![(1, true)]);
    assert_eq!(sink.set_textures, vec![(2, 0x290)]);
}

// ---------------------------------------------------------------------------
// 3. update_end_game_pop_up (0x3da130): 胜负横幅、旁观空串、槽复位、平局与靶子兜底
// ---------------------------------------------------------------------------

#[test]
fn team_overview_skips_bots_and_distinguishes_local_teams() {
    let players = vec![
        EndGamePlayer { player_id: 1, connection_id: 10, team: Some(0), is_bot: false },
        EndGamePlayer { player_id: 2, connection_id: 10, team: Some(1), is_bot: true },
        EndGamePlayer { player_id: 3, connection_id: 20, team: Some(1), is_bot: false },
    ];
    // 玩家 2 虽然挂在本地连接 10，但是 bot ⇒ 不计入 has_local_team2
    let ov = compute_team_overview(&players, Some(10), &[3]);
    assert!(ov.has_local_team1);
    assert!(!ov.has_local_team2, "电脑玩家不得置 has_local_team2");
    assert!(!ov.team1_on_turn);
    assert!(!ov.team2_on_turn, "0x4be6e0 only examines the local roster");

    // 回放/旁观模式（local_connection_id == None）⇒ 两队本地人类皆 false
    let replay_ov = compute_team_overview(&players, None, &[1]);
    assert!(!replay_ov.has_local_team1);
    assert!(!replay_ov.has_local_team2);
    assert!(!replay_ov.team1_on_turn);
}

#[test]
fn end_game_banner_texts_match_all_winner_and_local_combinations() {
    let only_t1 = TeamOverview { has_local_team1: true, has_local_team2: false, ..Default::default() };
    let only_t2 = TeamOverview { has_local_team1: false, has_local_team2: true, ..Default::default() };
    let spectator = TeamOverview { has_local_team1: false, has_local_team2: false, ..Default::default() };
    let hotseat = TeamOverview { has_local_team1: true, has_local_team2: true, ..Default::default() };

    // Team 1 胜
    assert_eq!(end_game_banner_texts(GraphwarGameResult::Team1, only_t1), ("Team 1 Victory!", "YOU WON"));
    assert_eq!(end_game_banner_texts(GraphwarGameResult::Team1, only_t2), ("Team 1 Victory!", "YOU lOST"));
    assert_eq!(end_game_banner_texts(GraphwarGameResult::Team1, spectator), ("Team 1 Victory!", ""));
    assert_eq!(end_game_banner_texts(GraphwarGameResult::Team1, hotseat), ("Team 1 Victory!", ""));

    // Team 2 胜
    assert_eq!(end_game_banner_texts(GraphwarGameResult::Team2, only_t2), ("Team 2 Victory!", "YOU WON"));
    assert_eq!(end_game_banner_texts(GraphwarGameResult::Team2, only_t1), ("Team 2 Victory!", "YOU lOST"));
    assert_eq!(end_game_banner_texts(GraphwarGameResult::Team2, spectator), ("Team 2 Victory!", ""));
    assert_eq!(end_game_banner_texts(GraphwarGameResult::Team2, hotseat), ("Team 2 Victory!", ""));

    // 平局（winner = 2）：无论本地在不在任一队都是 ("Tie!", "YOU DID NOT WIN")
    for ov in [only_t1, only_t2, spectator, hotseat] {
        assert_eq!(end_game_banner_texts(GraphwarGameResult::Draw, ov), ("Tie!", "YOU DID NOT WIN"));
    }
}

#[derive(Default)]
struct MockEndGameHost {
    nodes: Vec<String>,
    labels: Vec<(String, String)>,
    visibility: Vec<(String, bool)>,
    cleared_textures: Vec<String>,
    applied_textures: Vec<(String, u32)>,
    overview: TeamOverview,
    winner: Option<GraphwarGameResult>,
    players: Vec<u32>,
    positions: Vec<u32>,
    teams: BTreeMap<u32, u8>,
}

impl MockEndGameHost {
    fn intern(&mut self, tag: String) -> usize {
        if let Some(i) = self.nodes.iter().position(|n| n == &tag) {
            return i;
        }
        let i = self.nodes.len();
        self.nodes.push(tag);
        i
    }
}

impl EndGamePopUpHost for MockEndGameHost {
    type Node = usize;
    type Texture = u32;

    fn get_node_by_name_rec(&mut self, name: &str) -> Option<usize> {
        Some(self.intern(name.to_string()))
    }

    fn get_child_icon(&mut self, container: usize, name: &str) -> Option<usize> {
        let parent = self.nodes[container].clone();
        Some(self.intern(format!("{parent}/{name}")))
    }

    fn set_label_text(&mut self, label: usize, text: &str) {
        self.labels.push((self.nodes[label].clone(), text.to_string()));
    }

    fn set_visible(&mut self, node: usize, visible: bool) {
        self.visibility.push((self.nodes[node].clone(), visible));
    }

    fn clear_texture(&mut self, node: usize) {
        self.cleared_textures.push(self.nodes[node].clone());
    }

    fn call_set_texture(&mut self, node: usize, texture: u32) {
        self.applied_textures.push((self.nodes[node].clone(), texture));
    }

    fn has_cached_texture(&self, _kind: VictoryTextureKind, _entity_id: u32) -> bool {
        true
    }

    fn get_texture(&mut self, kind: VictoryTextureKind, entity_id: u32) -> Option<u32> {
        Some(entity_id * 10 + kind as u32)
    }

    fn empty_set_texture(&mut self) -> Option<u32> {
        Some(9999)
    }

    fn team_overview(&self) -> TeamOverview {
        self.overview
    }

    fn game_result(&self) -> Option<GraphwarGameResult> {
        self.winner
    }

    fn player_ids(&self) -> Vec<u32> {
        self.players.clone()
    }

    fn all_position_entity_ids(&self) -> Vec<u32> {
        self.positions.clone()
    }

    fn team_of(&self, entity_id: u32) -> Option<u8> {
        self.teams.get(&entity_id).copied()
    }
}

#[test]
fn team_and_personal_labels_match_the_original_writes() {
    #[derive(serde::Deserialize)]
    struct Row {
        result: u8,
        local: u8,
        labels: Vec<String>,
    }
    let ctrl = PlayScreenState::default();
    let rows = include_str!("../fixtures/game_result_labels.jsonl");
    assert_eq!(rows.lines().count(), 16);
    for (id, line) in rows.lines().enumerate() {
        let Row { result, local, labels } = serde_json::from_str(line).unwrap();
        assert_eq!((result, local), (id as u8 / 4, id as u8 % 4));
        let mut host = MockEndGameHost {
            winner: GraphwarGameResult::from_u8(result),
            overview: TeamOverview {
                has_local_team1: local & 1 != 0,
                has_local_team2: local & 2 != 0,
                ..Default::default()
            },
            ..Default::default()
        };
        let report = ctrl.update_end_game_pop_up(&mut host);
        assert_eq!(report.is_some(), !labels.is_empty());
        assert_eq!(host.labels.len(), labels.len());
        for ((target, observed), (expected, name)) in host.labels.iter()
            .zip(labels.iter().zip(["TeamVictoryLabel", "SelfVictoryLabel"]))
        {
            assert_eq!(target, name);
            assert_eq!(observed, expected, "{line}");
        }
    }
}

#[test]
fn undecided_game_returns_before_changing_labels_or_icons() {
    // ELF 0x1bea50[3] -> 0x3daea6 drops the borrow and returns.
    let ctrl = PlayScreenState::default();
    let mut host = MockEndGameHost { players: vec![1], ..Default::default() };
    assert!(ctrl.update_end_game_pop_up(&mut host).is_none());
    assert!(host.labels.is_empty());
    assert!(host.visibility.is_empty());
    assert!(host.cleared_textures.is_empty());
    assert!(host.applied_textures.is_empty());
}

#[test]
fn update_end_game_pop_up_resets_ten_slots_and_populates_winning_players() {
    let ctrl = PlayScreenState::default();
    let mut host = MockEndGameHost {
        overview: TeamOverview { has_local_team1: true, ..Default::default() },
        winner: Some(GraphwarGameResult::Team1),
        players: vec![10, 11, 12, 13],
        positions: vec![99],
        teams: BTreeMap::from([(10, 0), (11, 1), (12, 0)]), // 13 无队（哨兵 2）
        ..Default::default()
    };

    let res = ctrl.update_end_game_pop_up(&mut host).unwrap();
    assert_eq!(res.team_text, "Team 1 Victory!");
    assert_eq!(res.self_text, "YOU WON");
    assert_eq!(res.slots_reset, 10);
    assert_eq!(res.victory_icons_added, vec![(10, 1), (12, 2)]);
    assert!(!res.used_position_fallback);
    assert!(!res.tie_icon_added);

    // 必须写两条横幅
    assert_eq!(
        host.labels,
        vec![
            ("TeamVictoryLabel".into(), "Team 1 Victory!".into()),
            ("SelfVictoryLabel".into(), "YOU WON".into()),
        ]
    );
    // 1..=10 共清 30 次贴图（每槽 Skin/Face/Hat 各 1 次），且 1..=10 先全部隐藏
    assert_eq!(host.cleared_textures.len(), 30);
    assert_eq!(
        host.visibility[..10],
        (1..=10)
            .map(|i| (format!("VictoryPlayerContainer{i}"), false))
            .collect::<Vec<_>>()
    );
    // 随后槽 1 与槽 2 被打开
    assert_eq!(
        host.visibility[10..],
        vec![
            ("VictoryPlayerContainer1".into(), true),
            ("VictoryPlayerContainer2".into(), true),
        ]
    );
}

#[test]
fn update_end_game_pop_up_target_only_team2_win_uses_plane_pos_fallback() {
    let ctrl = PlayScreenState::default();
    // 纯打靶关：PlayerManager 只有人类 Team1，回合上限用尽 ⇒ Team2(靶子) 获胜
    let mut host = MockEndGameHost {
        overview: TeamOverview { has_local_team1: true, ..Default::default() },
        winner: Some(GraphwarGameResult::Team2),
        players: vec![10],
        positions: vec![10, 501, 502],
        teams: BTreeMap::from([(10, 0), (501, 1), (502, 1)]),
        ..Default::default()
    };

    let res = ctrl.update_end_game_pop_up(&mut host).unwrap();
    assert_eq!(res.team_text, "Team 2 Victory!");
    assert_eq!(res.self_text, "YOU lOST");
    assert!(res.used_position_fallback, "PlayerManager 无 Team2 玩家 ⇒ 走 PlanePosManager 兜底");
    // 原版兜底找到第一个匹配实体后立即 break，只填 1 个槽位
    assert_eq!(res.victory_icons_added, vec![(501, 1)]);
    assert!(!res.tie_icon_added);
}

#[test]
fn update_end_game_pop_up_tie_sets_empty_set_icon_in_both_paths() {
    let ctrl = PlayScreenState::default();

    // 路径 1：PlayerManager 非空时的平局
    let mut host = MockEndGameHost {
        overview: TeamOverview { has_local_team1: true, ..Default::default() },
        winner: Some(GraphwarGameResult::Draw),
        players: vec![10, 11],
        teams: BTreeMap::from([(10, 0), (11, 1)]),
        ..Default::default()
    };
    let res = ctrl.update_end_game_pop_up(&mut host).unwrap();
    assert_eq!(res.team_text, "Tie!");
    assert_eq!(res.self_text, "YOU DID NOT WIN");
    assert!(res.tie_icon_added);
    assert!(!res.used_position_fallback);
    assert!(res.victory_icons_added.is_empty());
    assert!(host.applied_textures.iter().any(|(_, tex)| *tex == 9999));

    // 路径 2：PlayerManager 为空、仅 PlanePosManager 有实体时的平局（调用点 #2）
    let mut host2 = MockEndGameHost {
        overview: TeamOverview::default(),
        winner: Some(GraphwarGameResult::Draw),
        players: vec![],
        positions: vec![501],
        teams: BTreeMap::from([(501, 1)]),
        ..Default::default()
    };
    let res2 = ctrl.update_end_game_pop_up(&mut host2).unwrap();
    assert!(res2.used_position_fallback);
    assert!(res2.tie_icon_added);
    assert!(host2.applied_textures.iter().any(|(_, tex)| *tex == 9999));
}

#[test]
fn update_end_game_pop_up_spectator_or_replay_leaves_self_label_empty() {
    let ctrl = PlayScreenState::default();
    let mut host = MockEndGameHost {
        overview: TeamOverview::default(), // 旁观/回放：has_local_team1 == false, has_local_team2 == false
        winner: Some(GraphwarGameResult::Team1),
        players: vec![10],
        teams: BTreeMap::from([(10, 0)]),
        ..Default::default()
    };
    let res = ctrl.update_end_game_pop_up(&mut host).unwrap();
    assert_eq!(res.team_text, "Team 1 Victory!");
    assert_eq!(res.self_text, "", "旁观/回放模式 SelfVictoryLabel 必须为空串而非 YOU lOST");
}

// ---------------------------------------------------------------------------
// 4. toggle_names 与二态 toggle_view_functions
// ---------------------------------------------------------------------------

#[derive(Default)]
struct MockButtonSink {
    set_calls: Vec<(ButtonSlot, u8)>,
}

impl ButtonIconSink for MockButtonSink {
    type Texture = u8;

    fn icon_table_is_empty(&self, _table: IconTable) -> bool {
        false
    }

    fn icon_for_index(&mut self, _table: IconTable, index: u8) -> Option<u8> {
        Some(index)
    }

    fn set_button_icon(&mut self, button: ButtonSlot, icon: u8) {
        self.set_calls.push((button, icon));
    }
}

/// Original 0x3dc7f0 constructor and the two FnMut registrations on each
/// replay client. A HashMap can assign the two new proxy IDs in either order.
#[test]
fn play_screen_receives_function_events_across_replacement() {
    use gw2_rebuild::_scaffold::id_probe::IdProbe;
    use gw2_rebuild::graphwar_backend::GraphwarBackend;
    use gw2_rebuild::graphwar_event::GraphwarEvent;
    use serde_json::{json, Value};
    use std::rc::Rc;

    let _ids = IdProbe::install(1);
    let mut backend = GraphwarBackend::default();
    let mut sink = MockButtonSink::default();
    let mut screen = Some(PlayScreenState::new(&mut backend, &mut sink));
    assert_eq!(sink.set_calls, [(ButtonSlot::ViewFunction, 0), (ButtonSlot::Names, 1)]);
    let lines = include_str!("../fixtures/play_subscriptions.jsonl");
    assert_eq!(lines.lines().count(), 10);
    for line in lines.lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let op = row["op"].as_str().unwrap();
        match op {
            "new" => {
                let expected: Vec<_> = row["subscriptions"].as_array().unwrap().iter()
                    .map(|s| json!([s[0], s[1]])).collect();
                assert_eq!(json!(backend.subscription_names()), json!(expected));
                assert!(!screen.as_ref().unwrap().borrow().function_event_dirty);
            }
            "client" => {
                backend.start_client_to_replay(
                    vec![],
                    #[cfg(not(feature = "player-build"))]
                    |_| (),
                );
                let handler = &backend.client.as_ref().unwrap().event_handler;
                let mut expected = Vec::new();
                let mut actual = Vec::new();
                for proxy in row["proxies"].as_array().unwrap() {
                    let (id, name) = backend.subscription_names().into_iter()
                        .find(|(id, _)| proxy[2] == *id).unwrap();
                    assert_eq!(name, if proxy[0] == 33 { "function_fire_event" } else { "function_info_event" });
                    assert!(id > 0);
                    actual.extend(handler.subscriber_ids(&name));
                    expected.push(proxy[1].as_u64().unwrap() as u32);
                }
                let first = *expected.iter().min().unwrap();
                actual.retain(|id| *id >= first);
                expected.sort_unstable();
                actual.sort_unstable();
                assert_eq!(actual, expected);
            }
            "event" | "expired" => {
                if op == "expired" {
                    let value = screen.take().unwrap();
                    let weak = Rc::downgrade(&value);
                    drop(value);
                    assert!(weak.upgrade().is_none());
                } else {
                    screen.as_ref().unwrap().borrow_mut().function_event_dirty = false;
                }
                let event = match row["tag"].as_u64().unwrap() {
                    43 => GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                        player_id: 50,
                        soldier_id: 51,
                    }),
                    35 => GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
                        owner_id: 51,
                        function: "x".into(),
                        corrected_function: None,
                    }),
                    33 => GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: 51 }),
                    tag => panic!("unexpected {tag}"),
                };
                let raw = event.serialize().unwrap();
                assert_eq!(serde_json::from_slice::<Value>(&raw).unwrap(), row["event"]);
                let client = backend.client.as_mut().unwrap();
                client.event_queue.borrow_mut().add_event(event);
                client.event_handler.process_events();
                if let Some(control) = &screen {
                    assert_eq!(row["dirty"], control.borrow().function_event_dirty);
                }
            }
            _ => panic!("unexpected {op}"),
        }
        if let Some(control) = &screen {
            assert_eq!(row["counts"], json!([Rc::strong_count(control), 1 + Rc::weak_count(control), 0]));
            assert!(control.try_borrow_mut().is_ok());
        }
    }
}

#[test]
fn toggles_are_binary_and_mark_dirty_flags_correctly() {
    let mut ctrl = PlayScreenState::default();
    let mut sink = MockButtonSink::default();

    // show_names 初值 true：翻转 false → true
    assert!(!ctrl.toggle_names(&mut sink));
    assert!(!ctrl.show_names);
    assert!(ctrl.toggle_names(&mut sink));
    assert!(ctrl.show_names);

    // view_functions 初值 false：二态翻转 true → false（绝无第三态）
    assert!(ctrl.toggle_view_functions(&mut sink));
    assert!(ctrl.view_functions);
    assert!(ctrl.view_functions_toggle_dirty);
    ctrl.view_functions_toggle_dirty = false;
    assert!(!ctrl.toggle_view_functions(&mut sink));
    assert!(!ctrl.view_functions);
    assert!(ctrl.view_functions_toggle_dirty);

    assert_eq!(
        sink.set_calls,
        vec![
            (ButtonSlot::Names, 0),
            (ButtonSlot::Names, 1),
            (ButtonSlot::ViewFunction, 1),
            (ButtonSlot::ViewFunction, 0),
        ]
    );
}

// ---------------------------------------------------------------------------
// 5. PlayScreenState::process 四段回归。原版对应 GraphwarPlayScreenControl::process (0x3dcbb0)。
// ---------------------------------------------------------------------------

#[test]
fn timer_label_formatting_matches_bitwise_fmt_templates() {
    // 有限时档：rem = end.saturating_sub(now), mins = rem/3600, secs = (rem/60)%60
    assert_eq!(format_timer_label(0, Some(10800), None, 0), "03:00");
    assert_eq!(format_timer_label(1, Some(10800), None, 0), "02:59", "整数向下取整：3m 过 1 tick 即 02:59");
    assert_eq!(format_timer_label(0, Some(1800), None, 0), "00:30", "Timer30s");
    assert_eq!(format_timer_label(0, Some(18000), None, 0), "05:00", "Timer5m");
    assert_eq!(format_timer_label(20000, Some(18000), None, 0), "00:00", "超时饱和为 00:00");

    // 无限时 + 回合上限：format!("{:^5}", rem_turns)（居中 5 宽）
    assert_eq!(format_timer_label(100, None, Some(6), 0), "  6  ");
    assert_eq!(format_timer_label(100, None, Some(6), 5), "  1  ");
    assert_eq!(format_timer_label(100, None, Some(6), 9), "  0  ");
    assert_eq!(format_timer_label(100, None, Some(12), 0), " 12  ");

    // 无限时 + 无回合上限：5 个 ASCII 空格（非空串）
    assert_eq!(format_timer_label(100, None, None, 0), TIMER_BLANK_TEXT);
    assert_eq!(TIMER_BLANK_TEXT, "     ");
    assert_eq!(TIMER_BLANK_TEXT.len(), 5);
}

#[test]
fn y_button_and_play_pause_predicates_match_disassembly() {
    // YButton：NormalFunction(0) 禁用，DiffEqFunction(1) 启用
    assert!(y_button_disabled_for_function_mode(0));
    assert!(!y_button_disabled_for_function_mode(DIFF_EQ_FUNCTION_MODE));

    // PlayPauseButton：1_000_000_000 表示无冻结时间
    assert!(!play_pause_is_paused(RUNNING_TICK_NANOS));
    assert!(play_pause_is_paused(0));
    assert!(play_pause_is_paused(16_666_667));
    assert!(play_pause_is_paused(999_999_999));

    // ColorManager 缺省色 = (50, 50, 50) / 255
    assert_eq!(rgb_to_entry_color(None), DEFAULT_ENTRY_COLOR);
    assert_eq!(rgb_to_entry_color(Some([255, 0, 51])), [1.0, 0.0, 51.0 / 255.0, 1.0]);
}

#[derive(Default)]
struct MockProcessHost {
    has_client: bool,
    now_tick: u32,
    tick_at_set: Option<u32>,
    clock_ops: std::cell::RefCell<Vec<&'static str>>,
    end_of_turn: Option<u32>,
    turn_limit: Option<u32>,
    turn_count: u32,
    game_state: u8,
    function_mode: u8,
    current_soldiers: Vec<u32>,
    soldier_owners: BTreeMap<u32, u32>,
    function_texts: BTreeMap<u32, String>,
    player_names: BTreeMap<u32, String>,
    player_colors: BTreeMap<u32, [u8; 3]>,
    history: Vec<FunctionData>,
    tick_override_nanos: u32,
    play_pause_icon: Option<PlayPauseIcon>,
    play_pause_updates: Vec<PlayPauseIcon>,
    y_disabled: bool,
    y_updates: Vec<bool>,
    timer_texts: Vec<String>,
    rt_ops: Vec<String>,
    rt_clears: usize,
}

impl PlayScreenProcessHost for MockProcessHost {
    type Label = ();

    fn has_game_client(&self) -> bool {
        self.has_client
    }
    fn now_tick(&self) -> u32 {
        self.clock_ops.borrow_mut().push("now_tick");
        self.now_tick
    }
    fn end_of_turn_tick(&self) -> Option<u32> {
        self.clock_ops.borrow_mut().push("end_of_turn");
        self.end_of_turn
    }
    fn turn_limit(&self) -> Option<u32> {
        self.clock_ops.borrow_mut().push("turn_limit");
        self.turn_limit
    }
    fn turn_count(&self) -> u32 {
        self.clock_ops.borrow_mut().push("turn_count");
        self.turn_count
    }
    fn set_timer_text(&mut self, text: &str) {
        self.clock_ops.get_mut().push("label");
        self.timer_texts.push(text.to_string());
        if let Some(tick) = self.tick_at_set {
            self.now_tick = tick;
        }
    }
    fn game_state(&self) -> u8 {
        self.clock_ops.borrow_mut().push("game_state");
        self.game_state
    }
    fn function_mode(&self) -> u8 {
        self.function_mode
    }
    fn current_turn_soldiers(&self) -> Vec<u32> {
        self.current_soldiers.clone()
    }
    fn soldier_owner(&self, soldier_id: u32) -> Option<u32> {
        self.soldier_owners.get(&soldier_id).copied()
    }
    fn function_text(&self, soldier_id: u32) -> Option<String> {
        self.function_texts.get(&soldier_id).cloned()
    }
    fn player_name(&self, player_id: u32) -> Option<String> {
        self.player_names.get(&player_id).cloned()
    }
    fn player_color(&self, player_id: u32) -> Option<[u8; 3]> {
        self.player_colors.get(&player_id).copied()
    }
    fn function_history(&self) -> &[FunctionData] {
        &self.history
    }
    fn view_functions_label(&mut self) -> () {}
    fn rich_text_clear(&mut self, _label: ()) {
        self.rt_clears += 1;
        self.rt_ops.push("clear".into());
    }
    fn rich_text_push_color(&mut self, _label: (), color: [f32; 4]) {
        self.rt_ops.push(format!("color({:.3},{:.3},{:.3})", color[0], color[1], color[2]));
    }
    fn rich_text_get_size(&mut self, _label: ()) -> (f32, f32) {
        (500.0, 200.0)
    }
    fn rich_text_push_font_size(&mut self, _label: (), size: i32) {
        self.rt_ops.push(format!("size({size})"));
    }
    fn rich_text_push_outline_size(&mut self, _label: (), _size: i32) {}
    fn rich_text_push_outline_color(&mut self, _label: (), _color: [f32; 4]) {}
    fn rich_text_append_text(&mut self, _label: (), text: &str) {
        self.rt_ops.push(format!("text({text})"));
    }
    fn rich_text_pop(&mut self, _label: ()) {}
    fn tick_override_nanos(&self) -> u32 {
        self.tick_override_nanos
    }
    fn current_play_pause_icon(&self) -> Option<PlayPauseIcon> {
        self.play_pause_icon
    }
    fn set_play_pause_icon(&mut self, icon: PlayPauseIcon) {
        self.play_pause_icon = Some(icon);
        self.play_pause_updates.push(icon);
    }
    fn y_button_is_disabled(&self) -> bool {
        self.y_disabled
    }
    fn set_y_button_disabled(&mut self, disabled: bool) {
        self.y_disabled = disabled;
        self.y_updates.push(disabled);
    }
}

#[test]
fn timer_precedes_a_fresh_clock_read_and_skips_unused_turn_fields() {
    for (deadline, limit, labels, fields) in [
        (Some(3730), Some(8), ["01:00", "00:59"], &[][..]),
        (None, Some(8), ["  3  "; 2], &["turn_limit", "turn_count"][..]),
        (None, None, ["     "; 2], &["turn_limit"][..]),
    ] {
        for (before, after, label, redraw) in [(130, 131, labels[0], true), (131, 130, labels[1], false)] {
            let mut ctrl = PlayScreenState::default();
            ctrl.last_game_state = WAITING_FOR_FUNCTIONS_STATE;
            ctrl.refresh_tick = Some(131);
            let mut host = MockProcessHost {
                has_client: true,
                now_tick: before,
                tick_at_set: Some(after),
                end_of_turn: deadline,
                turn_limit: limit,
                turn_count: 5,
                game_state: WAITING_FOR_FUNCTIONS_STATE,
                ..Default::default()
            };
            let report = ctrl.process(&mut host);
            let mut want = vec!["now_tick", "end_of_turn"];
            want.extend_from_slice(fields);
            want.extend(["label", "now_tick", "game_state"]);
            assert_eq!(host.clock_ops.into_inner(), want);
            assert_eq!(host.timer_texts, [label]);
            assert_eq!(report.timer_text.as_deref(), Some(label));
            assert_eq!(report.view_functions_refreshed, redraw);
            assert_eq!(host.rt_clears, usize::from(redraw));
            assert_eq!(ctrl.refresh_tick, Some(131));
        }
    }
}

#[test]
fn process_respects_client_gate_and_runs_all_four_sections() {
    let mut ctrl = PlayScreenState::default();
    let mut host = MockProcessHost {
        has_client: false,
        now_tick: 120,
        end_of_turn: Some(3720),
        game_state: WAITING_FOR_FUNCTIONS_STATE,
        function_mode: DIFF_EQ_FUNCTION_MODE,
        y_disabled: true,
        ..Default::default()
    };

    // [backend+0x1e0] == 0 ⇒ 直接返回
    let r0 = ctrl.process(&mut host);
    assert!(!r0.ran);
    assert!(host.timer_texts.is_empty());
    assert!(host.y_updates.is_empty());

    // 开启 client + 准备玩家、当前待发函数、历史记录（两项）
    host.has_client = true;
    host.current_soldiers = vec![101];
    host.soldier_owners.insert(101, 1);
    host.function_texts.insert(101, "x+y".into());
    host.player_names.insert(1, "Alice".into());
    host.player_names.insert(2, "Bob".into());
    host.player_colors.insert(1, [255, 0, 0]);
    // 玩家 2 故意不设颜色，检验 (50,50,50)/255 缺省色
    host.history = vec![
        FunctionData::new("x", 1, 101),
        FunctionData::new("sin(x)", 2, 202),
    ];
    host.tick_override_nanos = 16_666_667;

    // 首次 process（view_functions=false）：仍因 last_game_state(7) != 2 触发清空，但不追加条目
    let r1 = ctrl.process(&mut host);
    assert!(r1.ran);
    assert_eq!(r1.timer_text.as_deref(), Some("01:00"));
    assert!(r1.view_functions_refreshed);
    assert_eq!(r1.pending_entries_appended, 0);
    assert_eq!(r1.history_entries_appended, 0);
    assert_eq!(r1.play_pause_icon_updated, Some(PlayPauseIcon::Play));
    assert_eq!(r1.y_button_disabled_updated, Some(false), "DiffEq 模式启用 YButton");
    assert!(!host.y_disabled);

    // 稳态帧：无脏标记且状态未变 ⇒ 不重复刷 ViewFunctionsLabel、不重复设按钮图标/disabled
    let r2 = ctrl.process(&mut host);
    assert!(!r2.view_functions_refreshed);
    assert_eq!(r2.play_pause_icon_updated, None);
    assert_eq!(r2.y_button_disabled_updated, None);

    // 打开 view_functions（二态开关）⇒ 先渲染当前待开火士兵，再逆序渲染历史（Bob 在 Alice 之前）
    let mut btn_sink = MockButtonSink::default();
    assert!(ctrl.toggle_view_functions(&mut btn_sink));
    host.rt_ops.clear();
    let r3 = ctrl.process(&mut host);
    assert!(r3.view_functions_refreshed);
    assert_eq!(r3.pending_entries_appended, 1);
    assert_eq!(r3.history_entries_appended, 2);
    let appended_texts: Vec<&str> = host
        .rt_ops
        .iter()
        .filter_map(|op| op.strip_prefix("text(").and_then(|s| s.strip_suffix(')')))
        .collect();
    assert_eq!(
        appended_texts,
        vec![
            "Alice: ", "dy/dx = ", "x\u{200b}+\u{200b}y", "\n",
            "Bob: ", "dy/dx = ", "sin\u{200b}(\u{200b}x\u{200b})\u{200b}", "\n",
            "Alice: ", "dy/dx = ", "x", "\n",
        ],
        "顺序必须为：当前回合待开火(Alice) → 历史逆序(Bob → Alice)，且 DiffEq 使用 dy/dx = 前缀"
    );
    // 验证 Bob 缺色时使用 (50/255 ≈ 0.196)
    let expected_default = format!(
        "color({:.3},{:.3},{:.3})",
        DEFAULT_ENTRY_COLOR[0], DEFAULT_ENTRY_COLOR[1], DEFAULT_ENTRY_COLOR[2]
    );
    assert!(host.rt_ops.contains(&expected_default));

    // 切到非 WaitingForFunctions 状态（例如 ExecutingResults = 3）且 Normal 模式：
    // 跳过待开火士兵，仍逆序渲染历史（前缀切换为 "f(x) = "），且 YButton 变回 disabled=true
    host.game_state = 3;
    host.function_mode = 0;
    host.tick_override_nanos = RUNNING_TICK_NANOS; // 解除暂停
    host.rt_ops.clear();
    let r4 = ctrl.process(&mut host);
    assert!(r4.view_functions_refreshed);
    assert_eq!(r4.pending_entries_appended, 0);
    assert_eq!(r4.history_entries_appended, 2);
    assert_eq!(r4.play_pause_icon_updated, Some(PlayPauseIcon::Pause));
    assert_eq!(r4.y_button_disabled_updated, Some(true));
    assert!(host.rt_ops.iter().any(|op| op == "text(f(x) = )"));

    // on_function_event() 触发重绘，refresh_tick 到点触发重绘
    ctrl.on_function_event();
    assert!(ctrl.process(&mut host).view_functions_refreshed);
    assert!(!ctrl.process(&mut host).view_functions_refreshed);
    ctrl.refresh_tick = Some(200);
    host.now_tick = 199;
    assert!(!ctrl.process(&mut host).view_functions_refreshed);
    host.now_tick = 200;
    assert!(ctrl.process(&mut host).view_functions_refreshed);
}

// ---------------------------------------------------------------------------
// 6. GraphwarAudioControl: 常数、静音双标志、humm PCM 泵与队列泵真值
// ---------------------------------------------------------------------------

#[test]
fn audio_constants_and_layout_offsets_match_arm64_and_x86() {
    assert_eq!(HUM_TICKS_PER_SAMPLE.to_bits(), 0x3b75_c28f);
    assert_eq!(HUM_MOD_DEPTH.to_bits(), 0x3e4c_cccd);
    assert_eq!(PCM_FULL_SCALE.to_bits(), 0x46ff_fe00);
    assert_eq!(HUM_MIX_RATE, 16000.0);
    assert_eq!(HUM_BUFFER_LENGTH, 0.1);
    assert_eq!(HUM_HEIGHT_DIVISOR, 15.0);
    assert_eq!(HUM_SLOPE_SCALE, -0.5);
    assert_eq!(HUM_POINTS_PER_TICK, 30.0);
    assert_eq!(HUMM_RUNNING_NANOS, 1_000_000_000);
    assert_eq!(TEXTURE_LOADER_OFFSET, 0x20);
    assert_eq!(SOUND_PARENT_OFFSET, 0x60);
    assert_eq!(MUTE_BUTTON_OFFSET, 0x70);
    assert_eq!(MUTE_BUTTON_NODE, "MuteButton");
    use gw2_rebuild::graphwar_texture_loader::{mute_button_icon_name, ui_icon_path};
    assert_eq!(ui_icon_path(mute_button_icon_name(true)), "res://mute.svg");
    assert_eq!(ui_icon_path(mute_button_icon_name(false)), "res://unmute.svg");
    assert_eq!(
        audio_asset_candidates("res://assets", SoundSlot::Explosion.path()),
        vec!["res://sounds/explosion.mp3", "res://assets/sounds/explosion.mp3"]
    );
}

#[test]
fn humm_pitch_modulation_and_linear_interpolation_match_disassembly() {
    // 水平直线 y=0：slope=0 ⇒ sigmoid=0 ⇒ phase_step = (0 + 0)*0.2 + 1.0 = 1.0
    assert!((humm_phase_step((0.0, 0.0).into(), (1.0, 0.0).into()) - 1.0).abs() < 1e-6);

    // 高处正斜率提高音高，低处负斜率降低音高
    let high_up = humm_phase_step((0.0, 10.0).into(), (1.0, 15.0).into());
    let low_down = humm_phase_step((0.0, -10.0).into(), (1.0, -15.0).into());
    assert!(high_up > 1.2, "high_up={high_up}");
    assert!(low_down < 0.8, "low_down={low_down}");

    // 首尾回绕线性插值：samples=[0, 32767]，phase=1.5 ⇒ 0.5*1.0 + 0.5*0.0 = 0.5
    let pcm_i16 = [0i16, 32767];
    let pcm_f32: Vec<f32> = pcm_i16.iter().copied().map(normalize_pcm).collect();
    assert!((sample_humm_pcm_i16(&pcm_i16, 0.25) - 0.25).abs() < 1e-6);
    assert!((sample_humm_pcm_i16(&pcm_i16, 1.5) - 0.5).abs() < 1e-6);
    assert_eq!(
        sample_humm_pcm_i16(&pcm_i16, 1.5),
        sample_humm_pcm_f32(&pcm_f32, 1.5)
    );

    // 合成器：i16 与归一化 f32 路径输出逐位一致，且 pt_idx < 2 时跳过
    let points: Vec<(f64, f64)> = (0..100).map(|i| (i as f64 * 0.1, 0.0)).collect();
    let mut s1 = HummStreamState::new(10.0);
    let mut s2 = HummStreamState::new(10.0);
    let f1 = synthesize_humm_frames_i16(&pcm_i16, &points, 10, &mut s1, 40);
    let f2 = synthesize_humm_frames_f32(&pcm_f32, &points, 10, &mut s2, 40);
    assert_eq!(f1, f2);
    // 前 ~18 样本 (18 * 0.00375 * 30 = 2.025) 达到 pt_idx >= 2 后才开始产出帧
    assert!(f1.len() > 15 && f1.len() < 40, "产出帧数={}", f1.len());
}

#[derive(Default)]
struct MockAudioHost {
    has_client: bool,
    now_tick: u32,
    tick_override_nanos: u32,
    active_fns: Vec<u32>,
    trajectories: BTreeMap<u32, (u32, Vec<(f64, f64)>)>,
    humm_states: BTreeMap<u32, HummStreamState>,
    humm_avail: usize,
    humm_pcm: Vec<i16>,
    pushed_buffers: Vec<(u32, usize)>,
    effect_playing: Vec<bool>,
    effect_play_calls: Vec<usize>,
    effect_freed_count: usize,
    bus_mutes: Vec<bool>,
    mute_icons: Vec<bool>,
}

impl AudioControlHost for MockAudioHost {
    fn has_game_client(&self) -> bool {
        self.has_client
    }
    fn now_tick(&self) -> u32 {
        self.now_tick
    }
    fn tick_override_nanos(&self) -> u32 {
        self.tick_override_nanos
    }
    fn active_functions_no_fade(&self, _now_tick: u32) -> Vec<u32> {
        self.active_fns.clone()
    }
    fn has_humm_player(&self, id: u32) -> bool {
        self.humm_states.contains_key(&id)
    }
    fn humm_player_ids(&self) -> Vec<u32> {
        self.humm_states.keys().copied().collect()
    }
    fn spawn_humm_player(&mut self, id: u32, base_tick: f32) {
        self.humm_states.insert(id, HummStreamState::new(base_tick));
    }
    fn free_humm_player(&mut self, id: u32) {
        self.humm_states.remove(&id);
    }
    fn pump_humm_frames(&mut self, id: u32) -> usize {
        let (active_tick, points) = &self.trajectories[&id];
        let Some(state) = self.humm_states.get_mut(&id) else {
            return 0;
        };
        let frames =
            synthesize_humm_frames_i16(&self.humm_pcm, points, *active_tick, state, self.humm_avail);
        let n = frames.len();
        self.pushed_buffers.push((id, n));
        n
    }
    fn is_effect_playing(&self, index: usize, _: &SoundSlot) -> bool {
        self.effect_playing.get(index).copied().unwrap_or(false)
    }
    fn play_effect(&mut self, index: usize, _: &mut gw2_rebuild::graphwar_audio_control::RecordedEffect) {
        self.effect_play_calls.push(index);
        if let Some(flag) = self.effect_playing.get_mut(index) {
            *flag = true;
        }
    }
    fn free_effect(&mut self, index: usize, _: &SoundSlot) {
        self.effect_playing.remove(index);
        self.effect_freed_count += 1;
    }
    fn set_master_bus_mute(&mut self, muted: bool) {
        self.bus_mutes.push(muted);
    }
    fn set_mute_button_icon(&mut self, muted: bool) {
        self.mute_icons.push(muted);
    }
}

#[test]
fn audio_mute_distinguishes_user_mute_from_hidden_mute() {
    let mut audio = RecordingAudioControl::default();
    let mut host = MockAudioHost::default();

    // set_muted：同时改 MuteButton 图标与 Master 总线
    assert!(audio.set_muted_with_host(true, &mut host));
    assert_eq!(host.mute_icons, vec![true]);
    assert_eq!(host.bus_mutes, vec![true]);

    // set_hidden_muted（如回放暂停）：只改 Master 总线，不碰 MuteButton 图标
    assert!(audio.set_hidden_muted_with_host(true, &mut host));
    assert_eq!(host.mute_icons, vec![true], "set_hidden_muted 不得改 MuteButton 图标");
    assert_eq!(host.bus_mutes, vec![true, true]);

    // 解除用户静音，但 hidden_muted 仍为 true ⇒ 图标变回 false，总线保持 true
    assert!(audio.set_muted_with_host(false, &mut host));
    assert_eq!(host.mute_icons, vec![true, false]);
    assert_eq!(host.bus_mutes, vec![true, true, true]);

    // 解除 hidden_muted ⇒ 总线恢复 false
    assert!(!audio.set_hidden_muted_with_host(false, &mut host));
    assert_eq!(host.mute_icons, vec![true, false]);
    assert_eq!(host.bus_mutes, vec![true, true, true, false]);
}

#[test]
fn audio_process_pumps_humm_and_drains_effect_queue_by_start_tick() {
    let mut audio = RecordingAudioControl::default();
    let pts: Vec<(f64, f64)> = (0..120).map(|i| (i as f64 * 0.1, (i as f64) * 0.05)).collect();
    let mut host = MockAudioHost {
        has_client: true,
        now_tick: 100,
        tick_override_nanos: HUMM_RUNNING_NANOS,
        active_fns: vec![7],
        trajectories: BTreeMap::from([(7, (99, pts))]),
        humm_avail: 64,
        humm_pcm: vec![0, 16384, 32767, -16384],
        ..Default::default()
    };

    // 入队 3 个音效：#0 立即(pop, tick 0)，#1 tick 100(explosion)，#2 未来 tick 150(squash)
    audio.on_soldier_info();
    host.effect_playing.push(false);
    audio.on_effect_info(0, 100);
    host.effect_playing.push(false);
    audio.on_effect_info(1, 150);
    host.effect_playing.push(false);

    // 帧 1（tick=100）：spawn humm #7、推送帧；只播 #0，#1 同轮到期后释放，#2 留到未来
    let r1 = audio.process(&mut host);
    assert!(r1.ran);
    assert_eq!(r1.humm_spawned, vec![7]);
    assert!(r1.humm_frames_pushed > 0);
    assert_eq!(r1.effects_started, 1);
    assert_eq!(r1.effects_freed, 1);
    assert_eq!(host.effect_play_calls, [0]);
    assert_eq!(audio.pending(), 2);
    assert!(audio.queue[0].started && !audio.queue[1].started);
    assert_eq!(audio.queue[1].slot, SoundSlot::Squash);
    assert_eq!(host.humm_states[&7].base_tick, 100.0);

    // 有冻结时刻，暂停推帧。
    host.tick_override_nanos = 0;
    let r_pause = audio.process(&mut host);
    assert_eq!(r_pause.humm_frames_pushed, 0);

    // 帧 2（tick=120）：#0 播完（is_playing=false）⇒ 被 retain 清理释放；#7 结束 ⇒ humm 被释放
    host.tick_override_nanos = HUMM_RUNNING_NANOS;
    host.now_tick = 120;
    host.active_fns.clear();
    host.effect_playing[0] = false;
    let r2 = audio.process(&mut host);
    assert_eq!(r2.humm_freed, vec![7]);
    assert_eq!(r2.effects_freed, 1);
    assert_eq!(audio.pending(), 1);
    assert_eq!(audio.queue[0].slot, SoundSlot::Squash);
    assert_eq!(host.effect_play_calls, [0]);

    // 帧 3（tick=150）：#2 到点开播；随后 game_state_event(1) 一次性清空队列
    host.now_tick = 150;
    let r3 = audio.process(&mut host);
    assert_eq!(r3.effects_started, 1);
    assert_eq!(audio.on_game_state_info(GAME_STATE_CLEAR), 1);
    assert_eq!(audio.pending(), 0);
}

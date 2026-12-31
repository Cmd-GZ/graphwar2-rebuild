//! Wave 2A Foundation 验收测试：覆盖 `GraphwarAdSwitch` (C-18)、`GraphwarNodes`、
//! `GraphwarButton`、`GraphwarTextureLoader` 与 `GraphwarRootNode`（极性修复、
//! 15 屏表、叠层 `show_pop_up`、C-09 `AppMode`/`Option<GraphwarGameState>` 与
//! 完整 39+2 `process_button_pressed` 命令总线）。
//!
//! 回归保护测试，真值均源自 Linux/Windows/Android 2.0.60 二进制反汇编与回收 `.tscn`。

use std::collections::BTreeMap;
use std::net::SocketAddr;

#[path = "support/root_model.rs"]
pub mod graphwar_root_node;
#[cfg(not(feature = "player-build"))]
use gw2_rebuild::_scaffold::re_meta::graphwar_root_node::{
    constructor_init_fields, FN_SCREEN_GET, FN_SHOW_POP_UP,
};
#[cfg(feature = "player-build")]
use graphwar_root_node::{constructor_init_fields, FN_SCREEN_GET, FN_SHOW_POP_UP};
use graphwar_root_node::{
    apply_show_screen, classify_button_command,
    decode_optional_game_state, encode_optional_game_state,
    screen_swap, show_pop_up, AppMode, ButtonCommand,
    CommandBusHost, GameStateTransitionHost, GraphwarGameState, PopUpHost, RootControlState,
    Screen, ScreenHost, ScreenSwap, ADD_BOT_STRENGTHS, ALL_GAME_STATES, ALL_SCREENS,
    CMD_NEXT_CHECKPOINT, CMD_PREV_CHECKPOINT, DEFAULT_DISCONNECT_REASON,
    GAME_STATE_NONE_NICHE, STATIC_BUTTON_COMMAND_KEYS,
};
use gw2_rebuild::graphwar_texture_loader::{
    lock_button_icon_name, mute_button_icon_name, names_button_icon_name, play_pause_icon_name,
    rank_icon_path, ui_icon_path, view_functions_button_icon_name, ChatTextures, EMPTY_SET_ICON,
    RANKS,
};

// ---------------------------------------------------------------------------
// 1. ScreenSwap 极性修复 + 15 屏表 + 叠层 show_pop_up vs show_screen
// ---------------------------------------------------------------------------

#[test]
fn play_screen_ad_swap_polarity_matches_binary() {
    // 进入 PlayScreen（隐藏 → 可见，play_screen_visible == false）才拆广告
    assert_eq!(
        screen_swap("PlayScreen", "PlayScreen", true, false),
        ScreenSwap::ShowAndDestroyAdView
    );
    assert_eq!(
        screen_swap("PlayScreen", "PlayScreen", true, true),
        ScreenSwap::Show
    );
    assert_eq!(
        screen_swap("PlayScreen", "PlayScreen", false, false),
        ScreenSwap::Show
    );
    // 离开 PlayScreen（可见 → 隐藏，play_screen_visible == true）才建广告
    assert_eq!(
        screen_swap("PlayScreen", "MainMenu", true, true),
        ScreenSwap::HideAndCreateAdView
    );
    assert_eq!(
        screen_swap("PlayScreen", "MainMenu", true, false),
        ScreenSwap::Hide
    );
    assert_eq!(
        screen_swap("PlayScreen", "MainMenu", false, true),
        ScreenSwap::Hide
    );
}

#[test]
fn fifteen_screens_match_recovered_main_tscn_and_stacking_rules() {
    assert_eq!(ALL_SCREENS.len(), 15);
    assert_eq!(FN_SHOW_POP_UP, FN_SCREEN_GET);
    assert_eq!(Screen::ConfirmPlayExitPopUp.name(), "ConfirmPlayExitPopUp");
    assert_eq!(Screen::ConfirmPlayExitPopUp.len(), 20);
    assert_eq!(Screen::ChatPopUp.name(), "ChatPopUp");
    assert_eq!(Screen::ChatPopUp.len(), 9);
    assert!(Screen::from_name("ConfirmPlay").is_err());
    assert!(Screen::from_name("ExitPopUp").is_err());

    let popups: Vec<Screen> = ALL_SCREENS
        .iter()
        .copied()
        .filter(|s| s.is_popup_by_name())
        .collect();
    assert_eq!(popups.len(), 8);
    assert!(popups.iter().all(|s| s.name().ends_with("PopUp")));

    // 模拟 15 屏可见性表：show_pop_up 叠层显示不隐藏底层屏，show_screen 统一收起弹窗
    struct FakeScreens {
        vis: BTreeMap<&'static str, bool>,
        deferred: Vec<String>,
    }
    impl ScreenHost for FakeScreens {
        fn set_visible(&mut self, screen: &str, visible: bool) {
            if let Some(slot) = self.vis.get_mut(screen) {
                *slot = visible;
            }
        }
        fn call_deferred(&mut self, method: &str) {
            self.deferred.push(method.to_owned());
        }
        fn play_screen_visible(&self) -> bool {
            *self.vis.get("PlayScreen").unwrap_or(&false)
        }
    }
    impl PopUpHost for FakeScreens {
        type Node = &'static str;
        fn popup_by_name(&mut self, name: &str) -> Option<Self::Node> {
            self.vis.keys().copied().find(|k| *k == name)
        }
        fn upcast_canvas_item(&mut self, node: Self::Node) -> Self::Node {
            node
        }
        fn set_visible(&mut self, node: Self::Node, visible: bool) {
            if let Some(slot) = self.vis.get_mut(node) {
                *slot = visible;
            }
        }
    }

    let entries: Vec<&'static str> = ALL_SCREENS.iter().map(|s| s.name()).collect();
    let mut host = FakeScreens {
        vis: entries.iter().map(|&n| (n, false)).collect(),
        deferred: Vec::new(),
    };

    apply_show_screen(&mut host, &entries, "PlayScreen", true);
    assert_eq!(host.deferred, vec!["destroy_ad_view"]);
    assert!(host.vis["PlayScreen"]);

    // 叠层打开 ConfirmPlayExitPopUp：PlayScreen 保持可见
    assert!(show_pop_up(&mut host, "ConfirmPlayExitPopUp"));
    assert!(host.vis["PlayScreen"]);
    assert!(host.vis["ConfirmPlayExitPopUp"]);

    // 取消退出调用 show_screen("PlayScreen")：隐藏弹窗且因 PlayScreen 已可见不重复拆广告
    apply_show_screen(&mut host, &entries, "PlayScreen", true);
    assert!(host.vis["PlayScreen"]);
    assert!(!host.vis["ConfirmPlayExitPopUp"]);
    assert_eq!(host.deferred, vec!["destroy_ad_view"]);

    // 离开 PlayScreen：触发 create_ad_view
    apply_show_screen(&mut host, &entries, "MainMenu", true);
    assert!(!host.vis["PlayScreen"]);
    assert!(host.vis["MainMenu"]);
    assert_eq!(host.deferred, vec!["destroy_ad_view", "create_ad_view"]);
}

// ---------------------------------------------------------------------------
// 2. C-09：AppMode (+0x1704) & Option<GraphwarGameState> (+0x1705, niche 8 = None)
// ---------------------------------------------------------------------------

#[test]
fn c09_option_game_state_niche_and_app_mode_decode() {
    // 1 字节 Rust niche 布局验证
    assert_eq!(core::mem::size_of::<GraphwarGameState>(), 1);
    assert_eq!(core::mem::size_of::<Option<GraphwarGameState>>(), 1);
    assert_eq!(GAME_STATE_NONE_NICHE, 8);

    for (idx, st) in ALL_GAME_STATES.iter().enumerate() {
        assert_eq!(st.as_u8(), idx as u8);
        assert_eq!(GraphwarGameState::from_u8(idx as u8), Some(*st));
        assert_eq!(decode_optional_game_state(idx as u8), Ok(Some(*st)));
        assert_eq!(encode_optional_game_state(Some(*st)), idx as u8);
    }
    assert_eq!(GraphwarGameState::from_u8(8), None);
    assert_eq!(decode_optional_game_state(8), Ok(None));
    assert_eq!(encode_optional_game_state(None), 8);
    assert_eq!(decode_optional_game_state(9), Err(9));

    let init = constructor_init_fields();
    assert_eq!(init.app_mode(), Some(AppMode::Campaign));
    assert_eq!(init.previous_game_state(), Ok(None));
    assert_eq!(AppMode::DEFAULT_INIT, AppMode::Campaign);
    assert_eq!(AppMode::from_u8(5), None);

    assert_eq!(AppMode::MainMenu.exit_screen(), Screen::MainMenu);
    assert_eq!(AppMode::Campaign.exit_screen(), Screen::Campaign);
    assert_eq!(AppMode::Multiplayer.exit_screen(), Screen::LanLobby);
    assert_eq!(AppMode::PlayerSettings.exit_screen(), Screen::MainMenu);
    assert_eq!(AppMode::Replay.exit_screen(), Screen::ReplayLobby);
}

#[test]
fn game_state_transitions_match_eight_arm_process_table() {
    #[derive(Default)]
    struct Rec {
        ops: Vec<String>,
        reason: Option<String>,
        mode_at_label: Option<AppMode>,
    }
    impl GameStateTransitionHost for button_model::Model<'_, Rec> {
        transition_model::transition_fields!();

        fn on_show_screen(&mut self, s: Screen) {
            self.ops.push(format!("screen:{}", s.name()));
        }
        fn on_show_pop_up(&mut self, p: Screen) {
            self.ops.push(format!("popup:{}", p.name()));
        }
        fn on_check_save_level(&mut self) {
            assert_eq!(self.state.previous_game_state, Some(GraphwarGameState::EndingGame));
            self.ops.push("check_save_level".into());
        }
        fn on_stop_client(&mut self) {
            self.ops.push("stop_client".into());
        }
        fn on_stop_server(&mut self) {
            self.ops.push("stop_server".into());
        }
        fn on_plane_clear_state(&mut self) {
            self.ops.push("plane_clear".into());
        }
        fn on_update_end_game_pop_up(&mut self) {
            self.ops.push("update_end_game".into());
        }
        fn on_disconnect(&mut self) -> Option<String> {
            self.ops.push("disconnect".into());
            self.reason.take()
        }
        fn on_set_disconnected_label(&mut self, reason: Option<String>) {
            let text = reason.as_deref().unwrap_or(DEFAULT_DISCONNECT_REASON);
            self.ops.push(format!("disc_label:{text}"));
            if let Some(mode) = self.mode_at_label {
                self.state.app_mode = mode;
            }
        }
    }

    // Connecting -> ConnectingPopUp (stacked)
    let mut st = RootControlState::new();
    st.app_mode = AppMode::Multiplayer;
    let mut rec = Rec::default();
    assert!(process_game_state_transition(
        &mut st,
        &mut rec,
        Some(GraphwarGameState::Connecting)
    ));
    assert_eq!(rec.ops, vec!["popup:ConnectingPopUp"]);
    // 相同状态不重复触发
    assert!(!process_game_state_transition(
        &mut st,
        &mut rec,
        Some(GraphwarGameState::Connecting)
    ));

    // Setup in Multiplayer -> GameSetup + plane_clear
    rec.ops.clear();
    process_game_state_transition(&mut st, &mut rec, Some(GraphwarGameState::Setup));
    assert_eq!(rec.ops, vec!["screen:GameSetup", "plane_clear"]);

    // WaitingForFunctions -> PlayScreen
    rec.ops.clear();
    process_game_state_transition(
        &mut st,
        &mut rec,
        Some(GraphwarGameState::WaitingForFunctions),
    );
    assert_eq!(rec.ops, vec!["screen:PlayScreen"]);

    // EndingGame (Multiplayer) -> update_end_game + EndGamePopUp
    rec.ops.clear();
    process_game_state_transition(&mut st, &mut rec, Some(GraphwarGameState::EndingGame));
    assert_eq!(rec.ops, vec!["update_end_game", "popup:EndGamePopUp"]);

    // EndingGame (Campaign) -> update_end_game + EndGamePopUp
    st.app_mode = AppMode::Campaign;
    st.previous_game_state = Some(GraphwarGameState::ExecutingResults);
    rec.ops.clear();
    process_game_state_transition(&mut st, &mut rec, Some(GraphwarGameState::EndingGame));
    assert_eq!(rec.ops, vec!["update_end_game", "popup:EndGamePopUp"]);

    // EndingGame (Replay / MainMenu / PlayerSettings) -> keep EndGamePopUp hidden
    // (Linux 2.0.60 `0x3a6f50..0x3a6f5e`: `dec %al; cmp $0x2, %al; jae 0x3a8a09`).
    for mode in [AppMode::Replay, AppMode::MainMenu, AppMode::PlayerSettings] {
        st.app_mode = mode;
        st.previous_game_state = Some(GraphwarGameState::ExecutingResults);
        rec.ops.clear();
        assert!(process_game_state_transition(
            &mut st,
            &mut rec,
            Some(GraphwarGameState::EndingGame)
        ));
        assert!(
            rec.ops.is_empty(),
            "EndingGame in {mode:?} must not emit update_end_game or EndGamePopUp, got {:?}",
            rec.ops
        );
        assert_eq!(st.previous_game_state, Some(GraphwarGameState::EndingGame));
    }

    // Campaign: EndingGame -> Setup 触发 check_save_level + 停服 + 回 Campaign + plane_clear
    st.app_mode = AppMode::Campaign;
    st.previous_game_state = Some(GraphwarGameState::EndingGame);
    rec.ops.clear();
    process_game_state_transition(&mut st, &mut rec, Some(GraphwarGameState::Setup));
    assert_eq!(
        rec.ops,
        vec![
            "check_save_level",
            "stop_client",
            "stop_server",
            "screen:Campaign",
            "plane_clear"
        ]
    );

    // The native probe checks backend cleanup inside the disconnect callback.
    st.app_mode = AppMode::Multiplayer;
    rec.ops.clear();
    process_game_state_transition(&mut st, &mut rec, Some(GraphwarGameState::Disconnected));
    let expected_disc = format!("disc_label:{DEFAULT_DISCONNECT_REASON}");
    assert_eq!(
        rec.ops,
        vec![
            "disconnect",
            expected_disc.as_str(),
            "popup:DisconnectedPopUp"
        ]
    );

    // Replay still sets the reason, but does not open a popup.
    st.app_mode = AppMode::Replay;
    st.previous_game_state = Some(GraphwarGameState::ExecutingResults);
    rec.ops.clear();
    rec.reason = Some("EOF".into());
    process_game_state_transition(&mut st, &mut rec, Some(GraphwarGameState::Disconnected));
    assert!(!rec.ops.iter().any(|s| s == "popup:DisconnectedPopUp"));
    assert!(rec.ops.contains(&"disc_label:EOF".to_owned()));

    // Decide whether to open the popup after updating the label.
    for (before, after, show) in [
        (AppMode::Multiplayer, AppMode::Replay, false),
        (AppMode::Replay, AppMode::Multiplayer, true),
    ] {
        st.app_mode = before;
        st.previous_game_state = Some(GraphwarGameState::ExecutingResults);
        rec.ops.clear();
        rec.mode_at_label = Some(after);
        process_game_state_transition(&mut st, &mut rec, Some(GraphwarGameState::Disconnected));
        assert_eq!(rec.ops.iter().any(|s| s == "popup:DisconnectedPopUp"), show);
    }

    // None -> 写回 None (niche 8)
    assert!(process_game_state_transition(&mut st, &mut rec, None));
    assert_eq!(st.previous_game_state, None);
}

// Compare the observable order, including the old state seen by the save gate.
#[test]
fn setup_transition_matches_root_calls_before_writeback() {
    #[derive(serde::Deserialize)]
    struct Case {
        mode: u8,
        previous: Option<u8>,
        events: Vec<String>,
    }
    struct Trace {
        previous: Option<GraphwarGameState>,
        inject: Option<GraphwarGameState>,
        events: Vec<&'static str>,
    }
    impl GameStateTransitionHost for button_model::Model<'_, Trace> {
        transition_model::transition_fields!();

        fn on_show_screen(&mut self, screen: Screen) {
            self.events.push(screen.name());
        }
        fn on_show_pop_up(&mut self, popup: Screen) {
            panic!("unexpected {popup:?}");
        }
        fn on_check_save_level(&mut self) {
            assert_eq!(self.state.previous_game_state, self.previous);
            assert_eq!(self.state.app_mode, AppMode::Campaign);
            self.events.push("check");
            if let Some(value) = self.inject {
                self.state.previous_game_state = Some(value);
            }
        }
        fn on_stop_client(&mut self) {
            self.events.push("stop_client");
        }
        fn on_stop_server(&mut self) {
            self.events.push("stop_server");
        }
        fn on_plane_clear_state(&mut self) {
            self.events.push("clear");
        }
    }

    let rows = include_str!("../fixtures/setup_transition_truth.jsonl");
    assert_eq!(rows.lines().count(), 45);
    for (i, line) in rows.lines().enumerate() {
        let Case { mode, previous, events } = serde_json::from_str(line).unwrap();
        assert_eq!((mode as usize, previous.unwrap_or(8) as usize), (i / 9, i % 9));
        let previous = previous.map(|raw| GraphwarGameState::from_u8(raw).unwrap());
        let current = Some(GraphwarGameState::Setup);
        let mut state = RootControlState::new();
        state.app_mode = AppMode::from_u8(mode).unwrap();
        state.previous_game_state = previous;
        let mut trace = Trace { previous, inject: None, events: vec![] };
        let changed = process_game_state_transition(&mut state, &mut trace, current);
        assert_eq!(changed, current != previous);
        assert_eq!(state.previous_game_state, current);
        assert_eq!(trace.events, events, "mode={mode}, {previous:?} → {current:?}");
    }

    // Inject a change at the save gate to distinguish a reload from a cached value.
    use GraphwarGameState::{EndingGame, ExecutingResults, Setup};
    for (before, after, expected) in [
        (EndingGame, ExecutingResults, vec!["check", "clear"]),
        (ExecutingResults, EndingGame, vec!["check", "stop_client", "stop_server", "Campaign", "clear"]),
    ] {
        let mut state = RootControlState::new();
        state.app_mode = AppMode::Campaign;
        state.previous_game_state = Some(before);
        let mut trace = Trace { previous: Some(before), inject: Some(after), events: vec![] };
        assert!(process_game_state_transition(&mut state, &mut trace, Some(Setup)));
        assert_eq!(state.previous_game_state, Some(Setup));
        assert_eq!(trace.events, expected);
    }
}

// Run the same state matrix as tools/match_screen.py. Each true bit is an
// observed show_screen("PlayScreen") call, which also clears stacked popups.
#[test]
fn match_screen_calls_follow_the_original_previous_state_gate() {
    #[derive(serde::Deserialize)]
    struct Case {
        mode: u8,
        previous: Option<u8>,
        show: [bool; 4],
    }

    #[derive(Default)]
    struct Trace(Vec<Screen>);
    impl GameStateTransitionHost for button_model::Model<'_, Trace> {
        transition_model::transition_fields!();

        fn on_show_screen(&mut self, screen: Screen) {
            self.0.push(screen);
        }
        fn on_show_pop_up(&mut self, popup: Screen) {
            panic!("unexpected {popup:?}");
        }
    }

    let rows = include_str!("../fixtures/match_screen_truth.jsonl");
    assert_eq!(rows.lines().count(), 45);
    for (i, line) in rows.lines().enumerate() {
        let Case { mode, previous, show } = serde_json::from_str(line).unwrap();
        assert_eq!((mode as usize, previous.unwrap_or(8) as usize), (i / 9, i % 9));
        let prev = previous.map(|raw| GraphwarGameState::from_u8(raw).unwrap());
        for (byte, visible) in (2..=5).zip(show) {
            let current = Some(GraphwarGameState::from_u8(byte).unwrap());
            let mut state = RootControlState::new();
            state.app_mode = AppMode::from_u8(mode).unwrap();
            state.previous_game_state = prev;
            let mut trace = Trace::default();
            let changed = process_game_state_transition(&mut state, &mut trace, current);
            assert_eq!(changed, current != prev);
            assert_eq!(state.previous_game_state, current);
            let screens = if visible { vec![Screen::PlayScreen] } else { vec![] };
            assert_eq!(trace.0, screens, "mode={mode}, {prev:?} → {current:?}");
        }
    }
}

// ---------------------------------------------------------------------------
// 3. 完整 39 + 2 命令总线（process_button_pressed）
// ---------------------------------------------------------------------------

#[derive(Default)]
struct BusRecorder {
    ops: Vec<String>,
    leader: bool,
    join_ip: String,
    replay_paused: bool,
    perms_granted: bool,
}

use graphwar_root_node as buttons;
#[path = "../scaffold/button_model.rs"]
mod button_model;
use button_model::{process_button_pressed, ModelHooks};
#[path = "../scaffold/transition_model.rs"]
mod transition_model;
use transition_model::process_game_state_transition;

impl ModelHooks for button_model::Model<'_, BusRecorder> {
    fn on_start_server(&mut self, _: Option<&str>) {
        self.ops.push("start_server".into());
    }
    fn on_start_client_to_local_server(&mut self) {
        self.ops.push("client_local".into());
    }
    fn start_video(&mut self, summary: bool) -> Option<()> {
        self.ops.push(if summary { "start_summary" } else { "start_clip" }.into());
        Some(())
    }
    fn on_setup_level(&mut self, level_key: &str) {
        self.ops.push(format!("setup_level:{level_key}"));
    }
    fn on_save_game(&mut self) {
        self.ops.push("save_game".into());
    }
    fn with_video_target(&mut self, _: bool, apply: impl FnOnce(&mut Self, Option<u32>)) {
        apply(self, Some(180));
    }
    fn on_drop_video_writer(&mut self) {
        self.ops.push("drop_video".into());
    }
}

impl CommandBusHost for button_model::Model<'_, BusRecorder> {
    button_model::model_fields!();

    fn on_show_screen(&mut self, s: Screen) {
        self.ops.push(format!("screen:{}", s.name()));
    }
    fn on_show_pop_up(&mut self, p: Screen) {
        self.ops.push(format!("popup:{}", p.name()));
    }
    fn on_populate_join_level_popup(&mut self, level_key: &str) {
        self.ops.push(format!("populate_level:{level_key}"));
    }
    fn on_open_add_bot_popup(&mut self) {
        if self.leader {
            self.on_show_pop_up(Screen::AddBotPopUp);
        }
    }
    fn on_stop_server(&mut self) {
        self.ops.push("stop_server".into());
    }
    fn on_start_client_to_remote_server(&mut self, addr: SocketAddr) {
        self.ops.push(format!("client_remote:{addr}"));
    }
    fn on_stop_client(&mut self) {
        self.ops.push("stop_client".into());
    }
    fn on_check_save_level(&mut self) {
        assert_eq!(self.state.selected_level.as_deref(), Some("level_2"));
        self.ops.push("check_save_level".into());
    }
    fn on_start_lan_broadcaster(&mut self) {
        self.ops.push("start_lan".into());
    }
    fn on_stop_lan_broadcaster(&mut self) {
        self.ops.push("stop_lan".into());
    }
    fn on_start_server_broker_handler(&mut self) {
        self.ops.push("start_broker".into());
    }
    fn on_stop_server_broker_handler(&mut self) {
        self.ops.push("stop_broker".into());
    }
    fn on_request_add_bot(&mut self, strength: u32) {
        self.ops.push(format!("add_bot:{strength}"));
    }
    fn on_join_address(&mut self) -> Option<std::net::SocketAddr> {
        self.join_ip.parse().ok()
    }
    fn on_toggle_mute(&mut self) {
        self.ops.push("toggle_mute".into());
    }
    fn on_set_hidden_muted(&mut self, muted: bool) {
        self.ops.push(format!("hidden_muted:{muted}"));
    }
    fn on_toggle_names(&mut self) {
        self.ops.push("toggle_names".into());
    }
    fn on_toggle_view_functions(&mut self) {
        self.ops.push("toggle_view_functions".into());
    }
    fn on_replay_update(&mut self) {
        self.ops.push("replay_update".into());
    }
    fn on_replay_toggle_pause(&mut self) {
        self.replay_paused = !self.replay_paused;
        self.ops.push("replay_toggle_pause".into());
    }
    fn on_update_replay_mute(&mut self) {
        let paused = self.replay_paused;
        self.on_set_hidden_muted(paused);
    }
    fn on_replay_next_checkpoint(&mut self) {
        self.ops.push("replay_next".into());
    }
    fn on_replay_prev_checkpoint(&mut self) {
        self.ops.push("replay_prev".into());
    }
    fn on_replay_first_checkpoint(&mut self) {
        self.ops.push("replay_first".into());
    }
    fn on_enable_replay_buttons(&mut self) {
        self.ops.push("enable_replay_buttons".into());
    }
    fn on_disable_replay_buttons(&mut self) {
        self.ops.push("disable_replay_buttons".into());
    }
    fn on_enable_play_chat_button(&mut self, enabled: bool) {
        self.ops.push(format!("play_chat:{enabled}"));
    }
    fn on_setup_clear_state(&mut self) {
        self.ops.push("setup_clear".into());
    }
    fn on_plane_clear_state(&mut self) {
        self.ops.push("plane_clear".into());
    }
    fn on_plane_update_entities(&mut self) {
        self.ops.push("plane_update_entities".into());
    }
    fn on_plane_queue_redraw(&mut self) {
        self.ops.push("plane_redraw".into());
    }
    fn on_play_screen_clear_state(&mut self) {
        self.ops.push("play_clear".into());
    }
    fn on_play_screen_queue_redraw(&mut self) {
        self.ops.push("play_redraw".into());
    }
    fn on_request_permissions(&mut self) -> bool {
        self.ops.push("req_perms".into());
        self.perms_granted
    }
    fn on_iap_unlock_skins(&mut self) {
        self.ops.push("iap_unlock_skins".into());
    }
    fn on_backend_button_pressed(&mut self, cmd: &str) {
        self.ops.push(format!("backend:{cmd}"));
    }
}

#[test]
fn all_thirty_nine_plus_two_commands_are_classified_without_collision() {
    assert_eq!(STATIC_BUTTON_COMMAND_KEYS.len(), 40);
    assert_eq!(CMD_NEXT_CHECKPOINT.as_bytes(), &[0xe2, 0x8f, 0xad]);
    assert_eq!(
        CMD_PREV_CHECKPOINT.as_bytes(),
        &[0xe2, 0x8f, 0xae, 0xef, 0xb8, 0x8e]
    );
    for key in STATIC_BUTTON_COMMAND_KEYS {
        assert!(
            !matches!(classify_button_command(key), ButtonCommand::Unhandled(_)),
            "{key:?} 不应落入 Unhandled"
        );
    }
    // contains("level_") 不吞 start_level / cancel_level
    assert_eq!(classify_button_command("level_0"), ButtonCommand::Level("level_0"));
    assert_eq!(classify_button_command("level_20"), ButtonCommand::Level("level_20"));
    assert_eq!(classify_button_command("start_level"), ButtonCommand::StartLevel);
    assert_eq!(classify_button_command("cancel_level"), ButtonCommand::CancelLevel);
    assert_eq!(classify_button_command("start_game"), ButtonCommand::BackendStartGame);
    assert_eq!(classify_button_command("fire"), ButtonCommand::BackendFire);
    assert_eq!(classify_button_command("unknown_cmd"), ButtonCommand::Unhandled("unknown_cmd"));
}

#[test]
fn command_bus_executes_key_branches_and_edge_cases() {
    let mut st = RootControlState::new();
    let mut rec = BusRecorder {
        perms_granted: false,
        ..Default::default()
    };

    // 1) player_settings / exit_player_settings / campaign / exit_campaign
    process_button_pressed(&mut st, &mut rec, "player_settings");
    assert_eq!(st.app_mode, AppMode::PlayerSettings);
    assert_eq!(rec.ops, vec!["screen:PlayerScreen"]);

    rec.ops.clear();
    process_button_pressed(&mut st, &mut rec, "exit_player_settings");
    assert_eq!(st.app_mode, AppMode::MainMenu);
    assert_eq!(rec.ops, vec!["screen:MainMenu"]);

    // 2) level_7 -> start_level / cancel_level
    rec.ops.clear();
    process_button_pressed(&mut st, &mut rec, "campaign");
    process_button_pressed(&mut st, &mut rec, "level_7");
    assert_eq!(st.selected_level.as_deref(), Some("level_7"));
    assert_eq!(
        rec.ops,
        vec!["screen:Campaign", "populate_level:level_7", "popup:JoinLevelPopUp"]
    );

    rec.ops.clear();
    process_button_pressed(&mut st, &mut rec, "start_level");
    assert_eq!(
        rec.ops,
        vec!["start_server", "client_local", "setup_level:level_7"]
    );

    rec.ops.clear();
    process_button_pressed(&mut st, &mut rec, "cancel_level");
    assert_eq!(st.selected_level, None);
    assert_eq!(rec.ops, vec!["screen:Campaign"]);

    // 3) add_bot 房主闸门 + add_bot_0..=5 强度表
    rec.ops.clear();
    rec.leader = false;
    process_button_pressed(&mut st, &mut rec, "add_bot");
    assert!(rec.ops.is_empty(), "非房主点 add_bot 不弹框");
    rec.leader = true;
    process_button_pressed(&mut st, &mut rec, "add_bot");
    assert_eq!(rec.ops, vec!["popup:AddBotPopUp"]);

    // Read the six call-site immediates independently of the command dispatcher.
    #[derive(serde::Deserialize)]
    struct BotRequest {
        index: Option<usize>,
        level: u32,
    }
    let mut levels = [None; 6];
    for line in include_str!("../fixtures/add_bot_requests.jsonl").lines() {
        let BotRequest { index, level } = serde_json::from_str(line).unwrap();
        if let Some(tier) = index {
            assert_eq!(ADD_BOT_STRENGTHS[tier], level);
            levels[tier] = Some(level);
        }
    }
    for (tier, strength) in levels.into_iter().enumerate() {
        let strength = strength.expect("missing add-bot call site");
        rec.ops.clear();
        let key = format!("add_bot_{tier}");
        process_button_pressed(&mut st, &mut rec, &key);
        assert_eq!(rec.ops, vec![format!("add_bot:{strength}"), "screen:GameSetup".into()]);
    }

    for key in ["add_bot_6", "add_bot_255", "add_bot_256", "add_bot_", "add_bot_00", "ADD_BOT_0", "add_bot_-1"] {
        rec.ops.clear();
        assert_eq!(process_button_pressed(&mut st, &mut rec, key), ButtonCommand::Unhandled(key));
        assert_eq!(rec.ops, [format!("backend:{key}")]);
    }

    // 4) join_join_ip 合法 SocketAddr 连接；非法地址静默无操作
    rec.ops.clear();
    rec.join_ip = "not-an-addr".into();
    process_button_pressed(&mut st, &mut rec, "join_join_ip");
    assert!(rec.ops.is_empty());
    rec.join_ip = "127.0.0.1:42968".into();
    process_button_pressed(&mut st, &mut rec, "join_join_ip");
    assert_eq!(rec.ops, vec!["client_remote:127.0.0.1:42968"]);

    // 5) ask_exit_play：Multiplayer 弹确认框；Replay 跳过确认框直接退回 ReplayLobby
    st.app_mode = AppMode::Multiplayer;
    rec.ops.clear();
    process_button_pressed(&mut st, &mut rec, "ask_exit_play");
    assert_eq!(rec.ops, vec!["popup:ConfirmPlayExitPopUp"]);

    rec.ops.clear();
    process_button_pressed(&mut st, &mut rec, "replay");
    assert_eq!(st.app_mode, AppMode::Replay);
    assert_eq!(
        rec.ops,
        vec![
            "replay_update",
            "enable_replay_buttons",
            "play_chat:false",
            "screen:ReplayLobby"
        ]
    );

    rec.ops.clear();
    process_button_pressed(&mut st, &mut rec, "ask_exit_play");
    assert_eq!(
        rec.ops,
        vec![
            "screen:ReplayLobby",
            "hidden_muted:false",
            "stop_client",
            "stop_server",
            "drop_video"
        ]
    );

    // 6) Replay checkpoints & play_pause
    rec.ops.clear();
    process_button_pressed(&mut st, &mut rec, CMD_NEXT_CHECKPOINT);
    process_button_pressed(&mut st, &mut rec, CMD_PREV_CHECKPOINT);
    process_button_pressed(&mut st, &mut rec, "play_pause");
    assert_eq!(
        rec.ops,
        vec![
            "replay_next",
            "plane_clear",
            "play_clear",
            "replay_prev",
            "plane_redraw",
            "replay_toggle_pause",
            "hidden_muted:true"
        ]
    );

    // 7) ok_disconnected / exit_game_setup / exit_play 按 AppMode 返回目标屏
    st.app_mode = AppMode::Multiplayer;
    rec.ops.clear();
    process_button_pressed(&mut st, &mut rec, "ok_disconnected");
    assert_eq!(
        rec.ops,
        vec!["stop_client", "stop_server", "start_lan", "start_broker", "screen:LanLobby"]
    );

    rec.ops.clear();
    process_button_pressed(&mut st, &mut rec, "exit_game_setup");
    assert_eq!(
        rec.ops,
        vec![
            "stop_client",
            "stop_server",
            "setup_clear",
            "start_lan",
            "start_broker",
            "screen:LanLobby"
        ]
    );

    st.app_mode = AppMode::Campaign;
    st.selected_level = Some("level_2".into());
    rec.ops.clear();
    process_button_pressed(&mut st, &mut rec, "exit_play");
    assert_eq!(
        rec.ops,
        vec![
            "check_save_level",
            "screen:Campaign",
            "save_game",
            "hidden_muted:false",
            "stop_client",
            "stop_server",
            "drop_video"
        ]
    );

    // 8) save_screenshot / save_summary 权限闸门 + 后端兜底 start_game/fire
    rec.ops.clear();
    st.waiting_for_permissions = false;
    process_button_pressed(&mut st, &mut rec, "save_screenshot");
    assert!(st.capture_active);
    assert_eq!(st.capture_countdown, 1);
    assert!(st.waiting_for_permissions);

    rec.ops.clear();
    process_button_pressed(&mut st, &mut rec, "save_summary");
    assert!(st.is_saving_summary);
    assert!(rec.ops.contains(&"replay_first".to_owned()));

    rec.ops.clear();
    process_button_pressed(&mut st, &mut rec, "start_game");
    process_button_pressed(&mut st, &mut rec, "fire");
    assert_eq!(rec.ops, vec!["backend:start_game", "backend:fire"]);
}

// ---------------------------------------------------------------------------
// 4. GraphwarTextureLoader UI 图标与段位映射表
// ---------------------------------------------------------------------------

#[test]
fn texture_loader_ui_and_rank_mappings_are_exact() {
    assert_eq!(EMPTY_SET_ICON, "empty_set");
    assert_eq!(mute_button_icon_name(true), "mute");
    assert_eq!(mute_button_icon_name(false), "unmute");
    assert_eq!(names_button_icon_name(true), "view_names");
    assert_eq!(names_button_icon_name(false), "hide_names");
    assert_eq!(view_functions_button_icon_name(false), "view_recent_functions");
    assert_eq!(view_functions_button_icon_name(true), "view_all_functions");
    assert_eq!(play_pause_icon_name(true), "play_option");
    assert_eq!(play_pause_icon_name(false), "pause_option");
    assert_eq!(lock_button_icon_name(true), "lock");
    assert_eq!(lock_button_icon_name(false), "unlock");
    use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use gw2_rebuild::graphwar_turn_manager::TurnMode;
    use serde_json::Value;

    // Match the keys and paths used by the constructor to the original resource calls.
    let textures: Vec<Value> = include_str!("../fixtures/resource_truth.jsonl")
        .lines()
        .skip(1)
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    for (offset, paths, count) in [
        (0x000, AxisMode::ALL.map(AxisMode::icon_path).to_vec(), 4),
        (0x030, FunctionMode::ALL.map(FunctionMode::icon_path).to_vec(), 2),
        (0x060, TurnMode::ALL.map(TurnMode::icon_path).to_vec(), 2),
        (0x090, TimeMode::ALL.map(TimeMode::icon_path).to_vec(), 6),
        (0x210, ChatTextures::ALL.map(ChatTextures::icon_path).to_vec(), 3),
    ] {
        let rows = textures.iter().filter(|r| r["offset"] == offset);
        assert_eq!(rows.clone().count(), count);
        for (key, row) in rows.enumerate() {
            assert_eq!(row["key"], key);
            assert_eq!(row["path"], paths[key]);
        }
        assert!(paths.get(count).is_none());
    }

    assert_eq!(ui_icon_path(EMPTY_SET_ICON), "res://empty_set.svg");
    assert_eq!(rank_icon_path(RANKS[0]), "res://ranks/rank_0.svg");
    assert_eq!(rank_icon_path(RANKS[21]), "res://ranks/rank_21.svg");
}

// ---------------------------------------------------------------------------
// 5. `gdext-bindings` API 签名编译闸（不碰运行期 Godot 引擎）
// ---------------------------------------------------------------------------

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
use gw2_rebuild::graphwar_texture_loader as catalog;

#[cfg(feature = "player-build")]
pub mod catalog {
    use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use gw2_rebuild::graphwar_play_screen_control::ViewFunctionMode;
    use gw2_rebuild::graphwar_texture_loader::*;
    use gw2_rebuild::graphwar_turn_manager::TurnMode;
    use std::collections::HashMap;

    include!("../scaffold/texture_catalog.rs");
}

#[cfg(feature = "gdext-bindings")]
#[test]
fn gdext_foundation_api_signatures_compile_cleanly() {
    use godot::classes::{Control, Node};
    use godot::obj::Gd;
    use gw2_rebuild::graphwar_ad_switch::GraphwarAdSwitch;
    use gw2_rebuild::graphwar_button::GraphwarButton;
    use gw2_rebuild::graphwar_nodes::GraphwarNodes;
    use gw2_rebuild::graphwar_root_node::GraphwarRootNode;
    use gw2_rebuild::graphwar_texture_loader::GraphwarTextureLoader;

    // C-18：GraphwarAdSwitch 必须继承 Control
    fn assert_inherits_control<T: godot::obj::Inherits<Control>>() {}
    assert_inherits_control::<GraphwarAdSwitch>();

    // GraphwarNodes 三个场景树泛型入口签名检查
    let _f1: fn(Gd<Node>, &str) -> Option<Gd<Control>> = GraphwarNodes::get_node_by_name::<Control>;
    let _f2: fn(Gd<Node>, &str) -> Option<Gd<Control>> =
        GraphwarNodes::get_node_by_name_rec::<Control>;
    let _f3: fn(Gd<Node>) -> Vec<Gd<Control>> = GraphwarNodes::get_node_by_type_rec::<Control>;

    // GraphwarButton 原生写入与回调压栈入口签名检查
    let _b1: fn(&mut GraphwarButton, &str) = GraphwarButton::set_input_text_native;
    let _b2: fn(&mut GraphwarButton, Box<dyn FnMut(&str)>) = GraphwarButton::add_pressed_callback;

    // 签名来自原版 Windows 方法符号，空缺值测试用离线表。
    use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use gw2_rebuild::graphwar_play_screen_control::ViewFunctionMode;
    use gw2_rebuild::graphwar_turn_manager::TurnMode;

    use gw2_rebuild::graphwar_texture_loader::ChatTextures;
    use catalog::TextureCatalog;
    use godot::classes::Texture2D;
    type Texture = Gd<Texture2D>;
    type Loader = GraphwarTextureLoader;
    let _: fn() -> Loader = Loader::new;
    let _: fn(&Loader, &str) -> Option<Texture> = Loader::get_skin_texture;
    let _: fn(&Loader, &str) -> Option<Texture> = Loader::get_face_texture;
    let _: fn(&Loader, &str) -> Option<Texture> = Loader::get_hat_texture;
    let _: fn(&Loader, u32) -> Option<Texture> = Loader::get_rank_texture;
    let _: fn(&Loader, &bool) -> Option<Texture> = Loader::get_mute_button_texture;
    let _: fn(&Loader, &bool) -> Option<Texture> = Loader::get_names_button_texture;
    let _: fn(&Loader, &ViewFunctionMode) -> Option<Texture> = Loader::get_view_function_texture;
    let _: fn(&Loader, &AxisMode) -> Option<Texture> = Loader::get_axis_mode_texture;
    let _: fn(&Loader, &FunctionMode) -> Option<Texture> = Loader::get_function_mode_texture;
    let _: fn(&Loader, &TurnMode) -> Option<Texture> = Loader::get_turn_mode_texture;
    let _: fn(&Loader, &TimeMode) -> Option<Texture> = Loader::get_time_mode_texture;
    let _: fn(&Loader, ChatTextures) -> Texture = Loader::get_chat_texture;
    let _: fn(&Loader) -> Texture = Loader::get_play_option_texture;
    let _: fn(&Loader) -> Texture = Loader::get_pause_option_texture;
    let _: fn(&Loader, bool) -> Texture = Loader::get_lock_option_texture;
    let _: fn(&Loader) -> Texture = Loader::get_empty_texture;
    let _: fn(&Loader) -> Texture = Loader::get_empty_set_texture;
    let empty = TextureCatalog::<String>::default();
    assert_eq!(empty.loaded_count(), 0);
    assert!(empty.get_skin_texture("yellow").is_none());
    assert!(empty.get_face_texture("regular_eyes").is_none());
    assert!(empty.get_hat_texture("crown").is_none());
    assert!(empty.get_rank_texture(0).is_none());
    assert!(empty.get_mute_button_texture(&true).is_none());
    assert!(empty.get_empty_set_texture().is_none());
    assert!(empty.get_names_button_texture(&true).is_none());
    assert!(empty.get_view_function_texture(&ViewFunctionMode::Recent).is_none());
    assert!(empty.get_play_option_texture().is_none());
    assert!(empty.get_pause_option_texture().is_none());
    assert!(empty.get_axis_mode_texture(&AxisMode::EveryUnit).is_none());
    assert!(empty.get_function_mode_texture(&FunctionMode::NormalFunction).is_none());
    assert!(empty.get_turn_mode_texture(&TurnMode::ALL[0]).is_none());
    assert!(empty.get_time_mode_texture(&TimeMode::Timer1m).is_none());
    assert!(empty.get_lock_option_texture(false).is_none());
    assert!(empty.chat.is_empty());

    // GraphwarRootNode 暴露 texture_loader 与 process_button_pressed
    let _r1: fn(&GraphwarRootNode) -> std::rc::Rc<std::cell::RefCell<GraphwarTextureLoader>> =
        GraphwarRootNode::texture_loader;
    let _r2: fn(&mut GraphwarRootNode, &str) = GraphwarRootNode::process_button_pressed;
    let mut st = RootControlState::new();
    let mut rec = BusRecorder::default();
    assert_eq!(
        process_button_pressed(&mut st, &mut rec, "campaign"),
        ButtonCommand::Campaign
    );
}

/// Generated by tools/screen_map_oracle.py using the native Linux, Android and Windows routines.
#[test]
fn popup_and_screen_calls_follow_original_bucket_order() {
    use serde_json::{json, Value};
    use std::cell::RefCell;

    struct Trace<'a> {
        keys: Vec<&'a str>,
        visible: bool,
        calls: RefCell<Vec<Value>>,
    }

    impl ScreenHost for Trace<'_> {
        fn set_visible(&mut self, screen: &str, visible: bool) {
            self.calls.get_mut().push(json!(["set", screen, visible]));
        }

        fn call_deferred(&mut self, method: &str) {
            self.calls.get_mut().push(json!(["defer", method]));
        }

        fn play_screen_visible(&self) -> bool {
            self.calls.borrow_mut().push(json!(["get", "PlayScreen"]));
            self.visible
        }
    }

    impl PopUpHost for Trace<'_> {
        type Node = usize;

        fn popup_by_name(&mut self, name: &str) -> Option<Self::Node> {
            self.keys.iter().position(|s| *s == name)
        }

        fn upcast_canvas_item(&mut self, node: usize) -> usize {
            node
        }

        fn set_visible(&mut self, node: usize, visible: bool) {
            let name = self.keys[node];
            ScreenHost::set_visible(self, name, visible);
        }
    }

    for line in include_str!("../fixtures/screen_map_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let keys: Vec<_> = row["order"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        let mut host = Trace {
            keys: keys.clone(),
            visible: row["visible"].as_bool().unwrap(),
            calls: RefCell::default(),
        };
        let query = row["query"].as_str().unwrap();
        if row["popup"].as_bool().unwrap() {
            show_pop_up(&mut host, query);
        } else {
            apply_show_screen(&mut host, &keys, query, row["ads"].as_bool().unwrap());
        }
        assert_eq!(Value::Array(host.calls.into_inner()), row["events"], "{line}");
    }
}

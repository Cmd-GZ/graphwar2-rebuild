//! 准备页信号、按钮和后端事件的验收。原版 Linux 机器码样本见
//! setup_requests.jsonl、entry_change_team_truth.tsv、setup_control_truth.jsonl。
//! 本地借用保护与图标更新的其它组合用于回归，不推及未运行的平台。

use std::cell::RefCell;
use std::collections::HashMap;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::rc::Rc;

use gw2_rebuild::_scaffold::events::Event;
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_client_connection_handler::GraphwarClientConnectionHandler;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode};
use gw2_rebuild::graphwar_turn_manager::TurnMode;
include!("support/setup_screen.rs");
use setup_model::{
    chat_font_size_for_width, is_leader_local_from_players, lock_option_icon_path,
    make_chat_message_event_callback, make_chat_toggle_callback, make_game_state_event_callback,
    resolve_rank_icon, soldier_slot_visibility, ChatButtonSlot, ChatIconState, EntryButtonKind,
    PlayerGraphicsNames, SetupBoundNodes, SetupButtonCallback, SetupButtonTarget, SetupControlCore,
    SetupControlHost, SetupModeButton, SetupOptions, SetupSignalSource, Team, TimeMode, CHAT_BODY_COLOR,
    CHAT_FALLBACK_SENDER_RGB, CHAT_ICON_PATHS, CHAT_OUTLINE_COLOR, CHAT_OUTLINE_SIZE,
    DEFERRED_FORCE_TITLE_UPDATE, EMPTY_RANK_FALLBACK_ICON_PATH, GAME_STATE_INFO_EVENT_NAME,
    CHAT_MESSAGE_EVENT_NAME, LOCAL_IP_CONFIG_PATH, LOCK_ICON_PATH, READY_SIGNAL_WIRINGS,
    TEAM1_ENTRY_SCENE_PATH, TEAM2_ENTRY_SCENE_PATH, UNLOCK_ICON_PATH,
};

// ---------------------------------------------------------------------------
// 通用测试桩
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq)]
enum ChatOp {
    Clear,
    PushFontSize(i32),
    PushOutlineSize(i32),
    PushOutlineColor([f32; 4]),
    PushColor([f32; 4]),
    AppendText(String),
    Pop,
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct SlotWrite {
    team: Team,
    player_id: u32,
    slot_index: usize,
    visible: bool,
    skin_tex: Option<String>,
    face_tex: Option<String>,
    hat_tex: Option<String>,
}

struct FakeSetupHost {
    bound_nodes: SetupBoundNodes,
    has_game_client: bool,
    has_local_server: bool,
    visible_in_tree: bool,
    control_size_x: f32,
    players: Vec<(u32, u32)>,
    local_player_ids: Vec<u32>,
    teams: HashMap<u32, Team>,
    soldier_counts: HashMap<u32, usize>,
    names: HashMap<u32, String>,
    ranks: HashMap<u32, u32>,
    rank_textures: HashMap<u32, String>,
    graphics: HashMap<u32, PlayerGraphicsNames>,
    skin_textures: HashMap<String, String>,
    face_textures: HashMap<String, String>,
    hat_textures: HashMap<String, String>,
    colors: HashMap<u32, [u8; 3]>,
    modes: SetupOptions,
    game_name: String,
    locked: bool,
    connection_addr: Option<SocketAddr>,
    has_game_ip_label: bool,
    chat_pop_up_visible: bool,
    local_ip_config: Option<String>,
    local_ip_probe_result: Result<IpAddr, String>,

    // 记录轨迹
    signals: Vec<(SetupSignalSource, String, String)>,
    setup_button_targets: Vec<SetupButtonTarget>,
    subscribed_events: Vec<&'static str>,
    deferred_calls: Vec<String>,
    backend: Rc<RefCell<GraphwarBackend>>,
    requests: Vec<(&'static str, SetupButtonCallback)>,
    chat_line_clears: usize,
    active_entries: Vec<(Team, u32)>,
    instantiated_entries: Vec<(Team, String, u32)>,
    freed_entries: Vec<(Team, u32)>,
    bound_entry_buttons: Vec<(Team, u32, EntryButtonKind)>,
    slot_writes: Vec<SlotWrite>,
    name_writes: Vec<(Team, u32, String)>,
    rank_writes: Vec<(Team, u32, String)>,
    player_list_disabled_writes: Vec<bool>,
    mode_icon_writes: Vec<(SetupModeButton, String)>,
    room_name_editable_writes: Vec<bool>,
    room_name_text_writes: Vec<String>,
    lock_icon_writes: Vec<String>,
    chat_icon_writes: Vec<(ChatButtonSlot, String)>,
    play_chat_disabled_writes: Vec<bool>,
    chat_pop_up_visibility_writes: Vec<bool>,
    chat_ops: Vec<ChatOp>,
    game_ip_writes: Vec<String>,
    ip_canary_log: Vec<String>,
    action_order: Vec<String>,
}

impl Default for FakeSetupHost {
    fn default() -> Self {
        Self {
            bound_nodes: SetupBoundNodes::all(),
            has_game_client: true,
            has_local_server: true,
            visible_in_tree: true,
            control_size_x: 1280.0,
            players: Vec::new(),
            local_player_ids: Vec::new(),
            teams: HashMap::new(),
            soldier_counts: HashMap::new(),
            names: HashMap::new(),
            ranks: HashMap::new(),
            rank_textures: HashMap::new(),
            graphics: HashMap::new(),
            skin_textures: HashMap::new(),
            face_textures: HashMap::new(),
            hat_textures: HashMap::new(),
            colors: HashMap::new(),
            modes: SetupOptions::room_default(),
            game_name: "Graphwar Room".to_owned(),
            locked: false,
            connection_addr: Some(SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), 41234)),
            has_game_ip_label: true,
            chat_pop_up_visible: false,
            local_ip_config: None,
            local_ip_probe_result: Ok(IpAddr::V4(Ipv4Addr::new(192, 168, 1, 42))),
            signals: Vec::new(),
            setup_button_targets: Vec::new(),
            subscribed_events: Vec::new(),
            deferred_calls: Vec::new(),
            backend: Rc::default(),
            requests: Vec::new(),
            chat_line_clears: 0,
            active_entries: Vec::new(),
            instantiated_entries: Vec::new(),
            freed_entries: Vec::new(),
            bound_entry_buttons: Vec::new(),
            slot_writes: Vec::new(),
            name_writes: Vec::new(),
            rank_writes: Vec::new(),
            player_list_disabled_writes: Vec::new(),
            mode_icon_writes: Vec::new(),
            room_name_editable_writes: Vec::new(),
            room_name_text_writes: Vec::new(),
            lock_icon_writes: Vec::new(),
            chat_icon_writes: Vec::new(),
            play_chat_disabled_writes: Vec::new(),
            chat_pop_up_visibility_writes: Vec::new(),
            chat_ops: Vec::new(),
            game_ip_writes: Vec::new(),
            ip_canary_log: Vec::new(),
            action_order: Vec::new(),
        }
    }
}

impl SetupControlHost for FakeSetupHost {
    fn bind_setup_nodes(&mut self) -> SetupBoundNodes {
        self.bound_nodes
    }
    fn connect_signal(&mut self, source: SetupSignalSource, signal_name: &str, handler_name: &str) -> bool {
        self.signals
            .push((source, signal_name.to_owned(), handler_name.to_owned()));
        true
    }
    fn setup_backend(&self) -> &Rc<RefCell<GraphwarBackend>> {
        &self.backend
    }
    fn bind_setup_button_target(&mut self, target: SetupButtonTarget, callback: SetupButtonCallback) {
        self.setup_button_targets.push(target);
        self.requests.push((target.node_name(), callback));
    }
    fn bind_chat_button(&mut self, slot: ChatButtonSlot) {
        self.setup_button_targets.push(SetupButtonTarget::Chat(slot));
    }
    fn subscribe_backend_event(&mut self, event_name: &'static str) {
        self.subscribed_events.push(event_name);
    }
    fn call_deferred(&mut self, method_name: &str) {
        self.deferred_calls.push(method_name.to_owned());
    }
    fn clear_chat_line_edit(&mut self) {
        self.chat_line_clears += 1;
    }
    fn has_game_client(&self) -> bool {
        self.has_game_client
    }
    fn has_local_server(&self) -> bool {
        self.has_local_server
    }
    fn is_visible_in_tree(&self) -> bool {
        self.visible_in_tree
    }
    fn control_size_x(&self) -> f32 {
        self.control_size_x
    }
    fn all_players(&self) -> Vec<(u32, u32)> {
        self.players.clone()
    }
    fn local_player_ids(&self) -> Vec<u32> {
        self.local_player_ids.clone()
    }
    fn player_team(&self, player_id: u32) -> Option<Team> {
        self.teams.get(&player_id).copied()
    }
    fn player_soldier_count(&self, player_id: u32) -> usize {
        self.soldier_counts.get(&player_id).copied().unwrap_or(0)
    }
    fn player_name(&self, player_id: u32) -> Option<String> {
        self.names.get(&player_id).cloned()
    }
    fn player_rank(&self, player_id: u32) -> Option<u32> {
        self.ranks.get(&player_id).copied()
    }
    fn rank_texture_path(&self, rank: u32) -> Option<String> {
        self.rank_textures.get(&rank).cloned()
    }
    fn player_graphics(&self, player_id: u32) -> PlayerGraphicsNames {
        self.graphics.get(&player_id).cloned().unwrap_or_default()
    }
    fn skin_texture_path(&self, name: &str) -> Option<String> {
        self.skin_textures.get(name).cloned()
    }
    fn face_texture_path(&self, name: &str) -> Option<String> {
        self.face_textures.get(name).cloned()
    }
    fn hat_texture_path(&self, name: &str) -> Option<String> {
        self.hat_textures.get(name).cloned()
    }
    fn player_color_rgb(&self, player_id: u32) -> Option<[u8; 3]> {
        self.colors.get(&player_id).copied()
    }
    fn current_modes(&self) -> SetupOptions {
        self.modes
    }
    fn game_name(&self) -> String {
        self.game_name.clone()
    }
    fn is_game_locked(&self) -> bool {
        self.locked
    }
    fn connection_socket_addr(&self) -> Option<SocketAddr> {
        self.connection_addr
    }
    fn instantiate_entry(&mut self, team: Team, scene_path: &str, player_id: u32) {
        assert!(!self.has_entry(team, player_id));
        self.active_entries.push((team, player_id));
        self.instantiated_entries
            .push((team, scene_path.to_owned(), player_id));
    }
    fn retain_entries(&mut self, team: Team, mut keep: impl FnMut(u32) -> bool) {
        self.active_entries.retain(|&(entry_team, id)| {
            if team != entry_team || keep(id) {
                return true;
            }
            self.freed_entries.push((team, id));
            false
        });
    }
    fn has_entry(&self, team: Team, player_id: u32) -> bool {
        self.active_entries.contains(&(team, player_id))
    }
    fn entry_soldier_slot_count(&self, _team: Team, _player_id: u32) -> usize {
        5
    }
    fn bind_entry_button(&mut self, team: Team, player_id: u32, kind: EntryButtonKind, callback: SetupButtonCallback) {
        self.requests.push((kind.node_name(), callback));
        self.bound_entry_buttons.push((team, player_id, kind));
    }
    fn set_entry_soldier_slot(
        &mut self,
        team: Team,
        player_id: u32,
        slot_index: usize,
        visible: bool,
        skin_tex: Option<&str>,
        face_tex: Option<&str>,
        hat_tex: Option<&str>,
    ) {
        self.slot_writes.push(SlotWrite {
            team,
            player_id,
            slot_index,
            visible,
            skin_tex: skin_tex.map(str::to_owned),
            face_tex: face_tex.map(str::to_owned),
            hat_tex: hat_tex.map(str::to_owned),
        });
    }
    fn set_entry_player_name(&mut self, team: Team, player_id: u32, name: &str) {
        self.name_writes.push((team, player_id, name.to_owned()));
    }
    fn set_entry_rank_texture(&mut self, team: Team, player_id: u32, texture_path: &str) {
        self.rank_writes
            .push((team, player_id, texture_path.to_owned()));
    }
    fn set_player_list_buttons_disabled(&mut self, disabled: bool) {
        self.player_list_disabled_writes.push(disabled);
    }
    fn set_mode_button_icon(&mut self, button: SetupModeButton, icon_path: &str) {
        self.mode_icon_writes.push((button, icon_path.to_owned()));
    }
    fn set_room_name_editable(&mut self, editable: bool) {
        self.room_name_editable_writes.push(editable);
    }
    fn set_room_name_text(&mut self, text: &str) {
        self.room_name_text_writes.push(text.to_owned());
    }
    fn set_lock_button_icon(&mut self, icon_path: &str) {
        self.lock_icon_writes.push(icon_path.to_owned());
    }
    fn set_chat_button_icon(&mut self, slot: ChatButtonSlot, icon_path: &str) {
        self.chat_icon_writes.push((slot, icon_path.to_owned()));
        self.action_order
            .push(format!("chat_icon:{:?}:{}", slot, icon_path));
    }
    fn set_play_chat_button_disabled(&mut self, disabled: bool) {
        self.play_chat_disabled_writes.push(disabled);
    }
    fn is_chat_pop_up_visible(&self) -> bool {
        self.chat_pop_up_visible
    }
    fn set_chat_pop_up_visible(&mut self, visible: bool) {
        self.chat_pop_up_visible = visible;
        self.chat_pop_up_visibility_writes.push(visible);
        self.action_order.push(format!("popup_visible:{visible}"));
    }
    fn chat_box_clear(&mut self) {
        self.chat_ops.push(ChatOp::Clear);
        self.action_order.push("chat_box_clear".to_owned());
    }
    fn chat_box_push_font_size(&mut self, size: i32) {
        self.chat_ops.push(ChatOp::PushFontSize(size));
    }
    fn chat_box_push_outline_size(&mut self, size: i32) {
        self.chat_ops.push(ChatOp::PushOutlineSize(size));
    }
    fn chat_box_push_outline_color(&mut self, rgba: [f32; 4]) {
        self.chat_ops.push(ChatOp::PushOutlineColor(rgba));
    }
    fn chat_box_push_color(&mut self, rgba: [f32; 4]) {
        self.chat_ops.push(ChatOp::PushColor(rgba));
    }
    fn chat_box_append_text(&mut self, text: &str) {
        self.chat_ops.push(ChatOp::AppendText(text.to_owned()));
    }
    fn chat_box_pop(&mut self) {
        self.chat_ops.push(ChatOp::Pop);
    }
    fn has_game_ip_label(&self) -> bool {
        self.has_game_ip_label
    }
    fn set_game_ip_label_text(&mut self, text: &str) {
        self.game_ip_writes.push(text.to_owned());
        self.ip_canary_log.push(format!("set_ip:{text}"));
    }
    fn read_local_ip_config(&self, path: &str) -> Option<String> {
        assert_eq!(path, LOCAL_IP_CONFIG_PATH);
        self.local_ip_config.clone()
    }
    fn write_local_ip_config(&mut self, path: &str, contents: &str) {
        assert_eq!(path, LOCAL_IP_CONFIG_PATH);
        self.local_ip_config = Some(contents.to_owned());
        self.ip_canary_log.push(format!("write:{contents}"));
    }
    fn probe_local_ip(&self) -> Result<IpAddr, String> {
        self.local_ip_probe_result.clone()
    }
}

// ---------------------------------------------------------------------------
// 1. 4 个玩家行按钮原生 +0x40 闭包（tag 11 / 12 / 16 / 17 与双层 RefCell 守卫）
// ---------------------------------------------------------------------------

#[test]
fn all_four_entry_button_closures_match_oracle_tags_payloads_and_refcell_guards() {
    let cases = [
        (EntryButtonKind::ChangeTeam, "ChangeTeamButton", Event::ChangeTeamRequest, 0x8000_0000_0000_000b_u64),
        (EntryButtonKind::RemovePlayer, "RemovePlayerButton", Event::RemovePlayerRequest, 0x8000_0000_0000_000c_u64),
        (EntryButtonKind::AddSoldier, "AddSoldierButton", Event::AddSoldierRequest, 0x8000_0000_0000_0010_u64),
        (EntryButtonKind::RemoveSoldier, "RemoveSoldierButton", Event::RemoveSoldierRequest, 0x8000_0000_0000_0011_u64),
    ];

    assert_eq!(EntryButtonKind::ALL.len(), 4);
    for (idx, &(kind, node_name, expected_event, expected_tag_word)) in cases.iter().enumerate() {
        assert_eq!(EntryButtonKind::ALL[idx], kind);
        assert_eq!(kind.node_name(), node_name);
        assert_eq!(kind.event(), expected_event);

        // 原版的借用冲突语料来自换队按钮。其余三项额外做相同的回归。
        for line in include_str!("../fixtures/entry_change_team_truth.tsv").lines() {
            if line.starts_with('#') || line.starts_with("present") {
                continue;
            }
            let c: Vec<_> = line.split('\t').collect();
            let outer: i32 = c[1].parse().unwrap();
            let inner: i32 = c[2].parse().unwrap();
            let player_id = c[3].parse::<i32>().unwrap() as u32;
            let mut host = FakeSetupHost::default();
            host.set_client(true);
            let queue = host.backend.borrow().client.as_ref().unwrap().event_queue.clone();
            if c[0] == "0" {
                host.set_client(false);
            }
            SetupControlCore::new().connect_entry_buttons(&mut host, Team::One, player_id);
            let (label, callback) = &mut host.requests[idx];
            assert_eq!(*label, node_name);
            let outer_r = (outer > 0).then(|| host.backend.borrow());
            let outer_w = (outer < 0).then(|| host.backend.borrow_mut());
            let inner_r = (inner > 0).then(|| queue.borrow());
            let inner_w = (inner < 0).then(|| queue.borrow_mut());
            let res = catch_unwind(AssertUnwindSafe(|| callback("")));
            assert_eq!(res.is_err(), c[4] == "panic", "{kind:?} / {line}");
            if res.is_ok() {
                assert_eq!(host.backend.try_borrow_mut().is_ok(), c[7] == "0");
                assert_eq!(queue.try_borrow_mut().is_ok(), c[8] == "0");
            }
            drop((outer_r, outer_w, inner_r, inner_w));

            let mut pending = queue.borrow_mut();
            assert_eq!(pending.len(), usize::from(c[5] != "-"), "{kind:?} / {line}");
            if let Some(ev) = pending.get_event() {
                assert_eq!((1_u64 << 63) | u64::from(ev.wire_tag()), expected_tag_word);
                let id = match ev {
                    GraphwarEvent::ChangeTeamRequest(ge::ChangeTeamRequestEvent { player_id })
                    | GraphwarEvent::RemovePlayerRequest(ge::RemovePlayerRequestEvent { player_id })
                    | GraphwarEvent::AddSoldierRequest(ge::AddSoldierRequestEvent { player_id })
                    | GraphwarEvent::RemoveSoldierRequest(ge::RemoveSoldierRequestEvent {
                        player_id,
                    }) => player_id,
                    other => panic!("unexpected request {other:?}"),
                };
                assert_eq!(id, player_id);
                if kind == EntryButtonKind::ChangeTeam {
                    assert_eq!(format!("{expected_tag_word:016x}"), c[5]);
                    assert_eq!((id as i32).to_string(), c[6]);
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// 2. ready：3 条 Godot 信号、7 个按钮回调、2 条后端事件订阅
// ---------------------------------------------------------------------------

#[test]
fn ready_wires_three_signals_seven_buttons_and_two_backend_events_in_order() {
    let mut core = SetupControlCore::new();
    let mut host = FakeSetupHost::default();
    core.ready(&mut host);

    assert_eq!(
        host.signals,
        vec![
            (
                SetupSignalSource::Child("RoomNameLineEdit"),
                "text_changed".to_owned(),
                "on_text_change".to_owned()
            ),
            (
                SetupSignalSource::SelfNode,
                "visibility_changed".to_owned(),
                "on_visibility_change".to_owned()
            ),
            (
                SetupSignalSource::ParentDescendant("ChatLineEdit"),
                "text_submitted".to_owned(),
                "on_chat_submitted".to_owned()
            ),
        ]
    );
    assert_eq!(READY_SIGNAL_WIRINGS.len(), 3);
    assert_eq!(host.setup_button_targets, SetupButtonTarget::ALL.to_vec());
    assert_eq!(
        host.subscribed_events,
        vec![GAME_STATE_INFO_EVENT_NAME, CHAT_MESSAGE_EVENT_NAME]
    );
}

#[test]
fn signal_callbacks_match_binary_guards_and_deferred_semantics() {
    let mut core = SetupControlCore::new();
    let mut host = FakeSetupHost::default();
    core.ready(&mut host);

    host.set_client(true);
    core.on_text_change(&mut host, "Algebra Arena");
    assert_eq!(host.backend.borrow().room_name, "Algebra Arena");
    assert_eq!(host.requests_on_wire(), serde_json::json!([[22, r#"{"GameNameRequest":{"game_name":"Algebra Arena"}}"#]]));

    host.set_client(false);
    core.on_text_change(&mut host, "Offline Name");
    assert_eq!(host.backend.borrow().room_name, "Offline Name");
    assert_eq!(host.requests_on_wire(), serde_json::json!([]));

    // 2. on_visibility_change：延迟调用 force_title_update（不直接改文本框）
    core.on_visibility_change(&mut host);
    assert_eq!(host.deferred_calls, vec![DEFERRED_FORCE_TITLE_UPDATE]);
    assert!(host.room_name_text_writes.is_empty());

    // force_title_update：无客户端时不写文本框；有客户端时写回当前房间名
    core.force_title_update(&mut host);
    assert!(host.room_name_text_writes.is_empty());
    host.has_game_client = true;
    host.game_name = "Synced Room".to_owned();
    core.force_title_update(&mut host);
    assert_eq!(host.room_name_text_writes, vec!["Synced Room"]);

    host.set_client(true);
    host.set_inputs(false, Some(71));
    core.on_chat_submitted(&mut host, "gl hf");
    assert_eq!(host.requests_on_wire(), serde_json::json!([[70, r#"{"ChatMessageRequest":{"entity_id":71,"message":"gl hf"}}"#]]));
    assert_eq!(host.chat_line_clears, 1);
    host.set_client(false);
    core.on_chat_submitted(&mut host, "dropped");
    assert_eq!(host.requests_on_wire(), serde_json::json!([]));
    assert_eq!(host.chat_line_clears, 2);
}

// ---------------------------------------------------------------------------
// 3. 4 个模式按钮（单元载荷 tag 18..=21）、LockButton 与 enable_play_chat_button
// ---------------------------------------------------------------------------

#[test]
fn mode_and_lock_button_closures_enforce_unit_payloads_and_refcell_guards() {
    let mut core = SetupControlCore::new();
    let mut host = FakeSetupHost::default();
    host.set_client(true);
    assert_eq!(core.ready(&mut host), [true; 3]);
    let backend = host.backend.clone();
    let queue = backend.borrow().client.as_ref().unwrap().event_queue.clone();
    for (_, callback) in &mut host.requests {
        callback("unused");
    }
    for expected in [
        GraphwarEvent::AxisModeChangeRequest(ge::AxisModeChangeRequestEvent {}),
        GraphwarEvent::FunctionModeChangeRequest(ge::FunctionModeChangeRequestEvent {}),
        GraphwarEvent::TurnModeChangeRequest(ge::TurnModeChangeRequestEvent {}),
        GraphwarEvent::TimeModeChangeRequest(ge::TimeModeChangeRequestEvent {}),
        GraphwarEvent::LockRequest(ge::LockRequestEvent { lock: true }),
    ] {
        assert_eq!(queue.borrow_mut().get_event(), Some(expected));
    }
    assert!(queue.borrow().is_empty());
    for (_, callback) in &mut host.requests {
        let inner = queue.borrow_mut();
        assert!(catch_unwind(AssertUnwindSafe(|| callback(""))).is_err());
        drop(inner);
        let outer = backend.borrow();
        assert!(catch_unwind(AssertUnwindSafe(|| callback(""))).is_err());
        drop(outer);
    }
    host.set_client(false);
    let _guard = queue.borrow_mut();
    for (_, callback) in &mut host.requests {
        callback("");
    }
    // enable_play_chat_button 极性 set_disabled(!enabled)
    core.enable_play_chat_button(&mut host, false);
    core.enable_play_chat_button(&mut host, true);
    assert_eq!(host.play_chat_disabled_writes, vec![true, false]);
}

// ---------------------------------------------------------------------------
// 4. 三态聊天图标状态机、后端事件订阅与外部隐藏同步
// ---------------------------------------------------------------------------

#[test]
fn chat_icon_three_state_machine_and_backend_events_match_binary() {
    let core = Rc::new(RefCell::new(SetupControlCore::new()));
    let host = Rc::new(RefCell::new(FakeSetupHost::default()));
    core.borrow_mut().ready(&mut *host.borrow_mut());

    let mut setup_chat_cb = make_chat_toggle_callback(core.clone(), host.clone(), ChatButtonSlot::Setup);
    let mut play_chat_cb = make_chat_toggle_callback(core.clone(), host.clone(), ChatButtonSlot::Play);
    let mut state_ev_cb = make_game_state_event_callback(core.clone());
    let mut chat_ev_cb = make_chat_message_event_callback(core.clone(), host.clone());

    // game_state_info_event：只响应 Setup(1)，其它忽略，错误 tag panic
    core.borrow_mut().ip_dirty = false;
    state_ev_cb(Event::GameStateInfo, 2); // WaitingForFunctions
    assert!(!core.borrow().ip_dirty);
    state_ev_cb(Event::GameStateInfo, 1); // Setup
    assert!(core.borrow().ip_dirty);
    assert!(catch_unwind(AssertUnwindSafe(|| state_ev_cb(Event::ChatMessage, 1))).is_err());

    // chat_message_event 错误 tag panic
    assert!(catch_unwind(AssertUnwindSafe(|| {
        chat_ev_cb(Event::GameStateInfo, 1, "bad".to_owned());
    }))
    .is_err());

    // 状态 0 (ClosedNoUnread) 收到聊天 ⇒ 变 2 (ClosedUnread)，两个按钮同时切 no_chat_new_chat.svg
    assert_eq!(core.borrow().chat_icon_state, ChatIconState::ClosedNoUnread);
    chat_ev_cb(Event::ChatMessage, 100, "hello".to_owned());
    assert_eq!(core.borrow().chat_icon_state, ChatIconState::ClosedUnread);
    assert!(core.borrow().chat_dirty);
    assert_eq!(
        host.borrow().chat_icon_writes,
        vec![
            (ChatButtonSlot::Setup, CHAT_ICON_PATHS[2].to_owned()),
            (ChatButtonSlot::Play, CHAT_ICON_PATHS[2].to_owned()),
        ]
    );

    // 状态 2 再收到聊天 ⇒ 不重复改图标，仅入队 + chat_dirty
    host.borrow_mut().chat_icon_writes.clear();
    chat_ev_cb(Event::ChatMessage, 100, "second".to_owned());
    assert_eq!(core.borrow().chat_icon_state, ChatIconState::ClosedUnread);
    assert!(host.borrow().chat_icon_writes.is_empty());

    // 状态 2 点 ChatButtonSetup ⇒ 2 -> 1 (Open)，仅改被点击按钮图标 + 显示 ChatPopUp
    setup_chat_cb("");
    assert_eq!(core.borrow().chat_icon_state, ChatIconState::Open);
    assert!(host.borrow().chat_pop_up_visible);
    assert_eq!(
        host.borrow().chat_icon_writes,
        vec![(ChatButtonSlot::Setup, CHAT_ICON_PATHS[1].to_owned())]
    );

    // 状态 1 (Open) 收到聊天 ⇒ 保持 Open，不切未读图标
    host.borrow_mut().chat_icon_writes.clear();
    chat_ev_cb(Event::ChatMessage, 100, "while open".to_owned());
    assert_eq!(core.borrow().chat_icon_state, ChatIconState::Open);
    assert!(host.borrow().chat_icon_writes.is_empty());

    // 状态 1 点 ChatButtonPlay ⇒ 1 -> 0 (ClosedNoUnread)，仅改被点击按钮图标 + 隐藏 ChatPopUp
    play_chat_cb("");
    assert_eq!(core.borrow().chat_icon_state, ChatIconState::ClosedNoUnread);
    assert!(!host.borrow().chat_pop_up_visible);
    assert_eq!(
        host.borrow().chat_icon_writes,
        vec![(ChatButtonSlot::Play, CHAT_ICON_PATHS[0].to_owned())]
    );

    // 状态 0 点 ChatButtonSetup ⇒ 0 -> 1 (Open)，随后外部把 ChatPopUp 藏掉 → process 自动复位两个按钮到 0
    setup_chat_cb("");
    assert_eq!(core.borrow().chat_icon_state, ChatIconState::Open);
    host.borrow_mut().chat_icon_writes.clear();
    host.borrow_mut().chat_pop_up_visible = false;
    host.borrow_mut().visible_in_tree = false; // 即使 Setup 屏隐藏，步骤 8 仍执行
    core.borrow_mut().process(&mut *host.borrow_mut());
    assert_eq!(core.borrow().chat_icon_state, ChatIconState::ClosedNoUnread);
    assert_eq!(
        host.borrow().chat_icon_writes,
        vec![
            (ChatButtonSlot::Setup, CHAT_ICON_PATHS[0].to_owned()),
            (ChatButtonSlot::Play, CHAT_ICON_PATHS[0].to_owned()),
        ]
    );
}

// ---------------------------------------------------------------------------
// 5. is_leader_local 最小 connection_id 判据、房主门控与房间名编辑权限
// ---------------------------------------------------------------------------

#[test]
fn is_leader_local_uses_min_connection_id_and_gates_buttons_and_room_name() {
    // 空表 ⇒ false
    assert!(!is_leader_local_from_players(&[], &[1]));
    // 玩家 (pid=50, conn=1) 与 (pid=10, conn=2)：最小 conn=1 对应 pid=50（不是最小 pid=10！）
    assert!(is_leader_local_from_players(&[(10, 2), (50, 1)], &[50]));
    assert!(!is_leader_local_from_players(&[(10, 2), (50, 1)], &[10]));

    let mut core = SetupControlCore::new();
    let mut host = FakeSetupHost::default();
    core.ready(&mut host);
    host.players = vec![(10, 2), (50, 1)];
    host.teams.insert(10, Team::One);
    host.teams.insert(50, Team::Two);
    host.local_player_ids = vec![10]; // 本机不是房主（conn=2 > conn=1）
    host.game_name = "Host Room".to_owned();

    // 第 1 帧：新建 2 行（connect_entry_buttons 重置 prev_is_leader_local=None）⇒ 禁用按钮 + 锁定不可编辑 + 同步房名
    core.process(&mut host);
    assert_eq!(core.prev_is_leader_local, Some(false));
    assert_eq!(host.player_list_disabled_writes, vec![true]);
    assert_eq!(host.room_name_editable_writes, vec![false]);
    assert_eq!(host.room_name_text_writes, vec!["Host Room"]);

    // 第 2 帧无变化：PlayerListContainer 不重复刷，但非房主每帧维持 set_editable(false) + 同步房名
    core.process(&mut host);
    assert_eq!(host.player_list_disabled_writes, vec![true]);
    assert_eq!(host.room_name_editable_writes, vec![false, false]);
    assert_eq!(host.room_name_text_writes, vec!["Host Room", "Host Room"]);

    // 房主（pid=50, conn=1）离开，本机（pid=10, conn=2）成为新房主！
    host.players = vec![(10, 2)];
    core.process(&mut host);
    assert_eq!(host.freed_entries, vec![(Team::Two, 50)]);
    assert_eq!(core.prev_is_leader_local, Some(true));
    assert_eq!(host.player_list_disabled_writes, vec![true, false]);
    assert_eq!(host.room_name_editable_writes, vec![false, false, true]);
    // 成为房主后不再覆盖 RoomNameLineEdit 文本！
    assert_eq!(host.room_name_text_writes, vec!["Host Room", "Host Room"]);

    // 新玩家加入 ⇒ connect_entry_buttons 使 prev_is_leader_local 失效，下一帧立即对新行重刷门控！
    host.players = vec![(10, 2), (60, 3)];
    host.teams.insert(60, Team::Two);
    core.process(&mut host);
    assert_eq!(host.player_list_disabled_writes, vec![true, false, false]);
}

// ---------------------------------------------------------------------------
// 6. 队伍行生命周期、update_soldiers 方向、update_name 与 update_rank 三支单次调用
// ---------------------------------------------------------------------------

#[test]
fn team_sync_soldier_direction_name_and_single_rank_texture_match_binary() {
    // 逐数量核对 Team1 右对齐（counter = n - 4, step = +1）与 Team2 左对齐（counter = n, step = -1）
    assert_eq!(soldier_slot_visibility(Some(Team::One), 0, 5), vec![false, false, false, false, false]);
    assert_eq!(soldier_slot_visibility(Some(Team::One), 1, 5), vec![false, false, false, false, true]);
    assert_eq!(soldier_slot_visibility(Some(Team::One), 2, 5), vec![false, false, false, true, true]);
    assert_eq!(soldier_slot_visibility(Some(Team::One), 5, 5), vec![true, true, true, true, true]);

    assert_eq!(soldier_slot_visibility(Some(Team::Two), 0, 5), vec![false, false, false, false, false]);
    assert_eq!(soldier_slot_visibility(Some(Team::Two), 1, 5), vec![true, false, false, false, false]);
    assert_eq!(soldier_slot_visibility(Some(Team::Two), 2, 5), vec![true, true, false, false, false]);
    assert_eq!(soldier_slot_visibility(Some(Team::Two), 5, 5), vec![true, true, true, true, true]);

    // update_rank 三支互斥单次解析
    assert_eq!(
        resolve_rank_icon(Some(5), |r| (r == 5).then(|| "res://ranks/rank_5.svg".to_owned())),
        "res://ranks/rank_5.svg"
    );
    assert_eq!(resolve_rank_icon(Some(99), |_| None), EMPTY_RANK_FALLBACK_ICON_PATH);
    assert_eq!(resolve_rank_icon(None, |_| Some("unused".to_owned())), EMPTY_RANK_FALLBACK_ICON_PATH);

    let mut core = SetupControlCore::new();
    let mut host = FakeSetupHost::default();
    core.ready(&mut host);
    host.players = vec![(1, 1), (2, 2), (3, 3)];
    host.local_player_ids = vec![1];
    host.teams.insert(1, Team::One);
    host.teams.insert(2, Team::Two);
    // 玩家 3 无队伍（None）⇒ 跳过不建行
    host.soldier_counts.insert(1, 2);
    host.soldier_counts.insert(2, 3);
    host.names.insert(1, "Alice".to_owned());
    // 玩家 2 无名字 ⇒ 不写 PlayerNameLabel
    host.ranks.insert(1, 7);
    host.rank_textures.insert(7, "res://ranks/rank_7.svg".to_owned());
    host.ranks.insert(2, 999); // 未命中贴图 ⇒ 回退 no_hat.svg
    host.graphics.insert(
        1,
        PlayerGraphicsNames {
            skin: Some("blue".to_owned()),
            face: Some("happy".to_owned()),
            hat: Some("crown".to_owned()),
        },
    );
    host.skin_textures.insert("blue".to_owned(), "res://skins/blue.svg".to_owned());
    host.face_textures.insert("happy".to_owned(), "res://faces/happy.svg".to_owned());
    host.hat_textures.insert("crown".to_owned(), "res://hats/crown.svg".to_owned());

    core.process(&mut host);

    assert_eq!(
        host.instantiated_entries,
        vec![
            (Team::One, TEAM1_ENTRY_SCENE_PATH.to_owned(), 1),
            (Team::Two, TEAM2_ENTRY_SCENE_PATH.to_owned(), 2),
        ]
    );
    // 每行连 4 个按钮，共 8 次
    assert_eq!(host.bound_entry_buttons.len(), 8);
    assert_eq!(host.name_writes, vec![(Team::One, 1, "Alice".to_owned())]);
    // 每行 RankIcon 只 set_texture 一次（不是 3 次！）
    assert_eq!(
        host.rank_writes,
        vec![
            (Team::One, 1, "res://ranks/rank_7.svg".to_owned()),
            (Team::Two, 2, EMPTY_RANK_FALLBACK_ICON_PATH.to_owned()),
        ]
    );
    // 校验玩家 1（Team1, 2 兵）右对齐与贴图
    let p1_vis: Vec<bool> = host
        .slot_writes
        .iter()
        .filter(|w| w.player_id == 1)
        .map(|w| w.visible)
        .collect();
    assert_eq!(p1_vis, vec![false, false, false, true, true]);
    assert_eq!(
        host.slot_writes[0].skin_tex.as_deref(),
        Some("res://skins/blue.svg")
    );
    // 校验玩家 2（Team2, 3 兵）左对齐
    let p2_vis: Vec<bool> = host
        .slot_writes
        .iter()
        .filter(|w| w.player_id == 2)
        .map(|w| w.visible)
        .collect();
    assert_eq!(p2_vis, vec![true, true, true, false, false]);

    // 玩家 1 换到 Team2 ⇒ 释放 Team1 行并在 Team2 新建
    host.teams.insert(1, Team::Two);
    core.process(&mut host);
    assert_eq!(host.freed_entries, vec![(Team::One, 1)]);
    assert_eq!(
        host.instantiated_entries.last(),
        Some(&(Team::Two, TEAM2_ENTRY_SCENE_PATH.to_owned(), 1))
    );
}

// ---------------------------------------------------------------------------
// 7. 4 模式按钮 + LockButton 初值缓存与差异同步
// ---------------------------------------------------------------------------

#[test]
fn mode_and_lock_buttons_use_exact_init_cache_and_diff_gating() {
    let mut core = SetupControlCore::new();
    // 原版 init 9 字节初值：EveryUnit / NormalFunction / SimultaneousTurns / Timer1m / unlocked
    assert_eq!(core.prev_axis_mode, AxisMode::EveryUnit);
    assert_eq!(core.prev_function_mode, FunctionMode::NormalFunction);
    assert_eq!(core.prev_turn_mode, TurnMode::SimultaneousTurns);
    assert_eq!(core.prev_time_mode, TimeMode::Timer1m);
    assert!(!core.prev_locked);
    assert!(!core.chat_dirty);
    assert!(core.ip_dirty);
    assert_eq!(core.prev_is_leader_local, None);
    assert_eq!(core.chat_icon_state, ChatIconState::ClosedNoUnread);

    assert_eq!(lock_option_icon_path(true), LOCK_ICON_PATH);
    assert_eq!(lock_option_icon_path(false), UNLOCK_ICON_PATH);

    let mut host = FakeSetupHost::default();
    core.ready(&mut host);
    // room_default() 中 turns = SequentialTurns（与 init 缓存 SimultaneousTurns 不同），其余三格与锁相同
    core.process(&mut host);
    assert_eq!(
        host.mode_icon_writes,
        vec![(SetupModeButton::Turn, "res://turns_sequential.svg".to_owned())]
    );
    assert!(host.lock_icon_writes.is_empty());

    // 稳态帧：零冗余写入
    host.mode_icon_writes.clear();
    core.process(&mut host);
    assert!(host.mode_icon_writes.is_empty());
    assert!(host.lock_icon_writes.is_empty());

    // 全部 4 格 + 锁变化
    host.modes = SetupOptions {
        axis: AxisMode::NoAxis,
        function: FunctionMode::DiffEqFunction,
        turns: TurnMode::SimultaneousTurns,
        time: TimeMode::Timer5m,
    };
    host.locked = true;
    core.process(&mut host);
    assert_eq!(
        host.mode_icon_writes,
        vec![
            (SetupModeButton::Axis, "res://axis_option_0.svg".to_owned()),
            (SetupModeButton::Function, "res://dx_dy_option.svg".to_owned()),
            (SetupModeButton::Turn, "res://turns_simultaneous.svg".to_owned()),
            (SetupModeButton::Time, "res://turn_5m.svg".to_owned()),
        ]
    );
    assert_eq!(host.lock_icon_writes, vec![LOCK_ICON_PATH.to_owned()]);

    // 解锁回到 unlock.svg
    host.locked = false;
    core.process(&mut host);
    assert_eq!(
        host.lock_icon_writes,
        vec![LOCK_ICON_PATH.to_owned(), UNLOCK_ICON_PATH.to_owned()]
    );
}

// ---------------------------------------------------------------------------
// 8. ChatBox 倒序富文本渲染（字号、描边、颜色、min player_id、离线灰名回退）
// ---------------------------------------------------------------------------

#[test]
fn chat_box_renders_reverse_order_with_exact_richtext_calls_and_disconnected_fallback() {
    assert_eq!(chat_font_size_for_width(1280.0), 25);
    assert_eq!(chat_font_size_for_width(1920.0), 38);
    assert_eq!(chat_font_size_for_width(f32::NAN), 0);
    assert_eq!(chat_font_size_for_width(f32::INFINITY), i32::MAX);

    let mut core = SetupControlCore::new();
    let mut host = FakeSetupHost::default();
    core.ready(&mut host);
    host.visible_in_tree = false; // PlayScreen 期间隐藏 Setup 屏，聊天仍照常渲染
    host.control_size_x = 1280.0; // font_size = 25

    // 连接 10 上有房主玩家 pid=2 与房主添加的 Bot pid=9：聊天必须取 min(pid)=2 的名字与颜色！
    host.players = vec![(9, 10), (2, 10), (5, 20)];
    host.names.insert(2, "Alice".to_owned());
    host.names.insert(9, "BotZero".to_owned());
    host.names.insert(5, "Bob".to_owned());
    host.colors.insert(2, [255, 0, 128]);
    host.colors.insert(9, [0, 255, 0]);
    host.colors.insert(5, [0, 100, 200]);

    core.on_chat_message_event(&mut host, Event::ChatMessage, 10, "first".to_owned());
    core.on_chat_message_event(&mut host, Event::ChatMessage, 20, "second".to_owned());
    core.process(&mut host);

    let bob_rgba = [0.0, 100.0 / 255.0, 200.0 / 255.0, 1.0];
    let alice_rgba = [1.0, 0.0, 128.0 / 255.0, 1.0];
    // 倒序渲染：先 Bob ("second")，后 Alice ("first")
    assert_eq!(
        host.chat_ops,
        vec![
            ChatOp::Clear,
            // Message 2 (Bob, newest)
            ChatOp::PushFontSize(25),
            ChatOp::PushOutlineSize(CHAT_OUTLINE_SIZE),
            ChatOp::PushOutlineColor(CHAT_OUTLINE_COLOR),
            ChatOp::PushColor(bob_rgba),
            ChatOp::AppendText("Bob: ".to_owned()),
            ChatOp::Pop,
            ChatOp::PushColor(CHAT_BODY_COLOR),
            ChatOp::AppendText("second".to_owned()),
            ChatOp::AppendText("\n".to_owned()),
            ChatOp::Pop,
            ChatOp::Pop,
            ChatOp::Pop,
            ChatOp::Pop,
            // Message 1 (Alice, min_pid=2 on conn 10)
            ChatOp::PushFontSize(25),
            ChatOp::PushOutlineSize(CHAT_OUTLINE_SIZE),
            ChatOp::PushOutlineColor(CHAT_OUTLINE_COLOR),
            ChatOp::PushColor(alice_rgba),
            ChatOp::AppendText("Alice: ".to_owned()),
            ChatOp::Pop,
            ChatOp::PushColor(CHAT_BODY_COLOR),
            ChatOp::AppendText("first".to_owned()),
            ChatOp::AppendText("\n".to_owned()),
            ChatOp::Pop,
            ChatOp::Pop,
            ChatOp::Pop,
            ChatOp::Pop,
        ]
    );
    // 名字已缓存
    let (_, (alice, _)) = &core.chat_messages[0];
    let (_, (bob, _)) = &core.chat_messages[1];
    assert_eq!(alice.as_deref(), Some("Alice"));
    assert_eq!(bob.as_deref(), Some("Bob"));

    // Bob (conn 20) 断线，且出现一条来自从未缓存名字的幽灵连接 99 的消息：
    // Bob 保留缓存名字并使用灰字 [128, 128, 128] 渲染；连接 99 被静默跳过！
    host.players = vec![(2, 10)];
    host.chat_ops.clear();
    core.on_chat_message_event(&mut host, Event::ChatMessage, 99, "ghost".to_owned());
    core.process(&mut host);

    let grey_rgba = [
        CHAT_FALLBACK_SENDER_RGB[0] as f32 / 255.0,
        CHAT_FALLBACK_SENDER_RGB[1] as f32 / 255.0,
        CHAT_FALLBACK_SENDER_RGB[2] as f32 / 255.0,
        1.0,
    ];
    let appended: Vec<&str> = host
        .chat_ops
        .iter()
        .filter_map(|op| match op {
            ChatOp::AppendText(s) => Some(s.as_str()),
            _ => None,
        })
        .collect();
    assert_eq!(appended, vec!["Bob: ", "second", "\n", "Alice: ", "first", "\n"]);
    assert!(host.chat_ops.contains(&ChatOp::PushColor(grey_rgba)));
}

// ---------------------------------------------------------------------------
// 9. GameIpLabel 与 user://local_ip.config 崩溃金丝雀全路径
// ---------------------------------------------------------------------------

#[test]
fn game_ip_label_local_ip_canary_handles_fresh_crash_error_ipv6_and_remote() {
    // (a) 首次建房（无文件）：写 "0" → probe_local_ip() → 替换 IP 保留端口 → 写 "1" → set_text
    let mut core = SetupControlCore::new();
    let mut host = FakeSetupHost::default();
    core.ready(&mut host);
    host.connection_addr = Some(SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), 50001));
    host.local_ip_probe_result = Ok(IpAddr::V4(Ipv4Addr::new(10, 0, 0, 7)));
    core.process(&mut host);
    assert!(!core.ip_dirty);
    assert_eq!(host.local_ip_config.as_deref(), Some("1"));
    assert_eq!(
        host.ip_canary_log,
        vec!["write:0", "write:1", "set_ip:10.0.0.7:50001"]
    );

    // (b) 上次探测崩溃（配置文件残留 "0"）：跳过 probe_local_ip 且不覆写文件，直接回退原地址！
    host.ip_canary_log.clear();
    host.local_ip_config = Some("0".to_owned());
    host.local_ip_probe_result = Ok(IpAddr::V4(Ipv4Addr::new(10, 0, 0, 99)));
    core.on_game_state_info_event(Event::GameStateInfo, 1);
    core.process(&mut host);
    assert_eq!(host.local_ip_config.as_deref(), Some("0"));
    assert_eq!(host.ip_canary_log, vec!["set_ip:127.0.0.1:50001"]);

    // (c) probe_local_ip 返回 Err：依然先写 "0" 再写 "1"，保留原地址
    host.ip_canary_log.clear();
    host.local_ip_config = Some("1".to_owned());
    host.local_ip_probe_result = Err("no interface".to_owned());
    core.on_game_state_info_event(Event::GameStateInfo, 1);
    core.process(&mut host);
    assert_eq!(
        host.ip_canary_log,
        vec!["write:0", "write:1", "set_ip:127.0.0.1:50001"]
    );

    // (d) IPv6 地址替换：保留端口并按 SocketAddr Display 格式化 [ipv6]:port
    host.ip_canary_log.clear();
    host.local_ip_config = Some("1".to_owned());
    host.connection_addr = Some(SocketAddr::new(IpAddr::V6(Ipv6Addr::LOCALHOST), 50002));
    host.local_ip_probe_result = Ok(IpAddr::V6("fe80::1".parse().unwrap()));
    core.on_game_state_info_event(Event::GameStateInfo, 1);
    core.process(&mut host);
    assert_eq!(
        host.ip_canary_log,
        vec!["write:0", "write:1", "set_ip:[fe80::1]:50002"]
    );

    // A successful local probe keeps the port, dropping the old IPv6 scope.
    // The injected local result exercises the same branch as setup_ip_oracle.py.
    let scoped: SocketAddr = "[fe80::7%31]:4567".parse().unwrap();
    host.connection_addr = Some(scoped);
    host.local_ip_config = Some("0\n".into());
    host.local_ip_probe_result = Ok("2001:db8::5".parse().unwrap());
    host.ip_canary_log.clear();
    core.on_game_state_info_event(Event::GameStateInfo, 1);
    core.process(&mut host);
    assert_eq!(
        host.ip_canary_log,
        ["write:0", "write:1", "set_ip:[2001:db8::5]:4567"]
    );
    host.local_ip_probe_result = Err("no route".into());
    host.ip_canary_log.clear();
    core.on_game_state_info_event(Event::GameStateInfo, 1);
    core.process(&mut host);
    assert_eq!(
        host.ip_canary_log,
        ["write:0", "write:1", "set_ip:[fe80::7%31]:4567"]
    );
    assert_eq!(host.connection_addr, Some(scoped));

    // (e) 远端客户端（has_local_server = false）：完全跳过 local_ip.config 与 probe_local_ip
    host.ip_canary_log.clear();
    host.has_local_server = false;
    host.local_ip_config = Some("1".to_owned());
    host.connection_addr = Some(SocketAddr::new(IpAddr::V4(Ipv4Addr::new(203, 0, 113, 5)), 7777));
    core.on_game_state_info_event(Event::GameStateInfo, 1);
    core.process(&mut host);
    assert_eq!(host.ip_canary_log, vec!["set_ip:203.0.113.5:7777"]);

    // (f) 无客户端时 ip_dirty 仍被清除
    host.ip_canary_log.clear();
    host.has_game_client = false;
    core.on_game_state_info_event(Event::GameStateInfo, 1);
    assert!(core.ip_dirty);
    core.process(&mut host);
    assert!(!core.ip_dirty);
    assert!(host.ip_canary_log.is_empty());
}

// ---------------------------------------------------------------------------
// 10. clear_state 精确动作顺序与状态复位
// ---------------------------------------------------------------------------

#[test]
fn clear_state_executes_exact_binary_order_and_preserves_chat_messages_vec() {
    let mut core = SetupControlCore::new();
    let mut host = FakeSetupHost::default();
    core.ready(&mut host);
    core.on_chat_message_event(&mut host, Event::ChatMessage, 1, "keep me".to_owned());
    core.on_chat_button_pressed(&mut host, ChatButtonSlot::Setup);
    assert_eq!(core.chat_icon_state, ChatIconState::Open);
    assert!(host.chat_pop_up_visible);

    host.action_order.clear();
    core.clear_state(&mut host);

    assert_eq!(core.chat_icon_state, ChatIconState::ClosedNoUnread);
    assert!(!host.chat_pop_up_visible);
    // 严格按原版顺序：ChatBox::clear → ChatButtonSetup icon 0 → ChatButtonPlay icon 0 → ChatPopUp::set_visible(false)
    assert_eq!(
        host.action_order,
        vec![
            "chat_box_clear".to_owned(),
            format!("chat_icon:{:?}:{}", ChatButtonSlot::Setup, CHAT_ICON_PATHS[0]),
            format!("chat_icon:{:?}:{}", ChatButtonSlot::Play, CHAT_ICON_PATHS[0]),
            "popup_visible:false".to_owned(),
        ]
    );
    // 原版 clear_state 不清空内部 chat_messages 向量（Linux / Windows 两构建逐位证实）
    assert_eq!(core.chat_messages.len(), 1);
}

fn chat_draw_calls(draw: Vec<(String, usize)>) -> Vec<String> {
    draw
        .into_iter()
        .map(|(node, key)| match node.as_str() {
            "ChatBox" => "chat_box_clear".to_owned(),
            "ChatPopUp" => format!("popup_visible:{}", key != 0),
            "ChatButtonSetup" => format!("chat_icon:Setup:{}", CHAT_ICON_PATHS[key]),
            "ChatButtonPlay" => format!("chat_icon:Play:{}", CHAT_ICON_PATHS[key]),
            _ => panic!("unknown receiver {node}"),
        })
        .collect()
}

#[test]
fn button_dispatch_uses_the_cached_play_chat_button_if_present() {
    use serde_json::{json, Value};
    let mut cases = 0;
    for line in include_str!("../fixtures/setup_chat.jsonl").lines() {
        let r: Value = serde_json::from_str(line).unwrap();
        let mut host = FakeSetupHost::default();
        host.bound_nodes.chat_button_play = r["present"].as_bool().unwrap();
        let mut core = SetupControlCore::new();
        core.ready(&mut host);
        host.action_order.clear();
        if let Some(enabled) = r["enabled"].as_u64() {
            core.enable_play_chat_button(&mut host, enabled != 0);
            let writes: Vec<_> = host.play_chat_disabled_writes.into_iter()
                .map(|disabled| ("ChatButtonPlay", u8::from(disabled)))
                .collect();
            assert_eq!(json!(writes), r["writes"]);
        } else {
            core.clear_state(&mut host);
            let draw = serde_json::from_value(r["writes"].clone()).unwrap();
            assert_eq!(host.action_order, chat_draw_calls(draw));
        }
        cases += 1;
    }
    assert_eq!(cases, 6);
}

/// Linux 0x4cf670 installs the closures we drive via native buttons and the
/// backend in tools/setup_control_oracle.py. Keep engine operations ordered.
#[test]
fn linux_ready_and_chat_callbacks_follow_the_supplied_image() {
    use gw2_rebuild::graphwar_setup_control::ChatMessageEntry;
    use gw2_rebuild::_scaffold::turnstate::GameState;
    use serde::Deserialize;
    use serde_json::Value;

    #[derive(Deserialize)]
    struct Scenario {
        missing: Vec<String>,
        signals: Vec<(String, String, String)>,
        buttons: Vec<String>,
        events: Vec<String>,
        steps: Vec<Step>,
    }
    #[derive(Deserialize)]
    struct Step {
        op: String,
        value: Value,
        draw: Vec<(String, usize)>,
        messages: Vec<(u32, String)>,
        chat: u8,
        ip: u8,
        icon: u8,
    }

    assert_eq!(std::mem::size_of::<ChatMessageEntry>(), 56);
    assert_eq!(std::mem::offset_of!(ChatMessageEntry, 0), 0);
    assert_eq!(std::mem::offset_of!(ChatMessageEntry, 1.0), 8);
    assert_eq!(std::mem::offset_of!(ChatMessageEntry, 1.1), 32);
    let mut total = 0;
    for row in include_str!("../fixtures/setup_control_truth.jsonl").lines() {
        let scenario: Scenario = serde_json::from_str(row).unwrap();
        let mut host = FakeSetupHost::default();
        let has = |name| !scenario.missing.iter().any(|s| s == name);
        host.bound_nodes.chat_button_setup = has("ChatButtonSetup");
        host.bound_nodes.chat_button_play = has("ChatButtonPlay");
        host.bound_nodes.chat_pop_up = has("ChatPopUp");
        host.bound_nodes.chat_box = has("ChatBox");
        let mut core = SetupControlCore::new();
        // The oracle supplies a blank Control before ready. Constructor defaults
        // are tested separately. Only incoming events set the flags here.
        core.ip_dirty = false;
        core.chat_dirty = false;
        core.ready(&mut host);
        let signals: Vec<_> = host
            .signals
            .iter()
            .map(|(source, signal, handler)| {
                let name = match source {
                    SetupSignalSource::Child(s) | SetupSignalSource::ParentDescendant(s) => *s,
                    SetupSignalSource::SelfNode => "self",
                };
                (name.to_owned(), signal.clone(), handler.clone())
            })
            .collect();
        assert_eq!(signals, scenario.signals);
        assert_eq!(
            host.setup_button_targets
                .iter()
                .map(|b| b.node_name())
                .collect::<Vec<_>>(),
            scenario.buttons
        );
        assert_eq!(host.subscribed_events, scenario.events);

        for step in scenario.steps {
            total += 1;
            host.action_order.clear();
            match step.op.as_str() {
                "open" | "stop" => {}
                "state" => {
                    core.ip_dirty = false;
                    let state: GameState = serde_json::from_value(step.value).unwrap();
                    core.on_game_state_info_event(Event::GameStateInfo, state.index());
                }
                "chat" => {
                    core.chat_dirty = false;
                    let (id, text) = serde_json::from_value(step.value).unwrap();
                    core.on_chat_message_event(&mut host, Event::ChatMessage, id, text);
                }
                "click" => {
                    let slot = match step.value.as_str().unwrap() {
                        "ChatButtonSetup" => ChatButtonSlot::Setup,
                        "ChatButtonPlay" => ChatButtonSlot::Play,
                        _ => unreachable!(),
                    };
                    core.on_chat_button_pressed(&mut host, slot);
                }
                "clear" => core.clear_state(&mut host),
                _ => panic!("unknown step {}", step.op),
            }
            let calls = chat_draw_calls(step.draw);
            assert_eq!(host.action_order, calls, "step {total}");
            assert_eq!(core.chat_icon_state.as_u8(), step.icon);
            assert_eq!(core.ip_dirty as u8, step.ip);
            assert_eq!(core.chat_dirty as u8, step.chat);
            assert_eq!(core.chat_messages.len(), step.messages.len());
            for ((sender, (cached_name, body)), (id, text)) in
                core.chat_messages.iter().zip(step.messages)
            {
                assert_eq!(*sender, id);
                assert!(cached_name.is_none());
                assert_eq!(body, &text);
            }
        }
    }
    assert_eq!(total, 88);
}

impl FakeSetupHost {
    fn set_client(&mut self, present: bool) {
        self.has_game_client = present;
        self.backend.borrow_mut().client = present.then(|| {
            let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
            let initial = client.event_queue.borrow_mut().get_event().unwrap();
            assert_eq!(initial.wire_tag(), 30);
            client
        });
    }

    fn set_inputs(&self, lock: bool, connection: Option<u32>) {
        let backend = self.backend.borrow();
        let Some(client) = &backend.client else { return };
        let modules = client.modules.borrow();
        modules.get_module::<GraphwarGameStateManager>().unwrap().borrow_mut().lock = lock;
        let link = modules.get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>().unwrap();
        let mut link = link.borrow_mut();
        link.connection_id = connection;
    }

    fn requests_on_wire(&self) -> serde_json::Value {
        let mut result = vec![];
        if let Some(client) = &self.backend.borrow().client {
            while let Some(event) = client.event_queue.borrow_mut().get_event() {
                let wire = event.serialize().unwrap();
                result.push((event.wire_tag(), String::from_utf8(wire).unwrap()));
            }
        }
        serde_json::to_value(result).unwrap()
    }
}

#[test]
fn registered_buttons_and_input_signals_match_original_client_queue_before_next_frame() {
    for line in include_str!("../fixtures/setup_requests.jsonl").lines() {
        let case: serde_json::Value = serde_json::from_str(line).unwrap();
        let mut host = FakeSetupHost::default();
        let mut core = SetupControlCore::new();
        for missing in case["missing"].as_array().unwrap() {
            match missing.as_str().unwrap() {
                "LockButton" => host.bound_nodes.lock_button = false,
                "FunctionModeButton" => host.bound_nodes.function_mode_button = false,
                "TurnModeButton" => host.bound_nodes.turn_mode_button = false,
                "ChatLineEdit" => host.bound_nodes.chat_line_edit = false,
                other => panic!("unknown button {other}"),
            }
        }
        let before = Rc::strong_count(&host.backend);
        core.ready(&mut host);
        core.connect_entry_buttons(&mut host, Team::Two, case["pid"].as_u64().unwrap() as u32);
        let buttons: Vec<_> = host.requests.iter().map(|(name, _)| *name).collect();
        assert_eq!(serde_json::json!(buttons), case["buttons"]);
        assert_eq!(Rc::strong_count(&host.backend) - before, host.requests.len());
        for (i, (_, handler)) in host.requests.iter().enumerate() {
            let words = if i + 4 < buttons.len() { 1 } else { 2 };
            assert_eq!(std::mem::size_of_val(&**handler), words * std::mem::size_of::<usize>());
        }
        for step in case["steps"].as_array().unwrap() {
            let present = step["client"].as_bool().unwrap();
            if host.backend.borrow().client.is_some() != present {
                host.set_client(present);
            }
            host.set_inputs(step["lock"].as_bool().unwrap(), step["connection"].as_u64().map(|v| v as u32));
            let clears = host.chat_line_clears;
            if step["once"].as_bool().unwrap() {
                for (_, mut handler) in host.requests.drain(..) {
                    handler("irrelevant");
                }
                assert_eq!(Rc::strong_count(&host.backend), before);
            } else {
                for (_, handler) in &mut host.requests {
                    handler("irrelevant");
                }
            }
            let text = step["text"].as_str().unwrap();
            core.on_text_change(&mut host, text);
            core.on_chat_submitted(&mut host, text);
            assert_eq!(host.backend.borrow().room_name, step["room"]);
            let cleared = step["changes"].as_array().unwrap().iter().any(|op| op == "clear");
            assert_eq!(host.chat_line_clears - clears, usize::from(cleared));
            assert_eq!(host.requests_on_wire(), step["appended"], "{step}");
        }
    }
}

/// Execute the same event batches as Linux 0x4d3180. The offline row order
/// replays the observed hash seed. The real maps have their own RandomState.
#[test]
fn setup_messages_match_client_tables_cache_and_rich_text_ops() {
    use gw2_rebuild::{
        graphwar_event::GraphwarEvent,
        graphwar_local_player_manager::GraphwarLocalPlayerManager,
        graphwar_player_manager::GraphwarPlayerManager,
        _scaffold::remote::ModuleContainerRemoteHost,
        graphwar_setup_control::GraphwarSetupControl,
    };
    use serde::Deserialize;
    use serde_json::{json, Value};

    #[derive(Deserialize)]
    struct Frame {
        name: String,
        events: Vec<GraphwarEvent>,
        visible: bool,
        width: f32,
        pairs: Vec<(u32, u32)>,
        local: Vec<u32>,
        owners: Vec<Vec<u32>>,
        leader: Vec<bool>,
        disabled: Vec<bool>,
        titles: Vec<String>,
        cache: Vec<Option<String>>,
        dirty: bool,
        ops: Vec<Value>,
    }

    fn encode(op: &ChatOp) -> Value {
        match op {
            ChatOp::Clear => unreachable!("clear handled separately"),
            ChatOp::PushFontSize(n) => json!(["font", n]),
            ChatOp::PushOutlineSize(n) => json!(["outline_size", n]),
            ChatOp::PushOutlineColor(c) | ChatOp::PushColor(c) => {
                let tag = if matches!(op, ChatOp::PushColor(_)) { "color" } else { "outline_color" };
                let [r, g, b, a] = c.map(f32::to_bits);
                json!([tag, r, g, b, a])
            }
            ChatOp::AppendText(s) => json!(["append", s]),
            ChatOp::Pop => json!(["pop"]),
        }
    }

    let mut host = FakeSetupHost { game_name: "Graphwar Game".to_owned(), ..Default::default() };
    let mut core = SetupControlCore::new();
    core.ready(&mut host);
    host.set_client(true);
    let backend = host.backend.clone();
    let mut backend = backend.borrow_mut();
    let client = backend.client.as_mut().unwrap();
    let players = client.get_module::<GraphwarPlayerManager>();
    let local = client.get_module::<GraphwarLocalPlayerManager>();
    let mut remote = ModuleContainerRemoteHost::new(
        client.event_queue.clone(),
        Rc::downgrade(&client.modules),
    );
    drop(backend);
    let mut previous = None;
    let mut observed_previous = None;
    let mut total = 0;
    for line in include_str!("../fixtures/setup_messages_truth.jsonl").lines() {
        let f: Frame = serde_json::from_str(line).unwrap();
        let step = &f.name;
        total += 1;
        host.visible_in_tree = f.visible;
        host.control_size_x = f.width;
        host.player_list_disabled_writes.clear();
        host.room_name_editable_writes.clear();
        host.room_name_text_writes.clear();
        host.chat_ops.clear();
        for event in f.events {
            remote.dispatch_graphwar_event(event);
            loop {
                let next = host.backend.borrow_mut().client.as_mut().unwrap()
                    .event_handler.process_next_event();
                let Some((event, _)) = next else { break };
                if let GraphwarEvent::ChatMessage(ge::ChatMessageEvent { entity_id, message }) = event {
                    core.on_chat_message_event(&mut host, Event::ChatMessage, entity_id, message);
                }
            }
        }
        // Keep the host's fallback lists empty so a snapshot cannot pass in place of a module query.
        assert_eq!(players.borrow().players, f.pairs.iter().copied().collect(), "{step}");
        assert_eq!(local.borrow().player_ids, f.local, "{step}");
        assert_eq!(core.chat_dirty, f.dirty, "{step}");
        let ids = f.owners.first().map(Vec::as_slice).unwrap_or_default();
        let mut leader = false;
        if f.visible {
            let observed = is_leader_local_from_players(&f.pairs, &f.local);
            assert_eq!(f.leader, [observed], "{step}");
            assert_eq!(f.disabled, (observed_previous != Some(observed)).then_some(!observed)
                .into_iter().collect::<Vec<_>>(), "{step}");
            assert_eq!(f.titles, if observed { vec![] } else { vec!["Graphwar Game"] }, "{step}");
            observed_previous = Some(observed);

            let backend = host.backend.borrow();
            let client = backend.client.as_ref().unwrap();
            let order: Vec<_> = players.borrow().players.keys().copied()
                .filter(|id| ids.contains(id)).collect();
            assert_eq!(order.len(), ids.len());
            leader = order.first().is_some_and(|id| f.local.contains(id));
            assert_eq!(GraphwarSetupControl::is_leader_local(client), leader, "{step}");
            if step == "first-vs-min" {
                assert_eq!(ids, [71, 7]);
                for id in &order {
                    local.borrow_mut().player_ids = vec![*id];
                    assert_eq!(GraphwarSetupControl::is_leader_local(client), *id == order[0]);
                }
                local.borrow_mut().player_ids = f.local;
            } else {
                assert_eq!(leader, observed, "{step}");
            }
        }
        core.process(&mut host);
        let editable: Vec<_> = f.visible.then_some(leader).into_iter().collect();
        assert_eq!(host.room_name_editable_writes, editable, "{step}");
        let disabled: Vec<_> = (f.visible && previous != Some(leader))
            .then_some(!leader).into_iter().collect();
        assert_eq!(host.player_list_disabled_writes, disabled, "{step}");
        assert_eq!(host.room_name_text_writes, if f.visible && !leader {
            vec!["Graphwar Game"]
        } else { vec![] }, "{step}");
        if f.visible {
            previous = Some(leader);
        }
        assert_eq!(core.prev_is_leader_local, previous, "{step}");
        assert!(!core.chat_dirty);
        let cache: Vec<_> = core.chat_messages.iter().map(|(_, (name, _))| name.clone()).collect();
        assert_eq!(cache, f.cache, "{step}");
        assert_eq!(host.chat_ops.first() == Some(&ChatOp::Clear), f.dirty, "{step}");
        let ops: Vec<_> = host.chat_ops.iter().skip(usize::from(f.dirty)).map(encode).collect();
        assert_eq!(ops, f.ops, "{step}");
    }
    assert_eq!(total, 21);
}

//! PlayScreenControl ownership, 144 B original layout alignment, and full four-state
//! lifecycle truth tests (`PlayScreenState` and `GraphwarPlayScreenControl`).
//!
//! Covers:
//! 1. Unified `GraphwarPlayScreenControl` exact 144 B (`0x90`) release layout & all 15 original
//!    field offsets (`0x52235b..0x5223f7`), `default == player-build` invariance, zero fake
//!    padding, removal of legacy `GodotPlayScreenHost` / `PlayScreenButtonTextures`, and honest
//!    standalone comparison against pure-state `PlayScreenState` (24 B).
//! 2. Turn progression (`TimerLabel` `MM:SS`, `TimerInf` + `turn_limit` `"{:^5}"`, 5-space blank,
//!    turn-change clear, steady-state suppression, and `refresh_tick` trigger).
//! 3. Display-name toggle (`toggle_names` / `show_names`) & `view_functions` reverse-order
//!    `FunctionHistoryRecorder` rendering driven by real `GraphwarBackend` / `GraphwarGameClient`
//!    events and managers.
//! 4. Waiting / active-shot / replay-button visibility & pause-icon transitions.
//! 5. End-game popup (`EndingGame` Team 1 / Team 2 / Campaign win & loss `"YOU lOST"`,
//!    `VictoryPlayerContainer1..=10` texture fallback, Draw `empty_set.svg`, spectator/hotseat),
//!    plus clear, restart, and `Drop` teardown without stale state or `RefCell` borrow panics.

#[cfg(feature = "gdext-bindings")]
use std::cell::RefCell;
use std::collections::{BTreeMap, HashMap};
use std::mem::{align_of, size_of};
use std::rc::Rc;

use gw2_rebuild::function_history_recorder::{FunctionData, FunctionHistoryRecorder};
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_color_manager::{GraphwarColor, GraphwarColorManager};
use gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_recorder::EventInfo;
use gw2_rebuild::graphwar_game_state_manager::{
    GraphwarGameResult, GraphwarGameState, GraphwarGameStateManager,
};
use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
use gw2_rebuild::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use gw2_rebuild::graphwar_mode_manager::{FunctionMode, GraphwarModeManager};
use gw2_rebuild::graphwar_name_manager::GraphwarNameManager;
use gw2_rebuild::graphwar_plane_pos_manager::{GraphwarPlanePosManager, PosDef};
use gw2_rebuild::graphwar_play_screen_control::{
    extract_backend_frame_snapshot, ButtonIconSink, ButtonSlot,
    DebugLabelSink, EndGamePopUpHost, PlayScreenState, IconTable, PlayPauseIcon,
    PlayScreenFrameSnapshot, PlayScreenProcessHost, RichTextDebugSink, TeamOverview,
    VictoryTextureKind, WidgetSink, DEBUG_OUTLINE_COLOR, DEBUG_TEXT_COLOR, DEBUG_TEXT_POPS,
    DEFAULT_ENTRY_COLOR, EMPTY_SET_ICON_PATH, INITIAL_LAST_GAME_STATE, OUTLINE_SIZE,
    RUNNING_TICK_NANOS, PLAY_WIDGET_NODES, REPLAY_WIDGET_NODES, TIMER_BLANK_TEXT,
    WAITING_FOR_FUNCTIONS_STATE,
};
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_replay_player::ReplayInjectTarget;
use gw2_rebuild::graphwar_soldier_manager::GraphwarSoldierManager;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use gw2_rebuild::graphwar_texture_loader::GraphwarTextureLoader;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager;

const ORIG_PLAY_SCREEN_CONTROL_SIZE: usize = 144;
#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
const ORIG_PLAY_SCREEN_RCBOX_SIZE: usize = 168;

// ---------------------------------------------------------------------------
// Shared pure-Rust test harnesses wired to real `GraphwarBackend` / `GraphwarGameClient`
// ---------------------------------------------------------------------------

struct ClientReplayTarget<'a>(&'a mut GraphwarGameClient);

impl ReplayInjectTarget for ClientReplayTarget<'_> {
    fn dispatch_replay_event(&mut self, ev: &EventInfo) {
        self.0.dispatch_replay_event(ev);
    }
    fn process_replay_events(&mut self) {
        self.0.process_replay_events();
    }
    fn game_state_byte(&self) -> u8 {
        self.0.game_state_byte()
    }
    fn tick_handler_tick(&self) -> u32 {
        self.0.tick_handler_tick()
    }
    fn set_tick_handler_tick(&mut self, tick: u32) {
        self.0.set_tick_handler_tick(tick);
    }
    fn tick_handler_step(&mut self) {
        self.0.tick_handler_step();
    }
    fn game_client_step(&mut self) {
        self.0.game_client_step();
    }
    fn sync_tick_clock(&mut self) {
        self.0.sync_tick_clock();
    }
    fn tick_handler_base_nanos(&self) -> u32 {
        self.0.tick_handler_base_nanos()
    }
    fn freeze_tick_handler(&mut self) {
        self.0.freeze_tick_handler();
    }
    fn toggle_tick_clock(&mut self) {
        self.0.toggle_tick_clock();
    }
}

fn start_fresh_backend_client(backend: &mut GraphwarBackend) {
    backend.start_client_to_replay(Vec::new(), ClientReplayTarget);
    // Replay startup pauses the tick handler; unpause by default unless a test explicitly pauses.
    backend.toggle_replay_pause();
    assert!(!backend.is_paused());
}

fn inject_and_pump(backend: &mut GraphwarBackend, event: GraphwarEvent) {
    let client = backend.client.as_mut().expect("active client");
    client.event_queue.borrow_mut().add_event(event);
    client.event_handler.process_events();
}

#[derive(Default)]
struct RecordingButtonSink {
    calls: Vec<(ButtonSlot, u8)>,
}

impl ButtonIconSink for RecordingButtonSink {
    type Texture = u8;

    fn icon_table_is_empty(&self, _table: IconTable) -> bool {
        false
    }

    fn icon_for_index(&mut self, _table: IconTable, index: u8) -> Option<u8> {
        Some(index)
    }

    fn set_button_icon(&mut self, button: ButtonSlot, icon: u8) {
        self.calls.push((button, icon));
    }
}

#[derive(Default)]
struct RecordingRichTextSink {
    clears: usize,
    colors: Vec<[f32; 4]>,
    font_sizes: Vec<i32>,
    outline_sizes: Vec<i32>,
    outline_colors: Vec<[f32; 4]>,
    texts: Vec<String>,
    pops: usize,
}

impl DebugLabelSink for RecordingRichTextSink {
    type Label = ();
    fn debug_text_label(&mut self) -> () {}
    fn rich_text_clear(&mut self, _label: ()) {
        self.clears += 1;
        self.texts.clear();
    }
}

impl RichTextDebugSink for RecordingRichTextSink {
    type Label = ();
    fn debug_text_label(&mut self) -> () {}
    fn push_color(&mut self, _label: (), color: [f32; 4]) {
        self.colors.push(color);
    }
    fn get_size(&mut self, _label: ()) -> (f32, f32) {
        (500.0, 200.0)
    }
    fn push_font_size(&mut self, _label: (), size: i32) {
        self.font_sizes.push(size);
    }
    fn push_outline_size(&mut self, _label: (), size: i32) {
        self.outline_sizes.push(size);
    }
    fn push_outline_color(&mut self, _label: (), color: [f32; 4]) {
        self.outline_colors.push(color);
    }
    fn append_text(&mut self, _label: (), text: &str) {
        self.texts.push(text.to_owned());
    }
    fn pop(&mut self, _label: ()) {
        self.pops += 1;
    }
}

#[derive(Default)]
struct SnapshotProcessHarness {
    snapshot: PlayScreenFrameSnapshot,
    timer_text: String,
    timer_history: Vec<String>,
    clears: usize,
    rendered_text: String,
    rendered_colors: Vec<[f32; 4]>,
    rendered_pops: usize,
    play_pause_icon: Option<PlayPauseIcon>,
    play_pause_updates: Vec<PlayPauseIcon>,
    y_disabled: bool,
    y_updates: Vec<bool>,
}

impl SnapshotProcessHarness {
    fn sync_from_backend(
        &mut self,
        ctrl: &mut PlayScreenState,
        backend: &GraphwarBackend,
    ) -> gw2_rebuild::graphwar_play_screen_control::ProcessReport {
        self.snapshot = ctrl.snapshot_for_backend(backend);
        ctrl.process(self)
    }
}

impl PlayScreenProcessHost for SnapshotProcessHarness {
    type Label = ();

    fn has_game_client(&self) -> bool {
        self.snapshot.has_game_client
    }
    fn now_tick(&self) -> u32 {
        self.snapshot.now_tick
    }
    fn end_of_turn_tick(&self) -> Option<u32> {
        self.snapshot.end_of_turn_tick
    }
    fn turn_limit(&self) -> Option<u32> {
        self.snapshot.turn_limit
    }
    fn turn_count(&self) -> u32 {
        self.snapshot.turn_count
    }
    fn set_timer_text(&mut self, text: &str) {
        self.timer_text = text.to_owned();
        self.timer_history.push(text.to_owned());
    }
    fn game_state(&self) -> u8 {
        self.snapshot.game_state
    }
    fn function_mode(&self) -> u8 {
        self.snapshot.function_mode
    }
    fn current_turn_soldiers(&self) -> Vec<u32> {
        self.snapshot.pending.iter().map(|p| p.soldier_id).collect()
    }
    fn soldier_owner(&self, soldier_id: u32) -> Option<u32> {
        self.snapshot
            .pending
            .iter()
            .find(|p| p.soldier_id == soldier_id)
            .map(|p| p.player_id)
    }
    fn function_text(&self, soldier_id: u32) -> Option<String> {
        self.snapshot
            .pending
            .iter()
            .find(|p| p.soldier_id == soldier_id)
            .map(|p| p.text.clone())
    }
    fn player_name(&self, player_id: u32) -> Option<String> {
        self.snapshot.player_names.get(&player_id).cloned()
    }
    fn player_color(&self, player_id: u32) -> Option<[u8; 3]> {
        self.snapshot.player_colors.get(&player_id).copied()
    }
    fn function_history(&self) -> &[FunctionData] {
        &self.snapshot.history
    }
    fn view_functions_label(&mut self) -> () {}
    fn rich_text_clear(&mut self, _label: ()) {
        self.clears += 1;
        self.rendered_text.clear();
        self.rendered_colors.clear();
        self.rendered_pops = 0;
    }
    fn rich_text_push_color(&mut self, _label: (), color: [f32; 4]) {
        self.rendered_colors.push(color);
    }
    fn rich_text_get_size(&mut self, _label: ()) -> (f32, f32) {
        (500.0, 200.0)
    }
    fn rich_text_push_font_size(&mut self, _label: (), _size: i32) {}
    fn rich_text_push_outline_size(&mut self, _label: (), _size: i32) {}
    fn rich_text_push_outline_color(&mut self, _label: (), _color: [f32; 4]) {}
    fn rich_text_append_text(&mut self, _label: (), text: &str) {
        self.rendered_text.push_str(text);
    }
    fn rich_text_pop(&mut self, _label: ()) {
        self.rendered_pops += 1;
    }
    fn tick_override_nanos(&self) -> u32 {
        self.snapshot.tick_override_nanos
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

struct RecordingEndGameHarness {
    loader: GraphwarTextureLoader<String>,
    nodes: Vec<String>,
    textures: Vec<String>,
    labels: BTreeMap<String, String>,
    slot_visible: BTreeMap<String, bool>,
    slot_textures: BTreeMap<String, Option<String>>,
    cleared_count: usize,
    overview: TeamOverview,
    winner: Option<GraphwarGameResult>,
    players: Vec<u32>,
    positions: Vec<u32>,
    teams: HashMap<u32, u8>,
    graphics: HashMap<u32, (Option<String>, Option<String>, Option<String>)>,
}

impl RecordingEndGameHarness {
    fn from_backend(backend: &GraphwarBackend) -> Option<Self> {
        let data = extract_backend_endgame_data(backend)?;
        Some(Self {
            loader: GraphwarTextureLoader::paths(),
            nodes: Vec::new(),
            textures: Vec::new(),
            labels: BTreeMap::new(),
            slot_visible: BTreeMap::new(),
            slot_textures: BTreeMap::new(),
            cleared_count: 0,
            overview: data.overview,
            winner: data.winner,
            players: data.players,
            positions: data.positions,
            teams: data.teams,
            graphics: data.graphics,
        })
    }

    fn reload_from_backend(&mut self, backend: &GraphwarBackend) {
        let data = extract_backend_endgame_data(backend).expect("active client");
        self.cleared_count = 0;
        self.overview = data.overview;
        self.winner = data.winner;
        self.players = data.players;
        self.positions = data.positions;
        self.teams = data.teams;
        self.graphics = data.graphics;
    }

    fn intern(&mut self, name: String) -> usize {
        if let Some(idx) = self.nodes.iter().position(|n| n == &name) {
            return idx;
        }
        let idx = self.nodes.len();
        self.nodes.push(name);
        idx
    }

    fn resolve_cosmetic(&self, kind: VictoryTextureKind, entity_id: u32) -> Option<String> {
        let (skin, face, hat) = self.graphics.get(&entity_id)?;
        let raw = match kind {
            VictoryTextureKind::Skin => skin.as_deref()?,
            VictoryTextureKind::Face => face.as_deref()?,
            VictoryTextureKind::Hat => hat.as_deref()?,
        };
        let trimmed = raw.trim();
        match kind {
            VictoryTextureKind::Skin => self.loader.get_skin_texture(trimmed).or_else(|| {
                trimmed
                    .strip_prefix("skins/")
                    .and_then(|s| self.loader.get_skin_texture(s))
            }),
            VictoryTextureKind::Face => self.loader.get_face_texture(trimmed).or_else(|| {
                trimmed
                    .strip_prefix("faces/")
                    .and_then(|s| self.loader.get_face_texture(s))
            }),
            VictoryTextureKind::Hat => self.loader.get_hat_texture(trimmed).or_else(|| {
                trimmed
                    .strip_prefix("hats/")
                    .and_then(|s| self.loader.get_hat_texture(s))
            }),
        }
    }
}

impl EndGamePopUpHost for RecordingEndGameHarness {
    type Node = usize;
    type Texture = usize;

    fn get_node_by_name_rec(&mut self, name: &str) -> Option<usize> {
        Some(self.intern(name.to_owned()))
    }

    fn get_child_icon(&mut self, container: usize, name: &str) -> Option<usize> {
        let parent = self.nodes[container].clone();
        Some(self.intern(format!("{parent}/{name}")))
    }

    fn set_label_text(&mut self, label: usize, text: &str) {
        let key = self.nodes[label].clone();
        self.labels.insert(key, text.to_owned());
    }

    fn set_visible(&mut self, node: usize, visible: bool) {
        let key = self.nodes[node].clone();
        self.slot_visible.insert(key, visible);
    }

    fn clear_texture(&mut self, node: usize) {
        let key = self.nodes[node].clone();
        self.slot_textures.insert(key, None);
        self.cleared_count += 1;
    }

    fn call_set_texture(&mut self, node: usize, texture: usize) {
        let key = self.nodes[node].clone();
        let tex = self.textures[texture].clone();
        self.slot_textures.insert(key, Some(tex));
    }

    fn has_cached_texture(&self, kind: VictoryTextureKind, entity_id: u32) -> bool {
        self.resolve_cosmetic(kind, entity_id).is_some()
    }

    fn get_texture(&mut self, kind: VictoryTextureKind, entity_id: u32) -> Option<usize> {
        let tex = self.resolve_cosmetic(kind, entity_id)?;
        let idx = self.textures.len();
        self.textures.push(tex);
        Some(idx)
    }

    fn empty_set_texture(&mut self) -> Option<usize> {
        let tex = self.loader.get_empty_set_texture()?;
        let idx = self.textures.len();
        self.textures.push(tex);
        Some(idx)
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

#[derive(Default)]
struct RecordingWidgetSink {
    nodes: Vec<String>,
    visibility: Vec<(String, bool)>,
}

impl WidgetSink for RecordingWidgetSink {
    type Node = usize;

    fn get_node(&mut self, name: &str) -> Option<usize> {
        let idx = self.nodes.len();
        self.nodes.push(name.to_owned());
        Some(idx)
    }

    fn upcast_ref(&mut self, node: usize) -> usize {
        node
    }

    fn set_flag(&mut self, node: usize, value: bool) {
        self.visibility.push((self.nodes[node].clone(), value));
    }
}

fn extract_struct_body<'a>(src: &'a str, struct_name: &str) -> &'a str {
    let needle = format!("pub struct {struct_name} {{");
    let start = src
        .find(&needle)
        .unwrap_or_else(|| panic!("missing `{needle}`"));
    let after_open = start + needle.len();
    let mut depth = 1usize;
    for (rel, ch) in src[after_open..].char_indices() {
        match ch {
            '{' => depth += 1,
            '}' => {
                depth -= 1;
                if depth == 0 {
                    return &src[after_open..after_open + rel];
                }
            }
            _ => {}
        }
    }
    panic!("unclosed struct body for `{struct_name}`");
}

fn parse_struct_field_names(body: &str) -> Vec<String> {
    let mut names = Vec::new();
    for raw in body.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with("//") || line.starts_with('#') {
            continue;
        }
        if let Some((lhs, _)) = line.split_once(':') {
            let name = lhs
                .trim()
                .rsplit_once(' ')
                .map(|(_, ident)| ident)
                .unwrap_or(lhs.trim())
                .to_owned();
            names.push(name);
        }
    }
    names
}

// ---------------------------------------------------------------------------
// 1. Source hygiene, zero player-build divergence, and honest layout parity
// ---------------------------------------------------------------------------

#[test]
fn play_screen_source_has_zero_player_build_gated_fields_padding_cjk_or_hex() {
    let src = include_str!("../../src/graphwar_play_screen_control.rs");

    for (line_idx, line) in src.lines().enumerate() {
        assert!(
            !line.chars().any(|c| ('\u{4e00}'..='\u{9fff}').contains(&c)),
            "src/graphwar_play_screen_control.rs:{} contains CJK characters",
            line_idx + 1
        );
        // Reject bare 0xXXXX hex literals anywhere in `src/graphwar_play_screen_control.rs`.
        let bytes = line.as_bytes();
        for w in bytes.windows(3) {
            if w[0] == b'0' && (w[1] == b'x' || w[1] == b'X') && w[2].is_ascii_hexdigit() {
                panic!(
                    "src/graphwar_play_screen_control.rs:{} contains hex literal: {}",
                    line_idx + 1,
                    line.trim()
                );
            }
        }
    }

    assert!(
        !src.contains("GodotPlayScreenHost"),
        "legacy GodotPlayScreenHost bridge must be removed after Root cutover"
    );
    assert!(
        !src.contains("PlayScreenButtonTextures"),
        "legacy PlayScreenButtonTextures bridge must be removed after Root cutover"
    );

    let pure_body = extract_struct_body(src, "PlayScreenState");
    let live_body = extract_struct_body(src, "GraphwarPlayScreenControl");

    for (name, body) in [
        ("PlayScreenState", pure_body),
        ("GraphwarPlayScreenControl", live_body),
    ] {
        assert!(
            !body.contains("player-build"),
            "{name} must never diverge between default and player-build"
        );
        assert!(
            !body.contains("pad"),
            "{name} must never include artificial padding fields"
        );
    }

    assert_eq!(
        parse_struct_field_names(pure_body),
        vec![
            "weak_self",
            "refresh_tick",
            "view_functions",
            "show_names",
            "view_functions_toggle_dirty",
            "function_event_dirty",
            "last_game_state",
        ]
    );
    assert_eq!(
        parse_struct_field_names(live_body),
        vec![
            "refresh_tick",
            "weak_self",
            "texture_loader",
            "root_node",
            "timer_label",
            "view_functions_label",
            "view_function_button",
            "show_names_button",
            "play_pause_button",
            "y_button",
            "view_functions",
            "show_names",
            "view_functions_toggle_dirty",
            "function_event_dirty",
            "last_game_state",
        ]
    );

    // Pure-state core size is measured honestly on its own (24 B; delta = -120 B vs 144 B).
    let pure_size = size_of::<PlayScreenState>();
    assert_eq!(pure_size, 24);
    assert_eq!(align_of::<PlayScreenState>(), 8);
    assert_eq!(pure_size as isize - ORIG_PLAY_SCREEN_CONTROL_SIZE as isize, -120);
}

#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
#[test]
fn live_play_screen_control_matches_exact_144b_original_layout_and_offsets() {
    use godot::classes::{Button, Label, Node, RichTextLabel};
    use godot::obj::Gd;
    use gw2_rebuild::graphwar_play_screen_control::GraphwarPlayScreenControl;

    let extra = size_of::<Gd<Node>>() - 16;
    if !cfg!(debug_assertions) {
        assert_eq!(extra, 0, "release Gd<T> must be 16 B");
    } else {
        assert_eq!(extra, 8, "debug Gd<T> carries 8 B godot-rust RTTI");
    }

    let live_size = size_of::<GraphwarPlayScreenControl>();
    let expected_live = ORIG_PLAY_SCREEN_CONTROL_SIZE + 7 * extra;
    assert_eq!(
        live_size, expected_live,
        "GraphwarPlayScreenControl must be 144 B release / 200 B debug in BOTH default and player-build"
    );
    assert_eq!(align_of::<GraphwarPlayScreenControl>(), 8);

    // RcBox<RefCell<GraphwarPlayScreenControl>> = 16 B strong/weak + RefCell<T> (8 B borrow + T).
    let rcbox_size = 16 + size_of::<RefCell<GraphwarPlayScreenControl>>();
    assert_eq!(rcbox_size, ORIG_PLAY_SCREEN_RCBOX_SIZE + 7 * extra);

    let delta_vs_orig = live_size as isize - ORIG_PLAY_SCREEN_CONTROL_SIZE as isize;
    if extra == 0 {
        assert_eq!(live_size, 144);
        assert_eq!(delta_vs_orig, 0);
    } else {
        assert_eq!(live_size, 200);
        assert_eq!(delta_vs_orig, 56);
    }

    // Verify all 15 original field offsets match Linux 0x52235b..0x5223f7 (+k*extra in debug).
    let gd_sz = 16 + extra;
    assert_eq!(size_of::<Gd<Label>>(), gd_sz);
    assert_eq!(size_of::<Gd<RichTextLabel>>(), gd_sz);
    assert_eq!(size_of::<Gd<Button>>(), gd_sz);

    let expected_fields: [(&str, usize, usize); 15] = [
        ("refresh_tick", 0, 8),
        ("weak_self", 8, 8),
        ("texture_loader", 16, 8),
        ("root_node", 24, gd_sz),
        ("timer_label", 40 + extra, gd_sz),
        ("view_functions_label", 56 + 2 * extra, gd_sz),
        ("view_function_button", 72 + 3 * extra, gd_sz),
        ("show_names_button", 88 + 4 * extra, gd_sz),
        ("play_pause_button", 104 + 5 * extra, gd_sz),
        ("y_button", 120 + 6 * extra, gd_sz),
        ("view_functions", 136 + 7 * extra, 1),
        ("show_names", 137 + 7 * extra, 1),
        ("view_functions_toggle_dirty", 138 + 7 * extra, 1),
        ("function_event_dirty", 139 + 7 * extra, 1),
        ("last_game_state", 140 + 7 * extra, 1),
    ];
    let actual_fields = GraphwarPlayScreenControl::field_layout();
    assert_eq!(actual_fields, expected_fields);

    // Every field is disjoint and strictly in bounds (natural 3 B tail alignment to 8 B).
    for pair in actual_fields.windows(2) {
        let (n0, o0, s0) = pair[0];
        let (n1, o1, _) = pair[1];
        assert!(o0 + s0 <= o1, "{n0} overlaps {n1}");
    }
    let (_, last_off, last_sz) = *actual_fields.last().unwrap();
    assert!(last_off + last_sz <= live_size);

    // Pure-state core remains 24 B for offline non-gdext tests alongside the 144 B live type.
    let pure_size = size_of::<PlayScreenState>();
    assert_eq!(pure_size, 24);
    assert!(pure_size < live_size);
}

#[cfg(feature = "gdext-bindings")]
#[test]
fn live_play_screen_control_contract2_api_surface_compiles_with_exact_signatures() {
    use godot::classes::Node;
    use godot::obj::Gd;
    use gw2_rebuild::graphwar_play_screen_control::GraphwarPlayScreenControl;
    use gw2_rebuild::graphwar_texture_loader::GodotTextureLoader;

    let _mount: fn(
        Gd<Node>,
        Rc<RefCell<GraphwarBackend>>,
        Rc<RefCell<GodotTextureLoader>>,
    ) -> Rc<RefCell<GraphwarPlayScreenControl>> = GraphwarPlayScreenControl::new;
    let _process_live: fn(&mut GraphwarPlayScreenControl, &GraphwarBackend) =
        GraphwarPlayScreenControl::process;
    #[cfg(not(feature = "player-build"))]
    let _process_snap: fn(
        &mut GraphwarPlayScreenControl,
        &PlayScreenFrameSnapshot,
    ) -> gw2_rebuild::graphwar_play_screen_control::ProcessReport =
        GraphwarPlayScreenControl::process_snapshot;
    let _endgame_live: fn(&mut GraphwarPlayScreenControl, &GraphwarGameClient) =
        GraphwarPlayScreenControl::update_end_game_pop_up;
    let _victory_icon: fn(&mut GraphwarPlayScreenControl, u32, u32, &GraphwarGameClient) =
        GraphwarPlayScreenControl::add_player_victory_icon;
    let _clear_live: fn(&mut GraphwarPlayScreenControl) = GraphwarPlayScreenControl::clear_state;
    let _reset: fn(&mut GraphwarPlayScreenControl) = GraphwarPlayScreenControl::reset_for_match;
    let _append_debug: fn(&mut GraphwarPlayScreenControl, String) =
        GraphwarPlayScreenControl::append_debug_text;
    let _append_function: fn(
        &mut godot::prelude::Gd<godot::classes::RichTextLabel>,
        String,
        String,
        bool,
        godot::prelude::Color,
    ) = GraphwarPlayScreenControl::append_function_entry;
    let _enable_replay: fn(&mut GraphwarPlayScreenControl) =
        GraphwarPlayScreenControl::enable_replay_buttons;
    let _disable_replay: fn(&mut GraphwarPlayScreenControl) =
        GraphwarPlayScreenControl::disable_replay_buttons;
    let _toggle_names: fn(&mut GraphwarPlayScreenControl) -> bool = GraphwarPlayScreenControl::toggle_names;
    let _toggle_view: fn(&mut GraphwarPlayScreenControl) -> bool =
        GraphwarPlayScreenControl::toggle_view_functions;
    let _show_names: fn(&GraphwarPlayScreenControl) -> bool = GraphwarPlayScreenControl::show_names;
    let _view_functions: fn(&GraphwarPlayScreenControl) -> bool = GraphwarPlayScreenControl::view_functions;
    let _on_fn: fn(&mut GraphwarPlayScreenControl) = GraphwarPlayScreenControl::on_function_event;
    let _y_disabled: fn(&GraphwarPlayScreenControl) -> bool =
        GraphwarPlayScreenControl::y_button_is_disabled;
    let _tie_icon: fn(&mut GraphwarPlayScreenControl) = GraphwarPlayScreenControl::add_tie_icon;
    let _get_rt: fn(&GraphwarPlayScreenControl) -> Option<u32> = GraphwarPlayScreenControl::refresh_tick;
    let _set_rt: fn(&mut GraphwarPlayScreenControl, Option<u32>) =
        GraphwarPlayScreenControl::set_refresh_tick;
    let _last_gs: fn(&GraphwarPlayScreenControl) -> u8 = GraphwarPlayScreenControl::last_game_state;
}

// ---------------------------------------------------------------------------
// 2. State (a): Turn progression (TimerLabel countdown, turn_limit, blank, clear)
// ---------------------------------------------------------------------------

#[test]
fn turn_progression_timer_countdown_turn_limit_blank_and_turn_change_clear() {
    let mut backend = GraphwarBackend::default();
    let mut buttons = RecordingButtonSink::default();
    let ctrl = PlayScreenState::new(&mut backend, &mut buttons);
    let mut harness = SnapshotProcessHarness::default();

    // No client installed yet -> process is a strict no-op and preserves initial sentinel state.
    let idle = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert!(!idle.ran);
    assert!(harness.timer_history.is_empty());
    assert_eq!(ctrl.borrow().last_game_state, INITIAL_LAST_GAME_STATE);

    // Install a live client and configure a 60-second timed turn (3600 ticks at 60 Hz).
    start_fresh_backend_client(&mut backend);
    {
        let client = backend.client.as_ref().unwrap();
        client
            .get_module::<GraphwarGameStateManager>()
            .borrow_mut()
            .state = GraphwarGameState::WaitingForFunctions;
        client
            .get_module::<GraphwarTurnManager>()
            .borrow_mut()
            .set_end_of_turn_tick(1, 3600);
        client
            .get_module::<GraphwarTickHandler>()
            .borrow_mut()
            .set_tick(0);
    }

    let r0 = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert!(r0.ran);
    assert_eq!(harness.timer_text, "01:00");
    assert!(r0.view_functions_refreshed, "initial state 7 != 2 clears overlay");
    assert_eq!(harness.clears, 1);

    // 1 tick elapsed -> floor division drops immediately to 00:59; steady state does not re-clear.
    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarTickHandler>()
        .borrow_mut()
        .set_tick(1);
    let r1 = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert_eq!(harness.timer_text, "00:59");
    assert!(!r1.view_functions_refreshed);
    assert_eq!(harness.clears, 1);

    // Mid-turn and expired deadline (saturates cleanly to 00:00).
    for (tick, expected) in [(1800, "00:30"), (3600, "00:00"), (4200, "00:00")] {
        backend
            .client
            .as_ref()
            .unwrap()
            .get_module::<GraphwarTickHandler>()
            .borrow_mut()
            .set_tick(tick);
        let _ = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
        assert_eq!(harness.timer_text, expected);
    }

    // Switch to TimerInf (timer_on = 0) + campaign turn_limit = 6: renders centered "{:^5}".
    {
        let client = backend.client.as_ref().unwrap();
        client
            .get_module::<GraphwarTurnManager>()
            .borrow_mut()
            .set_end_of_turn_tick(0, 0);
        let gs = client.get_module::<GraphwarGameStateManager>();
        gs.borrow_mut().turn_limit = Some(6);
        gs.borrow_mut().turn_count = 0;
    }
    for (turn_count, expected) in [(0, "  6  "), (1, "  5  "), (5, "  1  "), (6, "  0  "), (9, "  0  ")] {
        backend
            .client
            .as_ref()
            .unwrap()
            .get_module::<GraphwarGameStateManager>()
            .borrow_mut()
            .turn_count = turn_count;
        let _ = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
        assert_eq!(harness.timer_text, expected);
    }

    // Campaign level 7 single-turn limit ("  1  " -> "  0  ").
    {
        let gs = backend
            .client
            .as_ref()
            .unwrap()
            .get_module::<GraphwarGameStateManager>();
        gs.borrow_mut().turn_limit = Some(1);
        gs.borrow_mut().turn_count = 0;
    }
    let _ = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert_eq!(harness.timer_text, "  1  ");
    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarGameStateManager>()
        .borrow_mut()
        .turn_count = 1;
    let _ = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert_eq!(harness.timer_text, "  0  ");

    // TimerInf without turn_limit -> exact 5 ASCII spaces (not empty string).
    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarGameStateManager>()
        .borrow_mut()
        .turn_limit = None;
    let _ = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert_eq!(harness.timer_text, TIMER_BLANK_TEXT);
    assert_eq!(harness.timer_text.len(), 5);

    // Turn-change state transition: WaitingForFunctions -> ExecutingResults -> WaitingForFunctions
    // triggers clear on each state transition even when view_functions == false.
    let clears_before = harness.clears;
    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarGameStateManager>()
        .borrow_mut()
        .state = GraphwarGameState::ExecutingResults;
    let r_exec = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert!(r_exec.view_functions_refreshed);
    assert_eq!(harness.clears, clears_before + 1);

    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarGameStateManager>()
        .borrow_mut()
        .state = GraphwarGameState::WaitingForFunctions;
    let r_next = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert!(r_next.view_functions_refreshed);
    assert_eq!(harness.clears, clears_before + 2);

    // Scheduled refresh_tick triggers strictly when now_tick >= refresh_tick.
    ctrl.borrow_mut().refresh_tick = Some(5000);
    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarTickHandler>()
        .borrow_mut()
        .set_tick(4999);
    let r_before = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert!(!r_before.view_functions_refreshed);
    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarTickHandler>()
        .borrow_mut()
        .set_tick(5000);
    let r_at = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert!(r_at.view_functions_refreshed);
}

// ---------------------------------------------------------------------------
// 3. State (b): Display-name toggle & reverse-order FunctionHistoryRecorder rendering
// ---------------------------------------------------------------------------

#[test]
fn display_name_toggle_and_view_functions_reverse_history_via_real_backend() {
    let mut backend = GraphwarBackend::default();
    let mut buttons = RecordingButtonSink::default();
    let ctrl = PlayScreenState::new(&mut backend, &mut buttons);
    assert_eq!(
        buttons.calls,
        vec![(ButtonSlot::ViewFunction, 0), (ButtonSlot::Names, 1)]
    );
    assert!(ctrl.borrow().show_names);
    assert!(!ctrl.borrow().view_functions);

    // Toggle names off -> on: updates ShowNames button icon and leaves function overlay untouched.
    buttons.calls.clear();
    assert!(!ctrl.borrow_mut().toggle_names(&mut buttons));
    assert!(!ctrl.borrow().show_names);
    assert!(!ctrl.borrow().view_functions_toggle_dirty);
    assert!(ctrl.borrow_mut().toggle_names(&mut buttons));
    assert!(ctrl.borrow().show_names);
    assert_eq!(
        buttons.calls,
        vec![(ButtonSlot::Names, 0), (ButtonSlot::Names, 1)]
    );

    // Start real client and register 3 players (Alice with custom color, Bob without color, Charlie with color).
    start_fresh_backend_client(&mut backend);
    {
        let client = backend.client.as_ref().unwrap();
        client
            .get_module::<GraphwarGameStateManager>()
            .borrow_mut()
            .state = GraphwarGameState::WaitingForFunctions;
        let sm = client.get_module::<GraphwarSoldierManager>();
        sm.borrow_mut().set_silent(101, 1);
        sm.borrow_mut().set_silent(202, 2);
        sm.borrow_mut().set_silent(303, 3);
        let nm = client.get_module::<GraphwarNameManager>();
        nm.borrow_mut().set_name(1, "Alice".into());
        nm.borrow_mut().set_name(2, "Bob".into());
        nm.borrow_mut().set_name(3, "Charlie".into());
        let cm = client.get_module::<GraphwarColorManager>();
        cm.borrow_mut().set_color(1, GraphwarColor::new(255, 0, 0));
        // Player 2 intentionally has no entry in ColorManager -> DEFAULT_ENTRY_COLOR.
        cm.borrow_mut().set_color(3, GraphwarColor::new(0, 128, 255));
        // Pending turn belongs to Alice (soldier 101).
        client
            .get_module::<GraphwarTurnManager>()
            .borrow_mut()
            .set_turn(1, 101);
        // Pending unfired function has `corrected_function: None` (not recorded in history yet).
        client
            .get_module::<GraphwarFunctionManager>()
            .borrow_mut()
            .set_function(101, "x+1", None);
    }

    // Pump real FunctionInfo events (with corrected_function) into FunctionHistoryRecorder.
    ctrl.borrow_mut().function_event_dirty = false;
    inject_and_pump(
        &mut backend,
        GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 101,
            function: "x".into(),
            corrected_function: Some("x".into()),
        }),
    );
    assert!(
        ctrl.borrow().function_event_dirty,
        "function_info_event must mark PlayScreenControl dirty via WeakCaller"
    );
    assert!(ctrl.try_borrow_mut().is_ok());

    ctrl.borrow_mut().function_event_dirty = false;
    inject_and_pump(
        &mut backend,
        GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 202,
            function: "sin(x)".into(),
            corrected_function: Some("sin(x)".into()),
        }),
    );
    inject_and_pump(
        &mut backend,
        GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 303,
            function: "x^2-1".into(),
            corrected_function: Some("x^2-1".into()),
        }),
    );
    assert_eq!(
        backend
            .client
            .as_ref()
            .unwrap()
            .get_module::<FunctionHistoryRecorder>()
            .borrow()
            .entries()
            .len(),
        3
    );

    // Also verify function_fire_event sets function_event_dirty cleanly.
    ctrl.borrow_mut().function_event_dirty = false;
    inject_and_pump(
        &mut backend,
        GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: 101 }),
    );
    assert!(ctrl.borrow().function_event_dirty);

    // Enable view_functions toggle -> renders pending Alice FIRST, then reverse history Charlie -> Bob -> Alice.
    let mut harness = SnapshotProcessHarness::default();
    buttons.calls.clear();
    assert!(ctrl.borrow_mut().toggle_view_functions(&mut buttons));
    assert_eq!(buttons.calls, vec![(ButtonSlot::ViewFunction, 1)]);

    let report = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert!(report.ran);
    assert!(report.view_functions_refreshed);
    assert_eq!(report.pending_entries_appended, 1);
    assert_eq!(report.history_entries_appended, 3);
    assert_eq!(report.y_button_disabled_updated, Some(true));
    assert!(harness.y_disabled);

    let expected_normal = concat!(
        "Alice: f(x) = x\u{200b}+\u{200b}1\n",
        "Charlie: f(x) = x\u{200b}^\u{200b}2\u{200b}-\u{200b}1\n",
        "Bob: f(x) = sin\u{200b}(\u{200b}x\u{200b})\u{200b}\n",
        "Alice: f(x) = x\n",
    );
    assert_eq!(harness.rendered_text, expected_normal);
    assert_eq!(
        harness.rendered_colors,
        vec![
            [1.0, 0.0, 0.0, 1.0],
            [0.0, 128.0 / 255.0, 1.0, 1.0],
            DEFAULT_ENTRY_COLOR,
            [1.0, 0.0, 0.0, 1.0],
        ]
    );
    // Each function entry issues 4 pops (color, font_size, outline_size, outline_color).
    assert_eq!(harness.rendered_pops, 4 * 4);

    // Switch to DiffEqFunction mode -> prefix changes to "dy/dx = " and YButton becomes enabled.
    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarModeManager>()
        .borrow_mut()
        .function_mode = FunctionMode::DiffEqFunction;
    ctrl.borrow_mut().on_function_event();
    let r_de = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert_eq!(r_de.y_button_disabled_updated, Some(false));
    assert!(!harness.y_disabled);
    assert!(harness.rendered_text.starts_with("Alice: dy/dx = "));
    assert!(harness
        .rendered_text
        .contains("Charlie: dy/dx = x\u{200b}^\u{200b}2\u{200b}-\u{200b}1\n"));

    // Toggle view_functions back off -> clears label and renders zero entries.
    assert!(!ctrl.borrow_mut().toggle_view_functions(&mut buttons));
    let r_off = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert!(r_off.view_functions_refreshed);
    assert_eq!(r_off.pending_entries_appended, 0);
    assert_eq!(r_off.history_entries_appended, 0);
    assert!(harness.rendered_text.is_empty());
}

// ---------------------------------------------------------------------------
// 4. State (c): Waiting / active-shot / replay-button visibility & pause states
// ---------------------------------------------------------------------------

#[test]
fn waiting_active_shot_replay_button_visibility_and_pause_transitions() {
    // 1. Exact 5-widget play vs replay visibility order.
    let mut replay_sink = RecordingWidgetSink::default();
    assert_eq!(
        PlayScreenState::enable_replay_buttons(&mut replay_sink),
        5
    );
    assert_eq!(
        replay_sink.visibility,
        vec![
            (PLAY_WIDGET_NODES[0].into(), false),
            (PLAY_WIDGET_NODES[1].into(), false),
            (PLAY_WIDGET_NODES[2].into(), false),
            (REPLAY_WIDGET_NODES[0].into(), true),
            (REPLAY_WIDGET_NODES[1].into(), true),
        ]
    );

    let mut play_sink = RecordingWidgetSink::default();
    assert_eq!(
        PlayScreenState::disable_replay_buttons(&mut play_sink),
        5
    );
    assert_eq!(
        play_sink.visibility,
        vec![
            (PLAY_WIDGET_NODES[0].into(), true),
            (PLAY_WIDGET_NODES[1].into(), true),
            (PLAY_WIDGET_NODES[2].into(), true),
            (REPLAY_WIDGET_NODES[0].into(), false),
            (REPLAY_WIDGET_NODES[1].into(), false),
        ]
    );

    // 2. Waiting vs active-shot (Calculating/Synchronizing/Executing/EndingGame) & pause icon sync.
    let mut backend = GraphwarBackend::default();
    let mut buttons = RecordingButtonSink::default();
    let ctrl = PlayScreenState::new(&mut backend, &mut buttons);
    start_fresh_backend_client(&mut backend);

    {
        let client = backend.client.as_ref().unwrap();
        client
            .get_module::<GraphwarSoldierManager>()
            .borrow_mut()
            .set_silent(10, 1);
        client
            .get_module::<GraphwarNameManager>()
            .borrow_mut()
            .set_name(1, "Shooter".into());
        client
            .get_module::<GraphwarTurnManager>()
            .borrow_mut()
            .set_turn(1, 10);
        // Pending unfired function has `corrected_function: None`.
        client
            .get_module::<GraphwarFunctionManager>()
            .borrow_mut()
            .set_function(10, "2*x", None);
    }
    inject_and_pump(
        &mut backend,
        GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 10,
            function: "x".into(),
            corrected_function: Some("x".into()),
        }),
    );

    ctrl.borrow_mut().toggle_view_functions(&mut buttons);
    let mut harness = SnapshotProcessHarness::default();

    // WaitingForFunctions: renders both pending + history, and unpaused replay -> Pause icon.
    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarGameStateManager>()
        .borrow_mut()
        .state = GraphwarGameState::WaitingForFunctions;
    let r_wait = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert_eq!(r_wait.pending_entries_appended, 1);
    assert_eq!(r_wait.history_entries_appended, 1);
    assert_eq!(r_wait.play_pause_icon_updated, Some(PlayPauseIcon::Pause));
    assert_eq!(harness.snapshot.game_state, WAITING_FOR_FUNCTIONS_STATE);
    assert_eq!(harness.snapshot.tick_override_nanos, RUNNING_TICK_NANOS);

    // Steady-state frame: zero redundant PlayPause / YButton / ViewFunctions updates.
    let r_steady = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert!(!r_steady.view_functions_refreshed);
    assert_eq!(r_steady.play_pause_icon_updated, None);
    assert_eq!(r_steady.y_button_disabled_updated, None);

    // Pause replay clock via GraphwarBackend::pause_replay -> a valid time switches the icon to Play.
    backend.pause_replay();
    assert!(backend.is_paused());
    let snap_paused = extract_backend_frame_snapshot(&backend, false).unwrap();
    assert!(snap_paused.tick_override_nanos < RUNNING_TICK_NANOS);
    let r_pause = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert_eq!(r_pause.play_pause_icon_updated, Some(PlayPauseIcon::Play));

    let clock = backend.client.as_ref().unwrap().get_module::<GraphwarTickHandler>();
    for nanos in [0, 1, 16_666_667, 999_999_999] {
        clock
            .borrow_mut()
            .set_elapsed_time(std::time::Duration::from_nanos(nanos as u64));
        let frozen = extract_backend_frame_snapshot(&backend, false).unwrap();
        assert_eq!(frozen.tick_override_nanos, nanos);
        let report = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
        assert_eq!(report.play_pause_icon_updated, None);
    }

    // Active-shot and post-shot states omit pending functions while preserving history.
    for state in [
        GraphwarGameState::CalculatingResults,
        GraphwarGameState::SynchronizingResults,
        GraphwarGameState::ExecutingResults,
        GraphwarGameState::EndingGame,
    ] {
        backend
            .client
            .as_ref()
            .unwrap()
            .get_module::<GraphwarGameStateManager>()
            .borrow_mut()
            .state = state;
        let r = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
        assert!(r.view_functions_refreshed);
        assert_eq!(r.pending_entries_appended, 0);
        assert_eq!(r.history_entries_appended, 1);
        assert_eq!(harness.rendered_text, "Shooter: f(x) = x\n");
    }

    // Unpause -> icon switches back to Pause.
    backend.toggle_replay_pause();
    let r_resume = harness.sync_from_backend(&mut ctrl.borrow_mut(), &backend);
    assert_eq!(r_resume.play_pause_icon_updated, Some(PlayPauseIcon::Pause));
    assert_eq!(
        harness.play_pause_updates,
        vec![PlayPauseIcon::Pause, PlayPauseIcon::Play, PlayPauseIcon::Pause]
    );
}

// ---------------------------------------------------------------------------
// 5. State (d): End-game popup, texture fallback, clear & restart, and Drop safety
// ---------------------------------------------------------------------------

#[test]
fn end_game_popup_team_campaign_fallback_and_tie_via_real_backend() {
    let mut backend = GraphwarBackend::default();
    let ctrl = PlayScreenState::default();
    start_fresh_backend_client(&mut backend);

    // Configure local human player 1 (Team 1) vs bot player 2 (Team 2, same local connection)
    // plus a remote Team 2 human player 3.
    {
        let client = backend.client.as_ref().unwrap();
        let lp = client.get_module::<GraphwarLocalPlayerManager>();
        lp.borrow_mut().connection_id = Some(10);
        lp.borrow_mut().player_ids = vec![1, 2];

        let pm = client.get_module::<GraphwarPlayerManager>();
        pm.borrow_mut().add_player(1, 10);
        pm.borrow_mut().add_player(2, 10);
        pm.borrow_mut().add_player(3, 20);

        let bots = client.get_module::<GraphwarComputerPlayerManager>();
        bots.borrow_mut().add_computer_player(2, 1, 1, 1, 1);

        let tm = client.get_module::<GraphwarTeamManager>();
        tm.borrow_mut().add_to_team(1, GraphwarTeam::Team1);
        tm.borrow_mut().add_to_team(2, GraphwarTeam::Team2);
        tm.borrow_mut().add_to_team(3, GraphwarTeam::Team2);

        let gm = client.get_module::<GraphwarGraphicsManager>();
        gm.borrow_mut().set_skin_graphics(1, "blue".into());
        gm.borrow_mut().set_face_graphics(1, "anime_eyes".into());
        gm.borrow_mut().set_hat_graphics(1, "crown".into());
        gm.borrow_mut().set_skin_graphics(2, "bot_1".into());
        gm.borrow_mut().set_skin_graphics(3, "red".into());
        gm.borrow_mut().set_face_graphics(3, "cat_eyes".into());
    }

    // 1. Undecided (winner = None) -> returns None without modifying labels or slots.
    let mut eg = RecordingEndGameHarness::from_backend(&backend).unwrap();
    assert!(ctrl.update_end_game_pop_up(&mut eg).is_none());
    assert!(eg.labels.is_empty());
    assert_eq!(eg.cleared_count, 0);

    // 2. Team 1 victory (bot on local connection 10 must NOT mark has_local_team2!).
    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarGameStateManager>()
        .borrow_mut()
        .winner = Some(GraphwarGameResult::Team1);
    eg.reload_from_backend(&backend);
    let r_t1 = ctrl.update_end_game_pop_up(&mut eg).unwrap();
    assert_eq!(r_t1.team_text, "Team 1 Victory!");
    assert_eq!(r_t1.self_text, "YOU WON");
    assert_eq!(r_t1.slots_reset, 10);
    assert_eq!(eg.cleared_count, 30);
    assert_eq!(r_t1.victory_icons_added, vec![(1, 1)]);
    assert!(!r_t1.used_position_fallback);
    assert_eq!(eg.slot_visible.get("VictoryPlayerContainer1"), Some(&true));
    assert_eq!(eg.slot_visible.get("VictoryPlayerContainer2"), Some(&false));
    assert_eq!(
        eg.slot_textures
            .get("VictoryPlayerContainer1/SkinIcon")
            .and_then(|v| v.as_deref()),
        Some("res://skins/blue.svg")
    );
    assert_eq!(
        eg.slot_textures
            .get("VictoryPlayerContainer1/FaceIcon")
            .and_then(|v| v.as_deref()),
        Some("res://faces/anime_eyes.svg")
    );
    assert_eq!(
        eg.slot_textures
            .get("VictoryPlayerContainer1/HatIcon")
            .and_then(|v| v.as_deref()),
        Some("res://hats/crown.svg")
    );

    // 3. Team 2 victory -> exact lowercase 'l' in "YOU lOST", populates slots 1 & 2 in live
    //    GraphwarPlayerManager iteration order (players 2 & 3).
    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarGameStateManager>()
        .borrow_mut()
        .winner = Some(GraphwarGameResult::Team2);
    let expected_t2_order: Vec<u32> = {
        let client = backend.client.as_ref().unwrap();
        let pm = client.get_module::<GraphwarPlayerManager>();
        let tm = client.get_module::<GraphwarTeamManager>();
        let t_guard = tm.borrow();
        let out = pm
            .borrow()
            .get_all_players()
            .copied()
            .filter(|&id| t_guard.get_team(id) == Some(GraphwarTeam::Team2))
            .collect();
        out
    };
    assert_eq!(expected_t2_order.len(), 2);
    assert!(expected_t2_order.contains(&2) && expected_t2_order.contains(&3));
    let expected_t2_slots: Vec<(u32, u32)> = expected_t2_order
        .iter()
        .enumerate()
        .map(|(idx, &id)| (id, (idx + 1) as u32))
        .collect();
    eg.reload_from_backend(&backend);
    let r_t2 = ctrl.update_end_game_pop_up(&mut eg).unwrap();
    assert_eq!(r_t2.team_text, "Team 2 Victory!");
    assert_eq!(r_t2.self_text, "YOU lOST");
    assert_eq!(r_t2.victory_icons_added, expected_t2_slots);
    assert_eq!(eg.slot_visible.get("VictoryPlayerContainer1"), Some(&true));
    assert_eq!(eg.slot_visible.get("VictoryPlayerContainer2"), Some(&true));
    assert_eq!(eg.slot_visible.get("VictoryPlayerContainer3"), Some(&false));
    for (player_id, slot_idx) in &expected_t2_slots {
        let (exp_skin, exp_face) = match *player_id {
            2 => (Some("res://skins/bot_1.svg"), None),
            3 => (Some("res://skins/red.svg"), Some("res://faces/cat_eyes.svg")),
            other => panic!("unexpected Team 2 player id {other}"),
        };
        assert_eq!(
            eg.slot_textures
                .get(&format!("VictoryPlayerContainer{slot_idx}/SkinIcon"))
                .and_then(|v| v.as_deref()),
            exp_skin
        );
        // Player 2 has no face/hat -> cleared during slot reset and skipped cleanly.
        assert_eq!(
            eg.slot_textures
                .get(&format!("VictoryPlayerContainer{slot_idx}/FaceIcon"))
                .and_then(|v| v.as_deref()),
            exp_face
        );
        assert_eq!(
            eg.slot_textures
                .get(&format!("VictoryPlayerContainer{slot_idx}/HatIcon")),
            Some(&None)
        );
    }

    // 4. Draw -> ("Tie!", "YOU DID NOT WIN") + empty_set.svg on VictoryPlayerContainer1/SkinIcon.
    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarGameStateManager>()
        .borrow_mut()
        .winner = Some(GraphwarGameResult::Draw);
    eg.reload_from_backend(&backend);
    let r_draw = ctrl.update_end_game_pop_up(&mut eg).unwrap();
    assert_eq!(r_draw.team_text, "Tie!");
    assert_eq!(r_draw.self_text, "YOU DID NOT WIN");
    assert!(r_draw.tie_icon_added);
    assert_eq!(
        eg.slot_textures
            .get("VictoryPlayerContainer1/SkinIcon")
            .and_then(|v| v.as_deref()),
        Some(EMPTY_SET_ICON_PATH)
    );

    // 5. Campaign target-only level loss: only Team 1 human in PlayerManager, Team 2 targets in PlanePosManager.
    start_fresh_backend_client(&mut backend);
    {
        let client = backend.client.as_ref().unwrap();
        let lp = client.get_module::<GraphwarLocalPlayerManager>();
        lp.borrow_mut().connection_id = Some(1);
        lp.borrow_mut().player_ids = vec![10];
        client
            .get_module::<GraphwarPlayerManager>()
            .borrow_mut()
            .add_player(10, 1);
        let pos = client.get_module::<GraphwarPlanePosManager>();
        pos.borrow_mut()
            .set_position(100, PosDef::from([-10.0, 0.0, 1.0]));
        pos.borrow_mut()
            .set_position(501, PosDef::from([10.0, 2.0, 1.0]));
        pos.borrow_mut()
            .set_position(502, PosDef::from([14.0, -3.0, 1.0]));
        let tm = client.get_module::<GraphwarTeamManager>();
        tm.borrow_mut().add_to_team(10, GraphwarTeam::Team1);
        tm.borrow_mut().add_to_team(100, GraphwarTeam::Team1);
        tm.borrow_mut().add_to_team(501, GraphwarTeam::Team2);
        tm.borrow_mut().add_to_team(502, GraphwarTeam::Team2);
        let gm = client.get_module::<GraphwarGraphicsManager>();
        gm.borrow_mut().set_skin_graphics(10, "green".into());
        gm.borrow_mut().set_skin_graphics(501, "target".into());
        gm.borrow_mut().set_skin_graphics(502, "target".into());
        let gs = client.get_module::<GraphwarGameStateManager>();
        gs.borrow_mut().state = GraphwarGameState::EndingGame;
        gs.borrow_mut().winner = Some(GraphwarGameResult::Team2);
    }
    let expected_camp_target: u32 = {
        let client = backend.client.as_ref().unwrap();
        let pos = client.get_module::<GraphwarPlanePosManager>();
        let tm = client.get_module::<GraphwarTeamManager>();
        let t_guard = tm.borrow();
        let out = pos
            .borrow()
            .get_all_positions()
            .into_iter()
            .find(|&id| t_guard.get_team(id) == Some(GraphwarTeam::Team2))
            .expect("Team 2 target entity");
        out
    };
    assert!(expected_camp_target == 501 || expected_camp_target == 502);
    let mut eg_camp = RecordingEndGameHarness::from_backend(&backend).unwrap();
    let r_camp = ctrl.update_end_game_pop_up(&mut eg_camp).unwrap();
    assert_eq!(r_camp.team_text, "Team 2 Victory!");
    assert_eq!(r_camp.self_text, "YOU lOST");
    assert!(r_camp.used_position_fallback);
    // Position fallback breaks after the first matching Team 2 entity in manager iteration order.
    assert_eq!(r_camp.victory_icons_added, vec![(expected_camp_target, 1)]);
    assert_eq!(
        eg_camp
            .slot_textures
            .get("VictoryPlayerContainer1/SkinIcon")
            .and_then(|v| v.as_deref()),
        Some("res://skins/target.svg")
    );
    // Targets have no face/hat entries in GraphwarGraphicsManager -> FaceIcon & HatIcon stay cleared (null).
    assert_eq!(
        eg_camp.slot_textures.get("VictoryPlayerContainer1/FaceIcon"),
        Some(&None)
    );
    assert_eq!(
        eg_camp.slot_textures.get("VictoryPlayerContainer1/HatIcon"),
        Some(&None)
    );
    assert_eq!(
        eg_camp.slot_visible.get("VictoryPlayerContainer2"),
        Some(&false)
    );

    // 6. Spectator / replay (no local human) -> SelfVictoryLabel is empty string on team win.
    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarLocalPlayerManager>()
        .borrow_mut()
        .player_ids
        .clear();
    eg_camp.reload_from_backend(&backend);
    let r_spec = ctrl.update_end_game_pop_up(&mut eg_camp).unwrap();
    assert_eq!(r_spec.team_text, "Team 2 Victory!");
    assert_eq!(r_spec.self_text, "");
}

#[test]
fn end_game_victory_slot_uses_own_id_and_never_borrows_soldier_cosmetics() {
    let ctrl = PlayScreenState::default();

    // Cases mirroring live TCP room verification (`check_victory.py`):
    // - Player 70 is on Team 1; soldier 71 owned by player 70 has green/regular_eyes/soldier_helmet.
    // - `player`: player 70 has blue/regular_eyes/soldier_helmet -> slot 1 uses player 70's blue set.
    // - `partial`: player 70 has blue skin only -> slot 1 gets blue/None/None (no soldier face/hat).
    // - `soldier`: player 70 has NO graphics events -> slot 1 is visible with None/None/None (must NOT
    //   borrow soldier 71's green/regular_eyes/soldier_helmet).
    let cases: [(&str, Option<&str>, Option<&str>, Option<&str>); 3] = [
        (
            "player",
            Some("blue"),
            Some("regular_eyes"),
            Some("soldier_helmet"),
        ),
        ("partial", Some("blue"), None, None),
        ("soldier", None, None, None),
    ];

    for (kind, p_skin, p_face, p_hat) in cases {
        let mut backend = GraphwarBackend::default();
        start_fresh_backend_client(&mut backend);
        {
            let client = backend.client.as_ref().unwrap();
            let lp = client.get_module::<GraphwarLocalPlayerManager>();
            lp.borrow_mut().connection_id = Some(1);
            lp.borrow_mut().player_ids = vec![70];

            let pm = client.get_module::<GraphwarPlayerManager>();
            pm.borrow_mut().add_player(70, 1);
            pm.borrow_mut().add_player(72, 2);

            let sm = client.get_module::<GraphwarSoldierManager>();
            sm.borrow_mut().set_silent(71, 70);
            sm.borrow_mut().set_silent(74, 72);

            let pos = client.get_module::<GraphwarPlanePosManager>();
            pos.borrow_mut()
                .set_position(71, PosDef::from([-8.0, 0.0, 1.0]));
            pos.borrow_mut()
                .set_position(74, PosDef::from([8.0, 0.0, 1.0]));

            let tm = client.get_module::<GraphwarTeamManager>();
            tm.borrow_mut().add_to_team(70, GraphwarTeam::Team1);
            tm.borrow_mut().add_to_team(71, GraphwarTeam::Team1);
            tm.borrow_mut().add_to_team(72, GraphwarTeam::Team2);
            tm.borrow_mut().add_to_team(74, GraphwarTeam::Team2);

            let gs = client.get_module::<GraphwarGameStateManager>();
            gs.borrow_mut().state = GraphwarGameState::EndingGame;
            gs.borrow_mut().winner = Some(GraphwarGameResult::Team1);
        }

        // Deliver soldier 71's full cosmetics through the real remote-event pipeline.
        {
            let client = backend.client.as_mut().unwrap();
            client.inject_event(GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
                entity_id: 71,
                graphics_str: "green".into(),
            }));
            client.inject_event(GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent {
                entity_id: 71,
                graphics_str: "regular_eyes".into(),
            }));
            client.inject_event(GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent {
                entity_id: 71,
                graphics_str: "soldier_helmet".into(),
            }));

            // Deliver player 70's cosmetics according to the case (`player` / `partial` / `soldier`).
            if let Some(skin) = p_skin {
                client.inject_event(GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
                    entity_id: 70,
                    graphics_str: skin.into(),
                }));
            }
            if let Some(face) = p_face {
                client.inject_event(GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent {
                    entity_id: 70,
                    graphics_str: face.into(),
                }));
            }
            if let Some(hat) = p_hat {
                client.inject_event(GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent {
                    entity_id: 70,
                    graphics_str: hat.into(),
                }));
            }
            client.process_events();
        }

        // Verify raw extracted backend graphics map keeps soldier 71 isolated from owner 70.
        let extracted = extract_backend_endgame_data(&backend).expect("active client");
        assert_eq!(
            extracted.graphics.get(&71),
            Some(&(
                Some("green".to_owned()),
                Some("regular_eyes".to_owned()),
                Some("soldier_helmet".to_owned()),
            )),
            "case={kind}: soldier 71 retains its own cosmetics"
        );
        let expected_raw_70 = if p_skin.is_some() || p_face.is_some() || p_hat.is_some() {
            Some((
                p_skin.map(str::to_owned),
                p_face.map(str::to_owned),
                p_hat.map(str::to_owned),
            ))
        } else {
            None
        };
        assert_eq!(
            extracted.graphics.get(&70),
            expected_raw_70.as_ref(),
            "case={kind}: player 70 must never inherit soldier 71 cosmetics"
        );

        let mut eg = RecordingEndGameHarness::from_backend(&backend).unwrap();
        let res = ctrl.update_end_game_pop_up(&mut eg).unwrap();
        assert_eq!(res.team_text, "Team 1 Victory!", "case={kind}");
        assert_eq!(res.self_text, "YOU WON", "case={kind}");
        assert!(!res.used_position_fallback, "case={kind}");
        assert_eq!(res.victory_icons_added, vec![(70, 1)], "case={kind}");
        assert_eq!(
            eg.slot_visible.get("VictoryPlayerContainer1"),
            Some(&true),
            "case={kind}: slot 1 container must be visible even when player 70 lacks graphics"
        );
        assert_eq!(
            eg.slot_visible.get("VictoryPlayerContainer2"),
            Some(&false),
            "case={kind}"
        );

        let expected_skin = p_skin.map(|s| format!("res://skins/{s}.svg"));
        let expected_face = p_face.map(|f| format!("res://faces/{f}.svg"));
        let expected_hat = p_hat.map(|h| format!("res://hats/{h}.svg"));
        assert_eq!(
            eg.slot_textures.get("VictoryPlayerContainer1/SkinIcon"),
            Some(&expected_skin),
            "case={kind}: SkinIcon mismatch"
        );
        assert_eq!(
            eg.slot_textures.get("VictoryPlayerContainer1/FaceIcon"),
            Some(&expected_face),
            "case={kind}: FaceIcon mismatch"
        );
        assert_eq!(
            eg.slot_textures.get("VictoryPlayerContainer1/HatIcon"),
            Some(&expected_hat),
            "case={kind}: HatIcon mismatch"
        );
    }

    // Campaign target-only level: verify BOTH outcomes keep own-ID lookups intact.
    // - Loss (Team 2 target wins via position fallback) -> target skin only, None face/hat.
    // - Win (Team 1 player wins via player path) -> player's full yellow/regular_eyes/soldier_helmet.
    let mut backend = GraphwarBackend::default();
    start_fresh_backend_client(&mut backend);
    {
        let client = backend.client.as_ref().unwrap();
        let lp = client.get_module::<GraphwarLocalPlayerManager>();
        lp.borrow_mut().connection_id = Some(1);
        lp.borrow_mut().player_ids = vec![10];
        client
            .get_module::<GraphwarPlayerManager>()
            .borrow_mut()
            .add_player(10, 1);
        client
            .get_module::<GraphwarSoldierManager>()
            .borrow_mut()
            .set_silent(100, 10);
        let pos = client.get_module::<GraphwarPlanePosManager>();
        pos.borrow_mut()
            .set_position(100, PosDef::from([-10.0, 0.0, 1.0]));
        pos.borrow_mut()
            .set_position(501, PosDef::from([10.0, 2.0, 1.0]));
        let tm = client.get_module::<GraphwarTeamManager>();
        tm.borrow_mut().add_to_team(10, GraphwarTeam::Team1);
        tm.borrow_mut().add_to_team(100, GraphwarTeam::Team1);
        tm.borrow_mut().add_to_team(501, GraphwarTeam::Team2);
        let gm = client.get_module::<GraphwarGraphicsManager>();
        gm.borrow_mut().set_skin_graphics(10, "yellow".into());
        gm.borrow_mut().set_face_graphics(10, "regular_eyes".into());
        gm.borrow_mut().set_hat_graphics(10, "soldier_helmet".into());
        gm.borrow_mut().set_skin_graphics(100, "yellow".into());
        gm.borrow_mut().set_face_graphics(100, "regular_eyes".into());
        gm.borrow_mut().set_hat_graphics(100, "soldier_helmet".into());
        gm.borrow_mut().set_skin_graphics(501, "target".into());
        let gs = client.get_module::<GraphwarGameStateManager>();
        gs.borrow_mut().state = GraphwarGameState::EndingGame;
        gs.borrow_mut().winner = Some(GraphwarGameResult::Team2);
    }

    let mut eg_loss = RecordingEndGameHarness::from_backend(&backend).unwrap();
    let r_loss = ctrl.update_end_game_pop_up(&mut eg_loss).unwrap();
    assert_eq!(r_loss.team_text, "Team 2 Victory!");
    assert_eq!(r_loss.self_text, "YOU lOST");
    assert!(r_loss.used_position_fallback);
    assert_eq!(r_loss.victory_icons_added, vec![(501, 1)]);
    assert_eq!(
        eg_loss.slot_textures.get("VictoryPlayerContainer1/SkinIcon"),
        Some(&Some("res://skins/target.svg".to_owned()))
    );
    assert_eq!(
        eg_loss.slot_textures.get("VictoryPlayerContainer1/FaceIcon"),
        Some(&None)
    );
    assert_eq!(
        eg_loss.slot_textures.get("VictoryPlayerContainer1/HatIcon"),
        Some(&None)
    );

    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarGameStateManager>()
        .borrow_mut()
        .winner = Some(GraphwarGameResult::Team1);
    let mut eg_win = RecordingEndGameHarness::from_backend(&backend).unwrap();
    let r_win = ctrl.update_end_game_pop_up(&mut eg_win).unwrap();
    assert_eq!(r_win.team_text, "Team 1 Victory!");
    assert_eq!(r_win.self_text, "YOU WON");
    assert!(!r_win.used_position_fallback);
    assert_eq!(r_win.victory_icons_added, vec![(10, 1)]);
    assert_eq!(
        eg_win.slot_textures.get("VictoryPlayerContainer1/SkinIcon"),
        Some(&Some("res://skins/yellow.svg".to_owned()))
    );
    assert_eq!(
        eg_win.slot_textures.get("VictoryPlayerContainer1/FaceIcon"),
        Some(&Some("res://faces/regular_eyes.svg".to_owned()))
    );
    assert_eq!(
        eg_win.slot_textures.get("VictoryPlayerContainer1/HatIcon"),
        Some(&Some("res://hats/soldier_helmet.svg".to_owned()))
    );
}

#[test]
fn end_game_popup_preserves_non_ascending_host_candidate_order_without_sorting() {
    let ctrl = PlayScreenState::default();

    // 1. Fixed non-ascending winning-player sequence: controller must preserve caller's exact
    //    input order while skipping non-winning-team and unteamed players.
    let mut host = RecordingEndGameHarness {
        loader: GraphwarTextureLoader::paths(),
        nodes: Vec::new(),
        textures: Vec::new(),
        labels: BTreeMap::new(),
        slot_visible: BTreeMap::new(),
        slot_textures: BTreeMap::new(),
        cleared_count: 0,
        overview: TeamOverview {
            has_local_team1: true,
            ..TeamOverview::default()
        },
        winner: Some(GraphwarGameResult::Team1),
        players: vec![84, 99, 73, 76, 70, 78],
        positions: Vec::new(),
        teams: HashMap::from([
            (84, GraphwarTeam::Team1.as_byte()),
            (73, GraphwarTeam::Team2.as_byte()),
            (76, GraphwarTeam::Team1.as_byte()),
            (70, GraphwarTeam::Team1.as_byte()),
            (78, GraphwarTeam::Team1.as_byte()),
        ]),
        graphics: HashMap::from([
            (84, (Some("green".into()), None, None)),
            (73, (Some("purple".into()), None, None)),
            (76, (Some("yellow".into()), None, None)),
            (70, (Some("blue".into()), None, None)),
            (78, (Some("red".into()), None, None)),
        ]),
    };

    let r_multi = ctrl.update_end_game_pop_up(&mut host).unwrap();
    assert_eq!(r_multi.team_text, "Team 1 Victory!");
    assert_eq!(r_multi.self_text, "YOU WON");
    assert!(!r_multi.used_position_fallback);
    assert_eq!(
        r_multi.victory_icons_added,
        vec![(84, 1), (76, 2), (70, 3), (78, 4)]
    );
    let expected_skins = [
        (1, "res://skins/green.svg"),
        (2, "res://skins/yellow.svg"),
        (3, "res://skins/blue.svg"),
        (4, "res://skins/red.svg"),
    ];
    for (slot, skin_path) in expected_skins {
        assert_eq!(
            host.slot_visible
                .get(&format!("VictoryPlayerContainer{slot}")),
            Some(&true)
        );
        assert_eq!(
            host.slot_textures
                .get(&format!("VictoryPlayerContainer{slot}/SkinIcon"))
                .and_then(|v| v.as_deref()),
            Some(skin_path)
        );
    }
    for slot in 5..=10 {
        assert_eq!(
            host.slot_visible
                .get(&format!("VictoryPlayerContainer{slot}")),
            Some(&false)
        );
        assert_eq!(
            host.slot_textures
                .get(&format!("VictoryPlayerContainer{slot}/SkinIcon")),
            Some(&None)
        );
    }

    // 2. Fixed non-ascending position fallback with a lower-ID non-winning-team entity (12) and
    //    unteamed entity (15) ahead of multiple Team 2 entities (87, 74, 80): must skip 12 & 15,
    //    select FIRST winning-team entity 87 (NOT min ID 74), populate ONLY slot 1, and wipe
    //    stale textures from slots 2..=4.
    host.winner = Some(GraphwarGameResult::Team2);
    host.players = vec![70];
    host.positions = vec![12, 15, 87, 74, 80];
    host.teams = HashMap::from([
        (70, GraphwarTeam::Team1.as_byte()),
        (12, GraphwarTeam::Team1.as_byte()),
        (87, GraphwarTeam::Team2.as_byte()),
        (74, GraphwarTeam::Team2.as_byte()),
        (80, GraphwarTeam::Team2.as_byte()),
    ]);
    host.graphics = HashMap::from([
        (12, (Some("blue".into()), None, None)),
        (87, (Some("red".into()), None, None)),
        (
            74,
            (
                Some("yellow".into()),
                Some("regular_eyes".into()),
                Some("soldier_helmet".into()),
            ),
        ),
        (80, (Some("green".into()), None, None)),
    ]);
    let r_fb = ctrl.update_end_game_pop_up(&mut host).unwrap();
    assert_eq!(r_fb.team_text, "Team 2 Victory!");
    assert_eq!(r_fb.self_text, "YOU lOST");
    assert!(r_fb.used_position_fallback);
    assert_eq!(r_fb.victory_icons_added, vec![(87, 1)]);
    assert_eq!(host.slot_visible.get("VictoryPlayerContainer1"), Some(&true));
    assert_eq!(
        host.slot_textures
            .get("VictoryPlayerContainer1/SkinIcon")
            .and_then(|v| v.as_deref()),
        Some("res://skins/red.svg")
    );
    assert_eq!(
        host.slot_textures.get("VictoryPlayerContainer1/FaceIcon"),
        Some(&None)
    );
    assert_eq!(
        host.slot_textures.get("VictoryPlayerContainer1/HatIcon"),
        Some(&None)
    );
    for slot in 2..=10 {
        assert_eq!(
            host.slot_visible
                .get(&format!("VictoryPlayerContainer{slot}")),
            Some(&false)
        );
        assert_eq!(
            host.slot_textures
                .get(&format!("VictoryPlayerContainer{slot}/SkinIcon")),
            Some(&None)
        );
    }

    // 3. First eligible fallback entity (87) has NO graphics while later winning-team entities
    //    (74, 80) and lower-ID non-winner (12) do: controller must still pick 87, keep slot 1
    //    visible with (None, None, None), clear previous slot 1 skin, and NOT skip to 74.
    host.graphics.remove(&87);
    let r_missing = ctrl.update_end_game_pop_up(&mut host).unwrap();
    assert_eq!(r_missing.team_text, "Team 2 Victory!");
    assert!(r_missing.used_position_fallback);
    assert_eq!(r_missing.victory_icons_added, vec![(87, 1)]);
    assert_eq!(host.slot_visible.get("VictoryPlayerContainer1"), Some(&true));
    assert_eq!(
        host.slot_textures.get("VictoryPlayerContainer1/SkinIcon"),
        Some(&None)
    );
    assert_eq!(
        host.slot_textures.get("VictoryPlayerContainer1/FaceIcon"),
        Some(&None)
    );
    assert_eq!(
        host.slot_textures.get("VictoryPlayerContainer1/HatIcon"),
        Some(&None)
    );
    for slot in 2..=10 {
        assert_eq!(
            host.slot_visible
                .get(&format!("VictoryPlayerContainer{slot}")),
            Some(&false)
        );
    }
}

#[test]
fn end_game_popup_manager_multi_winner_and_fallback_follow_live_table_order() {
    let ctrl = PlayScreenState::default();

    // 1. Multi-winner Team 1 (4 winners: 70 blue, 78 red, 76 yellow, 84 green) with conflicting
    //    soldier cosmetics on soldiers 71/79/77/85 -> exact live GraphwarPlayerManager order and
    //    own-ID-only graphics lookup.
    let mut backend = GraphwarBackend::default();
    start_fresh_backend_client(&mut backend);
    let winner_skins: HashMap<u32, &str> =
        HashMap::from([(70, "blue"), (78, "red"), (76, "yellow"), (84, "green")]);
    {
        let client = backend.client.as_ref().unwrap();
        let lp = client.get_module::<GraphwarLocalPlayerManager>();
        lp.borrow_mut().connection_id = Some(11);
        lp.borrow_mut().player_ids = vec![70];

        let pm = client.get_module::<GraphwarPlayerManager>();
        let sm = client.get_module::<GraphwarSoldierManager>();
        let tm = client.get_module::<GraphwarTeamManager>();
        let gm = client.get_module::<GraphwarGraphicsManager>();

        for (&pid, &skin) in &winner_skins {
            let sid = pid + 1;
            pm.borrow_mut().add_player(pid, if pid == 70 { 11 } else { pid + 20 });
            sm.borrow_mut().set_silent(sid, pid);
            tm.borrow_mut().add_to_team(pid, GraphwarTeam::Team1);
            tm.borrow_mut().add_to_team(sid, GraphwarTeam::Team1);
            gm.borrow_mut().set_skin_graphics(pid, skin.into());
            // Give each soldier a conflicting skin/face/hat to confirm no cross-borrowing.
            gm.borrow_mut().set_skin_graphics(sid, "purple".into());
            gm.borrow_mut().set_face_graphics(sid, "regular_eyes".into());
            gm.borrow_mut().set_hat_graphics(sid, "soldier_helmet".into());
        }
        pm.borrow_mut().add_player(73, 12);
        tm.borrow_mut().add_to_team(73, GraphwarTeam::Team2);
        gm.borrow_mut().set_skin_graphics(73, "pink".into());

        let gs = client.get_module::<GraphwarGameStateManager>();
        gs.borrow_mut().state = GraphwarGameState::EndingGame;
        gs.borrow_mut().winner = Some(GraphwarGameResult::Team1);
    }

    // Read the SAME live GraphwarPlayerManager instance's iteration order right before extraction.
    let (raw_players, expected_t1_winners): (Vec<u32>, Vec<u32>) = {
        let client = backend.client.as_ref().unwrap();
        let pm = client.get_module::<GraphwarPlayerManager>();
        let tm = client.get_module::<GraphwarTeamManager>();
        let t_guard = tm.borrow();
        let raw: Vec<u32> = pm.borrow().get_all_players().copied().collect();
        let winners: Vec<u32> = raw
            .iter()
            .copied()
            .filter(|&id| t_guard.get_team(id) == Some(GraphwarTeam::Team1))
            .collect();
        (raw, winners)
    };
    assert_eq!(expected_t1_winners.len(), 4);
    let extracted_multi = extract_backend_endgame_data(&backend).expect("active client");
    assert_eq!(
        extracted_multi.players, raw_players,
        "extract_backend_endgame_data must preserve GraphwarPlayerManager iteration order"
    );

    let mut eg_multi = RecordingEndGameHarness::from_backend(&backend).unwrap();
    let r_multi = ctrl.update_end_game_pop_up(&mut eg_multi).unwrap();
    let expected_slots: Vec<(u32, u32)> = expected_t1_winners
        .iter()
        .enumerate()
        .map(|(idx, &id)| (id, (idx + 1) as u32))
        .collect();
    assert_eq!(r_multi.team_text, "Team 1 Victory!");
    assert_eq!(r_multi.self_text, "YOU WON");
    assert!(!r_multi.used_position_fallback);
    assert_eq!(r_multi.victory_icons_added, expected_slots);
    for (pid, slot) in &expected_slots {
        let exp_skin = format!("res://skins/{}.svg", winner_skins[pid]);
        assert_eq!(
            eg_multi
                .slot_visible
                .get(&format!("VictoryPlayerContainer{slot}")),
            Some(&true)
        );
        assert_eq!(
            eg_multi
                .slot_textures
                .get(&format!("VictoryPlayerContainer{slot}/SkinIcon"))
                .and_then(|v| v.as_deref()),
            Some(exp_skin.as_str())
        );
        assert_eq!(
            eg_multi
                .slot_textures
                .get(&format!("VictoryPlayerContainer{slot}/FaceIcon")),
            Some(&None)
        );
        assert_eq!(
            eg_multi
                .slot_textures
                .get(&format!("VictoryPlayerContainer{slot}/HatIcon")),
            Some(&None)
        );
    }
    for slot in 5..=10 {
        assert_eq!(
            eg_multi
                .slot_visible
                .get(&format!("VictoryPlayerContainer{slot}")),
            Some(&false)
        );
    }

    // 2. Multi-target Team 2 position fallback with lower-ID Team 1 entity (10) plus three Team 2
    //    positioned entities (74 yellow, 80 green, 87 red) and ZERO Team 2 players.
    start_fresh_backend_client(&mut backend);
    let target_skins: HashMap<u32, &str> =
        HashMap::from([(74, "yellow"), (80, "green"), (87, "red")]);
    {
        let client = backend.client.as_ref().unwrap();
        let lp = client.get_module::<GraphwarLocalPlayerManager>();
        lp.borrow_mut().connection_id = Some(11);
        lp.borrow_mut().player_ids = vec![70];

        client
            .get_module::<GraphwarPlayerManager>()
            .borrow_mut()
            .add_player(70, 11);

        let pos = client.get_module::<GraphwarPlanePosManager>();
        let tm = client.get_module::<GraphwarTeamManager>();
        let gm = client.get_module::<GraphwarGraphicsManager>();

        // Lower-ID non-winning-team entity must be skipped even when present in PlanePosManager.
        pos.borrow_mut()
            .set_position(10, PosDef::from([-4.0, 0.0, 0.4]));
        tm.borrow_mut().add_to_team(70, GraphwarTeam::Team1);
        tm.borrow_mut().add_to_team(10, GraphwarTeam::Team1);
        gm.borrow_mut().set_skin_graphics(10, "blue".into());

        for (&tid, &skin) in &target_skins {
            pos.borrow_mut()
                .set_position(tid, PosDef::from([6.0, f64::from(tid % 10), 0.4]));
            tm.borrow_mut().add_to_team(tid, GraphwarTeam::Team2);
            gm.borrow_mut().set_skin_graphics(tid, skin.into());
        }

        let gs = client.get_module::<GraphwarGameStateManager>();
        gs.borrow_mut().state = GraphwarGameState::EndingGame;
        gs.borrow_mut().winner = Some(GraphwarGameResult::Team2);
    }

    let (raw_positions, expected_first_target): (Vec<u32>, u32) = {
        let client = backend.client.as_ref().unwrap();
        let pos = client.get_module::<GraphwarPlanePosManager>();
        let tm = client.get_module::<GraphwarTeamManager>();
        let t_guard = tm.borrow();
        let raw = pos.borrow().get_all_positions();
        let first = raw
            .iter()
            .copied()
            .find(|&id| t_guard.get_team(id) == Some(GraphwarTeam::Team2))
            .expect("Team 2 target entity");
        (raw, first)
    };
    assert!(target_skins.contains_key(&expected_first_target));
    let extracted_fb = extract_backend_endgame_data(&backend).expect("active client");
    assert_eq!(
        extracted_fb.positions, raw_positions,
        "extract_backend_endgame_data must preserve GraphwarPlanePosManager iteration order"
    );

    let mut eg_fb = RecordingEndGameHarness::from_backend(&backend).unwrap();
    let r_fb = ctrl.update_end_game_pop_up(&mut eg_fb).unwrap();
    assert_eq!(r_fb.team_text, "Team 2 Victory!");
    assert_eq!(r_fb.self_text, "YOU lOST");
    assert!(r_fb.used_position_fallback);
    assert_eq!(r_fb.victory_icons_added, vec![(expected_first_target, 1)]);
    assert_eq!(eg_fb.slot_visible.get("VictoryPlayerContainer1"), Some(&true));
    assert_eq!(
        eg_fb
            .slot_textures
            .get("VictoryPlayerContainer1/SkinIcon")
            .and_then(|v| v.as_deref()),
        Some(format!("res://skins/{}.svg", target_skins[&expected_first_target]).as_str())
    );
    assert_eq!(
        eg_fb.slot_textures.get("VictoryPlayerContainer1/FaceIcon"),
        Some(&None)
    );
    assert_eq!(
        eg_fb.slot_textures.get("VictoryPlayerContainer1/HatIcon"),
        Some(&None)
    );
    for slot in 2..=10 {
        assert_eq!(
            eg_fb
                .slot_visible
                .get(&format!("VictoryPlayerContainer{slot}")),
            Some(&false)
        );
    }

    // 3. First eligible fallback entity in live GraphwarPlanePosManager lacks graphics while all
    //    other positioned entities have full graphics: must keep slot 1 visible with (None, None,
    //    None), clear stale skin from prior popup, and NOT skip to the second Team 2 entity.
    start_fresh_backend_client(&mut backend);
    {
        let client = backend.client.as_ref().unwrap();
        client
            .get_module::<GraphwarPlayerManager>()
            .borrow_mut()
            .add_player(70, 11);
        let pos = client.get_module::<GraphwarPlanePosManager>();
        let tm = client.get_module::<GraphwarTeamManager>();
        pos.borrow_mut()
            .set_position(10, PosDef::from([-4.0, 0.0, 0.4]));
        tm.borrow_mut().add_to_team(70, GraphwarTeam::Team1);
        tm.borrow_mut().add_to_team(10, GraphwarTeam::Team1);
        for tid in [74u32, 80, 87] {
            pos.borrow_mut()
                .set_position(tid, PosDef::from([6.0, f64::from(tid % 10), 0.4]));
            tm.borrow_mut().add_to_team(tid, GraphwarTeam::Team2);
        }
        let gs = client.get_module::<GraphwarGameStateManager>();
        gs.borrow_mut().state = GraphwarGameState::EndingGame;
        gs.borrow_mut().winner = Some(GraphwarGameResult::Team2);
    }

    let first_missing_target: u32 = {
        let client = backend.client.as_ref().unwrap();
        let pos = client.get_module::<GraphwarPlanePosManager>();
        let tm = client.get_module::<GraphwarTeamManager>();
        let t_guard = tm.borrow();
        let out = pos
            .borrow()
            .get_all_positions()
            .into_iter()
            .find(|&id| t_guard.get_team(id) == Some(GraphwarTeam::Team2))
            .expect("Team 2 target entity");
        out
    };
    {
        let client = backend.client.as_ref().unwrap();
        let gm = client.get_module::<GraphwarGraphicsManager>();
        gm.borrow_mut().set_skin_graphics(10, "blue".into());
        gm.borrow_mut().set_face_graphics(10, "regular_eyes".into());
        gm.borrow_mut().set_hat_graphics(10, "soldier_helmet".into());
        for (&tid, &skin) in &target_skins {
            if tid == first_missing_target {
                continue;
            }
            gm.borrow_mut().set_skin_graphics(tid, skin.into());
            gm.borrow_mut().set_face_graphics(tid, "regular_eyes".into());
            gm.borrow_mut().set_hat_graphics(tid, "soldier_helmet".into());
        }
    }

    // Reuse `eg_fb` to verify stale slot 1 skin is cleared when the first eligible target has none.
    eg_fb.reload_from_backend(&backend);
    let r_fb_missing = ctrl.update_end_game_pop_up(&mut eg_fb).unwrap();
    assert_eq!(r_fb_missing.team_text, "Team 2 Victory!");
    assert!(r_fb_missing.used_position_fallback);
    assert_eq!(
        r_fb_missing.victory_icons_added,
        vec![(first_missing_target, 1)]
    );
    assert_eq!(eg_fb.slot_visible.get("VictoryPlayerContainer1"), Some(&true));
    assert_eq!(
        eg_fb.slot_textures.get("VictoryPlayerContainer1/SkinIcon"),
        Some(&None)
    );
    assert_eq!(
        eg_fb.slot_textures.get("VictoryPlayerContainer1/FaceIcon"),
        Some(&None)
    );
    assert_eq!(
        eg_fb.slot_textures.get("VictoryPlayerContainer1/HatIcon"),
        Some(&None)
    );
    for slot in 2..=10 {
        assert_eq!(
            eg_fb
                .slot_visible
                .get(&format!("VictoryPlayerContainer{slot}")),
            Some(&false)
        );
    }
}

#[test]
fn clear_restart_and_drop_lifecycle_leaves_zero_stale_state_or_borrow_panics() {
    let mut backend = GraphwarBackend::default();
    let mut buttons = RecordingButtonSink::default();
    let mut ctrl_opt = Some(PlayScreenState::new(&mut backend, &mut buttons));
    let mut harness = SnapshotProcessHarness::default();

    // User toggles both preferences before Match 1.
    {
        let ctrl = ctrl_opt.as_ref().unwrap();
        assert!(!ctrl.borrow_mut().toggle_names(&mut buttons)); // show_names = false
        assert!(ctrl.borrow_mut().toggle_view_functions(&mut buttons)); // view_functions = true
    }

    // --- Match 1 ---
    start_fresh_backend_client(&mut backend);
    {
        let client = backend.client.as_ref().unwrap();
        client
            .get_module::<GraphwarGameStateManager>()
            .borrow_mut()
            .state = GraphwarGameState::WaitingForFunctions;
        client
            .get_module::<GraphwarSoldierManager>()
            .borrow_mut()
            .set_silent(11, 1);
        client
            .get_module::<GraphwarNameManager>()
            .borrow_mut()
            .set_name(1, "MatchOnePlayer".into());
        let lp = client.get_module::<GraphwarLocalPlayerManager>();
        lp.borrow_mut().connection_id = Some(1);
        lp.borrow_mut().player_ids = vec![1];
        client
            .get_module::<GraphwarPlayerManager>()
            .borrow_mut()
            .add_player(1, 1);
        client
            .get_module::<GraphwarTeamManager>()
            .borrow_mut()
            .add_to_team(1, GraphwarTeam::Team1);
        client
            .get_module::<GraphwarGraphicsManager>()
            .borrow_mut()
            .set_skin_graphics(1, "red".into());
    }
    inject_and_pump(
        &mut backend,
        GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 11,
            function: "cos(x)".into(),
            corrected_function: Some("cos(x)".into()),
        }),
    );

    // Append debug text (verifies exact style stack: white, size 20, outline 4 black, 3 pops).
    let mut rt_sink = RecordingRichTextSink::default();
    ctrl_opt
        .as_ref()
        .unwrap()
        .borrow()
        .append_debug_text(&mut rt_sink, "Saved clip".into());
    assert_eq!(rt_sink.colors, vec![DEBUG_TEXT_COLOR]);
    assert_eq!(rt_sink.font_sizes, vec![20]);
    assert_eq!(rt_sink.outline_sizes, vec![OUTLINE_SIZE]);
    assert_eq!(rt_sink.outline_colors, vec![DEBUG_OUTLINE_COLOR]);
    assert_eq!(rt_sink.texts, vec!["Saved clip", "\n"]);
    assert_eq!(rt_sink.pops, DEBUG_TEXT_POPS);

    let r_m1 = harness.sync_from_backend(&mut ctrl_opt.as_ref().unwrap().borrow_mut(), &backend);
    assert_eq!(r_m1.history_entries_appended, 1);
    assert!(harness.rendered_text.contains("MatchOnePlayer"));

    // Match 1 ends with Draw -> VictoryPlayerContainer1/SkinIcon becomes empty_set.svg.
    {
        let gs = backend
            .client
            .as_ref()
            .unwrap()
            .get_module::<GraphwarGameStateManager>();
        gs.borrow_mut().state = GraphwarGameState::EndingGame;
        gs.borrow_mut().winner = Some(GraphwarGameResult::Draw);
    }
    let mut eg = RecordingEndGameHarness::from_backend(&backend).unwrap();
    let r_eg1 = ctrl_opt
        .as_ref()
        .unwrap()
        .borrow()
        .update_end_game_pop_up(&mut eg)
        .unwrap();
    assert!(r_eg1.tie_icon_added);
    assert_eq!(
        eg.slot_textures
            .get("VictoryPlayerContainer1/SkinIcon")
            .and_then(|v| v.as_deref()),
        Some(EMPTY_SET_ICON_PATH)
    );

    // --- Teardown & Restart ---
    backend.stop_client();
    {
        let ctrl = ctrl_opt.as_ref().unwrap();
        let mut guard = ctrl.borrow_mut();
        guard.refresh_tick = Some(999);
        guard.reset_for_match(&mut rt_sink);
        assert_eq!(guard.refresh_tick, None);
        assert!(!guard.view_functions_toggle_dirty);
        assert!(guard.function_event_dirty);
        assert_eq!(guard.last_game_state, INITIAL_LAST_GAME_STATE);
        // User toggles persist across match restart.
        assert!(!guard.show_names);
        assert!(guard.view_functions);
    }
    assert!(rt_sink.texts.is_empty());

    // Process while stopped -> no-op, does not consume reset dirty flags prematurely.
    let r_stopped =
        harness.sync_from_backend(&mut ctrl_opt.as_ref().unwrap().borrow_mut(), &backend);
    assert!(!r_stopped.ran);
    assert!(ctrl_opt.as_ref().unwrap().borrow().function_event_dirty);

    // --- Match 2 on a brand-new client (subscriptions automatically re-attached by backend) ---
    start_fresh_backend_client(&mut backend);
    {
        let client = backend.client.as_ref().unwrap();
        let gs = client.get_module::<GraphwarGameStateManager>();
        gs.borrow_mut().state = GraphwarGameState::WaitingForFunctions;
        gs.borrow_mut().turn_limit = Some(3);
        gs.borrow_mut().turn_count = 0;
        client
            .get_module::<GraphwarSoldierManager>()
            .borrow_mut()
            .set_silent(22, 2);
        client
            .get_module::<GraphwarNameManager>()
            .borrow_mut()
            .set_name(2, "MatchTwoPlayer".into());
        let lp = client.get_module::<GraphwarLocalPlayerManager>();
        lp.borrow_mut().connection_id = Some(2);
        lp.borrow_mut().player_ids = vec![2];
        client
            .get_module::<GraphwarPlayerManager>()
            .borrow_mut()
            .add_player(2, 2);
        client
            .get_module::<GraphwarTeamManager>()
            .borrow_mut()
            .add_to_team(2, GraphwarTeam::Team1);
        client
            .get_module::<GraphwarGraphicsManager>()
            .borrow_mut()
            .set_skin_graphics(2, "yellow".into());
    }

    // First frame of Match 2 clears Match 1 overlay text cleanly and shows fresh timer.
    let r_m2_start =
        harness.sync_from_backend(&mut ctrl_opt.as_ref().unwrap().borrow_mut(), &backend);
    assert!(r_m2_start.ran);
    assert!(r_m2_start.view_functions_refreshed);
    assert_eq!(harness.timer_text, "  3  ");
    assert!(
        harness.rendered_text.is_empty(),
        "Match 1 history must never leak into Match 2"
    );

    // New function event on Match 2 client reaches the re-attached subscription without borrow panics.
    inject_and_pump(
        &mut backend,
        GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 22,
            function: "x^3".into(),
            corrected_function: Some("x^3".into()),
        }),
    );
    assert!(ctrl_opt.as_ref().unwrap().borrow().function_event_dirty);
    let r_m2_fn = harness.sync_from_backend(&mut ctrl_opt.as_ref().unwrap().borrow_mut(), &backend);
    assert_eq!(r_m2_fn.history_entries_appended, 1);
    assert_eq!(harness.rendered_text, "MatchTwoPlayer: f(x) = x\u{200b}^\u{200b}3\n");

    // Match 2 ends with Team 1 win -> resets all 10 slots so Match 1's tie icon is wiped cleanly.
    backend
        .client
        .as_ref()
        .unwrap()
        .get_module::<GraphwarGameStateManager>()
        .borrow_mut()
        .winner = Some(GraphwarGameResult::Team1);
    eg.reload_from_backend(&backend);
    let r_eg2 = ctrl_opt
        .as_ref()
        .unwrap()
        .borrow()
        .update_end_game_pop_up(&mut eg)
        .unwrap();
    assert_eq!(r_eg2.team_text, "Team 1 Victory!");
    assert_eq!(r_eg2.self_text, "YOU WON");
    assert!(!r_eg2.tie_icon_added);
    assert_eq!(
        eg.slot_textures
            .get("VictoryPlayerContainer1/SkinIcon")
            .and_then(|v| v.as_deref()),
        Some("res://skins/yellow.svg")
    );

    // --- Drop teardown safety ---
    let ctrl_rc = ctrl_opt.take().unwrap();
    let weak = Rc::downgrade(&ctrl_rc);
    assert!(ctrl_rc.try_borrow_mut().is_ok());
    drop(ctrl_rc);
    assert!(
        weak.upgrade().is_none(),
        "dropping owning Rc must release controller without reference cycles"
    );

    // Dispatching function events and replacing the client after Drop must be a silent no-op.
    inject_and_pump(
        &mut backend,
        GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 22,
            function: "0".into(),
            corrected_function: Some("0".into()),
        }),
    );
    inject_and_pump(
        &mut backend,
        GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: 22 }),
    );
    start_fresh_backend_client(&mut backend);
    inject_and_pump(
        &mut backend,
        GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: 99 }),
    );
}

// Compare snapshots only in the offline harness.
/// Extracted end-game popup state read from an active [`gw2_rebuild::graphwar_backend::GraphwarBackend`].
#[derive(Debug, Clone, PartialEq, Eq)]
struct BackendEndGameData {
    overview: TeamOverview,
    winner: Option<GraphwarGameResult>,
    players: Vec<u32>,
    positions: Vec<u32>,
    teams: std::collections::HashMap<u32, u8>,
    graphics: std::collections::HashMap<u32, (Option<String>, Option<String>, Option<String>)>,
}

/// Extracts end-game banner inputs, player/position rosters, team assignments, and cosmetic names from `backend.client`.
fn extract_backend_endgame_data(
    backend: &gw2_rebuild::graphwar_backend::GraphwarBackend,
) -> Option<BackendEndGameData> {
    use gw2_rebuild::graphwar_draw_util::GraphwarDrawUtil;
    use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
    use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
    use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
    use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
    use gw2_rebuild::graphwar_team_manager::GraphwarTeamManager;
    use std::collections::HashMap;

    let client = backend.client.as_ref()?;
    let overview = GraphwarDrawUtil::get_team_overview(Some(client));

    let (state_mod, player_mod, pos_mod, team_mod, graphics_mod) = {
        let modules = client.modules.borrow();
        (
            modules.get_module::<GraphwarGameStateManager>(),
            modules.get_module::<GraphwarPlayerManager>(),
            modules.get_module::<GraphwarPlanePosManager>(),
            modules.get_module::<GraphwarTeamManager>(),
            modules.get_module::<GraphwarGraphicsManager>(),
        )
    };

    let winner = state_mod.and_then(|m| m.borrow().winner);
    let players: Vec<u32> = player_mod
        .map(|m| m.borrow().get_all_players().copied().collect())
        .unwrap_or_default();

    let positions: Vec<u32> = pos_mod
        .map(|m| m.borrow().get_all_positions())
        .unwrap_or_default();

    let mut teams = HashMap::new();
    if let Some(tm) = team_mod.as_ref() {
        let t_guard = tm.borrow();
        for &id in players.iter().chain(positions.iter()) {
            if let Some(team) = t_guard.get_team(id) {
                teams.insert(id, team.as_byte());
            }
        }
    }

    // Look up cosmetics strictly by each player/position's own entity ID; never borrow soldier
    // cosmetics onto an owner missing graphics events.
    let mut graphics = HashMap::new();
    if let Some(gm) = graphics_mod.as_ref() {
        let g_guard = gm.borrow();
        for &id in players.iter().chain(positions.iter()) {
            let entry = (
                g_guard.get_skin_graphics(id).cloned(),
                g_guard.get_face_graphics(id).cloned(),
                g_guard.get_hat_graphics(id).cloned(),
            );
            if entry.0.is_some() || entry.1.is_some() || entry.2.is_some() {
                graphics.insert(id, entry);
            }
        }
    }

    Some(BackendEndGameData {
        overview,
        winner,
        players,
        positions,
        teams,
        graphics,
    })
}

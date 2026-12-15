//! Wave 3 Batch 3B cutover truth tests.
//!
//! Covers:
//! - EndGameTieAdapter SkinIcon lookup scoping under VictoryPlayerContainer1 (#34 fix)
//! - EndGamePopUp banner, 10-slot reset, team overview, target fallback, and tie icon
//! - PlayScreenControl 4-section process loop (TimerLabel, 2-state ViewFunctionsLabel,
//!   PlayPauseButton, YButton) and 5-node replay layout
//! - GraphwarAudioControl 5 static-volume slots, dual-flag mute, queue clear, and process pump
//! - Cutover retirement check confirming scaffold and GDScript imitations are removed

use gw2_rebuild::graphwar_game_state_manager::GraphwarGameResult;
use std::collections::BTreeMap;
use std::path::Path;

use gw2_rebuild::function_history_recorder::FunctionData;
use gw2_rebuild::graphwar_audio_control::{
    AudioControlHost, EFFECT_VOLUME_DB, GAME_STATE_CLEAR, GraphwarAudioControl,
    HUM_BUFFER_LENGTH, HUM_FRAMES_PER_BUFFER, HUM_MIX_RATE, HUMM_RUNNING_NANOS,
    SOLDIER_VOLUME_DB, SoundSlot, UNPOP_VOLUME_DB, humm_phase_step, synthesize_humm_frames_f32,
};
use gw2_rebuild::graphwar_play_screen_control::{
    ButtonIconSink, ButtonSlot, DIFF_EQ_FUNCTION_MODE, EndGamePlayer, EndGamePopUpHost,
    GraphwarPlayScreenControl, IconTable, PAUSED_TICK_SENTINEL, PLAY_WIDGET_NODES,
    PlayPauseIcon, PlayScreenProcessHost, REPLAY_WIDGET_NODES, TIMER_BLANK_TEXT, TeamOverview,
    VICTORY_SLOT_COUNT, VICTORY_TEXTS, VictoryTextureKind, WAITING_FOR_FUNCTIONS_STATE,
    WidgetSink, ZERO_WIDTH_SPACE, compute_team_overview, end_game_banner_texts,
    format_timer_label, play_pause_is_paused, y_button_disabled_for_function_mode,
};

// ---------------------------------------------------------------------------
// 1. Mock EndGamePopUpHost with a decoy root SkinIcon (verifies #34 fix)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
enum MockNode {
    TeamLabel,
    SelfLabel,
    DecoyRootSkinIcon,
    SlotContainer(u32),
    SlotIcon(u32, &'static str),
}

#[derive(Default)]
struct MockEndGameHost {
    overview: TeamOverview,
    winner: Option<GraphwarGameResult>,
    players: Vec<u32>,
    positions: Vec<u32>,
    teams: BTreeMap<u32, u8>,
    cached_textures: BTreeMap<(u8, u32), u32>,
    empty_set_tex: Option<u32>,

    label_texts: BTreeMap<MockNode, String>,
    visible: BTreeMap<MockNode, bool>,
    textures_set: BTreeMap<MockNode, Option<u32>>,
    root_lookups: Vec<String>,
    child_lookups: Vec<(MockNode, String)>,
}

impl MockEndGameHost {
    fn new(winner: GraphwarGameResult, overview: TeamOverview) -> Self {
        Self {
            overview,
            winner: Some(winner),
            empty_set_tex: Some(999),
            ..Default::default()
        }
    }

    fn kind_key(kind: VictoryTextureKind) -> u8 {
        match kind {
            VictoryTextureKind::Skin => 0,
            VictoryTextureKind::Face => 1,
            VictoryTextureKind::Hat => 2,
        }
    }

    fn add_entity_textures(&mut self, entity_id: u32, skin: u32, face: u32, hat: u32) {
        self.cached_textures.insert((0, entity_id), skin);
        self.cached_textures.insert((1, entity_id), face);
        self.cached_textures.insert((2, entity_id), hat);
    }
}

impl EndGamePopUpHost for MockEndGameHost {
    type Node = MockNode;
    type Texture = u32;

    fn get_node_by_name_rec(&mut self, name: &str) -> Option<Self::Node> {
        self.root_lookups.push(name.to_string());
        match name {
            "TeamVictoryLabel" => Some(MockNode::TeamLabel),
            "SelfVictoryLabel" => Some(MockNode::SelfLabel),
            // Decoy SkinIcon sitting earlier in root DFS than VictoryPlayerContainer1!
            "SkinIcon" => Some(MockNode::DecoyRootSkinIcon),
            other => {
                let slot = other.strip_prefix("VictoryPlayerContainer")?.parse::<u32>().ok()?;
                if (1..=VICTORY_SLOT_COUNT).contains(&slot) {
                    Some(MockNode::SlotContainer(slot))
                } else {
                    None
                }
            }
        }
    }

    fn get_child_icon(&mut self, container: Self::Node, name: &str) -> Option<Self::Node> {
        self.child_lookups.push((container, name.to_string()));
        let MockNode::SlotContainer(slot) = container else {
            return None;
        };
        match name {
            "SkinIcon" => Some(MockNode::SlotIcon(slot, "SkinIcon")),
            "FaceIcon" => Some(MockNode::SlotIcon(slot, "FaceIcon")),
            "HatIcon" => Some(MockNode::SlotIcon(slot, "HatIcon")),
            _ => None,
        }
    }

    fn set_label_text(&mut self, label: Self::Node, text: &str) {
        self.label_texts.insert(label, text.to_string());
    }

    fn set_visible(&mut self, node: Self::Node, visible: bool) {
        self.visible.insert(node, visible);
    }

    fn clear_texture(&mut self, node: Self::Node) {
        self.textures_set.insert(node, None);
    }

    fn call_set_texture(&mut self, node: Self::Node, texture: Self::Texture) {
        self.textures_set.insert(node, Some(texture));
    }

    fn has_cached_texture(&self, kind: VictoryTextureKind, entity_id: u32) -> bool {
        self.cached_textures
            .contains_key(&(Self::kind_key(kind), entity_id))
    }

    fn get_texture(&mut self, kind: VictoryTextureKind, entity_id: u32) -> Option<Self::Texture> {
        self.cached_textures
            .get(&(Self::kind_key(kind), entity_id))
            .copied()
    }

    fn empty_set_texture(&mut self) -> Option<Self::Texture> {
        self.empty_set_tex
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
fn endgame_tie_adapter_scopes_skin_icon_under_victory_container_1() {
    let ctrl = GraphwarPlayScreenControl::default();

    // Case A: Tie triggered inside PlayerManager loop (players non-empty)
    let mut host = MockEndGameHost::new(
        GraphwarGameResult::Draw,
        TeamOverview {
            has_local_team1: true,
            has_local_team2: false,
            ..Default::default()
        },
    );
    host.players = vec![10, 20];
    host.teams.insert(10, 0);
    host.teams.insert(20, 1);

    let res = ctrl.update_end_game_pop_up(&mut host).unwrap();
    assert_eq!(res.team_text, "Tie!");
    assert_eq!(res.self_text, "YOU DID NOT WIN");
    assert_eq!(res.slots_reset, 10);
    assert!(res.tie_icon_added);
    assert!(!res.used_position_fallback);

    assert_eq!(
        host.visible.get(&MockNode::SlotContainer(1)),
        Some(&true),
        "VictoryPlayerContainer1 must be visible on tie"
    );
    assert_eq!(
        host.textures_set
            .get(&MockNode::SlotIcon(1, "SkinIcon")),
        Some(&Some(999)),
        "VictoryPlayerContainer1/SkinIcon must receive empty_set.svg"
    );
    assert_eq!(
        host.textures_set.get(&MockNode::DecoyRootSkinIcon),
        None,
        "Root DFS decoy SkinIcon must never be touched by EndGameTieAdapter"
    );
    assert!(
        !host.root_lookups.iter().any(|n| n == "SkinIcon"),
        "EndGameTieAdapter must resolve SkinIcon via get_child_icon, not root get_node_by_name_rec"
    );

    // Case B: Tie triggered via PlanePosManager fallback loop (players empty)
    let mut fallback_host = MockEndGameHost::new(GraphwarGameResult::Draw, TeamOverview::default());
    fallback_host.positions = vec![77];
    fallback_host.teams.insert(77, 1);

    let res_fb = ctrl.update_end_game_pop_up(&mut fallback_host).unwrap();
    assert!(res_fb.tie_icon_added);
    assert!(res_fb.used_position_fallback);
    assert_eq!(
        fallback_host
            .textures_set
            .get(&MockNode::SlotIcon(1, "SkinIcon")),
        Some(&Some(999))
    );
    assert_eq!(
        fallback_host.textures_set.get(&MockNode::DecoyRootSkinIcon),
        None,
        "Fallback tie path must also scope SkinIcon under VictoryPlayerContainer1"
    );
}

#[test]
fn endgame_popup_banners_slots_and_target_fallback_match_original() {
    let ctrl = GraphwarPlayScreenControl::default();

    // Bots on the local connection must NOT be counted as local human team members.
    let players = [
        EndGamePlayer {
            player_id: 1,
            connection_id: 7,
            team: Some(0),
            is_bot: false,
        },
        EndGamePlayer {
            player_id: 2,
            connection_id: 7,
            team: Some(1),
            is_bot: true,
        },
    ];
    let ov_human_t1 = compute_team_overview(&players, Some(7), &[1]);
    assert!(ov_human_t1.has_local_team1);
    assert!(!ov_human_t1.has_local_team2);
    assert_eq!(
        end_game_banner_texts(GraphwarGameResult::Team1, ov_human_t1),
        ("Team 1 Victory!", "YOU WON")
    );
    assert_eq!(
        end_game_banner_texts(GraphwarGameResult::Team2, ov_human_t1),
        ("Team 2 Victory!", "YOU lOST")
    );
    assert_eq!(VICTORY_TEXTS[4], "YOU lOST");

    // Spectator / replay -> empty SelfVictoryLabel.
    let ov_replay = compute_team_overview(&players, None, &[]);
    assert_eq!(
        end_game_banner_texts(GraphwarGameResult::Team1, ov_replay),
        ("Team 1 Victory!", "")
    );
    assert_eq!(
        end_game_banner_texts(GraphwarGameResult::Team2, ov_replay),
        ("Team 2 Victory!", "")
    );

    // Hotseat both teams local -> empty SelfVictoryLabel.
    let ov_hotseat = TeamOverview {
        has_local_team1: true,
        has_local_team2: true,
        ..Default::default()
    };
    assert_eq!(
        end_game_banner_texts(GraphwarGameResult::Team1, ov_hotseat),
        ("Team 1 Victory!", "")
    );

    // Multi-player Team 1 win populates containers 1 and 2, keeps 3..=10 hidden.
    let mut host = MockEndGameHost::new(GraphwarGameResult::Team1, ov_human_t1);
    host.players = vec![101, 102, 201];
    host.teams.insert(101, 0);
    host.teams.insert(102, 0);
    host.teams.insert(201, 1);
    host.add_entity_textures(101, 11, 12, 13);
    host.add_entity_textures(102, 21, 22, 23);

    let res = ctrl.update_end_game_pop_up(&mut host).unwrap();
    assert_eq!(res.team_text, "Team 1 Victory!");
    assert_eq!(res.self_text, "YOU WON");
    assert_eq!(res.slots_reset, 10);
    assert_eq!(res.victory_icons_added, vec![(101, 1), (102, 2)]);
    assert!(!res.used_position_fallback);
    assert_eq!(host.visible.get(&MockNode::SlotContainer(1)), Some(&true));
    assert_eq!(host.visible.get(&MockNode::SlotContainer(2)), Some(&true));
    for slot in 3..=VICTORY_SLOT_COUNT {
        assert_eq!(host.visible.get(&MockNode::SlotContainer(slot)), Some(&false));
        assert_eq!(
            host.textures_set.get(&MockNode::SlotIcon(slot, "SkinIcon")),
            Some(&None)
        );
    }

    // Target-only campaign defeat: PlayerManager only has Team 1, winner is Team 2 ->
    // falls back to PlanePosManager and renders first Team 2 target in slot 1.
    let mut target_host = MockEndGameHost::new(GraphwarGameResult::Team2, ov_human_t1);
    target_host.players = vec![101];
    target_host.positions = vec![101, 500, 501];
    target_host.teams.insert(101, 0);
    target_host.teams.insert(500, 1);
    target_host.teams.insert(501, 1);
    target_host.add_entity_textures(500, 51, 52, 53);

    let res_t = ctrl.update_end_game_pop_up(&mut target_host).unwrap();
    assert_eq!(res_t.team_text, "Team 2 Victory!");
    assert_eq!(res_t.self_text, "YOU lOST");
    assert!(res_t.used_position_fallback);
    assert_eq!(res_t.victory_icons_added, vec![(500, 1)]);
    assert_eq!(
        target_host
            .textures_set
            .get(&MockNode::SlotIcon(1, "SkinIcon")),
        Some(&Some(51))
    );
}

// ---------------------------------------------------------------------------
// 2. PlayScreenControl widgets & 5-node replay layout
// ---------------------------------------------------------------------------

#[derive(Default)]
struct MockPlayScreenHost {
    has_client: bool,
    now_tick: u32,
    end_of_turn_tick: Option<u32>,
    turn_limit: Option<u32>,
    turn_count: u32,
    game_state: u8,
    function_mode: u8,
    current_soldiers: Vec<u32>,
    soldier_owners: BTreeMap<u32, u32>,
    fn_texts: BTreeMap<u32, String>,
    player_names: BTreeMap<u32, String>,
    player_colors: BTreeMap<u32, [u8; 3]>,
    history: Vec<FunctionData>,
    tick_override_nanos: u32,
    play_pause_icon: Option<PlayPauseIcon>,
    y_disabled: bool,

    timer_text: String,
    rich_text: String,
    clear_count: usize,
    play_pause_updates: Vec<PlayPauseIcon>,
    y_updates: Vec<bool>,
}

impl PlayScreenProcessHost for MockPlayScreenHost {
    type Label = u8;

    fn has_game_client(&self) -> bool {
        self.has_client
    }
    fn now_tick(&self) -> u32 {
        self.now_tick
    }
    fn end_of_turn_tick(&self) -> Option<u32> {
        self.end_of_turn_tick
    }
    fn turn_limit(&self) -> Option<u32> {
        self.turn_limit
    }
    fn turn_count(&self) -> u32 {
        self.turn_count
    }
    fn set_timer_text(&mut self, text: &str) {
        self.timer_text = text.to_string();
    }

    fn game_state(&self) -> u8 {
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
        self.fn_texts.get(&soldier_id).cloned()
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

    fn view_functions_label(&mut self) -> Self::Label {
        1
    }
    fn rich_text_clear(&mut self, _label: Self::Label) {
        self.clear_count += 1;
        self.rich_text.clear();
    }
    fn rich_text_push_color(&mut self, _label: Self::Label, _color: [f32; 4]) {}
    fn rich_text_get_size(&mut self, _label: Self::Label) -> (f32, f32) {
        (500.0, 300.0)
    }
    fn rich_text_push_font_size(&mut self, _label: Self::Label, _size: i32) {}
    fn rich_text_push_outline_size(&mut self, _label: Self::Label, _size: i32) {}
    fn rich_text_push_outline_color(&mut self, _label: Self::Label, _color: [f32; 4]) {}
    fn rich_text_append_text(&mut self, _label: Self::Label, text: &str) {
        self.rich_text.push_str(text);
    }
    fn rich_text_pop(&mut self, _label: Self::Label) {}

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

#[derive(Default)]
struct MockButtonSink {
    set_calls: Vec<(ButtonSlot, u8)>,
}

impl ButtonIconSink for MockButtonSink {
    type Texture = u8;

    fn icon_table_is_empty(&self, _table: IconTable) -> bool {
        false
    }
    fn icon_for_index(&mut self, _table: IconTable, index: u8) -> Option<Self::Texture> {
        Some(index)
    }
    fn set_button_icon(&mut self, button: ButtonSlot, icon: Self::Texture) {
        self.set_calls.push((button, icon));
    }
}

#[test]
fn play_screen_control_widgets_process_and_two_state_toggles() {
    // Timer formatting truth: floor mm:ss, centered width-5 turn limit, 5-space blank.
    assert_eq!(format_timer_label(1, Some(10800), None, 0), "02:59");
    assert_eq!(format_timer_label(0, None, Some(5), 1), "  4  ");
    assert_eq!(format_timer_label(0, None, Some(12), 0), " 12  ");
    assert_eq!(format_timer_label(0, None, None, 0), TIMER_BLANK_TEXT);
    assert_eq!(TIMER_BLANK_TEXT, "     ");
    assert_eq!(TIMER_BLANK_TEXT.len(), 5);

    assert!(play_pause_is_paused(PAUSED_TICK_SENTINEL));
    assert!(!play_pause_is_paused(0));
    assert!(y_button_disabled_for_function_mode(0));
    assert!(!y_button_disabled_for_function_mode(DIFF_EQ_FUNCTION_MODE));

    let mut ctrl = GraphwarPlayScreenControl::default();
    let mut btn_sink = MockButtonSink::default();

    // Initial state: show_names=true, view_functions=false.
    assert!(ctrl.show_names);
    assert!(!ctrl.view_functions);
    assert!(!ctrl.toggle_names(&mut btn_sink));
    assert!(ctrl.toggle_names(&mut btn_sink));
    assert!(ctrl.toggle_view_functions(&mut btn_sink));
    assert!(ctrl.view_functions_toggle_dirty);
    assert_eq!(
        btn_sink.set_calls,
        vec![
            (ButtonSlot::Names, 0),
            (ButtonSlot::Names, 1),
            (ButtonSlot::ViewFunction, 1),
        ]
    );

    let mut host = MockPlayScreenHost {
        has_client: true,
        now_tick: 120,
        end_of_turn_tick: None,
        turn_limit: None,
        turn_count: 0,
        game_state: WAITING_FOR_FUNCTIONS_STATE,
        function_mode: DIFF_EQ_FUNCTION_MODE,
        current_soldiers: vec![7],
        tick_override_nanos: PAUSED_TICK_SENTINEL,
        y_disabled: true,
        ..Default::default()
    };
    host.soldier_owners.insert(7, 1);
    host.fn_texts.insert(7, "y+1".to_string());
    host.player_names.insert(1, "Alice".to_string());
    host.player_names.insert(2, "First".to_string());
    host.player_names.insert(3, "Second".to_string());
    host.player_colors.insert(1, [200, 100, 50]);
    host.player_colors.insert(2, [10, 20, 30]);
    host.player_colors.insert(3, [40, 50, 60]);
    host.history = vec![
        FunctionData {
            soldier_id: 7,
            player_id: 2,
            text: "x".to_string(),
        },
        FunctionData {
            soldier_id: 8,
            player_id: 3,
            text: "x*2".to_string(),
        },
    ];

    let rep = ctrl.process(&mut host);
    assert!(rep.ran);
    assert_eq!(host.timer_text, "     ");
    assert!(rep.view_functions_refreshed);
    assert_eq!(rep.pending_entries_appended, 1);
    assert_eq!(rep.history_entries_appended, 2);
    assert_eq!(rep.play_pause_icon_updated, Some(PlayPauseIcon::Play));
    assert_eq!(rep.y_button_disabled_updated, Some(false));
    assert!(!host.y_disabled);

    // Verify reverse history ordering (Second before First), dy/dx prefix, and ZWSP wrapping.
    let expected_pending = format!("Alice: dy/dx = y{ZERO_WIDTH_SPACE}+{ZERO_WIDTH_SPACE}1\n");
    let expected_second = format!("Second: dy/dx = x{ZERO_WIDTH_SPACE}*{ZERO_WIDTH_SPACE}2\n");
    let expected_first = "First: dy/dx = x\n";
    assert_eq!(
        host.rich_text,
        format!("{expected_pending}{expected_second}{expected_first}")
    );

    // Second frame with no dirty flag and unchanged icon/mode skips redundant work.
    let rep2 = ctrl.process(&mut host);
    assert!(!rep2.view_functions_refreshed);
    assert_eq!(rep2.play_pause_icon_updated, None);
    assert_eq!(rep2.y_button_disabled_updated, None);

    // Toggling view_functions off (2-state bool) clears label on next process.
    assert!(!ctrl.toggle_view_functions(&mut btn_sink));
    host.tick_override_nanos = 0;
    host.function_mode = 0;
    let rep3 = ctrl.process(&mut host);
    assert!(rep3.view_functions_refreshed);
    assert!(host.rich_text.is_empty());
    assert_eq!(rep3.play_pause_icon_updated, Some(PlayPauseIcon::Pause));
    assert_eq!(rep3.y_button_disabled_updated, Some(true));
    assert!(host.y_disabled);
}

#[test]
fn replay_five_node_layout_complement_matches_original_order() {
    #[derive(Default)]
    struct Sink(Vec<(String, bool)>);
    impl WidgetSink for Sink {
        type Node = usize;
        fn get_node(&mut self, name: &str) -> Option<Self::Node> {
            self.0.push((name.to_string(), false));
            Some(self.0.len() - 1)
        }
        fn upcast_ref(&mut self, node: Self::Node) -> Self::Node {
            node
        }
        fn set_flag(&mut self, node: Self::Node, value: bool) {
            self.0[node].1 = value;
        }
    }

    let mut replay_sink = Sink::default();
    assert_eq!(GraphwarPlayScreenControl::enable_replay_buttons(&mut replay_sink), 5);
    assert_eq!(
        replay_sink.0,
        vec![
            (PLAY_WIDGET_NODES[0].to_string(), false),
            (PLAY_WIDGET_NODES[1].to_string(), false),
            (PLAY_WIDGET_NODES[2].to_string(), false),
            (REPLAY_WIDGET_NODES[0].to_string(), true),
            (REPLAY_WIDGET_NODES[1].to_string(), true),
        ]
    );

    let mut play_sink = Sink::default();
    assert_eq!(GraphwarPlayScreenControl::disable_replay_buttons(&mut play_sink), 5);
    assert_eq!(
        play_sink.0,
        vec![
            (PLAY_WIDGET_NODES[0].to_string(), true),
            (PLAY_WIDGET_NODES[1].to_string(), true),
            (PLAY_WIDGET_NODES[2].to_string(), true),
            (REPLAY_WIDGET_NODES[0].to_string(), false),
            (REPLAY_WIDGET_NODES[1].to_string(), false),
        ]
    );
}

// ---------------------------------------------------------------------------
// 3. GraphwarAudioControl slots, dual-flag mute, queue clear, and process pump
// ---------------------------------------------------------------------------

#[derive(Default)]
struct MockAudioHost {
    has_client: bool,
    now_tick: u32,
    tick_override_nanos: u32,
    active_ids: Vec<u32>,
    humm_ids: Vec<u32>,
    trajectories: BTreeMap<u32, (u32, Vec<(f64, f64)>)>,
    frames_available: usize,
    effect_playing: Vec<bool>,
    effects_played: Vec<usize>,
    effects_freed: Vec<usize>,
    master_mute_log: Vec<bool>,
    mute_button_log: Vec<bool>,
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
        self.active_ids.clone()
    }
    fn has_humm_player(&self, id: u32) -> bool {
        self.humm_ids.contains(&id)
    }
    fn humm_player_ids(&self) -> Vec<u32> {
        self.humm_ids.clone()
    }
    fn spawn_humm_player(&mut self, id: u32, _base_tick: f32) {
        self.humm_ids.push(id);
    }
    fn free_humm_player(&mut self, id: u32) {
        self.humm_ids.retain(|x| *x != id);
    }
    fn pump_humm_frames(&mut self, id: u32) -> usize {
        let (active, points) = &self.trajectories[&id];
        let wav = vec![0.25_f32; 64];
        let mut st = gw2_rebuild::graphwar_audio_control::HummStreamState::new(self.now_tick as f32);
        synthesize_humm_frames_f32(&wav, points, *active, &mut st, self.frames_available).len()
    }
    fn is_effect_playing(&self, index: usize, _: &SoundSlot) -> bool {
        self.effect_playing.get(index).copied().unwrap_or(false)
    }
    fn play_effect(&mut self, index: usize, _: &mut gw2_rebuild::graphwar_audio_control::EffectAudioData) {
        self.effects_played.push(index);
        if let Some(flag) = self.effect_playing.get_mut(index) {
            *flag = true;
        }
    }
    fn free_effect(&mut self, index: usize, _: &mut SoundSlot) {
        self.effects_freed.push(index);
        if index < self.effect_playing.len() {
            self.effect_playing.remove(index);
        }
    }
    fn set_master_bus_mute(&mut self, muted: bool) {
        self.master_mute_log.push(muted);
    }
    fn set_mute_button_icon(&mut self, muted: bool) {
        self.mute_button_log.push(muted);
    }
}

#[test]
fn audio_control_slots_dual_mute_clear_and_process_match_original() {
    assert_eq!(SoundSlot::Explosion.volume_db(), EFFECT_VOLUME_DB);
    assert_eq!(SoundSlot::Squash.volume_db(), EFFECT_VOLUME_DB);
    assert_eq!(SoundSlot::Spark.volume_db(), EFFECT_VOLUME_DB);
    assert_eq!(SoundSlot::Pop.volume_db(), SOLDIER_VOLUME_DB);
    assert_eq!(SoundSlot::Unpop.volume_db(), UNPOP_VOLUME_DB);
    assert_eq!(EFFECT_VOLUME_DB, -15.0);
    assert_eq!(SOLDIER_VOLUME_DB, 0.0);
    assert_eq!(UNPOP_VOLUME_DB, -5.0);
    assert_eq!(HUM_MIX_RATE, 16000.0);
    assert_eq!(HUM_BUFFER_LENGTH, 0.1);
    assert_eq!(HUM_FRAMES_PER_BUFFER, 1600);

    let mut ctrl = GraphwarAudioControl::default();
    let mut host = MockAudioHost {
        has_client: true,
        now_tick: 10,
        tick_override_nanos: HUMM_RUNNING_NANOS,
        frames_available: 32,
        ..Default::default()
    };

    // Dual-flag mute: set_hidden_muted must NOT update MuteButton icon.
    assert!(ctrl.set_hidden_muted_with_host(true, &mut host));
    assert_eq!(host.master_mute_log, vec![true]);
    assert!(host.mute_button_log.is_empty());

    assert!(ctrl.set_muted_with_host(true, &mut host));
    assert_eq!(host.master_mute_log, vec![true, true]);
    assert_eq!(host.mute_button_log, vec![true]);

    assert!(ctrl.set_muted_with_host(false, &mut host));
    assert_eq!(host.master_mute_log, vec![true, true, true]);
    assert_eq!(host.mute_button_log, vec![true, false]);

    assert!(!ctrl.set_hidden_muted_with_host(false, &mut host));
    assert_eq!(host.master_mute_log, vec![true, true, true, false]);
    assert_eq!(host.mute_button_log, vec![true, false]);

    // Queue slots + game_state_event(1) clear vs non-1 preserve.
    let e0 = ctrl.effect_info_event(0, 10);
    let e1 = ctrl.effect_info_event(1, 20);
    let e2 = ctrl.effect_info_event(2, 10);
    let e3 = ctrl.effect_info_event(99, 10);
    let pop = ctrl.soldier_info_event();
    let unpop = ctrl.entity_removed_event();
    assert_eq!(e0.slot, SoundSlot::Explosion);
    assert_eq!(e1.slot, SoundSlot::Squash);
    assert_eq!(e2.slot, SoundSlot::Spark);
    assert_eq!(e3.slot, SoundSlot::Spark);
    assert_eq!(pop.slot, SoundSlot::Pop);
    assert_eq!(pop.value, 0);
    assert_eq!(unpop.slot, SoundSlot::Unpop);
    assert_eq!(unpop.value, 0);
    assert_eq!(ctrl.game_state_event(2), 0);
    assert_eq!(ctrl.pending(), 6);
    assert_eq!(ctrl.game_state_event(GAME_STATE_CLEAR), 6);
    assert_eq!(ctrl.pending(), 0);

    // Process pump: effect play/retain/free + humm spawn/pump/pause.
    ctrl.effect_info_event(0, 10);
    ctrl.effect_info_event(1, 50);
    host.effect_playing = vec![false, false];
    host.active_ids = vec![42];
    let traj: Vec<(f64, f64)> = (0..64).map(|i| (i as f64 * 0.1, (i as f64 * 0.1).sin())).collect();
    host.trajectories.insert(42, (9, traj));

    let step = humm_phase_step((0.0, 0.0), (1.0, 0.0));
    assert!((step - 1.0).abs() < 1e-6);

    let rep = ctrl.process(&mut host);
    assert!(rep.ran);
    assert_eq!(rep.humm_spawned, vec![42]);
    assert_eq!(rep.humm_frames_pushed, 32);
    assert_eq!(rep.effects_started, 1);
    assert_eq!(rep.effects_freed, 0);
    assert_eq!(ctrl.pending(), 2);

    // A frozen Instant suppresses PCM generation but still releases the effect.
    host.tick_override_nanos = 125_000_000;
    host.effect_playing[0] = false;
    let rep_paused = ctrl.process(&mut host);
    assert_eq!(rep_paused.humm_frames_pushed, 0);
    assert_eq!(rep_paused.effects_freed, 1);
    assert_eq!(ctrl.pending(), 1);
}

// ---------------------------------------------------------------------------
// 4. Cutover retirement assertions (scaffold + imitation GDScript removed)
// ---------------------------------------------------------------------------

#[test]
fn wave3b_retired_scaffold_and_imitation_files_are_removed() {
    let manifest_dir = Path::new(env!("CARGO_MANIFEST_DIR"));
    let retired = [
        "src/_scaffold/endgame_class.rs",
        "src/_scaffold/audio_control_class.rs",
        "client/src/screens/endgame_pop_up.gd",
        "client/src/screens/endgame_pop_up.gd.uid",
        "client/src/audio/gw_audio.gd",
    ];
    for rel in retired {
        assert!(
            !manifest_dir.join(rel).exists(),
            "Wave 3B retired file must not exist: {rel}"
        );
    }
}

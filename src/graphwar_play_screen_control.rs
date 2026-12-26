//! In-game and replay play-screen UI controller (`GraphwarPlayScreenControl`).
//! Synchronizes the turn timer, function history overlay, button textures, replay controls, and end-game victory popup.

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_play_screen_control::*;

/// Node names of the three interactive play-mode widget containers.
pub const PLAY_WIDGET_NODES: [&str; 3] = ["LeftButtonGrid", "RightButtonGrid", "FireContainer"];

/// Node names of the two replay-mode control grids.
pub const REPLAY_WIDGET_NODES: [&str; 2] =
    ["LeftReplaysButtonsGrid", "RightReplaysButtonsGrid"];

/// Node names bound during `GraphwarPlayScreenControl::new`.
pub const ACTION_NODES: [&str; 5] = [
    "TimerLabel",
    "ViewFunctionButton",
    "ShowNames",
    "PlayPauseButton",
    "YButton",
];

/// Event name for player connection info broadcasts.
pub const PLAYER_INFO_SIGNAL: &str = "player_info_event";

/// Display mode key for the function history toggle button texture table.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum ViewFunctionMode {
    Recent = 0,
    All = 1,
}

/// Backend event names subscribed to by [`GraphwarPlayScreenControl::new`].
pub const SUBSCRIBED_SIGNALS: [&str; 2] = ["function_info_event", "function_fire_event"];

/// Rich-text overlay node displaying current and historical function expressions.
pub const CONNECT_NODE: &str = "ViewFunctionsLabel";

/// Resource path for the empty-set icon displayed on a draw (`Tie!`).
pub const EMPTY_SET_ICON_PATH: &str = "res://empty_set.svg";

/// Slot container node populated by [`GraphwarPlayScreenControl::add_tie_icon`].
pub const TIE_SLOT_CONTAINER: &str = "VictoryPlayerContainer1";

/// Total number of `VictoryPlayerContainer1..=10` avatar slots in `EndGamePopUp`.
pub const VICTORY_SLOT_COUNT: u32 = 10;

/// End-game banner text literals (note the original lowercase `l` in `"YOU lOST"`).
pub const VICTORY_TEXTS: [&str; 6] = [
    "Team 1 Victory!",
    "Team 2 Victory!",
    "YOU WON",
    "YOU DID NOT WIN",
    "YOU lOST",
    "Tie!",
];

/// End-game popup label node names (`TeamVictoryLabel`, `SelfVictoryLabel`).
pub const VICTORY_LABELS: [&str; 2] = ["TeamVictoryLabel", "SelfVictoryLabel"];

/// Layered avatar icon child node names inside each `VictoryPlayerContainer{n}`.
pub const VICTORY_ICONS: [&str; 3] = ["SkinIcon", "FaceIcon", "HatIcon"];

use crate::graphwar_game_state_manager::GraphwarGameResult;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_play_screen_control__tests.rs"]
mod tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_play_screen_control__lifecycle_tests.rs"]
mod lifecycle_tests;

/// Initial `last_game_state` sentinel (`7`, outside `0..=5`) forcing a refresh on the first `process` frame.
pub const INITIAL_LAST_GAME_STATE: u8 = 7;
/// `z_index` assigned to `ViewFunctionsLabel` during initialization.
pub const VIEW_FUNCTIONS_LABEL_Z_INDEX: i32 = 10;
/// No frozen instant. All valid subsecond values denote a paused clock.
pub const RUNNING_TICK_NANOS: u32 = crate::graphwar_tick_handler::NANOS_PER_SECOND;
/// Five-space placeholder displayed in `TimerLabel` when neither a turn timer nor a turn limit is active.
pub const TIMER_BLANK_TEXT: &str = "     ";
/// `GameState::WaitingForFunctions` discriminant byte.
pub const WAITING_FOR_FUNCTIONS_STATE: u8 = 2;
/// `FunctionMode::DiffEqFunction` discriminant byte.
pub const DIFF_EQ_FUNCTION_MODE: u8 = 1;
/// Fallback normalized RGBA color `(50/255, 50/255, 50/255, 1.0)` when a player has no entry in `ColorManager`.
pub const DEFAULT_ENTRY_COLOR: [f32; 4] = [50.0 / 255.0, 50.0 / 255.0, 50.0 / 255.0, 1.0];

/// Ordered icon child node names inside each `VictoryPlayerContainer{index}` slot.
pub const VICTORY_ICON_NODES: [&str; 3] = ["SkinIcon", "FaceIcon", "HatIcon"];

/// Prefix used to format 1-based victory avatar container names (`"VictoryPlayerContainer{index}"`).
pub const VICTORY_SLOT_PREFIX: &str = "VictoryPlayerContainer";

/// Dynamic Godot method name invoked to assign a texture to victory icon nodes.
pub const ICON_SET_TEXTURE: &str = "set_texture";

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_play_screen_control__victory_icon_tests.rs"]
mod victory_icon_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_play_screen_control__f3_landing_tests.rs"]
mod f3_landing_tests;

/// Foreground color `(1, 1, 1, 1)` pushed by [`GraphwarPlayScreenControl::append_debug_text`].
pub const DEBUG_TEXT_COLOR: [f32; 4] = [1.0, 1.0, 1.0, 1.0];

/// Black text outline color `(0, 0, 0, 1)` pushed for debug and function history lines.
pub const DEBUG_OUTLINE_COLOR: [f32; 4] = [0.0, 0.0, 0.0, 1.0];

/// Width divisor (`25.0`) used to compute the rich-text font size `(width / 25.0) as i32`.
pub const FONT_SIZE_DIVISOR: f32 = 25.0;

/// Outline thickness (`4`) pushed to `ViewFunctionsLabel`.
pub const OUTLINE_SIZE: i32 = 4;

/// Trailing newline appended after each rich-text entry.
pub const NEWLINE: &str = "\n";

/// Number of `RichTextLabel::pop` calls issued by [`GraphwarPlayScreenControl::append_debug_text`] (`3` pops for `4` pushes).
pub const DEBUG_TEXT_POPS: usize = 3;

/// Number of `RichTextLabel::pop` calls issued by [`GraphwarPlayScreenControl::append_function_entry`] (`4` pops for `4` pushes).
pub const FUNCTION_ENTRY_POPS: usize = 4;

/// Separator appended after a player's name in function history lines.
pub const ENTRY_LABEL_SUFFIX: &str = ": ";

/// Prefix displayed before normal-mode function expressions.
pub const FUNCTION_PREFIX: &str = "f(x) = ";

/// Prefix displayed before differential-equation function expressions.
pub const DERIVATIVE_PREFIX: &str = "dy/dx = ";

/// Operator and parenthesis characters wrapped with [`ZERO_WIDTH_SPACE`] for line-wrapping in `ViewFunctionsLabel`.
pub const ZERO_WIDTH_OPERATORS: [char; 7] = ['+', '-', '*', '/', '^', '(', ')'];

/// Zero-width space (`U+200B`) inserted around each operator in [`ZERO_WIDTH_OPERATORS`].
pub const ZERO_WIDTH_SPACE: char = '\u{200b}';

/// Computes the rich-text font size for a label of `width` pixels: `(width / 25.0) as i32`.
pub fn font_size_for_width(width: f32) -> i32 {
    (width / FONT_SIZE_DIVISOR) as i32
}

/// Surrounds every occurrence of [`ZERO_WIDTH_OPERATORS`] in `text` with [`ZERO_WIDTH_SPACE`].
pub fn wrap_operators_with_zero_width_space(text: &str) -> String {
    let mut out = text.to_string();
    const REPLACEMENTS: [&str; 7] = [
        "\u{200b}+\u{200b}",
        "\u{200b}-\u{200b}",
        "\u{200b}*\u{200b}",
        "\u{200b}/\u{200b}",
        "\u{200b}^\u{200b}",
        "\u{200b}(\u{200b}",
        "\u{200b})\u{200b}",
    ];
    for (op, replacement) in ZERO_WIDTH_OPERATORS.into_iter().zip(REPLACEMENTS) {
        out = out.replace(op, replacement);
    }
    out
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_play_screen_control__append_text_tests.rs"]
mod append_text_tests;

pub use crate::graphwar_draw_util::TeamOverview;

/// Computes `(TeamVictoryLabel, SelfVictoryLabel)` strings from `winner` and local `overview`.
///
/// Spectator, replay, and local two-team hotseat sessions (`has_local_team1 == has_local_team2`)
/// leave `SelfVictoryLabel` empty (`""`) on a team win, while a draw always shows `("Tie!", "YOU DID NOT WIN")`.
pub const fn end_game_banner_texts(
    winner: GraphwarGameResult,
    overview: TeamOverview,
) -> (&'static str, &'static str) {
    match winner {
        GraphwarGameResult::Team1 => {
            let self_text = if overview.has_local_team1 && !overview.has_local_team2 {
                VICTORY_TEXTS[2] // "YOU WON"
            } else if !overview.has_local_team1 && overview.has_local_team2 {
                VICTORY_TEXTS[4] // "YOU lOST"
            } else {
                ""
            };
            (VICTORY_TEXTS[0], self_text) // "Team 1 Victory!"
        }
        GraphwarGameResult::Team2 => {
            let self_text = if overview.has_local_team2 && !overview.has_local_team1 {
                VICTORY_TEXTS[2] // "YOU WON"
            } else if !overview.has_local_team2 && overview.has_local_team1 {
                VICTORY_TEXTS[4] // "YOU lOST"
            } else {
                ""
            };
            (VICTORY_TEXTS[1], self_text) // "Team 2 Victory!"
        }
        GraphwarGameResult::Draw => (VICTORY_TEXTS[5], VICTORY_TEXTS[3]), // ("Tie!", "YOU DID NOT WIN")
    }
}

/// Target icon state for `PlayPauseButton` during replay playback.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PlayPauseIcon {
    /// Paused (a frozen instant): display `play_option.svg`.
    Play,
    /// Playing: display `pause_option.svg`.
    Pause,
}

/// Formats `TimerLabel` as `MM:SS` when a turn deadline is active, centered 5-char remaining turns when a turn limit is active, or 5 spaces otherwise.
pub fn format_timer_label(
    now_tick: u32,
    end_of_turn_tick: Option<u32>,
    turn_limit: Option<u32>,
    turn_count: u32,
) -> String {
    if let Some(end) = end_of_turn_tick {
        let rem = end.saturating_sub(now_tick);
        let mins = rem / 3600;
        let secs = (rem / 60) % 60;
        format!("{:02}:{:02}", mins, secs)
    } else if let Some(limit) = turn_limit {
        let rem_turns = limit.saturating_sub(turn_count);
        format!("{:^5}", rem_turns)
    } else {
        TIMER_BLANK_TEXT.to_string()
    }
}

/// Returns whether `YButton` should be disabled (`true` in `NormalFunction`, `false` in `DiffEqFunction`).
pub const fn y_button_disabled_for_function_mode(function_mode: u8) -> bool {
    (function_mode & 1) ^ 1 != 0
}

/// Converts an optional `[r, g, b]` byte triple from `ColorManager` into normalized RGBA, defaulting to [`DEFAULT_ENTRY_COLOR`].
pub fn rgb_to_entry_color(rgb: Option<[u8; 3]>) -> [f32; 4] {
    match rgb {
        Some([r, g, b]) => [
            f32::from(r) / 255.0,
            f32::from(g) / 255.0,
            f32::from(b) / 255.0,
            1.0,
        ],
        None => DEFAULT_ENTRY_COLOR,
    }
}

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/play_screen_model.rs");

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::turnstate::{ClockSnapshot, TurnAction, TurnClock};

/// Keep the model available to callers built without Godot.
#[cfg(not(feature = "gdext-bindings"))]
pub use PlayScreenState as GraphwarPlayScreenControl;

#[cfg(feature = "gdext-bindings")]
use {
    crate::graphwar_backend::GraphwarBackend,
    crate::graphwar_game_client::GraphwarGameClient,
    crate::graphwar_nodes::GraphwarNodes,
    crate::graphwar_texture_loader::GraphwarTextureLoader,
    crate::weak_caller::WeakCaller,
    godot::classes::{Button, Control, Label, Node, RichTextLabel},
    godot::prelude::{Color, Gd, ToGodot, Variant},
    std::cell::RefCell,
    std::rc::{Rc, Weak},
};

#[cfg(feature = "gdext-bindings")]
/// Owns the play and replay widgets and their refresh state.
#[repr(C)]
pub struct GraphwarPlayScreenControl {
    refresh_tick: Option<u32>,
    weak_self: Weak<RefCell<Self>>,
    texture_loader: Rc<RefCell<GraphwarTextureLoader>>,
    root_node: Gd<Node>,
    timer_label: Gd<Label>,
    view_functions_label: Gd<RichTextLabel>,
    view_function_button: Gd<Button>,
    show_names_button: Gd<Button>,
    play_pause_button: Gd<Button>,
    y_button: Gd<Button>,
    view_functions: ViewFunctionMode,
    show_names: bool,
    view_functions_toggle_dirty: bool,
    function_event_dirty: bool,
    last_game_state: u8,
}

#[cfg(feature = "gdext-bindings")]
#[cfg(target_pointer_width = "64")]
const _: () = {
    let extra = std::mem::size_of::<Gd<Node>>() - 16;
    assert!(std::mem::size_of::<GraphwarPlayScreenControl>() == 144 + 7 * extra);
    assert!(std::mem::align_of::<GraphwarPlayScreenControl>() == 8);
    assert!(std::mem::offset_of!(GraphwarPlayScreenControl, refresh_tick) == 0);
    assert!(std::mem::offset_of!(GraphwarPlayScreenControl, weak_self) == 8);
    assert!(std::mem::offset_of!(GraphwarPlayScreenControl, texture_loader) == 16);
    assert!(std::mem::offset_of!(GraphwarPlayScreenControl, root_node) == 24);
    assert!(std::mem::offset_of!(GraphwarPlayScreenControl, timer_label) == 40 + extra);
    assert!(
        std::mem::offset_of!(GraphwarPlayScreenControl, view_functions_label) == 56 + 2 * extra
    );
    assert!(
        std::mem::offset_of!(GraphwarPlayScreenControl, view_function_button) == 72 + 3 * extra
    );
    assert!(std::mem::offset_of!(GraphwarPlayScreenControl, show_names_button) == 88 + 4 * extra);
    assert!(std::mem::offset_of!(GraphwarPlayScreenControl, play_pause_button) == 104 + 5 * extra);
    assert!(std::mem::offset_of!(GraphwarPlayScreenControl, y_button) == 120 + 6 * extra);
    assert!(std::mem::offset_of!(GraphwarPlayScreenControl, view_functions) == 136 + 7 * extra);
    assert!(std::mem::offset_of!(GraphwarPlayScreenControl, show_names) == 137 + 7 * extra);
    assert!(
        std::mem::offset_of!(GraphwarPlayScreenControl, view_functions_toggle_dirty)
            == 138 + 7 * extra
    );
    assert!(
        std::mem::offset_of!(GraphwarPlayScreenControl, function_event_dirty) == 139 + 7 * extra
    );
    assert!(std::mem::offset_of!(GraphwarPlayScreenControl, last_game_state) == 140 + 7 * extra);
};

#[cfg(feature = "gdext-bindings")]
impl GraphwarPlayScreenControl {
    /// Resolve the overlay first, then build the remaining controls around a weak self handle.
    pub fn new(
        root_node: Gd<Node>,
        backend: Rc<RefCell<GraphwarBackend>>,
        texture_loader: Rc<RefCell<GraphwarTextureLoader>>,
    ) -> Rc<RefCell<Self>> {
        let mut view_functions_label = GraphwarNodes::get_node_by_name::<RichTextLabel>(
            root_node.clone(),
            "ViewFunctionsLabel",
        )
        .unwrap();
        view_functions_label.set_z_index(VIEW_FUNCTIONS_LABEL_Z_INDEX);

        let control = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                refresh_tick: None,
                weak_self: weak.clone(),
                texture_loader,
                timer_label: GraphwarNodes::get_node_by_name::<Label>(
                    root_node.clone(),
                    "TimerLabel",
                )
                .unwrap(),
                view_functions_label,
                view_function_button: GraphwarNodes::get_node_by_name::<Button>(
                    root_node.clone(),
                    "ViewFunctionButton",
                )
                .unwrap(),
                show_names_button: GraphwarNodes::get_node_by_name::<Button>(
                    root_node.clone(),
                    "ShowNames",
                )
                .unwrap(),
                play_pause_button: GraphwarNodes::get_node_by_name::<Button>(
                    root_node.clone(),
                    "PlayPauseButton",
                )
                .unwrap(),
                y_button: GraphwarNodes::get_node_by_name::<Button>(root_node.clone(), "YButton")
                    .unwrap(),
                root_node,
                view_functions: ViewFunctionMode::Recent,
                show_names: true,
                view_functions_toggle_dirty: false,
                function_event_dirty: false,
                last_game_state: INITIAL_LAST_GAME_STATE,
            })
        });
        control.borrow_mut().update_view_function_button_texture();
        control.borrow_mut().update_names_button_texture();

        let info = control.borrow().weak_self.clone();
        backend
            .borrow_mut()
            .subscribe_to_event(SUBSCRIBED_SIGNALS[0], Box::new(move |event| {
                WeakCaller::call(info.clone(), |screen, _| screen.on_function_event(), event);
            }));
        let fire = control.borrow().weak_self.clone();
        backend
            .borrow_mut()
            .subscribe_to_event(SUBSCRIBED_SIGNALS[1], Box::new(move |event| {
                WeakCaller::call(fire.clone(), |screen, _| screen.on_function_event(), event);
            }));
        control
    }

    pub fn update_end_game_pop_up(&mut self, client: &GraphwarGameClient) {
        use crate::graphwar_draw_util::GraphwarDrawUtil;
        use crate::graphwar_game_state_manager::GraphwarGameStateManager;
        use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
        use crate::graphwar_player_manager::GraphwarPlayerManager;
        use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};

        let mut team_label = GraphwarNodes::get_node_by_name_rec::<Label>(
            self.root_node.clone(),
            "TeamVictoryLabel",
        )
        .unwrap();
        let mut self_label = GraphwarNodes::get_node_by_name_rec::<Label>(
            self.root_node.clone(),
            "SelfVictoryLabel",
        )
        .unwrap();
        let overview = GraphwarDrawUtil::get_team_overview(Some(client));
        let state = client.get_module::<GraphwarGameStateManager>();
        let state = state.borrow();
        let Some(winner) = state.winner else {
            return;
        };
        let (team_text, self_text) = end_game_banner_texts(winner, overview);
        team_label.set_text(team_text);
        self_label.set_text(self_text);

        for index in 1..=VICTORY_SLOT_COUNT {
            let name = format!("{VICTORY_SLOT_PREFIX}{index}");
            let mut container =
                GraphwarNodes::get_node_by_name_rec::<Control>(self.root_node.clone(), &name)
                    .unwrap();
            let mut skin = GraphwarNodes::get_node_by_name_rec::<Control>(
                container.clone().upcast(),
                "SkinIcon",
            )
            .unwrap();
            let mut face = GraphwarNodes::get_node_by_name_rec::<Control>(
                container.clone().upcast(),
                "FaceIcon",
            )
            .unwrap();
            let mut hat = GraphwarNodes::get_node_by_name_rec::<Control>(
                container.clone().upcast(),
                "HatIcon",
            )
            .unwrap();
            container.set_visible(false);
            skin.call(ICON_SET_TEXTURE, &[Variant::nil()]);
            face.call(ICON_SET_TEXTURE, &[Variant::nil()]);
            hat.call(ICON_SET_TEXTURE, &[Variant::nil()]);
        }

        let players = client.get_module::<GraphwarPlayerManager>();
        let teams = client.get_module::<GraphwarTeamManager>();
        let mut index = 1;
        for &player in players.borrow().get_all_players() {
            if let Some(team) = teams.borrow().get_team(player) {
                match (winner, team) {
                    (GraphwarGameResult::Team1, GraphwarTeam::Team1)
                    | (GraphwarGameResult::Team2, GraphwarTeam::Team2) => {
                        self.add_player_victory_icon(player, index, client);
                        index += 1;
                    }
                    (GraphwarGameResult::Draw, _) => {
                        self.add_tie_icon();
                        return;
                    }
                    _ => {}
                }
            }
        }

        if index == 1 {
            let positions = client.get_module::<GraphwarPlanePosManager>();
            for entity_id in positions.borrow().get_all_positions() {
                if let Some(team) = teams.borrow().get_team(entity_id) {
                    match (winner, team) {
                        (GraphwarGameResult::Team1, GraphwarTeam::Team1)
                        | (GraphwarGameResult::Team2, GraphwarTeam::Team2) => {
                            self.add_player_victory_icon(entity_id, index, client);
                            break;
                        }
                        (GraphwarGameResult::Draw, _) => {
                            self.add_tie_icon();
                            break;
                        }
                        _ => {}
                    }
                }
            }
        }
    }

    pub fn add_player_victory_icon(
        &mut self,
        entity_id: u32,
        index: u32,
        client: &GraphwarGameClient,
    ) {
        use crate::graphwar_graphics_manager::GraphwarGraphicsManager;

        let name = format!("{VICTORY_SLOT_PREFIX}{index}");
        let mut container =
            GraphwarNodes::get_node_by_name_rec::<Control>(self.root_node.clone(), &name).unwrap();
        let mut skin =
            GraphwarNodes::get_node_by_name_rec::<Control>(container.clone().upcast(), "SkinIcon")
                .unwrap();
        let mut face =
            GraphwarNodes::get_node_by_name_rec::<Control>(container.clone().upcast(), "FaceIcon")
                .unwrap();
        let mut hat =
            GraphwarNodes::get_node_by_name_rec::<Control>(container.clone().upcast(), "HatIcon")
                .unwrap();
        let graphics = client.get_module::<GraphwarGraphicsManager>();
        let graphics = graphics.borrow();
        container.set_visible(true);
        if let Some(name) = graphics.get_skin_graphics(entity_id) {
            if let Some(texture) = self.texture_loader.borrow().get_skin_texture(name) {
                skin.call(ICON_SET_TEXTURE, &[texture.to_variant()]);
            }
        }
        if let Some(name) = graphics.get_face_graphics(entity_id) {
            if let Some(texture) = self.texture_loader.borrow().get_face_texture(name) {
                face.call(ICON_SET_TEXTURE, &[texture.to_variant()]);
            }
        }
        if let Some(name) = graphics.get_hat_graphics(entity_id) {
            if let Some(texture) = self.texture_loader.borrow().get_hat_texture(name) {
                hat.call(ICON_SET_TEXTURE, &[texture.to_variant()]);
            }
        }
    }

    pub fn add_tie_icon(&mut self) {
        let name = TIE_SLOT_CONTAINER.to_owned();
        let mut container = GraphwarNodes::get_node_by_name_rec::<Control>(
            self.root_node.clone(),
            &name,
        )
        .unwrap();
        let mut skin =
            GraphwarNodes::get_node_by_name_rec::<Control>(container.clone().upcast(), "SkinIcon")
                .unwrap();
        container.set_visible(true);
        skin.call(
            ICON_SET_TEXTURE,
            &[self.texture_loader.borrow().get_empty_set_texture().to_variant()],
        );
    }

    /// Update the four sections in order. Each one reads its own inputs.
    pub fn process(&mut self, backend: &GraphwarBackend) {
        use crate::function_history_recorder::FunctionHistoryRecorder;
        use crate::graphwar_color_manager::GraphwarColorManager;
        use crate::graphwar_function_manager::GraphwarFunctionManager;
        use crate::graphwar_game_state_manager::GraphwarGameStateManager;
        use crate::graphwar_mode_manager::GraphwarModeManager;
        use crate::graphwar_name_manager::GraphwarNameManager;
        use crate::graphwar_soldier_manager::GraphwarSoldierManager;
        use crate::graphwar_tick_handler::GraphwarTickHandler;
        use crate::graphwar_turn_manager::GraphwarTurnManager;

        let _probe =
            crate::time_probe::TimeProbe::new("src/graphwar_play_screen_control.rs:561", false);
        let Some(client) = &backend.client else {
            return;
        };
        {
            let clock = client.get_module::<GraphwarTickHandler>();
            let now = clock.borrow().current_tick;
            let turns = client.get_module::<GraphwarTurnManager>();
            let end = turns.borrow().get_end_of_turn_tick();
            let game = end
                .is_none()
                .then(|| client.get_module::<GraphwarGameStateManager>());
            let (limit, count) = if let Some(game) = &game {
                let game = game.borrow();
                (game.turn_limit, game.turn_count)
            } else {
                (None, 0)
            };
            let timer = format_timer_label(now, end, limit, count);
            self.timer_label.set_text(timer.as_str());
        }
        {
            let clock = client.get_module::<GraphwarTickHandler>();
            let now = clock.borrow().current_tick;
            let game = client.get_module::<GraphwarGameStateManager>();
            let state = game.borrow().state.as_u8();
            if self.function_event_dirty
                || state != self.last_game_state
                || self.view_functions_toggle_dirty
                || self.refresh_tick.is_some_and(|tick| now >= tick)
            {
                self.last_game_state = state;
                self.view_functions_toggle_dirty = false;
                self.function_event_dirty = false;
                if self.view_functions == ViewFunctionMode::All {
                    let functions = client.get_module::<GraphwarFunctionManager>();
                    let history = client.get_module::<FunctionHistoryRecorder>();
                    let turns = client.get_module::<GraphwarTurnManager>();
                    let soldiers = client.get_module::<GraphwarSoldierManager>();
                    let mode = client.get_module::<GraphwarModeManager>();
                    let names = client.get_module::<GraphwarNameManager>();
                    let colors = client.get_module::<GraphwarColorManager>();
                    let derivative = mode.borrow().function_mode.as_u8() == DIFF_EQ_FUNCTION_MODE;
                    self.view_functions_label.clear();
                    let mut append = |player_id, text: &String| {
                        if let Some(name) = names.borrow().get_name(player_id) {
                            let rgb = colors
                                .borrow()
                                .get_color(player_id)
                                .map(|c| [c.r, c.g, c.b]);
                            let [r, g, b, a] = rgb_to_entry_color(rgb);
                            Self::append_function_entry(
                                &mut self.view_functions_label,
                                name,
                                text.clone(),
                                derivative,
                                Color::from_rgba(r, g, b, a),
                            );
                        }
                    };
                    if state == WAITING_FOR_FUNCTIONS_STATE {
                        for sid in turns.borrow().get_current_turn_soldiers() {
                            if let Some(owner) = soldiers.borrow().get_soldier_owner(sid) {
                                if let Some(text) = functions.borrow().get_function_text(sid) {
                                    append(owner, &text);
                                }
                            }
                        }
                    }
                    for entry in history.borrow().entries().iter().rev() {
                        append(entry.player_id, &entry.text);
                    }
                } else {
                    self.view_functions_label.clear();
                }
            }
        }
        {
            let clock = client.get_module::<GraphwarTickHandler>();
            let paused = clock.borrow().is_paused();
            self.sync_play_pause_icon(if paused {
                PlayPauseIcon::Play
            } else {
                PlayPauseIcon::Pause
            });
        }
        let mode = client.get_module::<GraphwarModeManager>();
        let disabled = y_button_disabled_for_function_mode(mode.borrow().function_mode.as_u8());
        if self.y_button.is_disabled() != disabled {
            self.y_button.set_disabled(disabled);
        }
    }

    fn sync_play_pause_icon(&mut self, icon: PlayPauseIcon) {
        let target = {
            let loader = self.texture_loader.borrow();
            match icon {
                PlayPauseIcon::Play => loader.get_play_option_texture(),
                PlayPauseIcon::Pause => loader.get_pause_option_texture(),
            }
        };
        if self.play_pause_button.get_button_icon() != Some(target.clone()) {
            self.play_pause_button.set_button_icon(&target);
        }
    }

    /// Clears `ViewFunctionsLabel`.
    pub fn clear_state(&mut self) {
        self.view_functions_label.clear();
    }

    /// Resets overlay dirty flags and clears `ViewFunctionsLabel` when entering or leaving a match.
    pub fn reset_for_match(&mut self) {
        self.refresh_tick = None;
        self.view_functions_toggle_dirty = false;
        self.function_event_dirty = true;
        self.last_game_state = INITIAL_LAST_GAME_STATE;
        self.clear_state();
    }

    /// Leave the white text color on the stack until the next clear.
    pub fn append_debug_text(&mut self, text: String) {
        let label = &mut self.view_functions_label;
        label.push_color(Color::WHITE);
        let width = label.get_size().x;
        label.push_font_size(font_size_for_width(width));
        label.push_outline_size(OUTLINE_SIZE);
        label.push_outline_color(Color::BLACK);
        label.append_text(text.as_str());
        label.append_text(NEWLINE);
        for _ in 0..DEBUG_TEXT_POPS {
            label.pop();
        }
    }

    /// Append a formula without leaving style tags on the label.
    pub fn append_function_entry(
        label: &mut Gd<RichTextLabel>,
        mut name: String,
        text: String,
        derivative: bool,
        color: Color,
    ) {
        label.push_color(color);
        let width = label.get_size().x;
        label.push_font_size(font_size_for_width(width));
        label.push_outline_size(OUTLINE_SIZE);
        label.push_outline_color(Color::BLACK);
        name.push_str(ENTRY_LABEL_SUFFIX);
        label.append_text(name.as_str());
        label.append_text(if derivative {
            DERIVATIVE_PREFIX
        } else {
            FUNCTION_PREFIX
        });
        let wrapped = wrap_operators_with_zero_width_space(&text);
        label.append_text(wrapped.as_str());
        label.append_text(NEWLINE);
        for _ in 0..FUNCTION_ENTRY_POPS {
            label.pop();
        }
    }
}

#[cfg(feature = "gdext-bindings")]
impl GraphwarPlayScreenControl {
    pub fn enable_replay_buttons(&mut self) {
        GraphwarNodes::get_node_by_name::<Control>(self.root_node.clone(), "LeftButtonGrid")
            .unwrap()
            .set_visible(false);
        GraphwarNodes::get_node_by_name::<Control>(self.root_node.clone(), "RightButtonGrid")
            .unwrap()
            .set_visible(false);
        GraphwarNodes::get_node_by_name::<Control>(self.root_node.clone(), "FireContainer")
            .unwrap()
            .set_visible(false);
        GraphwarNodes::get_node_by_name::<Control>(
            self.root_node.clone(),
            "LeftReplaysButtonsGrid",
        )
        .unwrap()
        .set_visible(true);
        GraphwarNodes::get_node_by_name::<Control>(
            self.root_node.clone(),
            "RightReplaysButtonsGrid",
        )
        .unwrap()
        .set_visible(true);
    }

    pub fn disable_replay_buttons(&mut self) {
        GraphwarNodes::get_node_by_name::<Control>(self.root_node.clone(), "LeftButtonGrid")
            .unwrap()
            .set_visible(true);
        GraphwarNodes::get_node_by_name::<Control>(self.root_node.clone(), "RightButtonGrid")
            .unwrap()
            .set_visible(true);
        GraphwarNodes::get_node_by_name::<Control>(self.root_node.clone(), "FireContainer")
            .unwrap()
            .set_visible(true);
        GraphwarNodes::get_node_by_name::<Control>(
            self.root_node.clone(),
            "LeftReplaysButtonsGrid",
        )
        .unwrap()
        .set_visible(false);
        GraphwarNodes::get_node_by_name::<Control>(
            self.root_node.clone(),
            "RightReplaysButtonsGrid",
        )
        .unwrap()
        .set_visible(false);
    }

    fn update_view_function_button_texture(&mut self) {
        let loader = self.texture_loader.borrow();
        if let Some(tex) = loader.get_view_function_texture(&self.view_functions) {
            self.view_function_button.set_button_icon(&tex);
        }
    }

    fn update_names_button_texture(&mut self) {
        let loader = self.texture_loader.borrow();
        if let Some(tex) = loader.get_names_button_texture(&self.show_names) {
            self.show_names_button.set_button_icon(&tex);
        }
    }
}

#[cfg(feature = "gdext-bindings")]
impl GraphwarPlayScreenControl {
    /// Returns `(field_name, byte_offset, byte_size)` for all 15 original-aligned fields.
    pub const fn field_layout() -> [(&'static str, usize, usize); 15] {
        use std::mem::{offset_of, size_of};
        [
            (
                "refresh_tick",
                offset_of!(Self, refresh_tick),
                size_of::<Option<u32>>(),
            ),
            (
                "weak_self",
                offset_of!(Self, weak_self),
                size_of::<Weak<RefCell<Self>>>(),
            ),
            (
                "texture_loader",
                offset_of!(Self, texture_loader),
                size_of::<Rc<RefCell<GraphwarTextureLoader>>>(),
            ),
            (
                "root_node",
                offset_of!(Self, root_node),
                size_of::<Gd<Node>>(),
            ),
            (
                "timer_label",
                offset_of!(Self, timer_label),
                size_of::<Gd<Label>>(),
            ),
            (
                "view_functions_label",
                offset_of!(Self, view_functions_label),
                size_of::<Gd<RichTextLabel>>(),
            ),
            (
                "view_function_button",
                offset_of!(Self, view_function_button),
                size_of::<Gd<Button>>(),
            ),
            (
                "show_names_button",
                offset_of!(Self, show_names_button),
                size_of::<Gd<Button>>(),
            ),
            (
                "play_pause_button",
                offset_of!(Self, play_pause_button),
                size_of::<Gd<Button>>(),
            ),
            (
                "y_button",
                offset_of!(Self, y_button),
                size_of::<Gd<Button>>(),
            ),
            (
                "view_functions",
                offset_of!(Self, view_functions),
                size_of::<ViewFunctionMode>(),
            ),
            (
                "show_names",
                offset_of!(Self, show_names),
                size_of::<bool>(),
            ),
            (
                "view_functions_toggle_dirty",
                offset_of!(Self, view_functions_toggle_dirty),
                size_of::<bool>(),
            ),
            (
                "function_event_dirty",
                offset_of!(Self, function_event_dirty),
                size_of::<bool>(),
            ),
            (
                "last_game_state",
                offset_of!(Self, last_game_state),
                size_of::<u8>(),
            ),
        ]
    }

    /// Flips `show_names` and updates the `ShowNames` button icon.
    pub fn toggle_names(&mut self) -> bool {
        self.show_names = !self.show_names;
        self.update_names_button_texture();
        self.show_names
    }

    /// Flips `view_functions`, marks the overlay dirty, and updates the `ViewFunctionButton` icon.
    pub fn toggle_view_functions(&mut self) -> bool {
        self.view_functions = match self.view_functions {
            ViewFunctionMode::Recent => ViewFunctionMode::All,
            ViewFunctionMode::All => ViewFunctionMode::Recent,
        };
        self.update_view_function_button_texture();
        self.request_function_refresh();
        self.view_functions()
    }

    /// Rebuild the label on the next panel update without changing the display mode.
    pub(crate) fn request_function_refresh(&mut self) {
        self.view_functions_toggle_dirty = true;
    }

    /// Returns whether soldier name labels are currently enabled.
    pub fn show_names(&self) -> bool {
        self.show_names
    }

    /// Returns whether the function history overlay is currently enabled.
    pub fn view_functions(&self) -> bool {
        self.view_functions == ViewFunctionMode::All
    }

    /// Marks `ViewFunctionsLabel` dirty upon receiving a function info or fire event.
    pub fn on_function_event(&mut self) {
        self.function_event_dirty = true;
    }

    /// Returns whether `YButton` is currently disabled.
    pub fn y_button_is_disabled(&self) -> bool {
        self.y_button.is_disabled()
    }

    /// Returns the optional scheduled refresh tick.
    pub fn refresh_tick(&self) -> Option<u32> {
        self.refresh_tick
    }

    /// Updates the optional scheduled refresh tick.
    pub fn set_refresh_tick(&mut self, tick: Option<u32>) {
        self.refresh_tick = tick;
    }

    /// Returns the game state discriminant observed during the last overlay refresh.
    pub fn last_game_state(&self) -> u8 {
        self.last_game_state
    }
}

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
include!("../re/scaffold/play_screen_snapshot.rs");

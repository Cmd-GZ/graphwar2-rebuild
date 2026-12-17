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
#[repr(u8)]
pub enum ViewFunctionMode {
    Recent = 0,
    All = 1,
}

/// Active play-screen widget visibility layout (`Play` vs. `Replay`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UiMode {
    /// Live match layout: play keypad/fire controls visible, replay transport controls hidden.
    Play,
    /// Replay playback layout: play keypad/fire controls hidden, replay transport controls visible.
    Replay,
}

impl UiMode {
    /// Returns visibility flags for [`PLAY_WIDGET_NODES`] followed by [`REPLAY_WIDGET_NODES`].
    pub fn widget_flags(self) -> [bool; 5] {
        match self {
            UiMode::Replay => [false, false, false, true, true],
            UiMode::Play => [true, true, true, false, false],
        }
    }

    /// Returns `(node_name, visible)` pairs in lookup order.
    pub fn widgets(self) -> [(&'static str, bool); 5] {
        let f = self.widget_flags();
        [
            (PLAY_WIDGET_NODES[0], f[0]),
            (PLAY_WIDGET_NODES[1], f[1]),
            (PLAY_WIDGET_NODES[2], f[2]),
            (REPLAY_WIDGET_NODES[0], f[3]),
            (REPLAY_WIDGET_NODES[1], f[4]),
        ]
    }

    /// Returns the target visibility flag for `node`, or `None` if `node` is not one of the five mode widgets.
    pub fn flag_of(self, node: &str) -> Option<bool> {
        self.widgets()
            .iter()
            .find(|(n, _)| *n == node)
            .map(|(_, v)| *v)
    }
}

/// Backend event names subscribed to by [`GraphwarPlayScreenControl::new`].
pub const SUBSCRIBED_SIGNALS: [&str; 2] = ["function_info_event", "function_fire_event"];

/// Rich-text overlay node displaying current and historical function expressions.
pub const CONNECT_NODE: &str = "ViewFunctionsLabel";

/// Contiguous table of 15 remote/recorded match event names.
pub const REMOTE_EVENT_NAMES: [&str; 15] = [
    "game_name_info_event",
    "game_state_info_event",
    "function_fire_event",
    "function_info_event",
    "function_active_event",
    "function_points_event",
    "clear_obstacles_event",
    "add_obstacle_event",
    "destroy_obstacle_event",
    "turn_info_event",
    "effect_info_event",
    "axis_mode_info_event",
    "function_mode_info_event",
    "turn_mode_info_event",
    "time_mode_info_event",
];

/// Filters [`REMOTE_EVENT_NAMES`] down to those subscribed to by [`GraphwarPlayScreenControl`].
pub fn subscribed_remote_events() -> Vec<&'static str> {
    REMOTE_EVENT_NAMES
        .iter()
        .copied()
        .filter(|n| SUBSCRIBED_SIGNALS.contains(n))
        .collect()
}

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

/// Banner message variants displayed in `EndGamePopUp`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum VictoryBanner {
    Team1,
    Team2,
    SelfWon,
    SelfDidNotWin,
    SelfLost,
    Tie,
}

impl VictoryBanner {
    /// Returns the exact literal string for this banner variant.
    pub fn text(self) -> &'static str {
        match self {
            VictoryBanner::Team1 => VICTORY_TEXTS[0],
            VictoryBanner::Team2 => VICTORY_TEXTS[1],
            VictoryBanner::SelfWon => VICTORY_TEXTS[2],
            VictoryBanner::SelfDidNotWin => VICTORY_TEXTS[3],
            VictoryBanner::SelfLost => VICTORY_TEXTS[4],
            VictoryBanner::Tie => VICTORY_TEXTS[5],
        }
    }
}

/// End-game popup label node names (`TeamVictoryLabel`, `SelfVictoryLabel`).
pub const VICTORY_LABELS: [&str; 2] = ["TeamVictoryLabel", "SelfVictoryLabel"];

/// Layered avatar icon child node names inside each `VictoryPlayerContainer{n}`.
pub const VICTORY_ICONS: [&str; 3] = ["SkinIcon", "FaceIcon", "HatIcon"];

use crate::graphwar_game_state_manager::GraphwarGameResult;

/// Outcome of a single turn-clock check.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TurnAction {
    /// Turn has not timed out (or has already auto-fired).
    Nothing,
    /// Turn deadline reached: submit pending functions immediately.
    AutoFire,
}

/// 60 Hz turn countdown and timeout auto-fire tracker for offline/flow harnesses.
#[derive(Debug, Clone)]
pub struct TurnClock {
    time_mode: crate::graphwar_mode_manager::TimeMode,
    elapsed_ticks: i64,
    tick_remainder: f64,
    auto_fired: bool,
    auto_fired_total: i64,
}

impl Default for TurnClock {
    fn default() -> Self {
        TurnClock::new(5) // TimerInf
    }
}

impl TurnClock {
    /// Creates a turn clock for `time_mode` (`0 = Timer30s .. 4 = Timer5m, 5 = TimerInf`).
    pub fn new(time_mode: u8) -> Self {
        TurnClock {
            time_mode: time_mode_at(time_mode),
            elapsed_ticks: 0,
            tick_remainder: 0.0,
            auto_fired: false,
            auto_fired_total: 0,
        }
    }

    /// Updates `time_mode` and resets the current turn timer.
    pub fn set_time_mode(&mut self, time_mode: u8) {
        self.time_mode = time_mode_at(time_mode);
        self.restart();
    }

    /// Resets elapsed ticks and clears the per-turn auto-fire latch.
    pub fn restart(&mut self) {
        self.elapsed_ticks = 0;
        self.tick_remainder = 0.0;
        self.auto_fired = false;
    }

    /// Returns the turn duration in 60 Hz ticks, or `None` for `TimerInf`.
    pub fn turn_duration_ticks(&self) -> Option<i64> {
        self.time_mode
            .seconds()
            .map(|s| s as i64 * crate::graphwar_tick_handler::TICKS_PER_SECOND)
    }

    /// Returns the deadline tick relative to the start of the turn.
    pub fn end_of_turn_tick(&self) -> Option<i64> {
        self.turn_duration_ticks()
    }

    /// Advances the clock by `seconds` (accumulating fractional 60 Hz ticks) and returns total elapsed ticks.
    pub fn advance(&mut self, seconds: f64) -> i64 {
        if seconds > 0.0 {
            self.tick_remainder += seconds * crate::graphwar_tick_handler::TICKS_PER_SECOND as f64;
            let whole = self.tick_remainder.floor();
            self.tick_remainder -= whole;
            self.elapsed_ticks += whole as i64;
        }
        self.elapsed_ticks
    }

    /// Returns remaining seconds clamped to `0.0`, or `None` for `TimerInf`.
    pub fn seconds_left(&self) -> Option<f64> {
        let total = self.turn_duration_ticks()? as f64;
        Some(
            ((total - self.elapsed_ticks as f64)
                / crate::graphwar_tick_handler::TICKS_PER_SECOND as f64)
                .max(0.0),
        )
    }

    /// Returns elapsed whole ticks in the current turn.
    pub fn elapsed_ticks(&self) -> i64 {
        self.elapsed_ticks
    }

    /// Evaluates whether the turn should auto-fire given `in_flight` and `running` match flags.
    pub fn decide(&mut self, in_flight: bool, running: bool) -> TurnAction {
        if self.auto_fired {
            return TurnAction::Nothing;
        }
        let state = if !running {
            crate::graphwar_game_state_manager::GraphwarGameState::EndingGame
        } else if in_flight {
            crate::graphwar_game_state_manager::GraphwarGameState::ExecutingResults
        } else {
            crate::graphwar_game_state_manager::GraphwarGameState::WaitingForFunctions
        };
        let waiting = running && !in_flight;
        if crate::turnstate::should_auto_fire(
            state,
            self.elapsed_ticks,
            self.end_of_turn_tick(),
            waiting,
        ) {
            self.auto_fired = true;
            self.auto_fired_total += 1;
            TurnAction::AutoFire
        } else {
            TurnAction::Nothing
        }
    }

    /// Returns the cumulative count of auto-fires triggered by this clock.
    pub fn auto_fired_total(&self) -> i64 {
        self.auto_fired_total
    }

    /// Captures a read-only [`ClockSnapshot`] of the current turn timer state.
    pub fn snapshot(&self) -> ClockSnapshot {
        ClockSnapshot {
            time_mode: self.time_mode as u8,
            duration_ticks: self.turn_duration_ticks(),
            elapsed_ticks: self.elapsed_ticks,
            seconds_left: self.seconds_left(),
            auto_fired: self.auto_fired,
            auto_fired_total: self.auto_fired_total,
        }
    }
}

/// Read-only snapshot of [`TurnClock`].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ClockSnapshot {
    pub time_mode: u8,
    pub duration_ticks: Option<i64>,
    pub elapsed_ticks: i64,
    pub seconds_left: Option<f64>,
    pub auto_fired: bool,
    pub auto_fired_total: i64,
}

fn time_mode_at(index: u8) -> crate::graphwar_mode_manager::TimeMode {
    use crate::graphwar_mode_manager::TimeMode;
    match index {
        0 => TimeMode::Timer30s,
        1 => TimeMode::Timer1m,
        2 => TimeMode::Timer2m,
        3 => TimeMode::Timer3m,
        4 => TimeMode::Timer5m,
        _ => TimeMode::TimerInf,
    }
}

/// Countdown gate delaying bot shots in standalone UI flow tests.
#[derive(Debug, Clone)]
pub struct BotTurn {
    think_seconds: f64,
    think_left: f64,
}

impl Default for BotTurn {
    fn default() -> Self {
        BotTurn::new(0.6)
    }
}

impl BotTurn {
    /// Creates an unarmed bot turn gate with delay `think_seconds`.
    pub fn new(think_seconds: f64) -> Self {
        BotTurn {
            think_seconds,
            think_left: -1.0,
        }
    }

    /// Arms the countdown for a new bot turn.
    pub fn arm(&mut self) {
        self.think_left = self.think_seconds;
    }

    /// Cancels any active bot turn countdown.
    pub fn disarm(&mut self) {
        self.think_left = -1.0;
    }

    pub fn think_seconds(&self) -> f64 {
        self.think_seconds
    }

    pub fn think_left(&self) -> f64 {
        self.think_left
    }

    pub fn armed(&self) -> bool {
        self.think_left >= 0.0
    }

    /// Advances the countdown by `delta` when `can_fire` is `true`, returning `true` once when ready to fire.
    pub fn tick(&mut self, delta: f64, can_fire: bool) -> bool {
        if !self.armed() || !can_fire {
            return false;
        }
        self.think_left -= delta;
        if self.think_left <= 0.0 {
            self.think_left = -1.0;
            return true;
        }
        false
    }
}

/// Builds a linear expression `"{slope:.6}*x"` aiming from `shooter` toward the first living enemy in `others`.
pub fn bot_aim_expression(
    shooter: (f64, f64, i64),
    others: &[(f64, f64, i64, bool)],
) -> String {
    for (x, y, team, alive) in others {
        if !*alive || *team == shooter.2 {
            continue;
        }
        if (*x - shooter.0).abs() < f64::EPSILON && (*y - shooter.1).abs() < f64::EPSILON {
            continue;
        }
        let dx = *x - shooter.0;
        if dx.abs() < 0.000001 {
            return "0".to_string();
        }
        return format!("{:.6}*x", (*y - shooter.1) / dx);
    }
    "0".to_string()
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_play_screen_control__tests.rs"]
mod tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_play_screen_control__lifecycle_tests.rs"]
mod lifecycle_tests;

/// Host abstraction for toggling visibility across the five play/replay layout widgets.
pub trait WidgetSink {
    /// Handle to a looked-up UI node.
    type Node: Copy;

    /// Looks up a child widget by `name`; returning `None` triggers an unwrap panic matching the original controller.
    fn get_node(&mut self, name: &str) -> Option<Self::Node>;

    /// Upcasts `node` to `CanvasItem`.
    fn upcast_ref(&mut self, node: Self::Node) -> Self::Node;

    /// Sets the visibility flag on `node`.
    fn set_flag(&mut self, node: Self::Node, value: bool);
}

fn apply_widget_flags<S>(sink: &mut S, mode: UiMode) -> usize
where
    S: WidgetSink + ?Sized,
{
    let mut n = 0;
    for (name, value) in mode.widgets() {
        let node = sink.get_node(name).unwrap_or_else(|| panic!("{MSG_NO_NODE}"));
        let node = sink.upcast_ref(node);
        sink.set_flag(node, value);
        n += 1;
    }
    n
}

/// Standard `Option::unwrap` message used when a required play-screen widget node is missing.
pub const MSG_NO_NODE: &str = "called `Option::unwrap()` on a `None` value";

/// Initial `last_game_state` sentinel (`7`, outside `0..=5`) forcing a refresh on the first `process` frame.
pub const INITIAL_LAST_GAME_STATE: u8 = 7;
/// `z_index` assigned to `ViewFunctionsLabel` during initialization.
pub const VIEW_FUNCTIONS_LABEL_Z_INDEX: i32 = 10;
/// Nanosecond tick-override sentinel (`1_000_000_000` ns = 1 s) indicating a paused replay clock.
pub const PAUSED_TICK_SENTINEL: u32 = 1_000_000_000;
/// Five-space placeholder displayed in `TimerLabel` when neither a turn timer nor a turn limit is active.
pub const TIMER_BLANK_TEXT: &str = "     ";
/// `GameState::WaitingForFunctions` discriminant byte.
pub const WAITING_FOR_FUNCTIONS_STATE: u8 = 2;
/// `FunctionMode::DiffEqFunction` discriminant byte.
pub const DIFF_EQ_FUNCTION_MODE: u8 = 1;
/// Fallback normalized RGBA color `(50/255, 50/255, 50/255, 1.0)` when a player has no entry in `ColorManager`.
pub const DEFAULT_ENTRY_COLOR: [f32; 4] = [50.0 / 255.0, 50.0 / 255.0, 50.0 / 255.0, 1.0];

/// Play-screen UI state machine managing function overlay visibility, soldier name tags, and dirty refresh flags.
#[derive(Debug)]
pub struct GraphwarPlayScreenControl {
    /// Weak self-handle captured by backend event subscription closures.
    weak_self: std::rc::Weak<std::cell::RefCell<Self>>,
    /// Optional scheduled tick at or after which `ViewFunctionsLabel` refreshes.
    pub refresh_tick: Option<u32>,
    /// Two-state toggle controlling whether current/historical functions are shown in `ViewFunctionsLabel`.
    pub view_functions: bool,
    /// Toggle controlling whether soldier name labels are shown on the board.
    pub show_names: bool,
    /// Dirty flag set when `view_functions` is toggled.
    pub view_functions_toggle_dirty: bool,
    /// Dirty flag set when `function_info_event` or `function_fire_event` arrives.
    pub function_event_dirty: bool,
    /// Game state discriminant observed during the previous `ViewFunctionsLabel` refresh.
    pub last_game_state: u8,
}

impl Default for GraphwarPlayScreenControl {
    fn default() -> Self {
        Self {
            weak_self: std::rc::Weak::new(),
            refresh_tick: None,
            view_functions: false,
            show_names: true,
            view_functions_toggle_dirty: false,
            function_event_dirty: false,
            last_game_state: INITIAL_LAST_GAME_STATE,
        }
    }
}

impl GraphwarPlayScreenControl {
    /// Creates a new play-screen controller, synchronizes initial button icons, and subscribes to function events on `backend`.
    pub fn new(
        backend: &mut crate::graphwar_backend::GraphwarBackend,
        buttons: &mut impl ButtonIconSink,
    ) -> std::rc::Rc<std::cell::RefCell<Self>> {
        use crate::weak_caller::WeakCaller;
        use std::cell::RefCell;
        use std::rc::Rc;
        let control = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                weak_self: weak.clone(),
                ..Self::default()
            })
        });
        Self::update_view_function_button_texture(
            buttons,
            u8::from(control.borrow().view_functions),
        );
        Self::update_names_button_texture(buttons, u8::from(control.borrow().show_names));
        let info = control.borrow().weak_self.clone();
        backend.subscribe_to_event(SUBSCRIBED_SIGNALS[0], move |event| {
            WeakCaller::call(info.clone(), |screen, _| screen.on_function_event(), event);
        });
        let fire = control.borrow().weak_self.clone();
        backend.subscribe_to_event(SUBSCRIBED_SIGNALS[1], move |event| {
            WeakCaller::call(fire.clone(), |screen, _| screen.on_function_event(), event);
        });
        control
    }

    /// Marks `ViewFunctionsLabel` dirty upon receiving `function_info_event` or `function_fire_event`.
    pub fn on_function_event(&mut self) {
        self.function_event_dirty = true;
    }

    /// Flips `self.show_names` and updates the `ShowNames` button icon.
    pub fn toggle_names<S>(&mut self, sink: &mut S) -> bool
    where
        S: ButtonIconSink + ?Sized,
    {
        self.show_names = !self.show_names;
        Self::update_names_button_texture(sink, u8::from(self.show_names));
        self.show_names
    }

    /// Flips `self.view_functions`, updates the `ViewFunctionButton` icon, and marks the overlay dirty.
    pub fn toggle_view_functions<S>(&mut self, sink: &mut S) -> bool
    where
        S: ButtonIconSink + ?Sized,
    {
        self.view_functions = !self.view_functions;
        Self::update_view_function_button_texture(sink, u8::from(self.view_functions));
        self.view_functions_toggle_dirty = true;
        self.view_functions
    }

    /// Populates `EndGamePopUp` banner labels and winning player/target/tie icons for the finished match result.
    pub fn update_end_game_pop_up<H>(&self, host: &mut H) -> Option<EndGamePopUpResult>
    where
        H: EndGamePopUpHost + ?Sized,
    {
        let team_label = host
            .get_node_by_name_rec(VICTORY_LABELS[0])
            .expect("TeamVictoryLabel");
        let self_label = host
            .get_node_by_name_rec(VICTORY_LABELS[1])
            .expect("SelfVictoryLabel");

        let overview = host.team_overview();
        let winner = host.game_result()?;
        let (team_text, self_text) = end_game_banner_texts(winner, overview);
        host.set_label_text(team_label, team_text);
        host.set_label_text(self_label, self_text);

        // Reset slots 1..=10 by hiding each container and clearing all three icon textures.
        let mut slots_reset = 0usize;
        for slot in 1..=VICTORY_SLOT_COUNT {
            let container_name = format!("{}{}", VICTORY_SLOT_PREFIX, slot);
            let container = host
                .get_node_by_name_rec(&container_name)
                .expect("VictoryPlayerContainer{1..=10}");
            let skin = host
                .get_child_icon(container, VICTORY_ICON_NODES[0])
                .expect("SkinIcon");
            let face = host
                .get_child_icon(container, VICTORY_ICON_NODES[1])
                .expect("FaceIcon");
            let hat = host
                .get_child_icon(container, VICTORY_ICON_NODES[2])
                .expect("HatIcon");
            host.set_visible(container, false);
            host.clear_texture(skin);
            host.clear_texture(face);
            host.clear_texture(hat);
            slots_reset += 1;
        }

        let mut slot_index: u32 = 1;
        let mut added_any = false;
        let mut victory_icons_added = Vec::new();
        let mut used_position_fallback = false;
        let mut tie_icon_added = false;

        // First pass: populate winning players from PlayerManager (or show tie icon immediately on Draw).
        for player_id in host.player_ids() {
            let Some(team) = host.team_of(player_id) else {
                continue;
            };
            match winner {
                GraphwarGameResult::Team1 => {
                    if team == 0 {
                        let mut adapter = EndGameVictoryAdapter {
                            host,
                            last_container: None,
                        };
                        Self::add_player_victory_icon(&mut adapter, player_id, slot_index);
                        victory_icons_added.push((player_id, slot_index));
                        slot_index += 1;
                        added_any = true;
                    }
                }
                GraphwarGameResult::Team2 => {
                    if team == 1 {
                        let mut adapter = EndGameVictoryAdapter {
                            host,
                            last_container: None,
                        };
                        Self::add_player_victory_icon(&mut adapter, player_id, slot_index);
                        victory_icons_added.push((player_id, slot_index));
                        slot_index += 1;
                        added_any = true;
                    }
                }
                GraphwarGameResult::Draw => {
                    let mut adapter = EndGameTieAdapter {
                        host,
                        container: None,
                    };
                    self.add_tie_icon(&mut adapter);
                    tie_icon_added = true;
                    return Some(EndGamePopUpResult {
                        team_text,
                        self_text,
                        slots_reset,
                        victory_icons_added,
                        used_position_fallback,
                        tie_icon_added,
                    });
                }
            }
        }

        // Fallback pass: if no winning player matched (e.g. target-only level won by Team2), scan PlanePosManager entities.
        if !added_any {
            used_position_fallback = true;
            for entity_id in host.all_position_entity_ids() {
                let Some(team) = host.team_of(entity_id) else {
                    continue;
                };
                match winner {
                    GraphwarGameResult::Team1 => {
                        if team == 0 {
                            let mut adapter = EndGameVictoryAdapter {
                                host,
                                last_container: None,
                            };
                            Self::add_player_victory_icon(&mut adapter, entity_id, slot_index);
                            victory_icons_added.push((entity_id, slot_index));
                            break;
                        }
                    }
                    GraphwarGameResult::Team2 => {
                        if team == 1 {
                            let mut adapter = EndGameVictoryAdapter {
                                host,
                                last_container: None,
                            };
                            Self::add_player_victory_icon(&mut adapter, entity_id, slot_index);
                            victory_icons_added.push((entity_id, slot_index));
                            break;
                        }
                    }
                    GraphwarGameResult::Draw => {
                        let mut adapter = EndGameTieAdapter {
                            host,
                            container: None,
                        };
                        self.add_tie_icon(&mut adapter);
                        tie_icon_added = true;
                        break;
                    }
                }
            }
        }

        Some(EndGamePopUpResult {
            team_text,
            self_text,
            slots_reset,
            victory_icons_added,
            used_position_fallback,
            tie_icon_added,
        })
    }
    /// Shows `VictoryPlayerContainer{index}` and applies cached skin, face, and hat textures for `graphics_id`.
    pub fn add_player_victory_icon<S>(sink: &mut S, graphics_id: u32, index: u32) -> usize
    where
        S: VictoryIconSink + ?Sized,
    {
        let container_name = format!("{}{}", VICTORY_SLOT_PREFIX, index);
        let container = sink
            .get_node_by_name_rec(&container_name)
            .expect("VictoryPlayerContainer{n}");
        let mut icons = [None; 3];
        for (i, name) in VICTORY_ICON_NODES.iter().enumerate() {
            icons[i] = Some(
                sink.get_node_by_name_rec(name)
                    .unwrap_or_else(|| panic!("{}", name)),
            );
        }
        sink.set_visible(container, true);
        let mut applied = 0;
        for (i, kind) in VictoryTextureKind::ALL.iter().enumerate() {
            let node = icons[i].expect("icon node");
            if !sink.has_cached_texture(*kind, graphics_id) {
                continue;
            }
            let Some(texture) = sink.get_texture(*kind, graphics_id) else {
                continue;
            };
            sink.call_set_texture(node, texture);
            applied += 1;
        }
        applied
    }
}

/// Ordered icon child node names inside each `VictoryPlayerContainer{index}` slot.
pub const VICTORY_ICON_NODES: [&str; 3] = ["SkinIcon", "FaceIcon", "HatIcon"];

/// Prefix used to format 1-based victory avatar container names (`"VictoryPlayerContainer{index}"`).
pub const VICTORY_SLOT_PREFIX: &str = "VictoryPlayerContainer";

/// Dynamic Godot method name invoked to assign a texture to victory icon nodes.
pub const ICON_SET_TEXTURE: &str = "set_texture";

/// Cosmetic texture layer applied to a victory avatar slot.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum VictoryTextureKind {
    Skin,
    Face,
    Hat,
}

impl VictoryTextureKind {
    /// All three cosmetic layers in application order (`Skin`, `Face`, `Hat`).
    pub const ALL: [VictoryTextureKind; 3] = [
        VictoryTextureKind::Skin,
        VictoryTextureKind::Face,
        VictoryTextureKind::Hat,
    ];
}

/// Host abstraction for populating a single `VictoryPlayerContainer{index}` avatar slot.
pub trait VictoryIconSink {
    type Node: Copy;
    type Texture: Copy;

    /// Recursively finds a descendant node by `name`.
    fn get_node_by_name_rec(&mut self, name: &str) -> Option<Self::Node>;
    /// Sets `CanvasItem` visibility on `node`.
    fn set_visible(&mut self, node: Self::Node, visible: bool);
    /// Returns `true` if the texture loader holds a cached entry for `(kind, graphics_id)`.
    fn has_cached_texture(&self, kind: VictoryTextureKind, graphics_id: u32) -> bool;
    /// Resolves the texture handle for `(kind, graphics_id)`.
    fn get_texture(&mut self, kind: VictoryTextureKind, graphics_id: u32) -> Option<Self::Texture>;
    /// Invokes `set_texture` on `node` with `texture`.
    fn call_set_texture(&mut self, node: Self::Node, texture: Self::Texture);
}

/// Host abstraction for updating the `ShowNames` and `ViewFunctionButton` icons.
pub trait ButtonIconSink {
    type Texture: Copy;

    /// Returns `true` if `table` contains no loaded icons.
    fn icon_table_is_empty(&self, table: IconTable) -> bool;
    /// Looks up the icon texture in `table` for boolean key `index` (`0` or `1`).
    fn icon_for_index(&mut self, table: IconTable, index: u8) -> Option<Self::Texture>;
    /// Assigns `icon` to `button`.
    fn set_button_icon(&mut self, button: ButtonSlot, icon: Self::Texture);
}

/// Texture lookup table selector for play-screen toggle buttons.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum IconTable {
    Names,
    ViewFunction,
}

/// Target toggle button slot on the play screen.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ButtonSlot {
    Names,
    ViewFunction,
}

impl GraphwarPlayScreenControl {
    /// Makes `VictoryPlayerContainer1` visible and sets its `SkinIcon` texture to `res://empty_set.svg`.
    pub fn add_tie_icon<S>(&self, sink: &mut S) -> bool
    where
        S: TieIconSink + ?Sized,
    {
        let container = sink
            .get_node_by_name_rec(TIE_SLOT_CONTAINER)
            .expect("VictoryPlayerContainer1");
        let skin_icon = sink
            .get_node_by_name_rec(VICTORY_ICON_NODES[0])
            .expect("SkinIcon");
        sink.set_visible(container, true);
        if let Some(tex) = sink.empty_set_texture() {
            sink.call_set_texture(skin_icon, tex);
            true
        } else {
            false
        }
    }
    /// Synchronizes `TimerLabel`, `ViewFunctionsLabel` (pending + reverse-chronological history), `PlayPauseButton`, and `YButton` when a game client is active.
    pub fn process<H>(&mut self, host: &mut H) -> ProcessReport
    where
        H: PlayScreenProcessHost + ?Sized,
    {
        let mut report = ProcessReport::default();
        if !host.has_game_client() {
            return report;
        }
        report.ran = true;

        // --- Section A: TimerLabel ---
        let now_tick = host.now_tick();
        let timer_text = format_timer_label(
            now_tick,
            host.end_of_turn_tick(),
            host.turn_limit(),
            host.turn_count(),
        );
        host.set_timer_text(&timer_text);
        report.timer_text = Some(timer_text);

        // --- Section B: ViewFunctionsLabel ---
        let game_state = host.game_state();
        let refresh_due = self.refresh_tick.is_some_and(|t| now_tick >= t);
        let dirty = self.function_event_dirty
            || game_state != self.last_game_state
            || self.view_functions_toggle_dirty
            || refresh_due;

        if dirty {
            report.view_functions_refreshed = true;
            self.last_game_state = game_state;
            self.view_functions_toggle_dirty = false;
            self.function_event_dirty = false;

            let mut rt = ProcessRichTextAdapter(host);
            Self::clear_state(&mut rt);

            if self.view_functions {
                let is_derivative = host.function_mode() == DIFF_EQ_FUNCTION_MODE;

                if game_state == WAITING_FOR_FUNCTIONS_STATE {
                    let soldiers = host.current_turn_soldiers();
                    for sid in soldiers {
                        let Some(owner) = host.soldier_owner(sid) else {
                            continue;
                        };
                        let Some(fn_text) = host.function_text(sid) else {
                            continue;
                        };
                        let Some(name) = host.player_name(owner) else {
                            continue;
                        };
                        let color = rgb_to_entry_color(host.player_color(owner));
                        let mut rt = ProcessRichTextAdapter(host);
                        Self::append_function_entry(&mut rt, name, fn_text, is_derivative, color);
                        report.pending_entries_appended += 1;
                    }
                }

                // Append recorded history in reverse chronological order across all game states.
                let history_snapshot: Vec<crate::function_history_recorder::FunctionData> =
                    host.function_history().to_vec();
                for entry in history_snapshot.into_iter().rev() {
                    let Some(name) = host.player_name(entry.player_id) else {
                        continue;
                    };
                    let color = rgb_to_entry_color(host.player_color(entry.player_id));
                    let mut rt = ProcessRichTextAdapter(host);
                    Self::append_function_entry(&mut rt, name, entry.text, is_derivative, color);
                    report.history_entries_appended += 1;
                }
            }
        }

        // --- Section C: PlayPauseButton ---
        let desired_icon = if play_pause_is_paused(host.tick_override_nanos()) {
            PlayPauseIcon::Play
        } else {
            PlayPauseIcon::Pause
        };
        if host.current_play_pause_icon() != Some(desired_icon) {
            host.set_play_pause_icon(desired_icon);
            report.play_pause_icon_updated = Some(desired_icon);
        }

        // --- Section D: YButton ---
        let desired_disabled = y_button_disabled_for_function_mode(host.function_mode());
        if host.y_button_is_disabled() != desired_disabled {
            host.set_y_button_disabled(desired_disabled);
            report.y_button_disabled_updated = Some(desired_disabled);
        }

        report
    }

    /// Switches the five layout widgets to replay mode (`(false, false, false, true, true)`).
    pub fn enable_replay_buttons<S>(sink: &mut S) -> usize
    where
        S: WidgetSink + ?Sized,
    {
        apply_widget_flags(sink, UiMode::Replay)
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_play_screen_control__victory_icon_tests.rs"]
mod victory_icon_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_play_screen_control__f3_landing_tests.rs"]
mod f3_landing_tests;

/// Host abstraction for clearing `ViewFunctionsLabel`.
pub trait DebugLabelSink {
    /// Handle to the `RichTextLabel` widget.
    type Label: Copy;

    /// Returns the `ViewFunctionsLabel` handle.
    fn debug_text_label(&mut self) -> Self::Label;

    /// Calls `RichTextLabel::clear` on `label`.
    fn rich_text_clear(&mut self, label: Self::Label);
}

impl GraphwarPlayScreenControl {
    /// Clears `ViewFunctionsLabel`.
    pub fn clear_state<S>(sink: &mut S) -> usize
    where
        S: DebugLabelSink + ?Sized,
    {
        let label = sink.debug_text_label();
        sink.rich_text_clear(label);
        1
    }
}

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

/// Host abstraction for rich-text style stack and text append calls on `ViewFunctionsLabel`.
pub trait RichTextDebugSink {
    type Label: Copy;

    fn debug_text_label(&mut self) -> Self::Label;
    fn push_color(&mut self, label: Self::Label, color: [f32; 4]);
    fn get_size(&mut self, label: Self::Label) -> (f32, f32);
    fn push_font_size(&mut self, label: Self::Label, size: i32);
    fn push_outline_size(&mut self, label: Self::Label, size: i32);
    fn push_outline_color(&mut self, label: Self::Label, color: [f32; 4]);
    fn append_text(&mut self, label: Self::Label, text: &str);
    fn pop(&mut self, label: Self::Label);
}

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

impl GraphwarPlayScreenControl {
    /// Appends a white outlined status/debug line to `ViewFunctionsLabel` (popping 3 of the 4 pushed style tags).
    pub fn append_debug_text<S>(&self, sink: &mut S, text: String)
    where
        S: RichTextDebugSink + ?Sized,
    {
        let label = sink.debug_text_label();
        sink.push_color(label, DEBUG_TEXT_COLOR);
        let (width, _height) = sink.get_size(label);
        sink.push_font_size(label, font_size_for_width(width));
        sink.push_outline_size(label, OUTLINE_SIZE);
        sink.push_outline_color(label, DEBUG_OUTLINE_COLOR);
        sink.append_text(label, &text);
        sink.append_text(label, NEWLINE);
        for _ in 0..DEBUG_TEXT_POPS {
            sink.pop(label);
        }
    }

    /// Appends a player's colored, outlined function entry (`"{name}: f(x) = ..."` or `"dy/dx = ..."`) to `ViewFunctionsLabel`.
    pub fn append_function_entry<S>(
        sink: &mut S,
        mut entry_label: String,
        function_text: String,
        is_derivative: bool,
        color: [f32; 4],
    ) where
        S: RichTextDebugSink + ?Sized,
    {
        let label = sink.debug_text_label();
        sink.push_color(label, color);
        let (width, _height) = sink.get_size(label);
        sink.push_font_size(label, font_size_for_width(width));
        sink.push_outline_size(label, OUTLINE_SIZE);
        sink.push_outline_color(label, DEBUG_OUTLINE_COLOR);
        entry_label.push_str(ENTRY_LABEL_SUFFIX);
        sink.append_text(label, &entry_label);
        sink.append_text(
            label,
            if is_derivative {
                DERIVATIVE_PREFIX
            } else {
                FUNCTION_PREFIX
            },
        );
        let wrapped = wrap_operators_with_zero_width_space(&function_text);
        sink.append_text(label, &wrapped);
        sink.append_text(label, NEWLINE);
        for _ in 0..FUNCTION_ENTRY_POPS {
            sink.pop(label);
        }
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_play_screen_control__append_text_tests.rs"]
mod append_text_tests;

/// Host abstraction for [`GraphwarPlayScreenControl::add_tie_icon`].
pub trait TieIconSink {
    type Node: Copy;
    type Texture: Copy;

    fn get_node_by_name_rec(&mut self, name: &str) -> Option<Self::Node>;
    fn set_visible(&mut self, node: Self::Node, visible: bool);
    fn empty_set_texture(&mut self) -> Option<Self::Texture>;
    fn call_set_texture(&mut self, node: Self::Node, texture: Self::Texture);
}

pub use crate::graphwar_draw_util::TeamOverview;

/// Player summary row used to compute [`TeamOverview`] in offline end-game popup tests.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EndGamePlayer {
    pub player_id: u32,
    pub connection_id: u32,
    pub team: Option<u8>,
    pub is_bot: bool,
}

/// Computes local human team presence from `players` and `local_connection_id`.
pub fn compute_team_overview(
    players: &[EndGamePlayer],
    local_connection_id: Option<u32>,
    current_turn_players: &[u32],
) -> TeamOverview {
    use crate::graphwar_team_manager::GraphwarTeam;
    let mut out = TeamOverview::default();
    for p in players {
        if p.is_bot || local_connection_id != Some(p.connection_id) {
            continue;
        }
        let team = p.team.and_then(GraphwarTeam::from_byte);
        out.include_local(team, current_turn_players.contains(&p.player_id));
    }
    out
}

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

/// Host abstraction providing node lookups, texture operations, and manager queries for [`GraphwarPlayScreenControl::update_end_game_pop_up`].
pub trait EndGamePopUpHost {
    type Node: Copy;
    type Texture: Copy;

    fn get_node_by_name_rec(&mut self, name: &str) -> Option<Self::Node>;
    fn get_child_icon(&mut self, container: Self::Node, name: &str) -> Option<Self::Node> {
        let _ = container;
        self.get_node_by_name_rec(name)
    }
    fn set_label_text(&mut self, label: Self::Node, text: &str);
    fn set_visible(&mut self, node: Self::Node, visible: bool);
    fn clear_texture(&mut self, node: Self::Node);
    fn call_set_texture(&mut self, node: Self::Node, texture: Self::Texture);
    fn has_cached_texture(&self, kind: VictoryTextureKind, entity_id: u32) -> bool;
    fn get_texture(&mut self, kind: VictoryTextureKind, entity_id: u32) -> Option<Self::Texture>;
    fn empty_set_texture(&mut self) -> Option<Self::Texture>;

    fn team_overview(&self) -> TeamOverview;
    fn game_result(&self) -> Option<GraphwarGameResult>;
    fn player_ids(&self) -> Vec<u32>;
    fn all_position_entity_ids(&self) -> Vec<u32>;
    fn team_of(&self, entity_id: u32) -> Option<u8>;
}

/// Summary of nodes and icons updated by [`GraphwarPlayScreenControl::update_end_game_pop_up`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EndGamePopUpResult {
    pub team_text: &'static str,
    pub self_text: &'static str,
    pub slots_reset: usize,
    pub victory_icons_added: Vec<(u32, u32)>,
    pub used_position_fallback: bool,
    pub tie_icon_added: bool,
}

struct EndGameTieAdapter<'a, H: EndGamePopUpHost + ?Sized> {
    host: &'a mut H,
    container: Option<H::Node>,
}

impl<H: EndGamePopUpHost + ?Sized> TieIconSink for EndGameTieAdapter<'_, H> {
    type Node = H::Node;
    type Texture = H::Texture;

    fn get_node_by_name_rec(&mut self, name: &str) -> Option<Self::Node> {
        if name == TIE_SLOT_CONTAINER {
            let node = self.host.get_node_by_name_rec(name);
            self.container = node;
            node
        } else if let Some(container) = self.container {
            self.host.get_child_icon(container, name)
        } else {
            self.host.get_node_by_name_rec(name)
        }
    }

    fn set_visible(&mut self, node: Self::Node, visible: bool) {
        self.host.set_visible(node, visible);
    }

    fn empty_set_texture(&mut self) -> Option<Self::Texture> {
        self.host.empty_set_texture()
    }

    fn call_set_texture(&mut self, node: Self::Node, texture: Self::Texture) {
        self.host.call_set_texture(node, texture);
    }
}

struct EndGameVictoryAdapter<'a, H: EndGamePopUpHost + ?Sized> {
    host: &'a mut H,
    last_container: Option<H::Node>,
}

impl<H: EndGamePopUpHost + ?Sized> VictoryIconSink for EndGameVictoryAdapter<'_, H> {
    type Node = H::Node;
    type Texture = H::Texture;

    fn get_node_by_name_rec(&mut self, name: &str) -> Option<Self::Node> {
        if name.starts_with(VICTORY_SLOT_PREFIX) {
            let node = self.host.get_node_by_name_rec(name);
            self.last_container = node;
            node
        } else if let Some(container) = self.last_container {
            self.host.get_child_icon(container, name)
        } else {
            self.host.get_node_by_name_rec(name)
        }
    }

    fn set_visible(&mut self, node: Self::Node, visible: bool) {
        self.host.set_visible(node, visible);
    }

    fn has_cached_texture(&self, kind: VictoryTextureKind, graphics_id: u32) -> bool {
        self.host.has_cached_texture(kind, graphics_id)
    }

    fn get_texture(&mut self, kind: VictoryTextureKind, graphics_id: u32) -> Option<Self::Texture> {
        self.host.get_texture(kind, graphics_id)
    }

    fn call_set_texture(&mut self, node: Self::Node, texture: Self::Texture) {
        self.host.call_set_texture(node, texture);
    }
}

impl GraphwarPlayScreenControl {

    /// Switches the five layout widgets to live play mode (`(true, true, true, false, false)`).
    pub fn disable_replay_buttons<S>(sink: &mut S) -> usize
    where
        S: WidgetSink + ?Sized,
    {
        apply_widget_flags(sink, UiMode::Play)
    }

    /// Updates the `ViewFunctionButton` icon for `icon_index`, returning `true` if an icon was applied.
    pub fn update_view_function_button_texture<S>(sink: &mut S, icon_index: u8) -> bool
    where
        S: ButtonIconSink + ?Sized,
    {
        if sink.icon_table_is_empty(IconTable::ViewFunction) {
            return false;
        }
        let Some(icon) = sink.icon_for_index(IconTable::ViewFunction, icon_index) else {
            return false;
        };
        sink.set_button_icon(ButtonSlot::ViewFunction, icon);
        true
    }
}

/// Target icon state for `PlayPauseButton` during replay playback.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PlayPauseIcon {
    /// Paused (`tick_override_nanos == 1_000_000_000`): display `play_option.svg`.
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

/// Returns `true` when `tick_override_nanos` equals [`PAUSED_TICK_SENTINEL`].
pub const fn play_pause_is_paused(tick_override_nanos: u32) -> bool {
    tick_override_nanos == PAUSED_TICK_SENTINEL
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

/// Host abstraction providing state queries and UI widget setters for [`GraphwarPlayScreenControl::process`].
pub trait PlayScreenProcessHost {
    type Label: Copy;

    /// Returns `true` when `GraphwarBackend` currently holds an active `GraphwarGameClient`.
    fn has_game_client(&self) -> bool;

    // --- Section A: TimerLabel ---
    fn now_tick(&self) -> u32;
    fn end_of_turn_tick(&self) -> Option<u32>;
    fn turn_limit(&self) -> Option<u32>;
    fn turn_count(&self) -> u32;
    fn set_timer_text(&mut self, text: &str);

    // --- Section B: ViewFunctionsLabel ---
    fn game_state(&self) -> u8;
    fn function_mode(&self) -> u8;
    fn current_turn_soldiers(&self) -> Vec<u32>;
    fn soldier_owner(&self, soldier_id: u32) -> Option<u32>;
    fn function_text(&self, soldier_id: u32) -> Option<String>;
    fn player_name(&self, player_id: u32) -> Option<String>;
    fn player_color(&self, player_id: u32) -> Option<[u8; 3]>;
    fn function_history(&self) -> &[crate::function_history_recorder::FunctionData];

    fn view_functions_label(&mut self) -> Self::Label;
    fn rich_text_clear(&mut self, label: Self::Label);
    fn rich_text_push_color(&mut self, label: Self::Label, color: [f32; 4]);
    fn rich_text_get_size(&mut self, label: Self::Label) -> (f32, f32);
    fn rich_text_push_font_size(&mut self, label: Self::Label, size: i32);
    fn rich_text_push_outline_size(&mut self, label: Self::Label, size: i32);
    fn rich_text_push_outline_color(&mut self, label: Self::Label, color: [f32; 4]);
    fn rich_text_append_text(&mut self, label: Self::Label, text: &str);
    fn rich_text_pop(&mut self, label: Self::Label);

    // --- Section C: PlayPauseButton ---
    fn tick_override_nanos(&self) -> u32;
    fn current_play_pause_icon(&self) -> Option<PlayPauseIcon>;
    fn set_play_pause_icon(&mut self, icon: PlayPauseIcon);

    // --- Section D: YButton ---
    fn y_button_is_disabled(&self) -> bool;
    fn set_y_button_disabled(&mut self, disabled: bool);
}

/// Per-frame diagnostic summary returned by [`GraphwarPlayScreenControl::process`].
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ProcessReport {
    pub ran: bool,
    pub timer_text: Option<String>,
    pub view_functions_refreshed: bool,
    pub pending_entries_appended: usize,
    pub history_entries_appended: usize,
    pub play_pause_icon_updated: Option<PlayPauseIcon>,
    pub y_button_disabled_updated: Option<bool>,
}

struct ProcessRichTextAdapter<'a, H: ?Sized>(&'a mut H);

impl<H: PlayScreenProcessHost + ?Sized> DebugLabelSink for ProcessRichTextAdapter<'_, H> {
    type Label = H::Label;

    fn debug_text_label(&mut self) -> Self::Label {
        self.0.view_functions_label()
    }

    fn rich_text_clear(&mut self, label: Self::Label) {
        self.0.rich_text_clear(label);
    }
}

impl<H: PlayScreenProcessHost + ?Sized> RichTextDebugSink for ProcessRichTextAdapter<'_, H> {
    type Label = H::Label;

    fn debug_text_label(&mut self) -> Self::Label {
        self.0.view_functions_label()
    }

    fn push_color(&mut self, label: Self::Label, color: [f32; 4]) {
        self.0.rich_text_push_color(label, color);
    }

    fn get_size(&mut self, label: Self::Label) -> (f32, f32) {
        self.0.rich_text_get_size(label)
    }

    fn push_font_size(&mut self, label: Self::Label, size: i32) {
        self.0.rich_text_push_font_size(label, size);
    }

    fn push_outline_size(&mut self, label: Self::Label, size: i32) {
        self.0.rich_text_push_outline_size(label, size);
    }

    fn push_outline_color(&mut self, label: Self::Label, color: [f32; 4]) {
        self.0.rich_text_push_outline_color(label, color);
    }

    fn append_text(&mut self, label: Self::Label, text: &str) {
        self.0.rich_text_append_text(label, text);
    }

    fn pop(&mut self, label: Self::Label) {
        self.0.rich_text_pop(label);
    }
}

impl GraphwarPlayScreenControl {

    /// Updates the `ShowNames` button icon for `icon_index`, returning `true` if an icon was applied.
    pub fn update_names_button_texture<S>(sink: &mut S, icon_index: u8) -> bool
    where
        S: ButtonIconSink + ?Sized,
    {
        if sink.icon_table_is_empty(IconTable::Names) {
            return false;
        }
        let Some(icon) = sink.icon_for_index(IconTable::Names, icon_index) else {
            return false;
        };
        sink.set_button_icon(ButtonSlot::Names, icon);
        true
    }
}

/// Pending soldier function snapshot displayed while `GameState::WaitingForFunctions` is active.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PendingFunctionEntry {
    pub soldier_id: u32,
    pub player_id: u32,
    pub text: String,
}

/// Frame state snapshot consumed by play-screen process adapters.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct PlayScreenFrameSnapshot {
    pub has_game_client: bool,
    pub now_tick: u32,
    pub end_of_turn_tick: Option<u32>,
    pub turn_limit: Option<u32>,
    pub turn_count: u32,
    pub game_state: u8,
    pub function_mode: u8,
    pub tick_override_nanos: u32,
    pub pending: Vec<PendingFunctionEntry>,
    pub player_names: std::collections::HashMap<u32, String>,
    pub player_colors: std::collections::HashMap<u32, [u8; 3]>,
    pub history: Vec<crate::function_history_recorder::FunctionData>,
}

/// Extracted end-game popup state read from an active [`crate::graphwar_backend::GraphwarBackend`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BackendEndGameData {
    pub overview: TeamOverview,
    pub winner: Option<GraphwarGameResult>,
    pub players: Vec<u32>,
    pub positions: Vec<u32>,
    pub teams: std::collections::HashMap<u32, u8>,
    pub graphics: std::collections::HashMap<u32, (Option<String>, Option<String>, Option<String>)>,
}

fn read_backend_frame_header(
    backend: &crate::graphwar_backend::GraphwarBackend,
    client: &crate::graphwar_game_client::GraphwarGameClient,
) -> (u32, u32, Option<u32>, Option<u32>, u32, u8, u8) {
    use crate::graphwar_game_state_manager::GraphwarGameStateManager;
    use crate::graphwar_mode_manager::GraphwarModeManager;
    use crate::graphwar_tick_handler::GraphwarTickHandler;
    use crate::graphwar_turn_manager::GraphwarTurnManager;

    let (tick_mod, turn_mod, state_mod, mode_mod) = {
        let modules = client.modules.borrow();
        (
            modules.get_module::<GraphwarTickHandler>(),
            modules.get_module::<GraphwarTurnManager>(),
            modules.get_module::<GraphwarGameStateManager>(),
            modules.get_module::<GraphwarModeManager>(),
        )
    };

    let (now_tick, tick_paused) = tick_mod
        .map(|m| {
            let g = m.borrow();
            (g.current_tick, g.is_paused())
        })
        .unwrap_or((0, false));
    let is_paused = backend.is_paused() || tick_paused;
    let tick_override_nanos = if is_paused { PAUSED_TICK_SENTINEL } else { 0 };

    let end_of_turn_tick = turn_mod.and_then(|m| m.borrow().get_end_of_turn_tick());
    let (turn_limit, turn_count, game_state) = state_mod
        .map(|m| {
            let g = m.borrow();
            (g.turn_limit, g.turn_count, g.state.as_u8())
        })
        .unwrap_or((None, 0, INITIAL_LAST_GAME_STATE));
    let function_mode = mode_mod
        .map(|m| m.borrow().function_mode.as_u8())
        .unwrap_or(0);

    (
        now_tick,
        tick_override_nanos,
        end_of_turn_tick,
        turn_limit,
        turn_count,
        game_state,
        function_mode,
    )
}

fn build_backend_frame_snapshot(
    client: &crate::graphwar_game_client::GraphwarGameClient,
    now_tick: u32,
    tick_override_nanos: u32,
    end_of_turn_tick: Option<u32>,
    turn_limit: Option<u32>,
    turn_count: u32,
    game_state: u8,
    function_mode: u8,
    collect_functions: bool,
) -> PlayScreenFrameSnapshot {
    use crate::function_history_recorder::FunctionHistoryRecorder;
    use crate::graphwar_color_manager::GraphwarColorManager;
    use crate::graphwar_function_manager::GraphwarFunctionManager;
    use crate::graphwar_name_manager::GraphwarNameManager;
    use crate::graphwar_soldier_manager::GraphwarSoldierManager;
    use crate::graphwar_turn_manager::GraphwarTurnManager;
    use std::collections::HashMap;

    let mut pending = Vec::new();
    let mut history = Vec::new();
    let mut player_names = HashMap::new();
    let mut player_colors = HashMap::new();

    if collect_functions {
        let (turn_mod, soldier_mod, func_mod, history_mod, name_mod, color_mod) = {
            let modules = client.modules.borrow();
            (
                modules.get_module::<GraphwarTurnManager>(),
                modules.get_module::<GraphwarSoldierManager>(),
                modules.get_module::<GraphwarFunctionManager>(),
                modules.get_module::<FunctionHistoryRecorder>(),
                modules.get_module::<GraphwarNameManager>(),
                modules.get_module::<GraphwarColorManager>(),
            )
        };

        let mut referenced_players: Vec<u32> = Vec::new();

        if game_state == WAITING_FOR_FUNCTIONS_STATE {
            let soldiers = turn_mod
                .map(|m| m.borrow().get_current_turn_soldiers())
                .unwrap_or_default();
            if let (Some(sm), Some(fm)) = (soldier_mod.as_ref(), func_mod.as_ref()) {
                let s_guard = sm.borrow();
                let f_guard = fm.borrow();
                for sid in soldiers {
                    let Some(owner) = s_guard.get_soldier_owner(sid) else {
                        continue;
                    };
                    let Some(text) = f_guard.get_function_text(sid) else {
                        continue;
                    };
                    referenced_players.push(owner);
                    pending.push(PendingFunctionEntry {
                        soldier_id: sid,
                        player_id: owner,
                        text,
                    });
                }
            }
        }

        if let Some(hm) = history_mod.as_ref() {
            history = hm.borrow().entries().to_vec();
            for entry in &history {
                referenced_players.push(entry.player_id);
            }
        }

        referenced_players.sort_unstable();
        referenced_players.dedup();

        if let Some(nm) = name_mod.as_ref() {
            let n_guard = nm.borrow();
            for &pid in &referenced_players {
                if let Some(name) = n_guard.get_name(pid) {
                    player_names.insert(pid, name);
                }
            }
        }

        if let Some(cm) = color_mod.as_ref() {
            let c_guard = cm.borrow();
            for &pid in &referenced_players {
                if let Some(c) = c_guard.get_color(pid) {
                    player_colors.insert(pid, [c.r, c.g, c.b]);
                }
            }
        }
    }

    PlayScreenFrameSnapshot {
        has_game_client: true,
        now_tick,
        end_of_turn_tick,
        turn_limit,
        turn_count,
        game_state,
        function_mode,
        tick_override_nanos,
        pending,
        player_names,
        player_colors,
        history,
    }
}

/// Extracts a [`PlayScreenFrameSnapshot`] directly from `backend.client` managers, releasing all borrows before returning.
pub fn extract_backend_frame_snapshot(
    backend: &crate::graphwar_backend::GraphwarBackend,
    collect_functions: bool,
) -> Option<PlayScreenFrameSnapshot> {
    let client = backend.client.as_ref()?;
    let (
        now_tick,
        tick_override_nanos,
        end_of_turn_tick,
        turn_limit,
        turn_count,
        game_state,
        function_mode,
    ) = read_backend_frame_header(backend, client);
    Some(build_backend_frame_snapshot(
        client,
        now_tick,
        tick_override_nanos,
        end_of_turn_tick,
        turn_limit,
        turn_count,
        game_state,
        function_mode,
        collect_functions,
    ))
}

/// Builds a [`PlayScreenFrameSnapshot`] tailored to `ctrl`'s dirty state so steady-state frames avoid unnecessary allocations.
pub fn snapshot_from_backend(
    backend: &crate::graphwar_backend::GraphwarBackend,
    view_functions: bool,
    view_functions_toggle_dirty: bool,
    function_event_dirty: bool,
    last_game_state: u8,
    refresh_tick: Option<u32>,
) -> PlayScreenFrameSnapshot {
    let Some(client) = backend.client.as_ref() else {
        return PlayScreenFrameSnapshot::default();
    };
    let (
        now_tick,
        tick_override_nanos,
        end_of_turn_tick,
        turn_limit,
        turn_count,
        game_state,
        function_mode,
    ) = read_backend_frame_header(backend, client);
    let refresh_due = refresh_tick.is_some_and(|t| now_tick >= t);
    let dirty = function_event_dirty
        || game_state != last_game_state
        || view_functions_toggle_dirty
        || refresh_due;
    build_backend_frame_snapshot(
        client,
        now_tick,
        tick_override_nanos,
        end_of_turn_tick,
        turn_limit,
        turn_count,
        game_state,
        function_mode,
        view_functions && dirty,
    )
}

/// Extracts end-game banner inputs, player/position rosters, team assignments, and cosmetic names from `backend.client`.
pub fn extract_backend_endgame_data(
    backend: &crate::graphwar_backend::GraphwarBackend,
) -> Option<BackendEndGameData> {
    use crate::graphwar_draw_util::GraphwarDrawUtil;
    use crate::graphwar_game_state_manager::GraphwarGameStateManager;
    use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
    use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
    use crate::graphwar_player_manager::GraphwarPlayerManager;
    use crate::graphwar_soldier_manager::GraphwarSoldierManager;
    use crate::graphwar_team_manager::GraphwarTeamManager;
    use std::collections::HashMap;

    let client = backend.client.as_ref()?;
    let overview = GraphwarDrawUtil::get_team_overview(Some(client));

    let (state_mod, player_mod, pos_mod, team_mod, graphics_mod, soldier_mod) = {
        let modules = client.modules.borrow();
        (
            modules.get_module::<GraphwarGameStateManager>(),
            modules.get_module::<GraphwarPlayerManager>(),
            modules.get_module::<GraphwarPlanePosManager>(),
            modules.get_module::<GraphwarTeamManager>(),
            modules.get_module::<GraphwarGraphicsManager>(),
            modules.get_module::<GraphwarSoldierManager>(),
        )
    };

    let winner = state_mod.and_then(|m| m.borrow().winner);
    let mut players: Vec<u32> = player_mod
        .map(|m| m.borrow().get_all_players().copied().collect())
        .unwrap_or_default();
    players.sort_unstable();

    let positions: Vec<u32> = pos_mod
        .map(|m| m.borrow().get_all_positions_sorted())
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
        if let Some(sm) = soldier_mod.as_ref() {
            let s_guard = sm.borrow();
            for &eid in &positions {
                if let Some(owner) = s_guard.get_soldier_owner(eid) {
                    if !graphics.contains_key(&owner) {
                        if let Some(entry) = graphics.get(&eid).cloned() {
                            graphics.insert(owner, entry);
                        }
                    }
                }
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

impl GraphwarPlayScreenControl {
    /// Resets transient match-overlay dirty flags and clears `ViewFunctionsLabel` without altering user toggles.
    pub fn reset_for_match<S>(&mut self, sink: &mut S)
    where
        S: DebugLabelSink + ?Sized,
    {
        self.refresh_tick = None;
        self.view_functions_toggle_dirty = false;
        self.function_event_dirty = true;
        self.last_game_state = INITIAL_LAST_GAME_STATE;
        Self::clear_state(sink);
    }

    /// Snapshots `backend` according to this controller's current dirty state for pure-Rust `process` drivers.
    pub fn snapshot_for_backend(
        &self,
        backend: &crate::graphwar_backend::GraphwarBackend,
    ) -> PlayScreenFrameSnapshot {
        snapshot_from_backend(
            backend,
            self.view_functions,
            self.view_functions_toggle_dirty,
            self.function_event_dirty,
            self.last_game_state,
            self.refresh_tick,
        )
    }
}

/// Live Godot scene-tree bindings for [`GraphwarPlayScreenControl`], held by `GraphwarRootNode`.
#[cfg(feature = "gdext-bindings")]
pub mod godot_host {
    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::rc::{Rc, Weak};

    use godot::classes::{Button, CanvasItem, Control, Label, Node, RichTextLabel, Texture2D};
    use godot::prelude::*;

    pub use super::{PendingFunctionEntry, PlayScreenFrameSnapshot};

    use super::{
        extract_backend_endgame_data, snapshot_from_backend, ButtonIconSink, ButtonSlot,
        DebugLabelSink, EndGamePopUpResult, GraphwarGameResult, GraphwarPlayScreenControl,
        IconTable, PlayPauseIcon, PlayScreenProcessHost, ProcessReport, RichTextDebugSink,
        TeamOverview, TieIconSink, VictoryTextureKind, WidgetSink, ICON_SET_TEXTURE,
        INITIAL_LAST_GAME_STATE, SUBSCRIBED_SIGNALS, TIE_SLOT_CONTAINER, VICTORY_LABELS,
        VIEW_FUNCTIONS_LABEL_Z_INDEX,
    };
    use crate::graphwar_backend::GraphwarBackend;
    use crate::graphwar_texture_loader::GodotTextureLoader;
    use crate::weak_caller::WeakCaller;

    const END_GAME_POP_UP_NODE: &str = "EndGamePopUp";

    fn lookup_cosmetic_texture(
        loader: &GodotTextureLoader,
        kind: VictoryTextureKind,
        raw: &str,
    ) -> Option<Gd<Texture2D>> {
        let trimmed = raw.trim();
        if trimmed.is_empty() {
            return None;
        }
        match kind {
            VictoryTextureKind::Skin => loader.get_skin_texture(trimmed).or_else(|| {
                trimmed
                    .strip_prefix("skins/")
                    .and_then(|short| loader.get_skin_texture(short))
            }),
            VictoryTextureKind::Face => loader.get_face_texture(trimmed).or_else(|| {
                trimmed
                    .strip_prefix("faces/")
                    .and_then(|short| loader.get_face_texture(short))
            }),
            VictoryTextureKind::Hat => loader.get_hat_texture(trimmed).or_else(|| {
                trimmed
                    .strip_prefix("hats/")
                    .and_then(|short| loader.get_hat_texture(short))
            }),
        }
    }

    /// Unified original-aligned play-screen controller owning the shared texture loader, root node, six widget handles, and state flags.
    #[repr(C)]
    pub struct LivePlayScreenControl {
        refresh_tick: Option<u32>,
        weak_self: Weak<RefCell<Self>>,
        texture_loader: Rc<RefCell<GodotTextureLoader>>,
        root_node: Gd<Node>,
        timer_label: Gd<Label>,
        view_functions_label: Gd<RichTextLabel>,
        view_function_button: Gd<Button>,
        show_names_button: Gd<Button>,
        play_pause_button: Gd<Button>,
        y_button: Gd<Button>,
        view_functions: bool,
        show_names: bool,
        view_functions_toggle_dirty: bool,
        function_event_dirty: bool,
        last_game_state: u8,
    }

    #[cfg(target_pointer_width = "64")]
    const _: () = {
        let extra = std::mem::size_of::<Gd<Node>>() - 16;
        assert!(std::mem::size_of::<LivePlayScreenControl>() == 144 + 7 * extra);
        assert!(std::mem::align_of::<LivePlayScreenControl>() == 8);
        assert!(std::mem::offset_of!(LivePlayScreenControl, refresh_tick) == 0);
        assert!(std::mem::offset_of!(LivePlayScreenControl, weak_self) == 8);
        assert!(std::mem::offset_of!(LivePlayScreenControl, texture_loader) == 16);
        assert!(std::mem::offset_of!(LivePlayScreenControl, root_node) == 24);
        assert!(std::mem::offset_of!(LivePlayScreenControl, timer_label) == 40 + extra);
        assert!(std::mem::offset_of!(LivePlayScreenControl, view_functions_label) == 56 + 2 * extra);
        assert!(std::mem::offset_of!(LivePlayScreenControl, view_function_button) == 72 + 3 * extra);
        assert!(std::mem::offset_of!(LivePlayScreenControl, show_names_button) == 88 + 4 * extra);
        assert!(std::mem::offset_of!(LivePlayScreenControl, play_pause_button) == 104 + 5 * extra);
        assert!(std::mem::offset_of!(LivePlayScreenControl, y_button) == 120 + 6 * extra);
        assert!(std::mem::offset_of!(LivePlayScreenControl, view_functions) == 136 + 7 * extra);
        assert!(std::mem::offset_of!(LivePlayScreenControl, show_names) == 137 + 7 * extra);
        assert!(
            std::mem::offset_of!(LivePlayScreenControl, view_functions_toggle_dirty)
                == 138 + 7 * extra
        );
        assert!(
            std::mem::offset_of!(LivePlayScreenControl, function_event_dirty) == 139 + 7 * extra
        );
        assert!(std::mem::offset_of!(LivePlayScreenControl, last_game_state) == 140 + 7 * extra);
    };

    impl LivePlayScreenControl {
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
                    size_of::<Rc<RefCell<GodotTextureLoader>>>(),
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
                    size_of::<bool>(),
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

        /// Binds play-screen widgets under `root_node`, sets `ViewFunctionsLabel.z_index = 10`, initializes icons, and subscribes function events on `backend`.
        pub fn mount_live(
            root_node: Gd<Node>,
            backend: &mut GraphwarBackend,
            texture_loader: Rc<RefCell<GodotTextureLoader>>,
        ) -> Option<Rc<RefCell<Self>>> {
            let mut view_functions_label = find_node_rec(&root_node, "ViewFunctionsLabel")?
                .try_cast::<RichTextLabel>()
                .ok()?;
            view_functions_label.set_z_index(VIEW_FUNCTIONS_LABEL_Z_INDEX);
            let timer_label = find_node_rec(&root_node, "TimerLabel")?
                .try_cast::<Label>()
                .ok()?;
            let view_function_button = find_node_rec(&root_node, "ViewFunctionButton")?
                .try_cast::<Button>()
                .ok()?;
            let show_names_button = find_node_rec(&root_node, "ShowNames")?
                .try_cast::<Button>()
                .ok()?;
            let play_pause_button = find_node_rec(&root_node, "PlayPauseButton")?
                .try_cast::<Button>()
                .ok()?;
            let y_button = find_node_rec(&root_node, "YButton")?
                .try_cast::<Button>()
                .ok()?;

            let control = Rc::new_cyclic(|weak| {
                RefCell::new(Self {
                    refresh_tick: None,
                    weak_self: weak.clone(),
                    texture_loader,
                    root_node,
                    timer_label,
                    view_functions_label,
                    view_function_button,
                    show_names_button,
                    play_pause_button,
                    y_button,
                    view_functions: false,
                    show_names: true,
                    view_functions_toggle_dirty: false,
                    function_event_dirty: false,
                    last_game_state: INITIAL_LAST_GAME_STATE,
                })
            });

            {
                let mut ctrl = control.borrow_mut();
                ctrl.apply_view_function_button_texture();
                ctrl.apply_names_button_texture();
                ctrl.clear_state_live();
            }

            let info_weak = control.borrow().weak_self.clone();
            backend.subscribe_to_event(SUBSCRIBED_SIGNALS[0], move |event| {
                WeakCaller::call(info_weak.clone(), |screen, _| screen.on_function_event(), event);
            });
            let fire_weak = control.borrow().weak_self.clone();
            backend.subscribe_to_event(SUBSCRIBED_SIGNALS[1], move |event| {
                WeakCaller::call(fire_weak.clone(), |screen, _| screen.on_function_event(), event);
            });

            Some(control)
        }

        fn apply_names_button_texture(&mut self) -> bool {
            let icon = {
                let loader = self.texture_loader.borrow();
                if loader.names.is_empty() {
                    return false;
                }
                loader.get_names_button_texture(self.show_names)
            };
            let Some(tex) = icon else {
                return false;
            };
            self.show_names_button.set_button_icon(&tex);
            true
        }

        fn apply_view_function_button_texture(&mut self) -> bool {
            let icon = {
                let loader = self.texture_loader.borrow();
                if loader.view.is_empty() {
                    return false;
                }
                loader.get_view_functions_button_texture(self.view_functions)
            };
            let Some(tex) = icon else {
                return false;
            };
            self.view_function_button.set_button_icon(&tex);
            true
        }

        fn end_game_search_root(&self) -> Gd<Node> {
            find_node_rec(&self.root_node, END_GAME_POP_UP_NODE)
                .unwrap_or_else(|| self.root_node.clone())
        }

        /// Synchronizes `TimerLabel`, `ViewFunctionsLabel`, `PlayPauseButton`, and `YButton` directly from `backend`.
        pub fn process_live(&mut self, backend: &GraphwarBackend) -> ProcessReport {
            if backend.client.is_none() {
                return ProcessReport::default();
            }
            let snapshot = snapshot_from_backend(
                backend,
                self.view_functions,
                self.view_functions_toggle_dirty,
                self.function_event_dirty,
                self.last_game_state,
                self.refresh_tick,
            );
            self.process_snapshot(&snapshot)
        }

        /// Drives all four sections of [`GraphwarPlayScreenControl::process`] from a pre-extracted frame snapshot.
        pub fn process_snapshot(&mut self, snapshot: &PlayScreenFrameSnapshot) -> ProcessReport {
            let mut state = GraphwarPlayScreenControl {
                weak_self: Weak::new(),
                refresh_tick: self.refresh_tick,
                view_functions: self.view_functions,
                show_names: self.show_names,
                view_functions_toggle_dirty: self.view_functions_toggle_dirty,
                function_event_dirty: self.function_event_dirty,
                last_game_state: self.last_game_state,
            };
            let report = {
                let mut adapter = LiveControlProcessAdapter {
                    control: self,
                    snapshot,
                };
                state.process(&mut adapter)
            };
            self.refresh_tick = state.refresh_tick;
            self.view_functions = state.view_functions;
            self.show_names = state.show_names;
            self.view_functions_toggle_dirty = state.view_functions_toggle_dirty;
            self.function_event_dirty = state.function_event_dirty;
            self.last_game_state = state.last_game_state;
            report
        }

        /// Populates `EndGamePopUp` directly from `backend` and the internal shared `texture_loader`.
        pub fn update_end_game_pop_up_live(
            &self,
            backend: &GraphwarBackend,
        ) -> Option<EndGamePopUpResult> {
            let data = extract_backend_endgame_data(backend)?;
            let graphics = data.graphics;
            self.update_end_game_pop_up(
                data.overview,
                data.winner,
                data.players,
                data.positions,
                data.teams,
                |kind, entity_id| {
                    let (skin, face, hat) = graphics.get(&entity_id)?;
                    let raw = match kind {
                        VictoryTextureKind::Skin => skin.as_deref()?,
                        VictoryTextureKind::Face => face.as_deref()?,
                        VictoryTextureKind::Hat => hat.as_deref()?,
                    };
                    let loader = self.texture_loader.borrow();
                    lookup_cosmetic_texture(&loader, kind, raw)
                },
            )
        }

        /// Runs `update_end_game_pop_up` against `EndGamePopUp` resolved from `root_node`.
        #[allow(clippy::too_many_arguments)]
        pub fn update_end_game_pop_up<F>(
            &self,
            overview: TeamOverview,
            winner: Option<GraphwarGameResult>,
            players: Vec<u32>,
            positions: Vec<u32>,
            teams: HashMap<u32, u8>,
            lookup_texture: F,
        ) -> Option<EndGamePopUpResult>
        where
            F: FnMut(VictoryTextureKind, u32) -> Option<Gd<Texture2D>>,
        {
            let search_root = self.end_game_search_root();
            find_node_rec(&search_root, VICTORY_LABELS[0])?;
            let empty_set = self.texture_loader.borrow().get_empty_set_texture();
            let mut host = GodotEndGamePopUpHost::from_node(
                search_root,
                empty_set,
                overview,
                winner,
                players,
                positions,
                teams,
                lookup_texture,
            );
            GraphwarPlayScreenControl::default().update_end_game_pop_up(&mut host)
        }

        /// Clears `ViewFunctionsLabel`.
        pub fn clear_state_live(&mut self) {
            let mut sink = LiveRichTextSink {
                label: self.view_functions_label.clone(),
            };
            GraphwarPlayScreenControl::clear_state(&mut sink);
        }

        /// Resets overlay dirty flags and clears `ViewFunctionsLabel` when entering or leaving a match.
        pub fn reset_for_match(&mut self) {
            self.refresh_tick = None;
            self.view_functions_toggle_dirty = false;
            self.function_event_dirty = true;
            self.last_game_state = INITIAL_LAST_GAME_STATE;
            self.clear_state_live();
        }

        /// Appends a white outlined debug/status line to `ViewFunctionsLabel`.
        pub fn append_debug_text(&mut self, text: String) {
            let mut sink = LiveRichTextSink {
                label: self.view_functions_label.clone(),
            };
            GraphwarPlayScreenControl::default().append_debug_text(&mut sink, text);
        }

        /// Toggles visibility across the five play/replay layout widgets under `root_node`.
        pub fn set_replay_buttons(&mut self, replay: bool) -> usize {
            let mut sink = LiveWidgetSink {
                root: self.root_node.clone(),
                nodes: Vec::new(),
            };
            if replay {
                GraphwarPlayScreenControl::enable_replay_buttons(&mut sink)
            } else {
                GraphwarPlayScreenControl::disable_replay_buttons(&mut sink)
            }
        }

        /// Switches the five layout widgets to replay mode.
        pub fn enable_replay_buttons(&mut self) -> usize {
            self.set_replay_buttons(true)
        }

        /// Switches the five layout widgets to live play mode.
        pub fn disable_replay_buttons(&mut self) -> usize {
            self.set_replay_buttons(false)
        }

        /// Flips `show_names` and updates the `ShowNames` button icon without holding a texture-loader borrow across Godot FFI.
        pub fn toggle_names(&mut self) -> bool {
            self.show_names = !self.show_names;
            self.apply_names_button_texture();
            self.show_names
        }

        /// Flips `view_functions`, marks the overlay dirty, and updates the `ViewFunctionButton` icon.
        pub fn toggle_view_functions(&mut self) -> bool {
            self.view_functions = !self.view_functions;
            self.apply_view_function_button_texture();
            self.view_functions_toggle_dirty = true;
            self.view_functions
        }

        /// Returns whether soldier name labels are currently enabled.
        pub fn show_names(&self) -> bool {
            self.show_names
        }

        /// Returns whether the function history overlay is currently enabled.
        pub fn view_functions(&self) -> bool {
            self.view_functions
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

        /// Populates the tie icon on `EndGamePopUp` resolved from `root_node`.
        pub fn add_tie_icon(&self) -> bool {
            let search_root = self.end_game_search_root();
            if find_node_rec(&search_root, TIE_SLOT_CONTAINER).is_none() {
                return false;
            }
            let empty_set = self.texture_loader.borrow().get_empty_set_texture();
            let mut sink = LiveTieIconSink {
                root: search_root,
                container: None,
                empty_set,
                nodes: Vec::new(),
            };
            GraphwarPlayScreenControl::default().add_tie_icon(&mut sink)
        }

        fn sync_play_pause_icon(&mut self, icon: PlayPauseIcon) {
            let target = {
                let loader = self.texture_loader.borrow();
                loader.get_play_pause_texture(matches!(icon, PlayPauseIcon::Play))
            };
            if let Some(tex) = target {
                let same = self
                    .play_pause_button
                    .get_button_icon()
                    .is_some_and(|cur| cur.instance_id() == tex.instance_id());
                if !same {
                    self.play_pause_button.set_button_icon(&tex);
                }
            }
        }

        fn current_play_pause_icon(&self) -> Option<PlayPauseIcon> {
            let (pause_tex, play_tex) = {
                let loader = self.texture_loader.borrow();
                (
                    loader.get_play_pause_texture(false),
                    loader.get_play_pause_texture(true),
                )
            };
            let cur_id = self.play_pause_button.get_button_icon()?.instance_id();
            if play_tex
                .as_ref()
                .is_some_and(|tex| tex.instance_id() == cur_id)
            {
                Some(PlayPauseIcon::Play)
            } else if pause_tex
                .as_ref()
                .is_some_and(|tex| tex.instance_id() == cur_id)
            {
                Some(PlayPauseIcon::Pause)
            } else {
                None
            }
        }
    }

    struct LiveControlProcessAdapter<'a> {
        control: &'a mut LivePlayScreenControl,
        snapshot: &'a PlayScreenFrameSnapshot,
    }

    impl PlayScreenProcessHost for LiveControlProcessAdapter<'_> {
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
            self.control.timer_label.set_text(text);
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

        fn function_history(&self) -> &[crate::function_history_recorder::FunctionData] {
            &self.snapshot.history
        }

        fn view_functions_label(&mut self) -> () {}

        fn rich_text_clear(&mut self, _label: ()) {
            self.control.view_functions_label.clear();
        }

        fn rich_text_push_color(&mut self, _label: (), color: [f32; 4]) {
            self.control
                .view_functions_label
                .push_color(Color::from_rgba(color[0], color[1], color[2], color[3]));
        }

        fn rich_text_get_size(&mut self, _label: ()) -> (f32, f32) {
            let sz = self.control.view_functions_label.get_size();
            (sz.x, sz.y)
        }

        fn rich_text_push_font_size(&mut self, _label: (), size: i32) {
            self.control.view_functions_label.push_font_size(size);
        }

        fn rich_text_push_outline_size(&mut self, _label: (), size: i32) {
            self.control.view_functions_label.push_outline_size(size);
        }

        fn rich_text_push_outline_color(&mut self, _label: (), color: [f32; 4]) {
            self.control
                .view_functions_label
                .push_outline_color(Color::from_rgba(color[0], color[1], color[2], color[3]));
        }

        fn rich_text_append_text(&mut self, _label: (), text: &str) {
            self.control.view_functions_label.append_text(text);
        }

        fn rich_text_pop(&mut self, _label: ()) {
            self.control.view_functions_label.pop();
        }

        fn tick_override_nanos(&self) -> u32 {
            self.snapshot.tick_override_nanos
        }

        fn current_play_pause_icon(&self) -> Option<PlayPauseIcon> {
            self.control.current_play_pause_icon()
        }

        fn set_play_pause_icon(&mut self, icon: PlayPauseIcon) {
            self.control.sync_play_pause_icon(icon);
        }

        fn y_button_is_disabled(&self) -> bool {
            self.control.y_button.is_disabled()
        }

        fn set_y_button_disabled(&mut self, disabled: bool) {
            if self.control.y_button.is_disabled() != disabled {
                self.control.y_button.set_disabled(disabled);
            }
        }
    }

    /// Depth-first node search by `name` matching `GraphwarNodes::get_node_by_name_rec`.
    pub fn find_node_rec(root: &Gd<Node>, name: &str) -> Option<Gd<Node>> {
        if root.get_name().to_string() == name {
            return Some(root.clone());
        }
        let count = root.get_child_count();
        for i in 0..count {
            if let Some(child) = root.get_child(i) {
                if let Some(found) = find_node_rec(&child, name) {
                    return Some(found);
                }
            }
        }
        None
    }

    /// Preloaded play-screen button and tie-popup textures sourced from `GraphwarTextureLoader`.
    #[derive(Clone, Default)]
    pub struct PlayScreenButtonTextures {
        /// `(hide_names, view_names)` corresponding to `show_names = false / true`.
        pub names: (Option<Gd<Texture2D>>, Option<Gd<Texture2D>>),
        /// `(view_recent_functions, view_all_functions)` corresponding to `view_functions = false / true`.
        pub view_functions: (Option<Gd<Texture2D>>, Option<Gd<Texture2D>>),
        /// `(pause_option, play_option)` corresponding to `paused = false / true`.
        pub play_pause: (Option<Gd<Texture2D>>, Option<Gd<Texture2D>>),
        /// Draw icon `res://empty_set.svg`.
        pub empty_set: Option<Gd<Texture2D>>,
    }

    impl PlayScreenButtonTextures {
        /// Populates all play-screen texture handles from an initialized `GodotTextureLoader`.
        pub fn from_texture_loader(
            loader: &crate::graphwar_texture_loader::GodotTextureLoader,
        ) -> Self {
            Self {
                names: (
                    loader.get_names_button_texture(false),
                    loader.get_names_button_texture(true),
                ),
                view_functions: (
                    loader.get_view_functions_button_texture(false),
                    loader.get_view_functions_button_texture(true),
                ),
                play_pause: (
                    loader.get_play_pause_texture(false),
                    loader.get_play_pause_texture(true),
                ),
                empty_set: loader.get_empty_set_texture(),
            }
        }
    }

    /// Live Godot node host bound to `play_screen.tscn` (and optional `endgame_pop_up.tscn`).
    pub struct GodotPlayScreenHost {
        pub core: Rc<RefCell<GraphwarPlayScreenControl>>,
        pub play_screen: Gd<Control>,
        pub end_game_pop_up: Option<Gd<Control>>,
        pub timer_label: Gd<Label>,
        pub view_functions_label: Gd<RichTextLabel>,
        pub view_function_button: Gd<Button>,
        pub show_names_button: Gd<Button>,
        pub play_pause_button: Gd<Button>,
        pub y_button: Gd<Button>,
        pub textures: PlayScreenButtonTextures,
    }

    impl GodotPlayScreenHost {
        /// Binds to a mounted `PlayScreen` subtree, sets `ViewFunctionsLabel.z_index = 10`, clears placeholder text, and initializes button icons.
        pub fn bind_from_play_screen(
            play_screen: Gd<Control>,
            end_game_pop_up: Option<Gd<Control>>,
            textures: PlayScreenButtonTextures,
            backend: &mut crate::graphwar_backend::GraphwarBackend,
        ) -> Option<Self> {
            let root: Gd<Node> = play_screen.clone().upcast();
            let mut view_functions_label = find_node_rec(&root, "ViewFunctionsLabel")?
                .try_cast::<RichTextLabel>()
                .ok()?;
            view_functions_label.set_z_index(VIEW_FUNCTIONS_LABEL_Z_INDEX);
            let timer_label = find_node_rec(&root, "TimerLabel")?
                .try_cast::<Label>()
                .ok()?;
            let view_function_button = find_node_rec(&root, "ViewFunctionButton")?
                .try_cast::<Button>()
                .ok()?;
            let show_names_button = find_node_rec(&root, "ShowNames")?
                .try_cast::<Button>()
                .ok()?;
            let play_pause_button = find_node_rec(&root, "PlayPauseButton")?
                .try_cast::<Button>()
                .ok()?;
            let y_button = find_node_rec(&root, "YButton")?
                .try_cast::<Button>()
                .ok()?;
            let mut sink = LiveButtonIconSink {
                show_names_button: show_names_button.clone(),
                view_function_button: view_function_button.clone(),
                textures: textures.clone(),
                cache: Vec::new(),
            };
            let mut host = Self {
                core: GraphwarPlayScreenControl::new(backend, &mut sink),
                play_screen,
                end_game_pop_up,
                timer_label,
                view_functions_label,
                view_function_button,
                show_names_button,
                play_pause_button,
                y_button,
                textures,
            };
            host.clear_view_functions_label();
            Some(host)
        }

        /// Attaches or replaces the `EndGamePopUp` root control.
        pub fn set_end_game_pop_up(&mut self, popup: Gd<Control>) {
            self.end_game_pop_up = Some(popup);
        }

        /// Returns whether soldier name labels are currently enabled.
        pub fn show_names(&self) -> bool {
            self.core.borrow().show_names
        }

        /// Returns whether the function history overlay is currently enabled.
        pub fn view_functions(&self) -> bool {
            self.core.borrow().view_functions
        }

        /// Marks the function overlay dirty for the next `process` frame.
        pub fn on_function_event(&mut self) {
            self.core.borrow_mut().on_function_event();
        }

        /// Resets `ViewFunctionsLabel` and dirty flags when entering or leaving a match.
        pub fn reset_for_match(&mut self) {
            {
                let mut core = self.core.borrow_mut();
                core.refresh_tick = None;
                core.view_functions_toggle_dirty = false;
                core.last_game_state = INITIAL_LAST_GAME_STATE;
                core.function_event_dirty = true;
            }
            self.clear_view_functions_label();
        }

        /// Clears `ViewFunctionsLabel` (Contract 2 alias for [`Self::clear_view_functions_label`]).
        pub fn clear_state_live(&mut self) {
            self.clear_view_functions_label();
        }

        /// Returns whether `YButton` is currently disabled.
        pub fn y_button_is_disabled(&self) -> bool {
            self.y_button.is_disabled()
        }

        /// Drives all four sections of [`GraphwarPlayScreenControl::process`] directly from `backend`.
        pub fn process_live(&mut self, backend: &GraphwarBackend) -> ProcessReport {
            if backend.client.is_none() {
                return ProcessReport::default();
            }
            let snapshot = self.core.borrow().snapshot_for_backend(backend);
            self.process_snapshot(&snapshot)
        }

        /// Toggles visibility across the five play/replay layout widgets.
        pub fn set_replay_buttons(&mut self, replay: bool) -> usize {
            let mut sink = LiveWidgetSink {
                root: self.play_screen.clone().upcast(),
                nodes: Vec::new(),
            };
            if replay {
                GraphwarPlayScreenControl::enable_replay_buttons(&mut sink)
            } else {
                GraphwarPlayScreenControl::disable_replay_buttons(&mut sink)
            }
        }

        /// Clears `ViewFunctionsLabel`.
        pub fn clear_view_functions_label(&mut self) {
            let mut sink = LiveRichTextSink {
                label: self.view_functions_label.clone(),
            };
            GraphwarPlayScreenControl::clear_state(&mut sink);
        }

        /// Appends a status/debug message (such as clip or screenshot save results) to `ViewFunctionsLabel`.
        pub fn append_debug_text(&mut self, text: String) {
            let mut sink = LiveRichTextSink {
                label: self.view_functions_label.clone(),
            };
            self.core.borrow().append_debug_text(&mut sink, text);
        }

        /// Toggles soldier name visibility and updates the `ShowNames` button icon.
        pub fn toggle_names(&mut self) -> bool {
            let mut sink = LiveButtonIconSink {
                show_names_button: self.show_names_button.clone(),
                view_function_button: self.view_function_button.clone(),
                textures: self.textures.clone(),
                cache: Vec::new(),
            };
            self.core.borrow_mut().toggle_names(&mut sink)
        }

        /// Toggles the function history overlay and updates the `ViewFunctionButton` icon.
        pub fn toggle_view_functions(&mut self) -> bool {
            let mut sink = LiveButtonIconSink {
                show_names_button: self.show_names_button.clone(),
                view_function_button: self.view_function_button.clone(),
                textures: self.textures.clone(),
                cache: Vec::new(),
            };
            self.core.borrow_mut().toggle_view_functions(&mut sink)
        }

        /// Populates the tie icon on `EndGamePopUp`.
        pub fn add_tie_icon(&mut self) -> bool {
            let Some(popup) = self.end_game_pop_up.as_ref() else {
                return false;
            };
            let mut sink = LiveTieIconSink {
                root: popup.clone().upcast(),
                container: None,
                empty_set: self.textures.empty_set.clone(),
                nodes: Vec::new(),
            };
            self.core.borrow().add_tie_icon(&mut sink)
        }

        /// Runs `update_end_game_pop_up` against the live `EndGamePopUp` scene subtree.
        #[allow(clippy::too_many_arguments)]
        pub fn update_end_game_pop_up<F>(
            &self,
            overview: TeamOverview,
            winner: Option<GraphwarGameResult>,
            players: Vec<u32>,
            positions: Vec<u32>,
            teams: HashMap<u32, u8>,
            lookup_texture: F,
        ) -> Option<EndGamePopUpResult>
        where
            F: FnMut(VictoryTextureKind, u32) -> Option<Gd<Texture2D>>,
        {
            let popup = self.end_game_pop_up.clone()?;
            let mut host = GodotEndGamePopUpHost::new(
                popup,
                self.textures.empty_set.clone(),
                overview,
                winner,
                players,
                positions,
                teams,
                lookup_texture,
            );
            self.core.borrow().update_end_game_pop_up(&mut host)
        }

        /// Drives all four sections of [`GraphwarPlayScreenControl::process`] against the live Godot widgets.
        pub fn process_snapshot(&mut self, snapshot: &PlayScreenFrameSnapshot) -> ProcessReport {
            let core = self.core.clone();
            let mut adapter = LivePlayScreenProcessAdapter {
                host: self,
                snapshot,
            };
            let report = core.borrow_mut().process(&mut adapter);
            report
        }

        /// Sets the text on `TimerLabel`.
        pub fn set_timer_text(&mut self, text: &str) {
            self.timer_label.set_text(text);
        }

        /// Updates the `PlayPauseButton` icon if it differs from `icon`.
        pub fn sync_play_pause_icon(&mut self, icon: PlayPauseIcon) {
            let target = match icon {
                PlayPauseIcon::Pause => self.textures.play_pause.0.as_ref(),
                PlayPauseIcon::Play => self.textures.play_pause.1.as_ref(),
            };
            if let Some(tex) = target {
                let same = self
                    .play_pause_button
                    .get_button_icon()
                    .is_some_and(|cur| cur.instance_id() == tex.instance_id());
                if !same {
                    self.play_pause_button.set_button_icon(tex);
                }
            }
        }

        /// Updates `YButton.disabled` if it differs from `disabled`.
        pub fn sync_y_button_disabled(&mut self, disabled: bool) {
            if self.y_button.is_disabled() != disabled {
                self.y_button.set_disabled(disabled);
            }
        }
    }

    struct LivePlayScreenProcessAdapter<'a> {
        host: &'a mut GodotPlayScreenHost,
        snapshot: &'a PlayScreenFrameSnapshot,
    }

    impl PlayScreenProcessHost for LivePlayScreenProcessAdapter<'_> {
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
            self.host.set_timer_text(text);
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

        fn function_history(&self) -> &[crate::function_history_recorder::FunctionData] {
            &self.snapshot.history
        }

        fn view_functions_label(&mut self) -> () {}

        fn rich_text_clear(&mut self, _label: ()) {
            self.host.view_functions_label.clear();
        }

        fn rich_text_push_color(&mut self, _label: (), color: [f32; 4]) {
            self.host
                .view_functions_label
                .push_color(Color::from_rgba(color[0], color[1], color[2], color[3]));
        }

        fn rich_text_get_size(&mut self, _label: ()) -> (f32, f32) {
            let sz = self.host.view_functions_label.get_size();
            (sz.x, sz.y)
        }

        fn rich_text_push_font_size(&mut self, _label: (), size: i32) {
            self.host.view_functions_label.push_font_size(size);
        }

        fn rich_text_push_outline_size(&mut self, _label: (), size: i32) {
            self.host.view_functions_label.push_outline_size(size);
        }

        fn rich_text_push_outline_color(&mut self, _label: (), color: [f32; 4]) {
            self.host
                .view_functions_label
                .push_outline_color(Color::from_rgba(color[0], color[1], color[2], color[3]));
        }

        fn rich_text_append_text(&mut self, _label: (), text: &str) {
            self.host.view_functions_label.append_text(text);
        }

        fn rich_text_pop(&mut self, _label: ()) {
            self.host.view_functions_label.pop();
        }

        fn tick_override_nanos(&self) -> u32 {
            self.snapshot.tick_override_nanos
        }

        fn current_play_pause_icon(&self) -> Option<PlayPauseIcon> {
            let cur_id = self.host.play_pause_button.get_button_icon()?.instance_id();
            if self
                .host
                .textures
                .play_pause
                .1
                .as_ref()
                .is_some_and(|tex| tex.instance_id() == cur_id)
            {
                Some(PlayPauseIcon::Play)
            } else if self
                .host
                .textures
                .play_pause
                .0
                .as_ref()
                .is_some_and(|tex| tex.instance_id() == cur_id)
            {
                Some(PlayPauseIcon::Pause)
            } else {
                None
            }
        }

        fn set_play_pause_icon(&mut self, icon: PlayPauseIcon) {
            self.host.sync_play_pause_icon(icon);
        }

        fn y_button_is_disabled(&self) -> bool {
            self.host.y_button.is_disabled()
        }

        fn set_y_button_disabled(&mut self, disabled: bool) {
            self.host.sync_y_button_disabled(disabled);
        }
    }

    struct LiveWidgetSink {
        root: Gd<Node>,
        nodes: Vec<Gd<CanvasItem>>,
    }

    impl WidgetSink for LiveWidgetSink {
        type Node = usize;

        fn get_node(&mut self, name: &str) -> Option<usize> {
            let node = find_node_rec(&self.root, name)?
                .try_cast::<CanvasItem>()
                .ok()?;
            let idx = self.nodes.len();
            self.nodes.push(node);
            Some(idx)
        }

        fn upcast_ref(&mut self, node: usize) -> usize {
            node
        }

        fn set_flag(&mut self, node: usize, value: bool) {
            if let Some(ci) = self.nodes.get_mut(node) {
                ci.set_visible(value);
            }
        }
    }

    struct LiveRichTextSink {
        label: Gd<RichTextLabel>,
    }

    impl DebugLabelSink for LiveRichTextSink {
        type Label = ();

        fn debug_text_label(&mut self) -> () {}

        fn rich_text_clear(&mut self, _label: ()) {
            self.label.clear();
        }
    }

    impl RichTextDebugSink for LiveRichTextSink {
        type Label = ();

        fn debug_text_label(&mut self) -> () {}

        fn push_color(&mut self, _label: (), color: [f32; 4]) {
            self.label
                .push_color(Color::from_rgba(color[0], color[1], color[2], color[3]));
        }

        fn get_size(&mut self, _label: ()) -> (f32, f32) {
            let sz = self.label.get_size();
            (sz.x, sz.y)
        }

        fn push_font_size(&mut self, _label: (), size: i32) {
            self.label.push_font_size(size);
        }

        fn push_outline_size(&mut self, _label: (), size: i32) {
            self.label.push_outline_size(size);
        }

        fn push_outline_color(&mut self, _label: (), color: [f32; 4]) {
            self.label
                .push_outline_color(Color::from_rgba(color[0], color[1], color[2], color[3]));
        }

        fn append_text(&mut self, _label: (), text: &str) {
            self.label.append_text(text);
        }

        fn pop(&mut self, _label: ()) {
            self.label.pop();
        }
    }

    struct LiveButtonIconSink {
        show_names_button: Gd<Button>,
        view_function_button: Gd<Button>,
        textures: PlayScreenButtonTextures,
        cache: Vec<Gd<Texture2D>>,
    }

    impl ButtonIconSink for LiveButtonIconSink {
        type Texture = usize;

        fn icon_table_is_empty(&self, table: IconTable) -> bool {
            match table {
                IconTable::Names => {
                    self.textures.names.0.is_none() && self.textures.names.1.is_none()
                }
                IconTable::ViewFunction => {
                    self.textures.view_functions.0.is_none()
                        && self.textures.view_functions.1.is_none()
                }
            }
        }

        fn icon_for_index(&mut self, table: IconTable, index: u8) -> Option<usize> {
            let tex = match (table, index != 0) {
                (IconTable::Names, false) => self.textures.names.0.clone(),
                (IconTable::Names, true) => self.textures.names.1.clone(),
                (IconTable::ViewFunction, false) => self.textures.view_functions.0.clone(),
                (IconTable::ViewFunction, true) => self.textures.view_functions.1.clone(),
            }?;
            let idx = self.cache.len();
            self.cache.push(tex);
            Some(idx)
        }

        fn set_button_icon(&mut self, button: ButtonSlot, icon: usize) {
            if let Some(tex) = self.cache.get(icon) {
                match button {
                    ButtonSlot::Names => self.show_names_button.set_button_icon(tex),
                    ButtonSlot::ViewFunction => self.view_function_button.set_button_icon(tex),
                }
            }
        }
    }

    struct LiveTieIconSink {
        root: Gd<Node>,
        container: Option<Gd<Node>>,
        empty_set: Option<Gd<Texture2D>>,
        nodes: Vec<Gd<Node>>,
    }

    impl TieIconSink for LiveTieIconSink {
        type Node = usize;
        type Texture = ();

        fn get_node_by_name_rec(&mut self, name: &str) -> Option<usize> {
            let search_root = if name == super::TIE_SLOT_CONTAINER {
                &self.root
            } else {
                self.container.as_ref().unwrap_or(&self.root)
            };
            let node = find_node_rec(search_root, name)?;
            if name == super::TIE_SLOT_CONTAINER {
                self.container = Some(node.clone());
            }
            let idx = self.nodes.len();
            self.nodes.push(node);
            Some(idx)
        }

        fn set_visible(&mut self, node: usize, visible: bool) {
            if let Some(n) = self.nodes.get(node) {
                if let Ok(mut ci) = n.clone().try_cast::<CanvasItem>() {
                    ci.set_visible(visible);
                }
            }
        }

        fn empty_set_texture(&mut self) -> Option<()> {
            self.empty_set.as_ref().map(|_| ())
        }

        fn call_set_texture(&mut self, node: usize, _texture: ()) {
            if let (Some(n), Some(tex)) = (self.nodes.get_mut(node), self.empty_set.as_ref()) {
                n.call(ICON_SET_TEXTURE, &[tex.to_variant()]);
            }
        }
    }

    /// Adapts a live `EndGamePopUp` Godot control subtree to [`super::EndGamePopUpHost`].
    pub struct GodotEndGamePopUpHost<F> {
        root: Gd<Node>,
        nodes: Vec<Gd<Node>>,
        textures: Vec<Gd<Texture2D>>,
        empty_set: Option<Gd<Texture2D>>,
        overview: super::TeamOverview,
        winner: Option<GraphwarGameResult>,
        players: Vec<u32>,
        positions: Vec<u32>,
        teams: std::collections::HashMap<u32, u8>,
        lookup_texture: F,
    }

    impl<F> GodotEndGamePopUpHost<F>
    where
        F: FnMut(super::VictoryTextureKind, u32) -> Option<Gd<Texture2D>>,
    {
        #[allow(clippy::too_many_arguments)]
        pub fn new(
            end_game_pop_up: Gd<Control>,
            empty_set: Option<Gd<Texture2D>>,
            overview: super::TeamOverview,
            winner: Option<GraphwarGameResult>,
            players: Vec<u32>,
            positions: Vec<u32>,
            teams: std::collections::HashMap<u32, u8>,
            lookup_texture: F,
        ) -> Self {
            Self::from_node(
                end_game_pop_up.upcast(),
                empty_set,
                overview,
                winner,
                players,
                positions,
                teams,
                lookup_texture,
            )
        }

        #[allow(clippy::too_many_arguments)]
        pub fn from_node(
            root: Gd<Node>,
            empty_set: Option<Gd<Texture2D>>,
            overview: super::TeamOverview,
            winner: Option<GraphwarGameResult>,
            players: Vec<u32>,
            positions: Vec<u32>,
            teams: std::collections::HashMap<u32, u8>,
            lookup_texture: F,
        ) -> Self {
            Self {
                root,
                nodes: Vec::new(),
                textures: Vec::new(),
                empty_set,
                overview,
                winner,
                players,
                positions,
                teams,
                lookup_texture,
            }
        }
    }

    impl<F> super::EndGamePopUpHost for GodotEndGamePopUpHost<F>
    where
        F: FnMut(super::VictoryTextureKind, u32) -> Option<Gd<Texture2D>>,
    {
        type Node = usize;
        type Texture = usize;

        fn get_node_by_name_rec(&mut self, name: &str) -> Option<usize> {
            let node = find_node_rec(&self.root, name)?;
            let idx = self.nodes.len();
            self.nodes.push(node);
            Some(idx)
        }

        fn get_child_icon(&mut self, container: usize, name: &str) -> Option<usize> {
            let parent = self.nodes.get(container)?;
            let node = find_node_rec(parent, name)?;
            let idx = self.nodes.len();
            self.nodes.push(node);
            Some(idx)
        }

        fn set_label_text(&mut self, label: usize, text: &str) {
            if let Some(n) = self.nodes.get(label) {
                if let Ok(mut lbl) = n.clone().try_cast::<Label>() {
                    lbl.set_text(text);
                }
            }
        }

        fn set_visible(&mut self, node: usize, visible: bool) {
            if let Some(n) = self.nodes.get(node) {
                if let Ok(mut ci) = n.clone().try_cast::<CanvasItem>() {
                    ci.set_visible(visible);
                }
            }
        }

        fn clear_texture(&mut self, node: usize) {
            if let Some(n) = self.nodes.get_mut(node) {
                n.call(ICON_SET_TEXTURE, &[Variant::nil()]);
            }
        }

        fn call_set_texture(&mut self, node: usize, texture: usize) {
            if let (Some(n), Some(tex)) = (self.nodes.get_mut(node), self.textures.get(texture)) {
                n.call(ICON_SET_TEXTURE, &[tex.to_variant()]);
            }
        }

        fn has_cached_texture(&self, _kind: super::VictoryTextureKind, _entity_id: u32) -> bool {
            true
        }

        fn get_texture(
            &mut self,
            kind: super::VictoryTextureKind,
            entity_id: u32,
        ) -> Option<usize> {
            let tex = (self.lookup_texture)(kind, entity_id)?;
            let idx = self.textures.len();
            self.textures.push(tex);
            Some(idx)
        }

        fn empty_set_texture(&mut self) -> Option<usize> {
            let tex = self.empty_set.clone()?;
            let idx = self.textures.len();
            self.textures.push(tex);
            Some(idx)
        }

        fn team_overview(&self) -> super::TeamOverview {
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
}

#[cfg(feature = "gdext-bindings")]
pub use godot_host::LivePlayScreenControl;

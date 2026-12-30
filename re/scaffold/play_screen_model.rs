// Offline controller, flow helpers and frame snapshots for tests and development tools.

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

/// Rich-text overlay node displaying current and historical function expressions.
pub const CONNECT_NODE: &str = "ViewFunctionsLabel";

/// Resource path for the empty-set icon displayed on a draw (`Tie!`).
pub const EMPTY_SET_ICON_PATH: &str = "res://empty_set.svg";

/// End-game popup label node names (`TeamVictoryLabel`, `SelfVictoryLabel`).
pub const VICTORY_LABELS: [&str; 2] = ["TeamVictoryLabel", "SelfVictoryLabel"];

/// No frozen instant. All valid subsecond values denote a paused clock.
pub const RUNNING_TICK_NANOS: u32 = crate::graphwar_tick_handler::NANOS_PER_SECOND;

/// Ordered icon child node names inside each `VictoryPlayerContainer{index}` slot.
pub const VICTORY_ICON_NODES: [&str; 3] = ["SkinIcon", "FaceIcon", "HatIcon"];

/// Foreground color `(1, 1, 1, 1)` pushed by [`GraphwarPlayScreenControl::append_debug_text`].
pub const DEBUG_TEXT_COLOR: [f32; 4] = [1.0, 1.0, 1.0, 1.0];

/// Black text outline color `(0, 0, 0, 1)` pushed for debug and function history lines.
pub const DEBUG_OUTLINE_COLOR: [f32; 4] = [0.0, 0.0, 0.0, 1.0];

/// Target icon state for `PlayPauseButton` during replay playback.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PlayPauseIcon {
    /// Paused (a frozen instant): display `play_option.svg`.
    Play,
    /// Playing: display `pause_option.svg`.
    Pause,
}

/// Returns whether `YButton` should be disabled (`true` in `NormalFunction`, `false` in `DiffEqFunction`).
pub const fn y_button_disabled_for_function_mode(function_mode: u8) -> bool {
    (function_mode & 1) ^ 1 != 0
}

/// Formats `TimerLabel` as `MM:SS` when a turn deadline is active, centered 5-char remaining turns when a turn limit is active, or 5 spaces otherwise.
pub fn format_timer_label(
    now_tick: u32,
    end_of_turn_tick: Option<u32>,
    turn_limit: Option<u32>,
    turn_count: u32,
) -> String {
    read_timer_label(now_tick, end_of_turn_tick, || turn_limit, || turn_count)
}

fn read_timer_label(
    now_tick: u32,
    end_of_turn_tick: Option<u32>,
    turn_limit: impl FnOnce() -> Option<u32>,
    turn_count: impl FnOnce() -> u32,
) -> String {
    if let Some(end) = end_of_turn_tick {
        let rem = end.saturating_sub(now_tick);
        let mins = rem / 3600;
        let secs = (rem / 60) % 60;
        format!("{:02}:{:02}", mins, secs)
    } else if let Some(limit) = turn_limit() {
        let rem_turns = limit.saturating_sub(turn_count());
        format!("{:^5}", rem_turns)
    } else {
        TIMER_BLANK_TEXT.to_string()
    }
}

/// Operator and parenthesis characters wrapped with [`ZERO_WIDTH_SPACE`] for line-wrapping in `ViewFunctionsLabel`.
pub const ZERO_WIDTH_OPERATORS: [char; 7] = ['+', '-', '*', '/', '^', '(', ')'];

/// Zero-width space (`U+200B`) inserted around each operator in [`ZERO_WIDTH_OPERATORS`].
pub const ZERO_WIDTH_SPACE: char = '\u{200b}';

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

/// Engine-independent model for offline widget checks.
#[derive(Debug)]
pub struct PlayScreenState {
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

impl Default for PlayScreenState {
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

impl PlayScreenState {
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
        backend.subscribe_to_event(SUBSCRIBED_SIGNALS[0], Box::new(move |event| {
            WeakCaller::call(info.clone(), |screen, _| screen.on_function_event(), event);
        }));
        let fire = control.borrow().weak_self.clone();
        backend.subscribe_to_event(SUBSCRIBED_SIGNALS[1], Box::new(move |event| {
            WeakCaller::call(fire.clone(), |screen, _| screen.on_function_event(), event);
        }));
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
                        PlayScreenState::add_player_victory_icon(&mut adapter, player_id, slot_index);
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
                        PlayScreenState::add_player_victory_icon(&mut adapter, player_id, slot_index);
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
                            PlayScreenState::add_player_victory_icon(&mut adapter, entity_id, slot_index);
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
                            PlayScreenState::add_player_victory_icon(&mut adapter, entity_id, slot_index);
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
}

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

impl PlayScreenState {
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
        let timer_text = read_timer_label(
            host.now_tick(),
            host.end_of_turn_tick(),
            || host.turn_limit(),
            || host.turn_count(),
        );
        host.set_timer_text(&timer_text);
        report.timer_text = Some(timer_text);

        // --- Section B: ViewFunctionsLabel ---
        let now_tick = host.now_tick();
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

/// Host abstraction for clearing `ViewFunctionsLabel`.
pub trait DebugLabelSink {
    /// Handle to the `RichTextLabel` widget.
    type Label: Copy;

    /// Returns the `ViewFunctionsLabel` handle.
    fn debug_text_label(&mut self) -> Self::Label;

    /// Calls `RichTextLabel::clear` on `label`.
    fn rich_text_clear(&mut self, label: Self::Label);
}

impl PlayScreenState {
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

impl PlayScreenState {
    /// Appends a player's colored, outlined function entry (`"{name}: f(x) = ..."` or `"dy/dx = ..."`) to `ViewFunctionsLabel`.
    pub fn append_function_entry<S>(
        sink: &mut S,
        entry_label: String,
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
        sink.append_text(label, &(entry_label + ENTRY_LABEL_SUFFIX));
        sink.append_text(
            label,
            if is_derivative {
                DERIVATIVE_PREFIX
            } else {
                FUNCTION_PREFIX
            },
        );
        let wrapped = wrap_operators_with_zero_width_space(&function_text);
        drop(function_text);
        sink.append_text(label, &wrapped);
        drop(wrapped);
        sink.append_text(label, NEWLINE);
        for _ in 0..FUNCTION_ENTRY_POPS {
            sink.pop(label);
        }
    }
}

impl PlayScreenState {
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
}

impl PlayScreenState {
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

/// Host abstraction for [`PlayScreenState::add_tie_icon`].
pub trait TieIconSink {
    type Node: Copy;
    type Texture: Copy;

    fn get_node_by_name_rec(&mut self, name: &str) -> Option<Self::Node>;
    fn set_visible(&mut self, node: Self::Node, visible: bool);
    fn empty_set_texture(&mut self) -> Option<Self::Texture>;
    fn call_set_texture(&mut self, node: Self::Node, texture: Self::Texture);
}

/// Player summary row used to compute [`TeamOverview`] in offline end-game popup tests.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EndGamePlayer {
    pub player_id: u32,
    pub connection_id: u32,
    pub team: Option<u8>,
    pub is_bot: bool,
}

#[cfg(not(feature = "player-build"))]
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

/// Host abstraction providing node lookups, texture operations, and manager queries for [`PlayScreenState::update_end_game_pop_up`].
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

/// Summary of nodes and icons updated by [`PlayScreenState::update_end_game_pop_up`].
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

impl PlayScreenState {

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

/// A frozen clock contains a valid nanosecond field.
pub const fn play_pause_is_paused(tick_override_nanos: u32) -> bool {
    tick_override_nanos != RUNNING_TICK_NANOS
}

/// Host abstraction providing state queries and UI widget setters for [`PlayScreenState::process`].
pub trait PlayScreenProcessHost {
    type Label: Copy;

    /// Returns `true` when `GraphwarBackend` currently holds an active `GraphwarGameClient`.
    fn has_game_client(&self) -> bool;

    // --- Section A: TimerLabel ---
    /// Queried separately for the timer and the subsequent history refresh.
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

/// Per-frame diagnostic summary returned by [`PlayScreenState::process`].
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

impl PlayScreenState {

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

fn read_backend_frame_header(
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

    let (now_tick, tick_override_nanos) = tick_mod
        .map(|m| {
            let clock = m.borrow();
            let nanos = clock
                .frozen_now
                .map(|t| t.saturating_duration_since(clock.base).subsec_nanos())
                .unwrap_or(RUNNING_TICK_NANOS);
            (clock.current_tick, nanos)
        })
        .unwrap_or((0, RUNNING_TICK_NANOS));

    let end_of_turn_tick = turn_mod.and_then(|m| {
        m.borrow().get_end_of_turn_tick().as_ref().copied()
    });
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
    ) = read_backend_frame_header(client);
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
    ) = read_backend_frame_header(client);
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

impl PlayScreenState {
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

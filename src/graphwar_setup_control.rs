//! Match setup controller (`GraphwarSetupControl`) managing room options, team player rows,
//! leader permissions, chat overlay state, and local IP display on the `GameSetup` screen.

use crate::graphwar_campaign_control::LEVEL_INFO;
use crate::graphwar_game_client::GraphwarGameClient;
use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode};
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_root_node::Screen;
use crate::graphwar_turn_manager::TurnMode;

#[cfg(feature = "gdext-bindings")]
use std::{
    collections::HashMap,
    net::{SocketAddr, TcpStream},
};

#[cfg(feature = "gdext-bindings")]
use crate::{
    graphwar_button::GraphwarButton,
    graphwar_client_connection_handler::GraphwarClientConnectionHandler,
    graphwar_color_manager::GraphwarColorManager,
    graphwar_event::{self as ge, GraphwarEvent},
    graphwar_game_state_manager::GraphwarGameStateManager,
    graphwar_graphics_manager::GraphwarGraphicsManager,
    graphwar_mode_manager::GraphwarModeManager,
    graphwar_name_manager::GraphwarNameManager,
    graphwar_nodes::GraphwarNodes,
    graphwar_rank_manager::GraphwarRankManager,
    graphwar_root_node::GraphwarRootNode,
    graphwar_soldier_manager::SoldierTable,
    graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager},
    graphwar_texture_loader::GraphwarTextureLoader,
    graphwar_turn_manager::GraphwarTurnManager,
};
#[cfg(feature = "gdext-bindings")]
use godot::{
    builtin::{Color, GString},
    classes::{
        file_access::ModeFlags, BaseButton, Button, Control, FileAccess, HBoxContainer, IControl,
        Label, LineEdit, Node, PackedScene, RichTextLabel, VBoxContainer,
    },
    prelude::*,
};

/// Button icon resource paths for `AxisMode` variants (`0..=3`).
pub const AXIS_ICONS: [&str; 4] = [
    "res://axis_option_0.svg",
    "res://axis_option_1.svg",
    "res://axis_option_2.svg",
    "res://axis_option_3.svg",
];

/// Button icon resource paths for `FunctionMode` variants (`0..=1`).
pub const FUNCTION_MODE_ICONS: [&str; 2] = ["res://fx_option.svg", "res://dx_dy_option.svg"];

/// Button icon resource paths for `TurnMode` variants (`0..=1`).
pub const TURN_MODE_ICONS: [&str; 2] = [
    "res://turns_sequential.svg",
    "res://turns_simultaneous.svg",
];

/// Button icon resource paths for `TimeMode` variants (`0..=5`, where `5` is unlimited).
pub const TIME_MODE_ICONS: [&str; 6] = [
    "res://turn_30s.svg",
    "res://turn_1m.svg",
    "res://turn_2m.svg",
    "res://turn_3m.svg",
    "res://turn_5m.svg",
    "res://turn_inf.svg",
];

/// Contiguous wire-name table covering `FunctionMode` (2), `AxisMode` (4), and `TimeMode` (6).
pub const MODE_NAME_TABLE: [&str; 12] = [
    "NormalFunction",
    "DiffEqFunction",
    "NoAxis",
    "OnlyMain",
    "EveryFive",
    "EveryUnit",
    "Timer30s",
    "Timer1m",
    "Timer2m",
    "Timer3m",
    "Timer5m",
    "TimerInf",
];

/// Wire-name table for `TurnMode` variants (`0..=1`).
pub const TURN_MODE_NAMES: [&str; 2] = ["SequentialTurns", "SimultaneousTurns"];

pub use crate::graphwar_mode_manager::TimeMode;

/// All six turn-timer options ordered by discriminant.
pub const ALL_TIME_MODES: [TimeMode; 6] = [
    TimeMode::Timer30s,
    TimeMode::Timer1m,
    TimeMode::Timer2m,
    TimeMode::Timer3m,
    TimeMode::Timer5m,
    TimeMode::TimerInf,
];

impl TimeMode {
    /// All six turn-timer options ordered by discriminant.
    pub const ALL: [TimeMode; 6] = ALL_TIME_MODES;

    /// Converts a raw discriminant byte into a `TimeMode`, returning `None` if out of range.
    pub const fn from_u8(v: u8) -> Option<TimeMode> {
        Some(match v {
            0 => TimeMode::Timer30s,
            1 => TimeMode::Timer1m,
            2 => TimeMode::Timer2m,
            3 => TimeMode::Timer3m,
            4 => TimeMode::Timer5m,
            5 => TimeMode::TimerInf,
            _ => return None,
        })
    }

    pub const fn as_u8(self) -> u8 {
        self as u8
    }

    /// Returns the wire identifier string (`"Timer30s"`..=`"TimerInf"`).
    pub const fn name(self) -> &'static str {
        self.as_str()
    }

    /// Returns the button icon resource path for this timer mode.
    pub const fn icon_path(self) -> &'static str {
        self.icon()
    }

    /// Returns the turn duration in seconds, or `None` for `TimerInf`.
    pub const fn duration_secs(self) -> Option<u32> {
        self.seconds()
    }

    /// Returns the initial countdown value shown at turn start (`duration - 1`), or `None` for `TimerInf`.
    pub const fn initial_timer_secs(self) -> Option<u32> {
        match self.duration_secs() {
            Some(d) => Some(d - 1),
            None => None,
        }
    }

    /// Formats the initial turn countdown as `mm:ss`, returning `None` for `TimerInf`.
    pub fn timer_label(self) -> Option<String> {
        self.initial_timer_secs()
            .map(|s| format!("{:02}:{:02}", s / 60, s % 60))
    }

    /// Advances to the next timer option in discriminant cycle order.
    pub const fn next(self) -> TimeMode {
        ALL_TIME_MODES[(self as usize + 1) % ALL_TIME_MODES.len()]
    }

    /// Steps back to the previous timer option in discriminant cycle order.
    pub const fn prev(self) -> TimeMode {
        ALL_TIME_MODES[(self as usize + ALL_TIME_MODES.len() - 1) % ALL_TIME_MODES.len()]
    }

    /// Decodes a campaign `LevelModes::time_byte` into a `TimeMode`.
    pub const fn from_level_byte(byte: u8) -> Option<TimeMode> {
        TimeMode::from_u8(byte)
    }
}

impl AxisMode {
    pub const fn as_u8(self) -> u8 {
        self as u8
    }

    /// Returns the button icon resource path for this axis mode.
    pub const fn icon_path(self) -> &'static str {
        AXIS_ICONS[self as usize]
    }

    /// Returns the wire identifier string (`"NoAxis"`..=`"EveryUnit"`).
    pub const fn name(self) -> &'static str {
        MODE_NAME_TABLE[2 + self as usize]
    }

    /// Advances to the next axis mode in discriminant cycle order.
    pub const fn next(self) -> AxisMode {
        AxisMode::ALL[(self as usize + 1) % AxisMode::ALL.len()]
    }

    pub const fn prev(self) -> AxisMode {
        AxisMode::ALL[(self as usize + AxisMode::ALL.len() - 1) % AxisMode::ALL.len()]
    }
}

impl FunctionMode {
    pub const ALL: [FunctionMode; 2] = [FunctionMode::NormalFunction, FunctionMode::DiffEqFunction];

    pub const fn as_u8(self) -> u8 {
        self as u8
    }

    /// Returns the button icon resource path for this function mode.
    pub const fn icon_path(self) -> &'static str {
        FUNCTION_MODE_ICONS[self as usize]
    }

    pub const fn name(self) -> &'static str {
        MODE_NAME_TABLE[self as usize]
    }

    /// Toggles to the alternate function mode.
    pub const fn next(self) -> FunctionMode {
        FunctionMode::ALL[(self as usize + 1) % FunctionMode::ALL.len()]
    }

    pub const fn prev(self) -> FunctionMode {
        FunctionMode::ALL[(self as usize + FunctionMode::ALL.len() - 1) % FunctionMode::ALL.len()]
    }
}

impl TurnMode {
    pub const ALL: [TurnMode; 2] = [TurnMode::SequentialTurns, TurnMode::SimultaneousTurns];

    pub const fn as_u8(self) -> u8 {
        self as u8
    }

    /// Returns the button icon resource path for this turn mode.
    pub const fn icon_path(self) -> &'static str {
        TURN_MODE_ICONS[self as usize]
    }

    /// Returns the wire identifier string (`"SequentialTurns"` or `"SimultaneousTurns"`).
    pub const fn name(self) -> &'static str {
        TURN_MODE_NAMES[self as usize]
    }

    /// Toggles to the alternate turn mode.
    pub const fn next(self) -> TurnMode {
        TurnMode::ALL[(self as usize + 1) % TurnMode::ALL.len()]
    }

    pub const fn prev(self) -> TurnMode {
        TurnMode::ALL[(self as usize + TurnMode::ALL.len() - 1) % TurnMode::ALL.len()]
    }
}

/// Four-mode room configuration displayed by the setup mode buttons and advertised in `GameInfo`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SetupOptions {
    pub axis: AxisMode,
    pub function: FunctionMode,
    pub turns: TurnMode,
    pub time: TimeMode,
}

/// Default mode configuration when creating a new room.
pub const ROOM_DEFAULT_OPTIONS: SetupOptions = SetupOptions {
    axis: AxisMode::EveryUnit,
    function: FunctionMode::NormalFunction,
    turns: TurnMode::SequentialTurns,
    time: TimeMode::Timer1m,
};

impl SetupOptions {
    /// Returns [`ROOM_DEFAULT_OPTIONS`].
    pub const fn room_default() -> SetupOptions {
        ROOM_DEFAULT_OPTIONS
    }

    /// Builds the four-mode configuration for campaign level `index`.
    pub fn from_level(index: usize) -> Option<SetupOptions> {
        let info = LEVEL_INFO.get(index)?;
        let m = info.modes;
        let axis = match m.axis() {
            0 => AxisMode::NoAxis,
            1 => AxisMode::OnlyMain,
            2 => AxisMode::EveryFive,
            3 => AxisMode::EveryUnit,
            _ => return None,
        };
        let function = match m.function() {
            0 => FunctionMode::NormalFunction,
            1 => FunctionMode::DiffEqFunction,
            _ => return None,
        };
        let turns = match m.turn() {
            0 => TurnMode::SequentialTurns,
            1 => TurnMode::SimultaneousTurns,
            _ => return None,
        };
        Some(SetupOptions {
            axis,
            function,
            turns,
            time: TimeMode::from_level_byte(m.time())?,
        })
    }

    /// Returns the four mode button icon paths in panel order (`[axis, function, turns, time]`).
    pub fn icons(&self) -> [&'static str; 4] {
        [
            AXIS_ICONS[self.axis as usize],
            FUNCTION_MODE_ICONS[self.function as usize],
            TURN_MODE_ICONS[self.turns as usize],
            self.time.icon_path(),
        ]
    }

    /// Returns the four wire mode names in panel order (`[axis, function, turns, time]`).
    pub fn names(&self) -> [&'static str; 4] {
        [
            MODE_NAME_TABLE[2 + self.axis as usize],
            MODE_NAME_TABLE[self.function as usize],
            TURN_MODE_NAMES[self.turns as usize],
            self.time.name(),
        ]
    }

    /// Returns the initial `mm:ss` countdown label, or `None` when unlimited.
    pub fn timer_label(&self) -> Option<String> {
        self.time.timer_label()
    }

    /// Returns `true` when the selected time mode has a finite per-turn countdown.
    pub fn has_turn_clock(&self) -> bool {
        self.time.duration_secs().is_some()
    }
}

/// Maximum number of soldier slots per player row.
pub const MAX_SOLDIERS_PER_PLAYER: u8 = 5;

/// Team column in the setup lobby (`Team1Container` or `Team2Container`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Team {
    One,
    Two,
}

impl Team {
    /// Returns the opposing team.
    pub const fn other(self) -> Team {
        match self {
            Team::One => Team::Two,
            Team::Two => Team::One,
        }
    }

    /// Returns the Godot container node name for this team.
    pub const fn container(self) -> &'static str {
        match self {
            Team::One => "Team1Container",
            Team::Two => "Team2Container",
        }
    }

    /// Returns the `ChangeTeamButton` arrow icon resource path for a row in this team.
    pub const fn change_icon(self) -> &'static str {
        match self {
            Team::One => "res://arrow_right.svg",
            Team::Two => "res://arrow_left.svg",
        }
    }
}

/// Standalone model of a single player entry row in `GameSetup`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PlayerEntry {
    pub name: String,
    /// Bot difficulty tier (`0..=5`), or `None` for a human player.
    pub bot_level: Option<u8>,
    pub team: Team,
    /// Active soldier count clamped to `0..=MAX_SOLDIERS_PER_PLAYER`.
    pub soldiers: u8,
}

impl PlayerEntry {
    /// Creates a human player row with `soldiers` clamped to [`MAX_SOLDIERS_PER_PLAYER`].
    pub fn human(name: impl Into<String>, team: Team, soldiers: u8) -> PlayerEntry {
        PlayerEntry {
            name: name.into(),
            bot_level: None,
            team,
            soldiers: soldiers.min(MAX_SOLDIERS_PER_PLAYER),
        }
    }

    /// Creates a bot player row with `level` clamped to `0..=5` and `soldiers` clamped to [`MAX_SOLDIERS_PER_PLAYER`].
    pub fn bot(level: u8, name: impl Into<String>, team: Team, soldiers: u8) -> PlayerEntry {
        PlayerEntry {
            name: name.into(),
            bot_level: Some(level.min(5)),
            team,
            soldiers: soldiers.min(MAX_SOLDIERS_PER_PLAYER),
        }
    }

    pub fn is_bot(&self) -> bool {
        self.bot_level.is_some()
    }

    /// Increments `soldiers` up to [`MAX_SOLDIERS_PER_PLAYER`], returning `true` if changed.
    pub fn add_soldier(&mut self) -> bool {
        if self.soldiers >= MAX_SOLDIERS_PER_PLAYER {
            return false;
        }
        self.soldiers += 1;
        true
    }

    /// Decrements `soldiers` down to `0`, returning `true` if changed.
    pub fn remove_soldier(&mut self) -> bool {
        if self.soldiers == 0 {
            return false;
        }
        self.soldiers -= 1;
        true
    }

    /// Moves this player row to the opposing team.
    pub fn change_team(&mut self) {
        self.team = self.team.other();
    }

    /// Returns `(slot_index, occupied)` pairs for all [`MAX_SOLDIERS_PER_PLAYER`] slots.
    pub fn soldier_slots(&self) -> [(u8, bool); MAX_SOLDIERS_PER_PLAYER as usize] {
        let mut out = [(0u8, false); MAX_SOLDIERS_PER_PLAYER as usize];
        let mut i = 0;
        while i < out.len() {
            out[i] = (i as u8, (i as u8) < self.soldiers);
            i += 1;
        }
        out
    }
}

/// Returns the player soldier count configured for campaign level `index`.
pub fn campaign_soldier_count(index: usize) -> Option<u32> {
    LEVEL_INFO.get(index).map(|l| l.soldiers)
}

/// Returns the optional turn limit configured for campaign level `index` (`Some(None)` if unlimited).
pub fn campaign_turn_limit(index: usize) -> Option<Option<u32>> {
    LEVEL_INFO.get(index).map(|l| l.turn_limit)
}

/// Screen transition outcome triggered by setup start, cancel, or exit controls.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SetupAction {
    /// Enter the active match screen (`Screen::PlayScreen`).
    StartMatch,
    /// Ignore the press silently without showing a prompt.
    SilentNoOp,
    /// Return to `Screen`.
    Back(Screen),
}

/// Returns `true` when both `Team::One` and `Team::Two` contain at least one player entry.
pub fn can_start(entries: &[PlayerEntry]) -> bool {
    entries.iter().any(|e| e.team == Team::One) && entries.iter().any(|e| e.team == Team::Two)
}

/// Evaluates pressing `Start` on `GameSetup`: transitions to `PlayScreen` only when both teams are populated.
pub fn start_action(entries: &[PlayerEntry]) -> SetupAction {
    if can_start(entries) {
        SetupAction::StartMatch
    } else {
        SetupAction::SilentNoOp
    }
}

/// Evaluates pressing the exit button on `GameSetup`.
pub const fn exit_action() -> SetupAction {
    SetupAction::Back(Screen::LanLobby)
}

/// Evaluates pressing `Start` on `JoinLevelPopUp`.
pub const fn join_level_start() -> SetupAction {
    SetupAction::StartMatch
}

/// Evaluates pressing `Cancel` on `JoinLevelPopUp`.
pub const fn join_level_cancel() -> SetupAction {
    SetupAction::Back(Screen::Campaign)
}

/// Byte offset of the cached `ChatBox` `RichTextLabel` handle on `GraphwarSetupControl`.
pub const CLEAR_STATE_CHAT_OFFSET: usize = 0x118;

/// Byte offsets of the two cached chat toggle button handles (`ChatButtonSetup` and `ChatButtonPlay`).
pub const CLEAR_STATE_ICON_BUTTON_OFFSETS: [usize; 2] = [0xc0, 0xe0];

/// Default chat texture lookup key (`ClosedNoUnread`) restored by `clear_state`.
pub const CLEAR_STATE_DEFAULT_ICON_KEY: u8 = 0;

/// Scene node name of the rich-text chat history box cleared by `clear_state`.
pub const CLEAR_STATE_CHAT_NODE: &str = "ChatBox";

/// Resets standalone signal-test chat log and icon state keys to their initial defaults.
pub fn clear_state_pure(chat_log: &mut Vec<String>, icon_keys: &mut [u8; 2]) -> usize {
    chat_log.clear();
    *icon_keys = [CLEAR_STATE_DEFAULT_ICON_KEY; 2];
    CLEAR_STATE_ICON_BUTTON_OFFSETS.len()
}

/// Scene node name of the in-match chat toggle button.
pub const PLAY_CHAT_BUTTON_NODE: &str = "ChatButtonPlay";

/// Converts an `enable_play_chat_button(enabled)` flag into the `BaseButton::set_disabled` boolean (`!enabled`).
pub const fn play_chat_button_disabled(enabled: bool) -> bool {
    !enabled
}

/// Deferred method name invoked by `on_visibility_change`.
pub const DEFERRED_FORCE_TITLE_UPDATE: &str = "force_title_update";

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_setup_control__time_mode_convergence_tests.rs"]
mod time_mode_convergence_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_setup_control__axis_mode_convergence_tests.rs"]
mod axis_mode_convergence_tests;

/// Player entry row scene path for Team 1.
pub const TEAM1_ENTRY_SCENE_PATH: &str = "res://team1_entry.tscn";
/// Player entry row scene path for Team 2.
pub const TEAM2_ENTRY_SCENE_PATH: &str = "res://team2_entry.tscn";

/// Crash-canary file path guarding local LAN IP probing for `GameIpLabel`.
pub const LOCAL_IP_CONFIG_PATH: &str = "user://local_ip.config";

/// Icon resource path for `LockButton` when the room is locked.
pub const LOCK_ICON_PATH: &str = "res://lock.svg";
/// Icon resource path for `LockButton` when the room is unlocked.
pub const UNLOCK_ICON_PATH: &str = "res://unlock.svg";

/// Fallback texture resource path used by `update_rank` when a player has no resolved rank icon.
pub const EMPTY_RANK_FALLBACK_ICON_PATH: &str = crate::graphwar_texture_loader::NO_HAT_TYPO_PATH;

/// Tri-state chat toggle button icon resource paths (`0` = closed, `1` = open, `2` = unread).
pub const CHAT_ICON_PATHS: [&str; 3] = [
    "res://no_chat.svg",
    "res://view_chat.svg",
    "res://no_chat_new_chat.svg",
];

/// Width divisor computing `ChatBox` font size: `(control_size.x / 50.0) as i32`.
pub const CHAT_FONT_SIZE_DIVISOR: f32 = 50.0;
/// Outline thickness pushed onto `ChatBox` rich-text entries.
pub const CHAT_OUTLINE_SIZE: i32 = 4;
/// Opaque black outline RGBA color pushed onto `ChatBox` rich-text entries.
pub const CHAT_OUTLINE_COLOR: [f32; 4] = [0.0, 0.0, 0.0, 1.0];
/// Opaque white message body RGBA color pushed onto `ChatBox` rich-text entries.
pub const CHAT_BODY_COLOR: [f32; 4] = [1.0, 1.0, 1.0, 1.0];
/// Fallback sender name RGB color (`[128, 128, 128]`) when the sender's connection has no active players.
pub const CHAT_FALLBACK_SENDER_RGB: [u8; 3] = [128, 128, 128];

/// Byte discriminant of `GraphwarGameState::Setup`.
pub const GAME_STATE_SETUP_BYTE: u8 = 1;

/// Backend event channel name subscribed in `ready` for `GameStateInfo` updates.
pub const GAME_STATE_INFO_EVENT_NAME: &str = "game_state_info_event";
/// Backend event channel name subscribed in `ready` for `ChatMessage` broadcasts.
pub const CHAT_MESSAGE_EVENT_NAME: &str = "chat_message_event";

/// Tri-state chat icon key shared with `GraphwarTextureLoader`.
pub use crate::graphwar_texture_loader::ChatTextures as ChatIconState;

impl ChatIconState {
    /// Numeric lookup key (`0`, `1`, or `2`) for `GraphwarTextureLoader::get_chat_texture`.
    pub const fn as_u8(self) -> u8 {
        self as u8
    }

    /// Resource path of the chat button icon for this state.
    pub const fn icon_path(self) -> &'static str {
        CHAT_ICON_PATHS[self as usize]
    }

    /// Target popup visibility after clicking a chat button (`true` unless already `Open`).
    pub const fn toggled_open(self) -> bool {
        !matches!(self, ChatIconState::Open)
    }

    /// Next icon state after clicking a chat button (`Open` or `ClosedNoUnread`).
    pub const fn toggled_state(self) -> ChatIconState {
        if self.toggled_open() {
            ChatIconState::Open
        } else {
            ChatIconState::ClosedNoUnread
        }
    }
}

/// Selects the `LockButton` icon resource path for `locked`.
pub const fn lock_option_icon_path(locked: bool) -> &'static str {
    if locked {
        LOCK_ICON_PATH
    } else {
        UNLOCK_ICON_PATH
    }
}

/// Computes `ChatBox` font size from the control width (`(width / 50.0) as i32`).
pub fn chat_font_size_for_width(width: f32) -> i32 {
    (width / CHAT_FONT_SIZE_DIVISOR) as i32
}

/// Team one fills from the right edge of a five-slot row, team two from the left.
pub fn soldier_slots(team: Option<Team>, soldier_count: usize) -> impl Iterator<Item = bool> {
    let is_team1 = matches!(team, Some(Team::One));
    let n = soldier_count as i32;
    let mut counter = if is_team1 { n.wrapping_sub(4) } else { n };
    let step: i32 = if is_team1 { 1 } else { -1 };
    std::iter::repeat_with(move || {
        let visible = counter > 0;
        counter = counter.saturating_add(step);
        visible
    })
}

/// Stored chat history record pairing a sender connection ID, lazily cached sender name, and message body.
#[repr(C)]
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ChatMessageEntry {
    /// Connection ID of the sender (`ChatMessage` payload).
    pub sender_connection_id: u32,
    /// Sender name cached on first render from the lowest `player_id` on `sender_connection_id`.
    pub cached_sender_name: Option<String>,
    /// Chat message body text.
    pub text: String,
}

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/graphwar_setup_control_model.rs");

#[cfg(feature = "gdext-bindings")]
/// Godot `Control` node driving the `GameSetup` screen and shared chat overlay.
///
/// Field declaration order matches the binary drop order and exact 512-byte release layout.
#[derive(GodotClass)]
#[class(base = Control)]
pub struct GraphwarSetupControl {
    base: Base<Control>,
    team1_entry_scene: Gd<PackedScene>,
    team2_entry_scene: Gd<PackedScene>,
    team1_entries: HashMap<u32, Gd<Control>>,
    team2_entries: HashMap<u32, Gd<Control>>,
    room_name_line_edit: Option<Gd<LineEdit>>,
    axis_mode_button: Option<Gd<GraphwarButton>>,
    function_mode_button: Option<Gd<GraphwarButton>>,
    turn_mode_button: Option<Gd<GraphwarButton>>,
    turn_time_button: Option<Gd<GraphwarButton>>,
    lock_button: Option<Gd<GraphwarButton>>,
    chat_button_setup: Option<Gd<GraphwarButton>>,
    chat_button_play: Option<Gd<GraphwarButton>>,
    chat_pop_up: Option<Gd<Control>>,
    chat_box: Option<Gd<RichTextLabel>>,
    chat_line_edit: Option<Gd<LineEdit>>,
    chat_messages: Vec<ChatMessageEntry>,
    prev_axis_mode: AxisMode,
    prev_function_mode: FunctionMode,
    prev_turn_mode: TurnMode,
    prev_time_mode: TimeMode,
    prev_locked: bool,
    chat_dirty: bool,
    ip_dirty: bool,
    prev_is_leader_local: Option<bool>,
    chat_icon_state: ChatIconState,
}

#[cfg(feature = "gdext-bindings")]
impl GraphwarSetupControl {
    /// Missing names leave the label untouched. An empty name clears it.
    pub fn update_name(player_id: u32, row: Gd<Control>, client: &GraphwarGameClient) {
        let names = client.get_module::<GraphwarNameManager>();
        let mut label =
            GraphwarNodes::get_node_by_name_rec::<Label>(row.clone().upcast(), "PlayerNameLabel")
                .unwrap();
        let names = names.borrow();
        if let Some(name) = names.get_name(player_id) {
            label.set_text(&name);
        }
    }

    /// Missing ranks and ranks without a loaded icon share the empty texture.
    pub fn update_rank(
        player_id: u32,
        row: Gd<Control>,
        client: &GraphwarGameClient,
        loader: &GraphwarTextureLoader,
    ) {
        let ranks = client.get_module::<GraphwarRankManager>();
        let mut icon =
            GraphwarNodes::get_node_by_name_rec::<Control>(row.clone().upcast(), "RankIcon")
                .unwrap();
        let ranks = ranks.borrow();
        if let Some(texture) = ranks
            .get_rank(player_id)
            .and_then(|rank| loader.get_rank_texture(rank))
        {
            icon.call("set_texture", &[texture.to_variant()]);
        } else {
            icon.call("set_texture", &[loader.get_empty_texture().to_variant()]);
        }
    }

    /// Each slot keeps its previous textures until the new graphics are available.
    pub fn update_soldiers(
        player_id: u32,
        row: Gd<Control>,
        client: &GraphwarGameClient,
        loader: &GraphwarTextureLoader,
    ) {
        let soldiers = client.get_module::<SoldierTable>();
        let soldiers = soldiers.borrow();
        let teams = client.get_module::<GraphwarTeamManager>();
        let teams = teams.borrow();
        let graphics = client.get_module::<GraphwarGraphicsManager>();
        let graphics = graphics.borrow();
        let team = teams.get_team(player_id).map(|team| match team {
            GraphwarTeam::Team1 => Team::One,
            GraphwarTeam::Team2 => Team::Two,
        });
        let owned = soldiers.get_soldiers_from_owner(player_id);
        let container = GraphwarNodes::get_node_by_name_rec::<HBoxContainer>(
            row.clone().upcast(),
            "SoldierIconContainer",
        )
        .unwrap();
        let slots = container.get_children();
        for (slot, visible) in slots.iter_shared().zip(soldier_slots(team, owned.len())) {
            let mut skin =
                GraphwarNodes::get_node_by_name_rec::<Control>(slot.clone().upcast(), "SkinIcon").unwrap();
            skin.set_visible(visible);
            if let Some(texture) = graphics
                .get_skin_graphics(player_id)
                .and_then(|name| loader.get_skin_texture(name))
            {
                skin.call("set_texture", &[texture.to_variant()]);
            }

            let mut face =
                GraphwarNodes::get_node_by_name_rec::<Control>(slot.clone().upcast(), "FaceIcon").unwrap();
            face.set_visible(visible);
            if let Some(texture) = graphics
                .get_face_graphics(player_id)
                .and_then(|name| loader.get_face_texture(name))
            {
                face.call("set_texture", &[texture.to_variant()]);
            }

            let mut hat =
                GraphwarNodes::get_node_by_name_rec::<Control>(slot.clone().upcast(), "HatIcon").unwrap();
            hat.set_visible(visible);
            if let Some(texture) = graphics
                .get_hat_graphics(player_id)
                .and_then(|name| loader.get_hat_texture(name))
            {
                hat.call("set_texture", &[texture.to_variant()]);
            }

            GraphwarNodes::get_node_by_name_rec::<Control>(slot.clone().upcast(), "EmptyIcon")
                .unwrap()
                .set_visible(!visible);
        }
    }

    /// Bind each row action to the player and the backend present at registration.
    pub fn connect_entry_buttons(&mut self, player_id: u32, row: Gd<Control>) {
        let root = GraphwarNodes::get_node_by_name::<GraphwarRootNode>(
            self.base_mut().clone().upcast(),
            "GraphwarRootNode",
        )
        .unwrap();
        let backend = root.bind().get_graphwar_backend();

        {
            let mut button = GraphwarNodes::get_child_node_by_name::<GraphwarButton>(
                row.clone().upcast(),
                "ChangeTeamButton",
            )
            .unwrap();
            let backend = backend.clone();
            button.bind_mut().add_pressed_callback(Box::new(move |_| {
                backend.borrow_mut().request_team_change(player_id);
            }));
        }
        {
            let mut button = GraphwarNodes::get_child_node_by_name::<GraphwarButton>(
                row.clone().upcast(),
                "RemovePlayerButton",
            )
            .unwrap();
            let backend = backend.clone();
            button.bind_mut().add_pressed_callback(Box::new(move |_| {
                backend.borrow_mut().request_remove_player(player_id);
            }));
        }
        {
            let mut button = GraphwarNodes::get_child_node_by_name::<GraphwarButton>(
                row.clone().upcast(),
                "AddSoldierButton",
            )
            .unwrap();
            let backend = backend.clone();
            button.bind_mut().add_pressed_callback(Box::new(move |_| {
                backend.borrow_mut().request_add_soldier(player_id);
            }));
        }
        {
            let mut button = GraphwarNodes::get_child_node_by_name::<GraphwarButton>(
                row.clone().upcast(),
                "RemoveSoldierButton",
            )
            .unwrap();
            let backend = backend.clone();
            button.bind_mut().add_pressed_callback(Box::new(move |_| {
                backend.borrow_mut().request_remove_soldier(player_id);
            }));
        }
        self.prev_is_leader_local = None;
    }

    /// Queue stale rows for deletion before pruning each team's map.
    fn remove_old_players(&mut self, client: &GraphwarGameClient) {
        let players = client.get_module::<GraphwarPlayerManager>();
        let players = players.borrow();
        let teams = client.get_module::<GraphwarTeamManager>();
        let teams = teams.borrow();
        for (&id, row) in &self.team1_entries {
            if !players.is_player(id) || teams.get_team(id) != Some(GraphwarTeam::Team1) {
                row.clone().queue_free();
            }
        }
        self.team1_entries.retain(|&id, _| {
            players.is_player(id) && teams.get_team(id) == Some(GraphwarTeam::Team1)
        });
        for (&id, row) in &self.team2_entries {
            if !players.is_player(id) || teams.get_team(id) != Some(GraphwarTeam::Team2) {
                row.clone().queue_free();
            }
        }
        self.team2_entries.retain(|&id, _| {
            players.is_player(id) && teams.get_team(id) == Some(GraphwarTeam::Team2)
        });
    }

    /// Clear the displayed history without discarding messages or player rows.
    pub fn clear_state(&mut self, loader: &GraphwarTextureLoader) {
        if let Some(chat_box) = self.chat_box.as_mut() {
            chat_box.clear();
        }
        let closed = ChatIconState::ClosedNoUnread;
        if let Some(btn) = self.chat_button_setup.as_mut() {
            btn.set_button_icon(&loader.get_chat_texture(closed));
        }
        if let Some(btn) = self.chat_button_play.as_mut() {
            btn.set_button_icon(&loader.get_chat_texture(closed));
        }
        self.chat_icon_state = closed;
        if let Some(popup) = self.chat_pop_up.as_mut() {
            popup.set_visible(false);
        }
    }
}

impl GraphwarSetupControl {
    /// Returns `true` if the first player on the lowest active `connection_id` belongs to the local client.
    pub fn is_leader_local(client: &GraphwarGameClient) -> bool {
        let players = client.get_module::<GraphwarPlayerManager>();
        let players = players.borrow();
        let local = client.get_module::<GraphwarLocalPlayerManager>();
        let local = local.borrow();
        let Some(connection) = players.get_leader_connection_id() else {
            return false;
        };
        players
            .get_players_from_connection(connection)
            .first()
            .is_some_and(|player| local.is_local_player(*player))
    }
}

#[cfg(feature = "gdext-bindings")]
#[godot_api]
impl GraphwarSetupControl {
    /// Emitted in diagnostic builds when any of the four room mode options changes.
    #[cfg(not(feature = "player-build"))]
    #[signal]
    fn options_changed(axis: i64, function: i64, turns: i64, time: i64);

    /// Emitted in diagnostic builds when a standalone match start succeeds.
    #[cfg(not(feature = "player-build"))]
    #[signal]
    fn start_requested();

    /// Emitted in diagnostic builds when exiting setup.
    #[cfg(not(feature = "player-build"))]
    #[signal]
    fn exit_requested();

    /// Emitted in diagnostic builds when a chat message is submitted.
    #[cfg(not(feature = "player-build"))]
    #[signal]
    fn chat_message(text: GString);

    /// Handles `GraphwarSetupControl.visibility_changed` by deferring `force_title_update` to the next idle frame.
    #[func]
    fn on_visibility_change(&mut self) {
        #[cfg(not(feature = "player-build"))]
        self.diag_inc_visibility_change();
        self.base_mut().call_deferred(DEFERRED_FORCE_TITLE_UPDATE, &[]);
    }

    /// Enables or disables `ChatButtonPlay` (`set_disabled(!enabled)`).
    pub fn enable_play_chat_button(&mut self, enabled: bool) {
        if let Some(button) = self.chat_button_play.as_mut() {
            button
                .upcast_mut::<BaseButton>()
                .set_disabled(play_chat_button_disabled(enabled));
        }
    }

    /// Handles `RoomNameLineEdit.text_changed`.
    #[func]
    fn on_text_change(&mut self, text: GString) {
        #[cfg(not(feature = "player-build"))]
        {
            self.diag_on_text_change(text.clone());
            if self.diag_standalone() {
                self.force_title_update();
                return;
            }
        }
        let root = GraphwarNodes::get_node_by_name::<GraphwarRootNode>(
            self.base_mut().clone().upcast(),
            "GraphwarRootNode",
        )
        .unwrap();
        let backend = root.bind().get_graphwar_backend();
        backend.borrow_mut().set_game_name(text.to_string());
    }

    /// Refreshes the room title / `RoomNameLineEdit` text from the active client room state.
    #[func]
    pub(crate) fn force_title_update(&mut self) {
        #[cfg(not(feature = "player-build"))]
        {
            self.diag_on_force_title_update();
            if self.diag_standalone() {
                return;
            }
        }
        let root = GraphwarNodes::get_node_by_name::<GraphwarRootNode>(
            self.base_mut().clone().upcast::<Node>(),
            "GraphwarRootNode",
        )
        .unwrap();
        let backend = root.bind().get_graphwar_backend();
        let backend = backend.borrow();
        if let (Some(edit), Some(client)) = (self.room_name_line_edit.as_mut(), &backend.client) {
            let state = client.get_module::<GraphwarGameStateManager>();
            edit.set_text(state.borrow_mut().game_name.as_str());
        }
    }

    /// Handles `ChatLineEdit.text_submitted`, sending the message over the active client and clearing the input.
    #[func]
    fn on_chat_submitted(&mut self, text: GString) {
        #[cfg(not(feature = "player-build"))]
        {
            self.diag_on_chat_submitted(&text);
            if self.diag_standalone() {
                self.emit_chat_message(&text);
                return;
            }
        }
        let root = GraphwarNodes::get_node_by_name::<GraphwarRootNode>(
            self.base_mut().clone().upcast(),
            "GraphwarRootNode",
        )
        .unwrap();
        let backend = root.bind().get_graphwar_backend();
        {
            let mut backend = backend.borrow_mut();
            if let Some(client) = &mut backend.client {
                client.send_chat_message(text.to_string());
            }
            if let Some(edit) = self.chat_line_edit.as_mut() {
                edit.clear();
            }
        }
        #[cfg(not(feature = "player-build"))]
        self.emit_chat_message(&text);
    }
}

#[cfg(feature = "gdext-bindings")]
#[godot_api]
impl IControl for GraphwarSetupControl {
    fn init(base: Base<Control>) -> Self {
        #[cfg(not(feature = "player-build"))]
        reset_setup_diagnostics(base.obj_sys() as usize);
        Self {
            base,
            team1_entry_scene: load(TEAM1_ENTRY_SCENE_PATH),
            team2_entry_scene: load(TEAM2_ENTRY_SCENE_PATH),
            team1_entries: std::collections::HashMap::new(),
            team2_entries: std::collections::HashMap::new(),
            room_name_line_edit: None,
            axis_mode_button: None,
            function_mode_button: None,
            turn_mode_button: None,
            turn_time_button: None,
            lock_button: None,
            chat_button_setup: None,
            chat_button_play: None,
            chat_pop_up: None,
            chat_box: None,
            chat_line_edit: None,
            chat_messages: Vec::new(),
            prev_axis_mode: AxisMode::EveryUnit,
            prev_function_mode: FunctionMode::NormalFunction,
            prev_turn_mode: TurnMode::SimultaneousTurns,
            prev_time_mode: TimeMode::Timer1m,
            prev_locked: false,
            chat_dirty: false,
            ip_dirty: true,
            prev_is_leader_local: None,
            chat_icon_state: ChatIconState::ClosedNoUnread,
        }
    }

    fn ready(&mut self) {
        let myself = self.base_mut().clone();
        let root = GraphwarNodes::get_node_by_name::<GraphwarRootNode>(
            myself.clone().upcast(),
            "GraphwarRootNode",
        );
        #[cfg(not(feature = "player-build"))]
        if self.diag_begin_ready(root.as_ref()) {
            self.diag_wire_standalone(&self.to_gd());
            return;
        }
        let root = root.unwrap();
        let backend = root.bind().get_graphwar_backend();
        let texture_loader = root.bind().get_texture_loader();

        self.room_name_line_edit =
            GraphwarNodes::get_node_by_name(myself.clone().upcast(), "RoomNameLineEdit");
        let changed = self.base().callable("on_text_change");
        let _changed = if let Some(edit) = self.room_name_line_edit.as_mut() {
            Some(edit.connect("text_changed", &changed))
        } else {
            None
        };
        let visible = self.base().callable("on_visibility_change");
        let _visible = self.base_mut().connect("visibility_changed", &visible);

        self.axis_mode_button =
            GraphwarNodes::get_node_by_name(myself.clone().upcast(), "AxisModeButton");
        if let Some(btn) = self.axis_mode_button.as_mut() {
            let backend = backend.clone();
            btn.bind_mut().add_pressed_callback(Box::new(move |_| {
                backend.borrow_mut().request_axis_mode_change();
            }));
        }
        self.function_mode_button =
            GraphwarNodes::get_node_by_name(myself.clone().upcast(), "FunctionModeButton");
        if let Some(btn) = self.function_mode_button.as_mut() {
            let backend = backend.clone();
            btn.bind_mut().add_pressed_callback(Box::new(move |_| {
                backend.borrow_mut().request_function_mode_change();
            }));
        }
        self.turn_mode_button =
            GraphwarNodes::get_node_by_name(myself.clone().upcast(), "TurnModeButton");
        if let Some(btn) = self.turn_mode_button.as_mut() {
            let backend = backend.clone();
            btn.bind_mut().add_pressed_callback(Box::new(move |_| {
                backend.borrow_mut().request_turn_mode_change();
            }));
        }
        self.turn_time_button =
            GraphwarNodes::get_node_by_name(myself.clone().upcast(), "TurnTimeButton");
        if let Some(btn) = self.turn_time_button.as_mut() {
            let backend = backend.clone();
            btn.bind_mut().add_pressed_callback(Box::new(move |_| {
                backend.borrow_mut().request_time_mode_change();
            }));
        }
        self.lock_button = GraphwarNodes::get_node_by_name(myself.clone().upcast(), "LockButton");
        if let Some(btn) = self.lock_button.as_mut() {
            let backend = backend.clone();
            btn.bind_mut().add_pressed_callback(Box::new(move |_| {
                backend.borrow_mut().request_lock_change();
            }));
        }
        self.chat_button_setup =
            GraphwarNodes::get_node_by_name(myself.clone().upcast(), "ChatButtonSetup");
        self.chat_button_play =
            GraphwarNodes::get_node_by_name(myself.clone().upcast(), "ChatButtonPlay");
        let owner = self.to_gd();
        for button in [&mut self.chat_button_setup, &mut self.chat_button_play] {
            let ctrl = owner.clone();
            let Some(button) = button else {
                continue;
            };
            let target = button.clone();
            let loader = texture_loader.clone();
            button.bind_mut().add_pressed_callback(Box::new(move |_| {
                let mut ctrl = ctrl.clone();
                let next = ctrl.bind().chat_icon_state.toggled_state();
                let loader = loader.clone();
                let mut target = target.clone();
                target.set_button_icon(&loader.borrow().get_chat_texture(next));
                ctrl.bind_mut().chat_icon_state = next;
                let mut ctrl = ctrl.bind_mut();
                if let Some(popup) = ctrl.chat_pop_up.as_mut() {
                    popup.set_visible(next == ChatIconState::Open);
                }
            }));
        }

        self.chat_pop_up =
            GraphwarNodes::get_node_by_name(self.base().get_parent().unwrap(), "ChatPopUp");
        self.chat_box =
            GraphwarNodes::get_node_by_name(self.base().get_parent().unwrap(), "ChatBox");
        self.chat_line_edit =
            GraphwarNodes::get_node_by_name(self.base().get_parent().unwrap(), "ChatLineEdit");
        let submitted = self.base().callable("on_chat_submitted");
        let _submitted = if let Some(edit) = self.chat_line_edit.as_mut() {
            Some(edit.connect("text_submitted", &submitted))
        } else {
            None
        };
        #[cfg(not(feature = "player-build"))]
        self.diag_record_connected([
            _changed == Some(godot::global::Error::OK),
            _visible == godot::global::Error::OK,
            _submitted == Some(godot::global::Error::OK),
        ]);

        let ctrl = self.to_gd();
        backend
            .borrow_mut()
            .subscribe_to_event(GAME_STATE_INFO_EVENT_NAME, Box::new(move |event| {
                let GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state }) = event
                else {
                    panic!()
                };
                if game_state.index() == GAME_STATE_SETUP_BYTE {
                    ctrl.clone().bind_mut().ip_dirty = true;
                }
            }));

        let ctrl = self.to_gd();
        let setup_button = self.chat_button_setup.clone();
        let play_button = self.chat_button_play.clone();
        let texture_loader = texture_loader.clone();
        backend
            .borrow_mut()
            .subscribe_to_event(CHAT_MESSAGE_EVENT_NAME, Box::new(move |event| {
                let mut ctrl = ctrl.clone();
                let GraphwarEvent::ChatMessage(ge::ChatMessageEvent { entity_id, message }) = event
                else {
                    panic!()
                };
                {
                    let mut ctrl = ctrl.bind_mut();
                    ctrl.chat_messages.push(ChatMessageEntry {
                        sender_connection_id: *entity_id,
                        cached_sender_name: None,
                        text: message.clone(),
                    });
                    ctrl.chat_dirty = true;
                }
                if ctrl.bind().chat_icon_state == ChatIconState::ClosedNoUnread {
                    let unread = ChatIconState::ClosedUnread;
                    let loader = texture_loader.clone();
                    if let Some(mut button) = setup_button.clone() {
                        button.set_button_icon(&loader.borrow().get_chat_texture(unread));
                    }
                    if let Some(mut button) = play_button.clone() {
                        button.set_button_icon(&loader.borrow().get_chat_texture(unread));
                    }
                    ctrl.bind_mut().chat_icon_state = unread;
                }
            }));
    }

    fn process(&mut self, _delta: f64) {
        #[cfg(not(feature = "player-build"))]
        if self.diag_standalone() {
            return;
        }
        let root = GraphwarNodes::get_node_by_name::<GraphwarRootNode>(
            self.base_mut().clone().upcast(),
            "GraphwarRootNode",
        )
        .unwrap();
        let backend = root.bind().get_graphwar_backend();
        let backend_ref = backend.borrow();
        let texture_loader = root.bind().get_texture_loader();
        if let Some(client) = backend_ref.client.as_ref() {
            if self.base().is_visible_in_tree() {
                self.remove_old_players(client);

                // Retain the loader and both manager borrows across the entire player pass.
                {
                    let loader = texture_loader.borrow();
                    let players = client.get_module::<GraphwarPlayerManager>();
                    let players = players.borrow();
                    let teams = client.get_module::<GraphwarTeamManager>();
                    let teams = teams.borrow();
                    for &pid in players.players.keys() {
                        let Some(team) = teams.get_team(pid) else {
                            continue;
                        };
                        let (existing, parent) = match team {
                            GraphwarTeam::Team1 => (self.team1_entries.get(&pid), "Team1Container"),
                            GraphwarTeam::Team2 => (self.team2_entries.get(&pid), "Team2Container"),
                        };
                        let row = if let Some(row) = existing {
                            row.clone()
                        } else {
                            let mut container = GraphwarNodes::get_node_by_name::<VBoxContainer>(
                                self.base_mut().clone().upcast(),
                                parent,
                            )
                            .unwrap();
                            let scene = match team {
                                GraphwarTeam::Team1 => &self.team1_entry_scene,
                                GraphwarTeam::Team2 => &self.team2_entry_scene,
                            };
                            let row = scene.instantiate_as::<Control>();
                            container.add_child(&row);
                            let entries = match team {
                                GraphwarTeam::Team1 => &mut self.team1_entries,
                                GraphwarTeam::Team2 => &mut self.team2_entries,
                            };
                            entries.insert(pid, row.clone());
                            self.connect_entry_buttons(pid, row.clone());
                            row
                        };
                        Self::update_soldiers(pid, row.clone(), client, &loader);
                        Self::update_name(pid, row.clone(), client);
                        Self::update_rank(pid, row.clone(), client, &loader);
                    }
                }

                // Update the row buttons when leadership changes.
                let leader = GraphwarSetupControl::is_leader_local(client);
                if self.prev_is_leader_local != Some(leader) {
                    self.prev_is_leader_local = Some(leader);
                    let container = GraphwarNodes::get_node_by_name::<HBoxContainer>(
                        self.base_mut().clone().upcast(),
                        "PlayerListContainer",
                    )
                    .unwrap();
                    let disabled = !leader;
                    for mut btn in GraphwarNodes::get_node_by_type_rec::<Button>(
                        container.upcast::<Node>(),
                    ) {
                        btn.upcast_mut::<BaseButton>().set_disabled(disabled);
                    }
                }

                // Borrow modes across the four button updates.
                {
                    let loader = texture_loader.borrow();
                    let modes = client.get_module::<GraphwarModeManager>();
                    let modes = modes.borrow();
                    let turns = client.get_module::<GraphwarTurnManager>();
                    if let Some(btn) = self.axis_mode_button.as_mut() {
                        let axis = modes.get_axis_mode();
                        if axis != self.prev_axis_mode {
                            self.prev_axis_mode = axis;
                            if let Some(tex) = loader.get_axis_mode_texture(&axis) {
                                btn.set_button_icon(&tex);
                            }
                        }
                    }
                    if let Some(btn) = self.function_mode_button.as_mut() {
                        let function = modes.get_function_mode();
                        if function != self.prev_function_mode {
                            self.prev_function_mode = function;
                            if let Some(tex) = loader.get_function_mode_texture(&function) {
                                btn.set_button_icon(&tex);
                            }
                        }
                    }
                    if let Some(btn) = self.turn_mode_button.as_mut() {
                        let turn = turns.borrow().get_turn_mode();
                        if turn != self.prev_turn_mode {
                            self.prev_turn_mode = turn;
                            if let Some(tex) = loader.get_turn_mode_texture(&turn) {
                                btn.set_button_icon(&tex);
                            }
                        }
                    }
                    if let Some(btn) = self.turn_time_button.as_mut() {
                        let time = modes.get_time_mode();
                        if time != self.prev_time_mode {
                            self.prev_time_mode = time;
                            if let Some(tex) = loader.get_time_mode_texture(&time) {
                                btn.set_button_icon(&tex);
                            }
                        }
                    }
                }

                // Only the leader may edit the room name.
                if let Some(edit) = self.room_name_line_edit.as_mut() {
                    let leader_now = GraphwarSetupControl::is_leader_local(client);
                    edit.set_editable(leader_now);
                    if !leader_now {
                        let state = client.get_module::<GraphwarGameStateManager>();
                        edit.set_text(state.borrow_mut().game_name.as_str());
                    }
                }

                // Update the lock icon independently of the mode buttons.
                let loader = texture_loader.borrow();
                if let Some(btn) = self.lock_button.as_mut() {
                    let state = client.get_module::<GraphwarGameStateManager>();
                    let locked = state.borrow().lock;
                    if locked != self.prev_locked {
                        self.prev_locked = locked;
                        let tex = loader.get_lock_option_texture(locked);
                        btn.set_button_icon(&tex);
                    }
                }
            }

            // Re-render `ChatBox` in reverse chronological order (runs even while setup is hidden).
            if self.chat_dirty {
                self.chat_dirty = false;
                let font_size = chat_font_size_for_width(self.base().get_size().x);
                if let Some(chat_box) = self.chat_box.as_mut() {
                    chat_box.clear();
                    let players_mod = client.get_module::<GraphwarPlayerManager>();
                    let names_mod = client.get_module::<GraphwarNameManager>();
                    let colors_mod = client.get_module::<GraphwarColorManager>();
                    let players = players_mod.borrow();
                    let names = names_mod.borrow();
                    let colors = colors_mod.borrow();
                    let outline_color = Color::from_rgba(
                        CHAT_OUTLINE_COLOR[0],
                        CHAT_OUTLINE_COLOR[1],
                        CHAT_OUTLINE_COLOR[2],
                        CHAT_OUTLINE_COLOR[3],
                    );
                    let body_color = Color::from_rgba(
                        CHAT_BODY_COLOR[0],
                        CHAT_BODY_COLOR[1],
                        CHAT_BODY_COLOR[2],
                        CHAT_BODY_COLOR[3],
                    );
                    for entry in self.chat_messages.iter_mut().rev() {
                        let min_pid = players
                            .get_players_from_connection(entry.sender_connection_id)
                            .into_iter()
                            .min();
                        let sender_rgb = match min_pid {
                            None => Some(CHAT_FALLBACK_SENDER_RGB),
                            Some(pid) => {
                                if entry.cached_sender_name.is_none() {
                                    entry.cached_sender_name = names.get_name(pid);
                                }
                                colors.get_color(pid).map(|c| [c.r, c.g, c.b])
                            }
                        };
                        if let (Some(rgb), Some(name)) =
                            (sender_rgb, entry.cached_sender_name.as_deref())
                        {
                            let sender_color = Color::from_rgba(
                                rgb[0] as f32 / 255.0,
                                rgb[1] as f32 / 255.0,
                                rgb[2] as f32 / 255.0,
                                1.0,
                            );
                            chat_box.push_font_size(font_size);
                            chat_box.push_outline_size(CHAT_OUTLINE_SIZE);
                            chat_box.push_outline_color(outline_color);
                            chat_box.push_color(sender_color);
                            chat_box.append_text(&GString::from(format!("{name}: ").as_str()));
                            chat_box.pop();
                            chat_box.push_color(body_color);
                            chat_box.append_text(&GString::from(entry.text.as_str()));
                            chat_box.append_text(&GString::from("\n"));
                            chat_box.pop();
                            chat_box.pop();
                            chat_box.pop();
                            chat_box.pop();
                        }
                    }
                }
            }

            // An external popup close resets both icons.
            let loader = texture_loader.borrow();
            if self.chat_pop_up.as_ref().is_some_and(|p| !p.is_visible())
                && self.chat_icon_state == ChatIconState::Open
            {
                let closed = ChatIconState::ClosedNoUnread;
                if let Some(btn) = self.chat_button_setup.as_mut() {
                    btn.set_button_icon(&loader.get_chat_texture(closed));
                }
                if let Some(btn) = self.chat_button_play.as_mut() {
                    btn.set_button_icon(&loader.get_chat_texture(closed));
                }
                self.chat_icon_state = closed;
            }
        }

        if self.ip_dirty {
            let label = GraphwarNodes::get_node_by_name::<Label>(
                self.base_mut().clone().upcast(),
                "GameIpLabel",
            );
            if let (Some(mut label), Some(client)) = (label, backend_ref.client.as_ref()) {
                let handler = client.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
                let handler = handler.borrow();
                let mut addr = handler.addr;
                if backend_ref.server.is_some() {
                    // A previous probe that did not return left a single zero in the file.
                    let path = LOCAL_IP_CONFIG_PATH;
                    let skip = if let Some(file) = FileAccess::open(path, ModeFlags::READ) {
                        file.get_as_text().to_string() == "0"
                    } else {
                        false
                    };
                    if !skip {
                        if let Some(mut file) = FileAccess::open(path, ModeFlags::WRITE) {
                            file.store_string("0");
                            file.close();
                        }
                        if let Ok(ip) = local_ip_address::local_ip() {
                            addr = SocketAddr::new(ip, addr.port());
                        }
                        if let Some(mut file) = FileAccess::open(path, ModeFlags::WRITE) {
                            file.store_string("1");
                            file.close();
                        }
                    }
                }
                label.set_text(&addr.to_string());
            }
            self.ip_dirty = false;
        }
    }
}

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
include!("../re/scaffold/graphwar_setup_control_diagnostics.rs");

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_setup_control::*;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_setup_control__f3_landing_tests.rs"]
mod f3_landing_tests;

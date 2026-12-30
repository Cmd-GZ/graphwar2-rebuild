#[cfg(not(feature = "player-build"))]
use crate::_scaffold::campaign_model::LEVEL_INFO;
use crate::graphwar_root_node::Screen;

// The player-facing integration tests also include the view model below.
// Only the crate defining the enums can provide their research methods.
#[cfg(not(feature = "player-build"))]
impl crate::graphwar_mode_manager::GraphwarModeManager {
    /// Creates a standalone mode snapshot with an isolated event queue.
    pub fn with_modes(
        axis_mode: AxisMode,
        function_mode: FunctionMode,
        time_mode: TimeMode,
    ) -> Self {
        Self {
            axis_mode,
            function_mode,
            time_mode,
            ..Self::default()
        }
    }
}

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

const fn time_from_byte(v: u8) -> Option<TimeMode> {
    if (v as usize) < ALL_TIME_MODES.len() {
        Some(ALL_TIME_MODES[v as usize])
    } else {
        None
    }
}

const fn initial_seconds(time: TimeMode) -> Option<u32> {
    match time.seconds() {
        Some(seconds) => Some(seconds - 1),
        None => None,
    }
}

fn countdown_label(time: TimeMode) -> Option<String> {
    initial_seconds(time).map(|s| format!("{:02}:{:02}", s / 60, s % 60))
}

#[cfg(not(feature = "player-build"))]
impl TimeMode {
    /// Converts a raw discriminant byte into a `TimeMode`, returning `None` if out of range.
    pub const fn from_u8(v: u8) -> Option<TimeMode> {
        time_from_byte(v)
    }

    pub const fn as_u8(self) -> u8 {
        self as u8
    }

    /// Returns the wire identifier string (`"Timer30s"`..=`"TimerInf"`).
    pub const fn name(self) -> &'static str {
        self.as_str()
    }

    /// Returns the turn duration in seconds, or `None` for `TimerInf`.
    pub const fn duration_secs(self) -> Option<u32> {
        self.seconds()
    }

    /// Returns the initial countdown value shown at turn start (`duration - 1`), or `None` for `TimerInf`.
    pub const fn initial_timer_secs(self) -> Option<u32> {
        initial_seconds(self)
    }

    /// Formats the initial turn countdown as `mm:ss`, returning `None` for `TimerInf`.
    pub fn timer_label(self) -> Option<String> {
        countdown_label(self)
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

    /// Returns the wire variant name used in serialized protocol events.
    pub const fn as_str(self) -> &'static str {
        MODE_NAME_TABLE[6 + self as usize]
    }

    /// Parses a time mode from its serialized variant name.
    pub fn from_str(s: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|mode| mode.as_str() == s)
    }
}

#[cfg(not(feature = "player-build"))]
impl AxisMode {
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

    /// Returns the wire variant name used in serialized protocol events.
    pub fn as_str(self) -> &'static str {
        self.name()
    }

    /// Parses an axis mode from its serialized variant name.
    pub fn from_str(s: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|mode| mode.as_str() == s)
    }
}

#[cfg(not(feature = "player-build"))]
impl FunctionMode {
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

    /// Returns the wire variant name used in serialized protocol events.
    pub fn as_str(self) -> &'static str {
        self.name()
    }

    /// Parses a function mode from its serialized variant name.
    pub fn from_str(s: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|mode| mode.as_str() == s)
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
            time: time_from_byte(m.time())?,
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
            MODE_NAME_TABLE[6 + self.time as usize],
        ]
    }

    /// Returns the initial `mm:ss` countdown label, or `None` when unlimited.
    pub fn timer_label(&self) -> Option<String> {
        countdown_label(self.time)
    }

    /// Returns `true` when the selected time mode has a finite per-turn countdown.
    pub fn has_turn_clock(&self) -> bool {
        self.time.seconds().is_some()
    }
}

/// Maximum number of soldier slots per player row.
pub const MAX_SOLDIERS_PER_PLAYER: u8 = 5;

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

/// Icon resource path for `LockButton` when the room is locked.
pub const LOCK_ICON_PATH: &str = "res://lock.svg";
/// Icon resource path for `LockButton` when the room is unlocked.
pub const UNLOCK_ICON_PATH: &str = "res://unlock.svg";

/// Fallback texture resource path used by `update_rank` when a player has no resolved rank icon.
pub const EMPTY_RANK_FALLBACK_ICON_PATH: &str = crate::graphwar_texture_loader::NO_HAT_TYPO_PATH;

/// Selects the `LockButton` icon resource path for `locked`.
pub const fn lock_option_icon_path(locked: bool) -> &'static str {
    if locked {
        LOCK_ICON_PATH
    } else {
        UNLOCK_ICON_PATH
    }
}

/// Callback closure signature stored in `GraphwarButton.callbacks`.
pub type SetupButtonCallback = Box<dyn FnMut(&str)>;

/// Per-row action buttons wired by `connect_entry_buttons`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum EntryButtonKind {
    /// `ChangeTeamButton` -> `Event::ChangeTeamRequest`.
    ChangeTeam,
    /// `RemovePlayerButton` -> `Event::RemovePlayerRequest`.
    RemovePlayer,
    /// `AddSoldierButton` -> `Event::AddSoldierRequest`.
    AddSoldier,
    /// `RemoveSoldierButton` -> `Event::RemoveSoldierRequest`.
    RemoveSoldier,
}

impl EntryButtonKind {
    /// All four row buttons in `connect_entry_buttons` wiring order.
    pub const ALL: [EntryButtonKind; 4] = [
        EntryButtonKind::ChangeTeam,
        EntryButtonKind::RemovePlayer,
        EntryButtonKind::AddSoldier,
        EntryButtonKind::RemoveSoldier,
    ];

    /// Scene node name of this row button.
    pub const fn node_name(self) -> &'static str {
        match self {
            EntryButtonKind::ChangeTeam => "ChangeTeamButton",
            EntryButtonKind::RemovePlayer => "RemovePlayerButton",
            EntryButtonKind::AddSoldier => "AddSoldierButton",
            EntryButtonKind::RemoveSoldier => "RemoveSoldierButton",
        }
    }

    /// Request `Event` variant dispatched when pressed.
    pub const fn event(self) -> crate::graphwar_event::Event {
        match self {
            EntryButtonKind::ChangeTeam => crate::graphwar_event::Event::ChangeTeamRequest,
            EntryButtonKind::RemovePlayer => crate::graphwar_event::Event::RemovePlayerRequest,
            EntryButtonKind::AddSoldier => crate::graphwar_event::Event::AddSoldierRequest,
            EntryButtonKind::RemoveSoldier => crate::graphwar_event::Event::RemoveSoldierRequest,
        }
    }
}

/// Mode toggle buttons wired during `ready`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum SetupModeButton {
    /// `AxisModeButton` -> `Event::AxisModeChangeRequest`.
    Axis,
    /// `FunctionModeButton` -> `Event::FunctionModeChangeRequest`.
    Function,
    /// `TurnModeButton` -> `Event::TurnModeChangeRequest`.
    Turn,
    /// `TurnTimeButton` -> `Event::TimeModeChangeRequest`.
    Time,
}

impl SetupModeButton {
    /// All four mode buttons in `ready` wiring order.
    pub const ALL: [SetupModeButton; 4] = [
        SetupModeButton::Axis,
        SetupModeButton::Function,
        SetupModeButton::Turn,
        SetupModeButton::Time,
    ];

    /// Scene node name of this mode button.
    pub const fn node_name(self) -> &'static str {
        match self {
            SetupModeButton::Axis => "AxisModeButton",
            SetupModeButton::Function => "FunctionModeButton",
            SetupModeButton::Turn => "TurnModeButton",
            SetupModeButton::Time => "TurnTimeButton",
        }
    }

    /// Request `Event` variant dispatched when pressed.
    pub const fn event(self) -> crate::graphwar_event::Event {
        match self {
            SetupModeButton::Axis => crate::graphwar_event::Event::AxisModeChangeRequest,
            SetupModeButton::Function => crate::graphwar_event::Event::FunctionModeChangeRequest,
            SetupModeButton::Turn => crate::graphwar_event::Event::TurnModeChangeRequest,
            SetupModeButton::Time => crate::graphwar_event::Event::TimeModeChangeRequest,
        }
    }
}

/// Chat toggle button slots on the setup and in-match screens.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum ChatButtonSlot {
    /// `ChatButtonSetup` on `GameSetup`.
    Setup,
    /// `ChatButtonPlay` on `PlayScreen`.
    Play,
}

impl ChatButtonSlot {
    /// Scene node name of this chat button.
    pub const fn node_name(self) -> &'static str {
        match self {
            ChatButtonSlot::Setup => "ChatButtonSetup",
            ChatButtonSlot::Play => "ChatButtonPlay",
        }
    }
}

/// All seven `GraphwarButton` targets registered during `ready`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum SetupButtonTarget {
    Mode(SetupModeButton),
    Lock,
    Chat(ChatButtonSlot),
}

impl SetupButtonTarget {
    /// All seven native callback button targets in `ready` registration order.
    pub const ALL: [SetupButtonTarget; 7] = [
        SetupButtonTarget::Mode(SetupModeButton::Axis),
        SetupButtonTarget::Mode(SetupModeButton::Function),
        SetupButtonTarget::Mode(SetupModeButton::Turn),
        SetupButtonTarget::Mode(SetupModeButton::Time),
        SetupButtonTarget::Lock,
        SetupButtonTarget::Chat(ChatButtonSlot::Setup),
        SetupButtonTarget::Chat(ChatButtonSlot::Play),
    ];

    /// Scene node name of this button target.
    pub const fn node_name(self) -> &'static str {
        match self {
            SetupButtonTarget::Mode(m) => m.node_name(),
            SetupButtonTarget::Lock => "LockButton",
            SetupButtonTarget::Chat(c) => c.node_name(),
        }
    }
}

/// Signal emitter node location for the three Godot signals connected in `ready`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SetupSignalSource {
    /// The room name edit in the default scene.
    Child(&'static str),
    /// The `GraphwarSetupControl` node itself (`visibility_changed`).
    SelfNode,
    /// The chat edit in the default scene. Lookup starts from the window.
    ParentDescendant(&'static str),
}

/// Godot signal connections `(source, signal_name, handler_name)` established during `ready`.
pub const READY_SIGNAL_WIRINGS: [(SetupSignalSource, &str, &str); 3] = [
    (
        SetupSignalSource::Child("RoomNameLineEdit"),
        "text_changed",
        "on_text_change",
    ),
    (
        SetupSignalSource::SelfNode,
        "visibility_changed",
        "on_visibility_change",
    ),
    (
        SetupSignalSource::ParentDescendant("ChatLineEdit"),
        "text_submitted",
        "on_chat_submitted",
    ),
];

pub fn soldier_slot_visibility(
    team: Option<Team>,
    soldier_count: usize,
    slot_count: usize,
) -> Vec<bool> {
    soldier_slots(team, soldier_count).take(slot_count).collect()
}

#[cfg(not(feature = "gdext-bindings"))]
pub use SetupControlCore as GraphwarSetupControl;

/// Offline equivalent of [`GraphwarSetupControl::is_leader_local`]; `players` must preserve map iteration order.
pub fn is_leader_local_from_players(players: &[(u32, u32)], local_player_ids: &[u32]) -> bool {
    let Some(min_conn) = players.iter().map(|&(_, conn)| conn).min() else {
        return false;
    };
    let Some((first_player_id, _)) = players.iter().copied().find(|&(_, conn)| conn == min_conn) else {
        return false;
    };
    local_player_ids.contains(&first_player_id)
}

/// Resolves the `RankIcon` texture path for `rank`, falling back to [`EMPTY_RANK_FALLBACK_ICON_PATH`].
pub fn resolve_rank_icon(
    rank: Option<u32>,
    lookup: impl FnOnce(u32) -> Option<String>,
) -> String {
    match rank.and_then(lookup) {
        Some(path) => path,
        None => EMPTY_RANK_FALLBACK_ICON_PATH.to_owned(),
    }
}

/// Three-layer soldier cosmetic keys (`skin`, `face`, `hat`) from `GraphwarGraphicsManager`.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct PlayerGraphicsNames {
    pub skin: Option<String>,
    pub face: Option<String>,
    pub hat: Option<String>,
}

/// Readiness summary of the 11 scene control handles bound during `ready`.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct SetupBoundNodes {
    pub room_name_line_edit: bool,
    pub axis_mode_button: bool,
    pub function_mode_button: bool,
    pub turn_mode_button: bool,
    pub turn_time_button: bool,
    pub lock_button: bool,
    pub chat_button_setup: bool,
    pub chat_button_play: bool,
    pub chat_pop_up: bool,
    pub chat_box: bool,
    pub chat_line_edit: bool,
}

impl SetupBoundNodes {
    /// Marks all 11 scene nodes as bound.
    pub const fn all() -> Self {
        Self {
            room_name_line_edit: true,
            axis_mode_button: true,
            function_mode_button: true,
            turn_mode_button: true,
            turn_time_button: true,
            lock_button: true,
            chat_button_setup: true,
            chat_button_play: true,
            chat_pop_up: true,
            chat_box: true,
            chat_line_edit: true,
        }
    }
}

/// Scene operations for the engine-independent setup tests.
pub trait SetupControlHost {
    fn bind_setup_nodes(&mut self) -> SetupBoundNodes;

    fn connect_signal(&mut self, source: SetupSignalSource, signal_name: &str, handler_name: &str) -> bool;

    /// Returns the shared backend handle so button callbacks resolve the active client at click time.
    fn setup_backend(&self) -> &std::rc::Rc<std::cell::RefCell<crate::graphwar_backend::GraphwarBackend>>;
    fn bind_setup_button_target(&mut self, target: SetupButtonTarget, callback: SetupButtonCallback);
    fn bind_chat_button(&mut self, slot: ChatButtonSlot);

    fn subscribe_backend_event(&mut self, event_name: &'static str);

    fn call_deferred(&mut self, method_name: &str);

    fn clear_chat_line_edit(&mut self);

    fn has_game_client(&self) -> bool;

    fn has_local_server(&self) -> bool;

    fn is_visible_in_tree(&self) -> bool;

    fn control_size_x(&self) -> f32;

    fn all_players(&self) -> Vec<(u32, u32)>;

    fn local_player_ids(&self) -> Vec<u32>;

    fn player_team(&self, player_id: u32) -> Option<Team>;

    fn player_soldier_count(&self, player_id: u32) -> usize;

    fn player_name(&self, player_id: u32) -> Option<String>;

    fn player_rank(&self, player_id: u32) -> Option<u32>;

    fn rank_texture_path(&self, rank: u32) -> Option<String>;

    fn player_graphics(&self, player_id: u32) -> PlayerGraphicsNames;

    fn skin_texture_path(&self, name: &str) -> Option<String>;

    fn face_texture_path(&self, name: &str) -> Option<String>;

    fn hat_texture_path(&self, name: &str) -> Option<String>;

    fn player_color_rgb(&self, player_id: u32) -> Option<[u8; 3]>;

    fn current_modes(&self) -> SetupOptions;

    fn game_name(&self) -> String;

    fn is_game_locked(&self) -> bool;

    fn connection_socket_addr(&self) -> Option<std::net::SocketAddr>;

    fn instantiate_entry(&mut self, team: Team, scene_path: &str, player_id: u32);

    /// Retains rows matching `keep` and calls `queue_free` on removed rows.
    fn retain_entries(&mut self, team: Team, keep: impl FnMut(u32) -> bool);
    fn has_entry(&self, team: Team, player_id: u32) -> bool;

    fn entry_soldier_slot_count(&self, team: Team, player_id: u32) -> usize;

    fn bind_entry_button(
        &mut self,
        team: Team,
        player_id: u32,
        kind: EntryButtonKind,
        callback: SetupButtonCallback,
    );

    #[allow(clippy::too_many_arguments)]
    fn set_entry_soldier_slot(
        &mut self,
        team: Team,
        player_id: u32,
        slot_index: usize,
        visible: bool,
        skin_tex: Option<&str>,
        face_tex: Option<&str>,
        hat_tex: Option<&str>,
    );

    fn set_entry_player_name(&mut self, team: Team, player_id: u32, name: &str);

    fn set_entry_rank_texture(&mut self, team: Team, player_id: u32, texture_path: &str);

    fn set_player_list_buttons_disabled(&mut self, disabled: bool);

    fn set_mode_button_icon(&mut self, button: SetupModeButton, icon_path: &str);

    fn set_room_name_editable(&mut self, editable: bool);

    fn set_room_name_text(&mut self, text: &str);

    fn set_lock_button_icon(&mut self, icon_path: &str);

    fn set_chat_button_icon(&mut self, slot: ChatButtonSlot, icon_path: &str);

    fn set_play_chat_button_disabled(&mut self, disabled: bool);

    fn is_chat_pop_up_visible(&self) -> bool;

    fn set_chat_pop_up_visible(&mut self, visible: bool);

    fn chat_box_clear(&mut self);
    fn chat_box_push_font_size(&mut self, size: i32);
    fn chat_box_push_outline_size(&mut self, size: i32);
    fn chat_box_push_outline_color(&mut self, rgba: [f32; 4]);
    fn chat_box_push_color(&mut self, rgba: [f32; 4]);
    fn chat_box_append_text(&mut self, text: &str);
    fn chat_box_pop(&mut self);

    fn has_game_ip_label(&self) -> bool;
    fn set_game_ip_label_text(&mut self, text: &str);
    fn read_local_ip_config(&self, path: &str) -> Option<String>;
    fn write_local_ip_config(&mut self, path: &str, contents: &str);
    fn probe_local_ip(&self) -> Result<std::net::IpAddr, String>;
}

/// Pure controller state machine for `GraphwarSetupControl`, tracking cached UI icons,
/// chat messages, leader gating, and dirty flags.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SetupControlCore {
    pub bound_nodes: SetupBoundNodes,
    pub chat_messages: Vec<ChatMessageEntry>,
    pub prev_axis_mode: AxisMode,
    pub prev_function_mode: FunctionMode,
    pub prev_turn_mode: TurnMode,
    pub prev_time_mode: TimeMode,
    pub prev_locked: bool,
    pub chat_dirty: bool,
    pub ip_dirty: bool,
    pub prev_is_leader_local: Option<bool>,
    pub chat_icon_state: ChatIconState,
}

impl Default for SetupControlCore {
    fn default() -> Self {
        Self::new()
    }
}

impl SetupControlCore {
    /// Creates initial `GraphwarSetupControl` state matching the default scene button icons.
    pub fn new() -> Self {
        Self {
            bound_nodes: SetupBoundNodes::default(),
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

    /// Binds scene nodes, connects Godot signals, registers 7 button callbacks, and subscribes to backend events.
    pub fn ready<H: SetupControlHost>(&mut self, host: &mut H) -> [bool; 3] {
        let mut connected = [false; 3];
        self.bound_nodes = host.bind_setup_nodes();

        if self.bound_nodes.room_name_line_edit {
            let (src, sig, handler) = READY_SIGNAL_WIRINGS[0];
            connected[0] = host.connect_signal(src, sig, handler);
        }
        {
            let (src, sig, handler) = READY_SIGNAL_WIRINGS[1];
            connected[1] = host.connect_signal(src, sig, handler);
        }

        // Each mode and lock callback captures one shared backend Rc.
        if self.bound_nodes.axis_mode_button {
            let backend = host.setup_backend().clone();
            host.bind_setup_button_target(SetupButtonTarget::Mode(SetupModeButton::Axis), Box::new(move |_| {
                backend.borrow_mut().request_axis_mode_change();
            }));
        }
        if self.bound_nodes.function_mode_button {
            let backend = host.setup_backend().clone();
            host.bind_setup_button_target(SetupButtonTarget::Mode(SetupModeButton::Function), Box::new(move |_| {
                backend.borrow_mut().request_function_mode_change();
            }));
        }
        if self.bound_nodes.turn_mode_button {
            let backend = host.setup_backend().clone();
            host.bind_setup_button_target(SetupButtonTarget::Mode(SetupModeButton::Turn), Box::new(move |_| {
                backend.borrow_mut().request_turn_mode_change();
            }));
        }
        if self.bound_nodes.turn_time_button {
            let backend = host.setup_backend().clone();
            host.bind_setup_button_target(SetupButtonTarget::Mode(SetupModeButton::Time), Box::new(move |_| {
                backend.borrow_mut().request_time_mode_change();
            }));
        }
        if self.bound_nodes.lock_button {
            let backend = host.setup_backend().clone();
            host.bind_setup_button_target(SetupButtonTarget::Lock, Box::new(move |_| {
                backend.borrow_mut().request_lock_change();
            }));
        }
        if self.bound_nodes.chat_button_setup {
            host.bind_chat_button(ChatButtonSlot::Setup);
        }
        if self.bound_nodes.chat_button_play {
            host.bind_chat_button(ChatButtonSlot::Play);
        }

        if self.bound_nodes.chat_line_edit {
            let (src, sig, handler) = READY_SIGNAL_WIRINGS[2];
            connected[2] = host.connect_signal(src, sig, handler);
        }

        host.subscribe_backend_event(GAME_STATE_INFO_EVENT_NAME);
        host.subscribe_backend_event(CHAT_MESSAGE_EVENT_NAME);
        connected
    }

    /// Forwards room name edits to `GraphwarBackend::set_game_name`.
    pub fn on_text_change<H: SetupControlHost>(&mut self, host: &mut H, new_text: &str) {
        host.setup_backend().borrow_mut().set_game_name(new_text.to_owned());
    }

    /// Defers `force_title_update` whenever `GraphwarSetupControl` changes visibility.
    pub fn on_visibility_change<H: SetupControlHost>(&mut self, host: &mut H) {
        host.call_deferred(DEFERRED_FORCE_TITLE_UPDATE);
    }

    /// Copies the authoritative room name into `RoomNameLineEdit` when a client is active.
    pub fn force_title_update<H: SetupControlHost>(&mut self, host: &mut H) {
        if self.bound_nodes.room_name_line_edit && host.has_game_client() {
            let name = host.game_name();
            host.set_room_name_text(&name);
        }
    }

    /// Sends a submitted chat string if connected and unconditionally clears `ChatLineEdit`.
    pub fn on_chat_submitted<H: SetupControlHost>(&mut self, host: &mut H, message: &str) {
        let backend = host.setup_backend().clone();
        let mut backend = backend.borrow_mut();
        if let Some(client) = &mut backend.client {
            client.send_chat_message(message.to_owned());
        }
        if self.bound_nodes.chat_line_edit {
            host.clear_chat_line_edit();
        }
    }

    /// Enables or disables `ChatButtonPlay` (`set_disabled(!enabled)`).
    pub fn enable_play_chat_button<H: SetupControlHost>(&self, host: &mut H, enabled: bool) {
        if self.bound_nodes.chat_button_play {
            host.set_play_chat_button_disabled(play_chat_button_disabled(enabled));
        }
    }

    /// Toggles `ChatPopUp` visibility and updates the clicked chat button's icon state.
    pub fn on_chat_button_pressed<H: SetupControlHost>(
        &mut self,
        host: &mut H,
        slot: ChatButtonSlot,
    ) {
        let new_open = self.chat_icon_state.toggled_open();
        let next_state = self.chat_icon_state.toggled_state();
        let slot_bound = match slot {
            ChatButtonSlot::Setup => self.bound_nodes.chat_button_setup,
            ChatButtonSlot::Play => self.bound_nodes.chat_button_play,
        };
        if slot_bound {
            host.set_chat_button_icon(slot, next_state.icon_path());
        }
        self.chat_icon_state = next_state;
        if self.bound_nodes.chat_pop_up {
            host.set_chat_pop_up_visible(new_open);
        }
    }

    /// Marks `ip_dirty` when a `GameStateInfo` event reports transition into `Setup`.
    pub fn on_game_state_info_event(&mut self, event: crate::graphwar_event::Event, state_byte: u8) {
        assert_eq!(
            event,
            crate::graphwar_event::Event::GameStateInfo,
            "game_state_info_event expects Event::GameStateInfo (tag 30)"
        );
        if state_byte == GAME_STATE_SETUP_BYTE {
            self.ip_dirty = true;
        }
    }

    /// Appends an incoming `ChatMessage`, marks `chat_dirty`, and switches closed chat buttons to unread.
    pub fn on_chat_message_event<H: SetupControlHost>(
        &mut self,
        host: &mut H,
        event: crate::graphwar_event::Event,
        sender_connection_id: u32,
        message: String,
    ) {
        assert_eq!(
            event,
            crate::graphwar_event::Event::ChatMessage,
            "chat_message_event expects Event::ChatMessage (tag 71)"
        );
        self.chat_messages.push((sender_connection_id, (None, message)));
        self.chat_dirty = true;
        if self.chat_icon_state == ChatIconState::ClosedNoUnread {
            let unread_icon = ChatIconState::ClosedUnread.icon_path();
            if self.bound_nodes.chat_button_setup {
                host.set_chat_button_icon(ChatButtonSlot::Setup, unread_icon);
            }
            if self.bound_nodes.chat_button_play {
                host.set_chat_button_icon(ChatButtonSlot::Play, unread_icon);
            }
            self.chat_icon_state = ChatIconState::ClosedUnread;
        }
    }

    fn leader_for_host<H: SetupControlHost>(host: &H) -> bool {
        if let Some(client) = host.setup_backend().borrow().client.as_ref() {
            return GraphwarSetupControl::is_leader_local(client);
        }
        is_leader_local_from_players(&host.all_players(), &host.local_player_ids())
    }

    /// Wires the four action buttons on a newly instantiated player row and invalidates cached leader gating.
    pub fn connect_entry_buttons<H: SetupControlHost>(
        &mut self,
        host: &mut H,
        team: Team,
        player_id: u32,
    ) {
        let backend = host.setup_backend().clone();
        host.bind_entry_button(team, player_id, EntryButtonKind::ChangeTeam, Box::new(move |_| {
            backend.borrow_mut().request_team_change(player_id);
        }));
        let backend = host.setup_backend().clone();
        host.bind_entry_button(team, player_id, EntryButtonKind::RemovePlayer, Box::new(move |_| {
            backend.borrow_mut().request_remove_player(player_id);
        }));
        let backend = host.setup_backend().clone();
        host.bind_entry_button(team, player_id, EntryButtonKind::AddSoldier, Box::new(move |_| {
            backend.borrow_mut().request_add_soldier(player_id);
        }));
        let backend = host.setup_backend().clone();
        host.bind_entry_button(team, player_id, EntryButtonKind::RemoveSoldier, Box::new(move |_| {
            backend.borrow_mut().request_remove_soldier(player_id);
        }));
        self.prev_is_leader_local = None;
    }

    /// Refreshes soldier slot visibility and cosmetic textures on a player row.
    pub fn update_soldiers<H: SetupControlHost>(
        &self,
        host: &mut H,
        team: Team,
        player_id: u32,
    ) {
        let actual_team = host.player_team(player_id);
        let soldier_count = host.player_soldier_count(player_id);
        let slot_count = host.entry_soldier_slot_count(team, player_id);
        let visibility = soldier_slots(actual_team, soldier_count).take(slot_count);
        let gfx = host.player_graphics(player_id);
        let skin_tex = gfx.skin.as_deref().and_then(|s| host.skin_texture_path(s));
        let face_tex = gfx.face.as_deref().and_then(|f| host.face_texture_path(f));
        let hat_tex = gfx.hat.as_deref().and_then(|h| host.hat_texture_path(h));
        for (slot_index, visible) in visibility.enumerate() {
            host.set_entry_soldier_slot(
                team,
                player_id,
                slot_index,
                visible,
                skin_tex.as_deref(),
                face_tex.as_deref(),
                hat_tex.as_deref(),
            );
        }
    }

    /// Updates `PlayerNameLabel` on a player row if the player's name is known.
    pub fn update_name<H: SetupControlHost>(&self, host: &mut H, team: Team, player_id: u32) {
        if let Some(name) = host.player_name(player_id) {
            host.set_entry_player_name(team, player_id, &name);
        }
    }

    /// Updates `RankIcon` on a player row, using the fallback texture when no rank is available.
    pub fn update_rank<H: SetupControlHost>(&self, host: &mut H, team: Team, player_id: u32) {
        let rank = host.player_rank(player_id);
        let texture = resolve_rank_icon(rank, |r| host.rank_texture_path(r));
        host.set_entry_rank_texture(team, player_id, &texture);
    }

    /// Removes cached team rows whose player is no longer present or has switched teams.
    fn remove_old_players<H: SetupControlHost>(host: &mut H) {
        use crate::graphwar_player_manager::GraphwarPlayerManager;
        use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};

        let backend = host.setup_backend().clone();
        let backend = backend.borrow();
        let Some(client) = &backend.client else {
            // Offline host fallback when no live `GraphwarGameClient` is attached.
            let active: std::collections::HashMap<_, _> = host
                .all_players()
                .into_iter()
                .filter_map(|(id, _)| host.player_team(id).map(|team| (id, team)))
                .collect();
            for team in [Team::One, Team::Two] {
                host.retain_entries(team, |id| active.get(&id) == Some(&team));
            }
            return;
        };
        let players = client.get_module::<GraphwarPlayerManager>();
        let players = players.borrow();
        let teams = client.get_module::<GraphwarTeamManager>();
        let teams = teams.borrow();
        host.retain_entries(Team::One, |id| {
            players.is_player(id) && teams.get_team(id) == Some(GraphwarTeam::Team1)
        });
        host.retain_entries(Team::Two, |id| {
            players.is_player(id) && teams.get_team(id) == Some(GraphwarTeam::Team2)
        });
    }

    /// Runs the 9-stage per-frame synchronization for player rows, leader permissions, mode/lock icons, chat, and IP label.
    pub fn process<H: SetupControlHost>(&mut self, host: &mut H) {
        if host.has_game_client() {
            if host.is_visible_in_tree() {
                // 1. Prune stale rows across both teams before reading active players.
                Self::remove_old_players(host);

                // 2. Instantiate missing player rows and refresh soldiers, names, and rank icons.
                for (pid, _) in host.all_players() {
                    match host.player_team(pid) {
                        Some(Team::One) => {
                            if !host.has_entry(Team::One, pid) {
                                host.instantiate_entry(Team::One, TEAM1_ENTRY_SCENE_PATH, pid);
                                self.connect_entry_buttons(host, Team::One, pid);
                            }
                            self.update_soldiers(host, Team::One, pid);
                            self.update_name(host, Team::One, pid);
                            self.update_rank(host, Team::One, pid);
                        }
                        Some(Team::Two) => {
                            if !host.has_entry(Team::Two, pid) {
                                host.instantiate_entry(Team::Two, TEAM2_ENTRY_SCENE_PATH, pid);
                                self.connect_entry_buttons(host, Team::Two, pid);
                            }
                            self.update_soldiers(host, Team::Two, pid);
                            self.update_name(host, Team::Two, pid);
                            self.update_rank(host, Team::Two, pid);
                        }
                        None => {}
                    }
                }

                // 3. Apply leader button gating whenever leader ownership changes or a row was added.
                let leader = Self::leader_for_host(host);
                if self.prev_is_leader_local != Some(leader) {
                    self.prev_is_leader_local = Some(leader);
                    host.set_player_list_buttons_disabled(!leader);
                }

                // 4. Refresh any changed mode button icons.
                let modes = host.current_modes();
                if self.bound_nodes.axis_mode_button && modes.axis != self.prev_axis_mode {
                    self.prev_axis_mode = modes.axis;
                    host.set_mode_button_icon(SetupModeButton::Axis, modes.axis.icon_path());
                }
                if self.bound_nodes.function_mode_button && modes.function != self.prev_function_mode {
                    self.prev_function_mode = modes.function;
                    host.set_mode_button_icon(SetupModeButton::Function, modes.function.icon_path());
                }
                if self.bound_nodes.turn_mode_button && modes.turns != self.prev_turn_mode {
                    self.prev_turn_mode = modes.turns;
                    host.set_mode_button_icon(SetupModeButton::Turn, modes.turns.icon_path());
                }
                if self.bound_nodes.turn_time_button && modes.time != self.prev_time_mode {
                    self.prev_time_mode = modes.time;
                    host.set_mode_button_icon(SetupModeButton::Time, modes.time.icon_path());
                }

                // 5. Update `RoomNameLineEdit` editability and mirror the room name on non-leader clients.
                if self.bound_nodes.room_name_line_edit {
                    let leader_now = Self::leader_for_host(host);
                    host.set_room_name_editable(leader_now);
                    if !leader_now {
                        let room_name = host.game_name();
                        host.set_room_name_text(&room_name);
                    }
                }

                // 6. Refresh `LockButton` icon when the room lock state changes.
                if self.bound_nodes.lock_button {
                    let locked = host.is_game_locked();
                    if locked != self.prev_locked {
                        self.prev_locked = locked;
                        host.set_lock_button_icon(lock_option_icon_path(locked));
                    }
                }
            }

            // 7. Re-render `ChatBox` in reverse chronological order (runs even while setup is hidden).
            if self.chat_dirty {
                self.chat_dirty = false;
                let width = host.control_size_x();
                let font_size = chat_font_size_for_width(width);
                if self.bound_nodes.chat_box {
                    host.chat_box_clear();
                    use crate::graphwar_color_manager::GraphwarColorManager;
                    use crate::graphwar_name_manager::GraphwarNameManager;
                    use crate::graphwar_player_manager::GraphwarPlayerManager;

                    // Cache sender names on first lookup while resolving sender colors from the current lowest player ID.
                    let modules = host.setup_backend().borrow().client.as_ref().map(|client| (
                        client.get_module::<GraphwarPlayerManager>(),
                        client.get_module::<GraphwarNameManager>(),
                        client.get_module::<GraphwarColorManager>(),
                    ));
                    let colors = modules.as_ref().map(|(_, _, colors)| colors.borrow());
                    for (sender, (cached_name, text)) in self.chat_messages.iter_mut().rev() {
                        let connection = *sender;
                        let min_pid = if let Some((players, _, _)) = &modules {
                            let ids = players.borrow().get_players_from_connection(connection);
                            ids.into_iter().min()
                        } else {
                            host.all_players().into_iter()
                                .filter(|&(_, conn)| conn == connection)
                                .map(|(pid, _)| pid)
                                .min()
                        };

                        let sender_rgb = match min_pid {
                            None => Some(CHAT_FALLBACK_SENDER_RGB),
                            Some(pid) => {
                                if cached_name.is_none() {
                                    *cached_name = match &modules {
                                        Some((_, names, _)) => names.borrow().get_name(pid),
                                        None => host.player_name(pid),
                                    };
                                }
                                match &colors {
                                    Some(colors) => colors.get_color(pid).map(|c| [c.r, c.g, c.b]),
                                    None => host.player_color_rgb(pid),
                                }
                            }
                        };

                        if let (Some(rgb), Some(name)) = (sender_rgb, cached_name.as_deref()) {
                            let sender_rgba = [
                                rgb[0] as f32 / 255.0,
                                rgb[1] as f32 / 255.0,
                                rgb[2] as f32 / 255.0,
                                1.0,
                            ];
                            host.chat_box_push_font_size(font_size);
                            host.chat_box_push_outline_size(CHAT_OUTLINE_SIZE);
                            host.chat_box_push_outline_color(CHAT_OUTLINE_COLOR);
                            host.chat_box_push_color(sender_rgba);
                            host.chat_box_append_text(&format!("{name}: "));
                            host.chat_box_pop();
                            host.chat_box_push_color(CHAT_BODY_COLOR);
                            host.chat_box_append_text(text);
                            host.chat_box_append_text("\n");
                            host.chat_box_pop();
                            host.chat_box_pop();
                            host.chat_box_pop();
                            host.chat_box_pop();
                        }
                    }
                }
            }

            // 8. Reset chat button icons if `ChatPopUp` was hidden externally (e.g. during a screen change).
            if self.bound_nodes.chat_pop_up
                && !host.is_chat_pop_up_visible()
                && self.chat_icon_state == ChatIconState::Open
            {
                let closed_icon = ChatIconState::ClosedNoUnread.icon_path();
                if self.bound_nodes.chat_button_setup {
                    host.set_chat_button_icon(ChatButtonSlot::Setup, closed_icon);
                }
                if self.bound_nodes.chat_button_play {
                    host.set_chat_button_icon(ChatButtonSlot::Play, closed_icon);
                }
                self.chat_icon_state = ChatIconState::ClosedNoUnread;
            }
        }

        // 9. Update `GameIpLabel` using the `user://local_ip.config` crash canary when hosting locally.
        if self.ip_dirty {
            if host.has_game_ip_label() && host.has_game_client() {
                if let Some(mut addr) = host.connection_socket_addr() {
                    if host.has_local_server() {
                        let prev_crashed =
                            host.read_local_ip_config(LOCAL_IP_CONFIG_PATH).as_deref() == Some("0");
                        if !prev_crashed {
                            host.write_local_ip_config(LOCAL_IP_CONFIG_PATH, "0");
                            if let Ok(local_ip) = host.probe_local_ip() {
                                addr = std::net::SocketAddr::new(local_ip, addr.port());
                            }
                            host.write_local_ip_config(LOCAL_IP_CONFIG_PATH, "1");
                        }
                    }
                    host.set_game_ip_label_text(&addr.to_string());
                }
            }
            self.ip_dirty = false;
        }
    }

    /// Clears `ChatBox`, resets both chat toggle icons and `chat_icon_state` to `ClosedNoUnread`,
    /// and hides `ChatPopUp` while keeping `chat_messages` intact.
    pub fn clear_state<H: SetupControlHost>(&mut self, host: &mut H) {
        if self.bound_nodes.chat_box {
            host.chat_box_clear();
        }
        let closed_icon = ChatIconState::ClosedNoUnread.icon_path();
        if self.bound_nodes.chat_button_setup {
            host.set_chat_button_icon(ChatButtonSlot::Setup, closed_icon);
        }
        if self.bound_nodes.chat_button_play {
            host.set_chat_button_icon(ChatButtonSlot::Play, closed_icon);
        }
        self.chat_icon_state = ChatIconState::ClosedNoUnread;
        if self.bound_nodes.chat_pop_up {
            host.set_chat_pop_up_visible(false);
        }
    }
}

/// Builds a native `GraphwarButton` callback toggling `slot` on a shared `SetupControlCore`.
pub fn make_chat_toggle_callback<H: SetupControlHost + 'static>(
    core: std::rc::Rc<std::cell::RefCell<SetupControlCore>>,
    host: std::rc::Rc<std::cell::RefCell<H>>,
    slot: ChatButtonSlot,
) -> SetupButtonCallback {
    Box::new(move |_input_text: &str| {
        let mut core = core.borrow_mut();
        let mut host = host.borrow_mut();
        core.on_chat_button_pressed(&mut *host, slot);
    })
}

/// Builds a `game_state_info_event` subscription callback forwarding to [`SetupControlCore::on_game_state_info_event`].
pub fn make_game_state_event_callback(
    core: std::rc::Rc<std::cell::RefCell<SetupControlCore>>,
) -> Box<dyn FnMut(crate::graphwar_event::Event, u8)> {
    Box::new(move |event, state_byte| {
        core.borrow_mut().on_game_state_info_event(event, state_byte);
    })
}

/// Builds a `chat_message_event` subscription callback forwarding to [`SetupControlCore::on_chat_message_event`].
pub fn make_chat_message_event_callback<H: SetupControlHost + 'static>(
    core: std::rc::Rc<std::cell::RefCell<SetupControlCore>>,
    host: std::rc::Rc<std::cell::RefCell<H>>,
) -> Box<dyn FnMut(crate::graphwar_event::Event, u32, String)> {
    Box::new(move |event, sender_connection_id, message| {
        let mut core = core.borrow_mut();
        let mut host = host.borrow_mut();
        core.on_chat_message_event(&mut *host, event, sender_connection_id, message);
    })
}

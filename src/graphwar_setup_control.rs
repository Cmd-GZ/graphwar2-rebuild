//! Match setup controller (`GraphwarSetupControl`) managing room options, team player rows,
//! leader permissions, chat overlay state, and local IP display on the `GameSetup` screen.

use crate::graphwar_campaign_control::LEVEL_INFO;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode};
use crate::graphwar_root_node::Screen;
use crate::graphwar_turn_manager::TurnMode;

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

/// Panic message emitted when a GDExtension `upcast_ref` check fails.
pub const MSG_UPCAST_FAILED: &str = "Upcast failed. This is a bug; please report it.";

/// Standard panic message emitted on `Option::unwrap()` of `None`.
pub const MSG_OPTION_UNWRAP: &str = "called `Option::unwrap()` on a `None` value";

/// Panic message emitted on a conflicting `RefCell::borrow_mut`.
pub const MSG_ALREADY_MUTABLY_BORROWED: &str = "already mutably borrowed";

/// Abstract two-word `Gd<T>` handle (`obj` pointer paired with cached `rtti`) for headless seam tests.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct GdHandle {
    /// Engine object pointer.
    pub obj: usize,
    /// Cached RTTI pointer.
    pub rtti: usize,
}

impl GdHandle {
    /// Null object handle.
    pub const NULL: GdHandle = GdHandle { obj: 0, rtti: 0 };

    pub const fn new(obj: usize, rtti: usize) -> GdHandle {
        GdHandle { obj, rtti }
    }

    pub const fn is_null(&self) -> bool {
        self.obj == 0
    }
}

/// Opaque three-word value returned by manager lookup seams.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct OpaqueValue {
    pub a: usize,
    pub b: usize,
    pub c: usize,
}

/// Named handle representing a module retrieved from `GraphwarModuleContainer`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ModuleSlot(pub &'static str);

/// Abstract Godot engine operations invoked by [`SetupControlIntent`] row helpers.
pub trait SetupEngine {
    fn gd_clone(&mut self, src: GdHandle) -> Option<GdHandle>;

    fn upcast_ref(&mut self, src: GdHandle) -> Option<GdHandle>;

    fn get_node_by_name(&mut self, base: GdHandle, name: &str) -> Option<GdHandle>;

    fn to_godot(&mut self, src: GdHandle) -> Option<GdHandle>;

    fn set_texture(&mut self, icon: GdHandle, tex: GdHandle);

    fn gd_touch(&mut self, src: GdHandle);
}

/// Abstract module-container lookups invoked by [`SetupControlIntent`] row helpers.
pub trait SetupModules {
    fn name_manager(&mut self) -> Option<ModuleSlot>;
    fn rank_manager(&mut self) -> Option<ModuleSlot>;
    fn soldier_manager(&mut self) -> Option<ModuleSlot>;
    fn team_manager(&mut self) -> Option<ModuleSlot>;
    fn graphics_manager(&mut self) -> Option<ModuleSlot>;

    fn name_row(&mut self, mgr: ModuleSlot, index: i32) -> Option<OpaqueValue>;

    fn rank_row(&mut self, mgr: ModuleSlot, rank_id: u32) -> Option<OpaqueValue>;

    fn get_team(&mut self, mgr: ModuleSlot, team_id: u32) -> Option<ModuleSlot>;

    fn soldier_slots(&mut self, mgr: ModuleSlot, team: ModuleSlot) -> Vec<bool>;

    fn apply_name_row(&mut self, label: GdHandle, row: OpaqueValue);
}

/// Child icon lookup order inside each slot of `SoldierIconContainer`.
pub const SOLDIER_ICON_ORDER: [&str; 4] = ["SkinIcon", "FaceIcon", "HatIcon", "EmptyIcon"];

/// Headless seam model for associated row-update functions on `GraphwarSetupControl`.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct SetupControlIntent;

/// Number of texture update stages executed on `RankIcon` in the seam model.
pub const RANK_ICON_LAYERS: usize = 3;

/// Button node names wired on each player entry row in registration order.
pub const ENTRY_BUTTONS: [&str; 4] = [
    "ChangeTeamButton",
    "RemovePlayerButton",
    "AddSoldierButton",
    "RemoveSoldierButton",
];

impl SetupControlIntent {
    /// Looks up `PlayerNameLabel` on `label` and applies the player's name entry if present.
    pub fn update_name<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(
        engine: &mut E,
        modules: &mut M,
        index: i32,
        label: GdHandle,
    ) {
        let names = modules.name_manager().expect(MSG_OPTION_UNWRAP);
        let mut owned = label;
        if !label.is_null() && label.rtti != 0 {
            owned = engine.gd_clone(label).expect(MSG_OPTION_UNWRAP);
        }
        let up = engine.upcast_ref(owned).expect(MSG_UPCAST_FAILED);
        let node = engine
            .get_node_by_name(up, "PlayerNameLabel")
            .expect(MSG_OPTION_UNWRAP);
        if let Some(row) = modules.name_row(names, index) {
            engine.gd_touch(node);
            modules.apply_name_row(node, row);
        }
    }

    /// Looks up `RankIcon` on `node` and updates its rank texture layers.
    pub fn update_rank<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(
        engine: &mut E,
        modules: &mut M,
        rank_id: u32,
        node: GdHandle,
    ) {
        let ranks = modules.rank_manager().expect(MSG_OPTION_UNWRAP);
        let mut owned = node;
        if !node.is_null() && node.rtti != 0 {
            owned = engine.gd_clone(node).expect(MSG_OPTION_UNWRAP);
        }
        let up = engine.upcast_ref(owned).expect(MSG_UPCAST_FAILED);
        let icon = engine
            .get_node_by_name(up, "RankIcon")
            .expect(MSG_OPTION_UNWRAP);
        let _ = modules.rank_row(ranks, rank_id);
        for _layer in 0..RANK_ICON_LAYERS {
            let tex = engine.upcast_ref(icon).expect(MSG_UPCAST_FAILED);
            engine.gd_touch(tex);
            let gd = engine.to_godot(tex).expect(MSG_OPTION_UNWRAP);
            engine.set_texture(icon, gd);
        }
    }

    /// Looks up `SoldierIconContainer` on `node` and refreshes its four layered icon nodes.
    pub fn update_soldiers<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(
        engine: &mut E,
        modules: &mut M,
        team_id: u32,
        node: GdHandle,
    ) {
        let soldiers = modules.soldier_manager().expect(MSG_OPTION_UNWRAP);
        let teams = modules.team_manager().expect(MSG_OPTION_UNWRAP);
        let _graphics = modules.graphics_manager().expect(MSG_OPTION_UNWRAP);
        let team = modules.get_team(teams, team_id).expect(MSG_OPTION_UNWRAP);
        let mut owned = node;
        if !node.is_null() && node.rtti != 0 {
            owned = engine.gd_clone(node).expect(MSG_OPTION_UNWRAP);
        }
        let up = engine.upcast_ref(owned).expect(MSG_UPCAST_FAILED);
        let container = engine
            .get_node_by_name(up, "SoldierIconContainer")
            .expect(MSG_OPTION_UNWRAP);
        let _occupied = modules.soldier_slots(soldiers, team);
        for name in SOLDIER_ICON_ORDER {
            let icon = engine
                .get_node_by_name(container, name)
                .expect(MSG_OPTION_UNWRAP);
            let tex = engine.upcast_ref(icon).expect(MSG_UPCAST_FAILED);
            engine.gd_touch(tex);
            let gd = engine.to_godot(tex).expect(MSG_OPTION_UNWRAP);
            engine.set_texture(icon, gd);
        }
    }
}

impl SetupControlIntent {
    /// Models GDExtension trait registration storage initialization.
    pub fn init(registration: &mut dyn SetupEngine, init_a: u64, init_b: u64) {
        let slot = GdHandle::new(init_a as usize, init_b as usize);
        registration.gd_touch(slot);
    }
}

/// Models one-time GDExtension callback-table registration guarded by `done`.
pub fn register_constants_candidate(
    engine: &mut dyn SetupEngine,
    done: &mut bool,
    ptr_a: u64,
    ptr_b: u64,
) {
    if *done {
        return;
    }
    engine.gd_touch(GdHandle::new(ptr_a as usize, 0x9c_0e88));
    engine.gd_touch(GdHandle::new(ptr_b as usize, 0x9c_0ea0));
    *done = true;
    engine.gd_touch(GdHandle::new(0x9c_0e80, 0x9c_0e84));
}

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
    pub const fn event(self) -> crate::events::Event {
        match self {
            EntryButtonKind::ChangeTeam => crate::events::Event::ChangeTeamRequest,
            EntryButtonKind::RemovePlayer => crate::events::Event::RemovePlayerRequest,
            EntryButtonKind::AddSoldier => crate::events::Event::AddSoldierRequest,
            EntryButtonKind::RemoveSoldier => crate::events::Event::RemoveSoldierRequest,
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
    pub const fn event(self) -> crate::events::Event {
        match self {
            SetupModeButton::Axis => crate::events::Event::AxisModeChangeRequest,
            SetupModeButton::Function => crate::events::Event::FunctionModeChangeRequest,
            SetupModeButton::Turn => crate::events::Event::TurnModeChangeRequest,
            SetupModeButton::Time => crate::events::Event::TimeModeChangeRequest,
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
    /// Child node inside `GameSetup` (`RoomNameLineEdit`).
    Child(&'static str),
    /// The `GraphwarSetupControl` node itself (`visibility_changed`).
    SelfNode,
    /// Sibling subtree descendant under `ScreensControl` (`ChatLineEdit` inside `ChatPopUp`).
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

/// Computes per-slot soldier icon visibility across `slot_count` slots.
///
/// `Team::One` right-aligns occupied slots (`counter = soldier_count - 4`, step `+1`);
/// `Team::Two` (or `None`) left-aligns occupied slots (`counter = soldier_count`, step `-1`).
/// Each slot displays `SkinIcon`/`FaceIcon`/`HatIcon` when `counter > 0` and `EmptyIcon` otherwise.
pub fn soldier_slot_visibility(
    team: Option<Team>,
    soldier_count: usize,
    slot_count: usize,
) -> Vec<bool> {
    let is_team1 = matches!(team, Some(Team::One));
    let n = soldier_count as i32;
    let mut counter = if is_team1 { n.wrapping_sub(4) } else { n };
    let step: i32 = if is_team1 { 1 } else { -1 };
    let mut out = Vec::with_capacity(slot_count);
    for _ in 0..slot_count {
        out.push(counter > 0);
        counter = counter.saturating_add(step);
    }
    out
}

#[cfg(not(feature = "gdext-bindings"))]
pub use SetupControlCore as GraphwarSetupControl;

impl GraphwarSetupControl {
    /// Removes cached team rows whose player is no longer present or has switched teams.
    fn remove_old_players<H: SetupControlHost>(host: &mut H) {
        use crate::graphwar_player_manager::GraphwarPlayerManager;
        use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};

        let backend = host.setup_backend().clone();
        let backend = backend.borrow();
        let Some(client) = &backend.client else {
            // Offline host fallback when no live `GraphwarGameClient` is attached.
            let active: std::collections::HashMap<_, _> = host.all_players().into_iter()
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

    /// Returns `true` if the first player on the lowest active `connection_id` belongs to the local client.
    pub fn is_leader_local(client: &crate::graphwar_game_client::GraphwarGameClient) -> bool {
        use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
        use crate::graphwar_player_manager::GraphwarPlayerManager;

        let players = client.get_module::<GraphwarPlayerManager>();
        let players = players.borrow();
        let local = client.get_module::<GraphwarLocalPlayerManager>();
        let local = local.borrow();
        // Match the lowest connection ID and inspect the first matching player in map order without sorting IDs.
        let Some(connection) = players.get_leader_connection_id() else {
            return false;
        };
        players.get_players_from_connection(connection).first()
            .is_some_and(|player| local.is_local_player(*player))
    }
}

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

/// Engine-agnostic host trait driving [`SetupControlCore`] across headless tests and live Godot scenes.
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
    pub fn on_game_state_info_event(&mut self, event: crate::events::Event, state_byte: u8) {
        assert_eq!(
            event,
            crate::events::Event::GameStateInfo,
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
        event: crate::events::Event,
        sender_connection_id: u32,
        message: String,
    ) {
        assert_eq!(
            event,
            crate::events::Event::ChatMessage,
            "chat_message_event expects Event::ChatMessage (tag 71)"
        );
        self.chat_messages.push(ChatMessageEntry {
            sender_connection_id,
            cached_sender_name: None,
            text: message,
        });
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
        let visibility = soldier_slot_visibility(actual_team, soldier_count, slot_count);
        let gfx = host.player_graphics(player_id);
        let skin_tex = gfx.skin.as_deref().and_then(|s| host.skin_texture_path(s));
        let face_tex = gfx.face.as_deref().and_then(|f| host.face_texture_path(f));
        let hat_tex = gfx.hat.as_deref().and_then(|h| host.hat_texture_path(h));
        for (slot_index, visible) in visibility.into_iter().enumerate() {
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

    /// Runs the 9-stage per-frame synchronization for player rows, leader permissions, mode/lock icons, chat, and IP label.
    pub fn process<H: SetupControlHost>(&mut self, host: &mut H) {
        if host.has_game_client() {
            if host.is_visible_in_tree() {
                // 1. Prune stale rows across both teams before reading active players.
                GraphwarSetupControl::remove_old_players(host);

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
                    for entry in self.chat_messages.iter_mut().rev() {
                        let connection = entry.sender_connection_id;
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
                                if entry.cached_sender_name.is_none() {
                                    entry.cached_sender_name = match &modules {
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

                        if let (Some(rgb), Some(name)) = (sender_rgb, entry.cached_sender_name.as_deref()) {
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
                            host.chat_box_append_text(&entry.text);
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
                                addr.set_ip(local_ip);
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
) -> Box<dyn FnMut(crate::events::Event, u8)> {
    Box::new(move |event, state_byte| {
        core.borrow_mut().on_game_state_info_event(event, state_byte);
    })
}

/// Builds a `chat_message_event` subscription callback forwarding to [`SetupControlCore::on_chat_message_event`].
pub fn make_chat_message_event_callback<H: SetupControlHost + 'static>(
    core: std::rc::Rc<std::cell::RefCell<SetupControlCore>>,
    host: std::rc::Rc<std::cell::RefCell<H>>,
) -> Box<dyn FnMut(crate::events::Event, u32, String)> {
    Box::new(move |event, sender_connection_id, message| {
        let mut core = core.borrow_mut();
        let mut host = host.borrow_mut();
        core.on_chat_message_event(&mut *host, event, sender_connection_id, message);
    })
}

#[cfg(feature = "gdext-bindings")]
mod node_class {
use crate::graphwar_event::{self as ge, GraphwarEvent};
use std::cell::RefCell;
use std::rc::Rc;

use godot::classes::{Control, IControl, LineEdit, PackedScene, RichTextLabel};
use godot::prelude::*;

use crate::graphwar_mode_manager::{AxisMode, FunctionMode};
use crate::graphwar_setup_control::{
    self as setup, PlayerEntry, SetupOptions, Team, TimeMode, ROOM_DEFAULT_OPTIONS,
};
use crate::graphwar_turn_manager::TurnMode;

/// All 11 scene node names queried during `GraphwarSetupControl::ready`.
pub const ALL_GET_NODE_NAMES: [&str; 11] = [
    "RoomNameLineEdit",
    "AxisModeButton",
    "FunctionModeButton",
    "TurnModeButton",
    "TurnTimeButton",
    "LockButton",
    "ChatButtonSetup",
    "ChatButtonPlay",
    "ChatPopUp",
    "ChatBox",
    "ChatLineEdit",
];

/// Subset of child nodes synthesized by `build_stub_children` for standalone signal checks.
pub const STUB_NODE_NAMES: [&str; 3] = ["RoomNameLineEdit", "ChatPopUp", "ChatLineEdit"];

/// Marker type for standalone setup controller state helpers.
pub struct GraphwarSetupControlStateMarker;

/// Godot `Control` node driving the `GameSetup` screen and shared chat overlay.
#[derive(GodotClass)]
#[class(base = Control)]
pub struct GraphwarSetupControl {
    base: Base<Control>,
    /// Preloaded `team1_entry.tscn` and `team2_entry.tscn` scenes retained across the node's lifetime.
    entry_scenes: [Gd<PackedScene>; 2],

    /// Four-mode room configuration (`GameInfo` mode fields).
    options: SetupOptions,

    /// Standalone player entries for headless signal tests.
    entries: Vec<PlayerEntry>,

    /// Latest room name text received via `RoomNameLineEdit.text_changed`.
    room_name: GString,

    /// Title text recorded by standalone tests during `force_title_update`.
    title: GString,

    /// Submitted chat lines recorded for standalone signal tests.
    chat_log: Vec<String>,

    /// Chat button icon keys tracked in standalone signal tests.
    icon_keys: [u8; 2],

    /// Number of Godot signals connected during `ready` (expected `3` when all nodes exist).
    wired: i64,

    /// Names of missing or unconnected signal targets recorded during `ready`.
    missing: Rc<RefCell<Vec<String>>>,

    /// Shared controller core managing player rows, chat state, and dirty flags.
    core: setup::SetupControlCore,

    /// Weak handle to the live scene host when mounted under `GraphwarRootNode`.
    live_host: Option<std::rc::Weak<RefCell<crate::graphwar_setup_control::godot_host::LiveSetupControl>>>,

    ready_calls: i64,
    text_change_calls: i64,
    visibility_change_calls: i64,
    chat_submitted_calls: i64,
    title_update_calls: i64,
    options_changed_calls: i64,
}

/// Wrapper for a single chat message payload emitted to GDScript.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ChatMessage(pub String);

#[godot_api]
impl IControl for GraphwarSetupControl {
    fn init(base: Base<Control>) -> Self {
        Self {
            base,
            entry_scenes: [
                load(setup::TEAM1_ENTRY_SCENE_PATH),
                load(setup::TEAM2_ENTRY_SCENE_PATH),
            ],
            options: ROOM_DEFAULT_OPTIONS,
            entries: Vec::new(),
            room_name: GString::new(),
            title: GString::new(),
            chat_log: Vec::new(),
            icon_keys: [setup::CLEAR_STATE_DEFAULT_ICON_KEY; 2],
            wired: 0,
            missing: Rc::new(RefCell::new(Vec::new())),
            core: setup::SetupControlCore::new(),
            live_host: None,
            ready_calls: 0,
            text_change_calls: 0,
            visibility_change_calls: 0,
            chat_submitted_calls: 0,
            title_update_calls: 0,
            options_changed_calls: 0,
        }
    }

    /// Drives per-frame row, icon, chat, and local IP synchronization when attached to a live host.
    fn process(&mut self, _delta: f64) {
        if let Some(live) = self.live_host.as_ref().and_then(std::rc::Weak::upgrade) {
            self.core.process(&mut live.borrow_mut().adapter(&self.entry_scenes));
        }
    }

    /// Registers with `GraphwarRootNode` when mounted in the live scene tree, or wires standalone signals.
    fn ready(&mut self) {
        self.ready_calls += 1;
        use setup::SetupSignalSource::{Child, ParentDescendant, SelfNode};
        let myself = self.to_gd();
        // Standalone test fixtures without a live `GraphwarRootNode` ancestor skip backend registration.
        if myself.get_name() == StringName::from("GraphwarSetupControl") {
            use crate::graphwar_nodes::GraphwarNodes;
            use crate::graphwar_root_node::GraphwarRootNode;
            let node = myself.clone().upcast::<Node>();
            let control = GraphwarNodes::get_node_by_name::<GraphwarRootNode>(
                node.clone(), "GraphwarRootNode",
            )
            .filter(|root| root.is_ancestor_of(&node))
            .and_then(|mut root| root.bind_mut().register_setup_control(myself.clone()));
            if let Some(control) = control {
                self.live_host = Some(Rc::downgrade(&control));
                let connected = self.core.ready(&mut control.borrow_mut().adapter(&self.entry_scenes));
                for ((source, _, _), ok) in setup::READY_SIGNAL_WIRINGS.into_iter().zip(connected) {
                    if ok {
                        self.wired += 1;
                    } else {
                        let name = match source {
                            SelfNode => "self",
                            Child(name) | ParentDescendant(name) => name,
                        };
                        self.missing.borrow_mut().push(name.to_owned());
                    }
                }
                return;
            }
        }
        for (source, signal, handler) in setup::READY_SIGNAL_WIRINGS {
            let (name, target) = match source {
                SelfNode => ("self", Some(myself.clone().upcast::<Node>())),
                Child(name) | ParentDescendant(name) => {
                    let entry = crate::graphwar_nodes::GraphwarNodes::get_node_by_name::<LineEdit>(
                        myself.clone().upcast::<Node>(), name,
                    );
                    (name, entry.map(|edit| edit.upcast::<Node>()))
                }
            };
            let Some(mut node) = target else {
                self.missing.borrow_mut().push(name.to_owned());
                continue;
            };
            let callable = myself.callable(handler);
            let err = node.connect(signal, &callable);
            if err == godot::global::Error::OK {
                self.wired += 1;
            } else {
                self.missing
                    .borrow_mut()
                    .push(format!("{name}.{signal}: {err:?}"));
            }
        }
    }
}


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

    /// Delegates `update_name` to [`setup::SetupControlCore`].
    pub fn update_name<H: setup::SetupControlHost>(&self, host: &mut H, team: Team, player_id: u32) {
        self.core.update_name(host, team, player_id);
    }

    /// Handles `GraphwarSetupControl.visibility_changed` by deferring `force_title_update` to the next idle frame.
    #[func]
    fn on_visibility_change(&mut self) {
        self.visibility_change_calls += 1;
        let deferred = self.to_gd().callable(setup::DEFERRED_FORCE_TITLE_UPDATE);
        let _ = deferred.call_deferred(&[]);
    }

    /// Delegates `update_rank` to [`setup::SetupControlCore`].
    pub fn update_rank<H: setup::SetupControlHost>(&self, host: &mut H, team: Team, player_id: u32) {
        self.core.update_rank(host, team, player_id);
    }

    /// Enables or disables `ChatButtonPlay` (`set_disabled(!enabled)`).
    pub fn enable_play_chat_button(&mut self, enabled: bool) {
        if let Some(live) = self.live_host.as_ref().and_then(std::rc::Weak::upgrade) {
            self.core.enable_play_chat_button(&mut live.borrow_mut().adapter(&self.entry_scenes), enabled);
            return;
        }
        let Some(node) = self
            .base()
            .find_child_ex(setup::PLAY_CHAT_BUTTON_NODE)
            .owned(false)
            .done()
        else {
            self.missing
                .borrow_mut()
                .push(setup::PLAY_CHAT_BUTTON_NODE.to_owned());
            return;
        };
        let Ok(mut button) = node.try_cast::<godot::classes::BaseButton>() else {
            self.missing.borrow_mut().push(format!(
                "{}: not a BaseButton",
                setup::PLAY_CHAT_BUTTON_NODE
            ));
            return;
        };
        button.set_disabled(setup::play_chat_button_disabled(enabled));
    }

    /// Toggles chat popup visibility and updates the pressed chat button's icon.
    pub(super) fn on_chat_button_pressed(&mut self, slot: setup::ChatButtonSlot) {
        if let Some(host) = self.live_host.as_ref().and_then(std::rc::Weak::upgrade) {
            self.core
                .on_chat_button_pressed(&mut host.borrow_mut().adapter(&self.entry_scenes), slot);
        }
    }

    /// Appends a received `ChatMessage` event and updates unread chat button icons when closed.
    pub(super) fn on_chat_message_event(
        &mut self,
        event: &crate::graphwar_event::GraphwarEvent,
    ) {
        let GraphwarEvent::ChatMessage(ge::ChatMessageEvent { entity_id, message }) = event
        else {
            panic!()
        };
        if let Some(host) = self.live_host.as_ref().and_then(std::rc::Weak::upgrade) {
            self.core.on_chat_message_event(
                &mut host.borrow_mut().adapter(&self.entry_scenes),
                crate::events::Event::ChatMessage,
                *entity_id,
                message.clone(),
            );
        }
    }

    /// Marks `ip_dirty` when `GameStateInfo` transitions to `Setup`.
    pub(super) fn on_game_state_info_event(
        &mut self,
        event: &crate::graphwar_event::GraphwarEvent,
    ) {
        let GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state }) = event else {
            panic!()
        };
        self.core
            .on_game_state_info_event(crate::events::Event::GameStateInfo, game_state.index());
    }

    /// Returns a shared reference to the inner [`setup::SetupControlCore`].
    pub fn core(&self) -> &setup::SetupControlCore {
        &self.core
    }

    /// Returns a mutable reference to the inner [`setup::SetupControlCore`].
    pub fn core_mut(&mut self) -> &mut setup::SetupControlCore {
        &mut self.core
    }

    pub(super) fn core_and_scenes(&mut self) -> (&mut setup::SetupControlCore, &[Gd<PackedScene>; 2]) {
        (&mut self.core, &self.entry_scenes)
    }

    /// Delegates `update_soldiers` to [`setup::SetupControlCore`].
    pub fn update_soldiers<H: setup::SetupControlHost>(
        &self,
        host: &mut H,
        team: Team,
        player_id: u32,
    ) {
        self.core.update_soldiers(host, team, player_id);
    }

    /// Delegates `connect_entry_buttons` to [`setup::SetupControlCore`].
    pub fn connect_entry_buttons<H: setup::SetupControlHost>(
        &mut self,
        host: &mut H,
        team: Team,
        player_id: u32,
    ) {
        self.core.connect_entry_buttons(host, team, player_id);
    }

    /// Handles `RoomNameLineEdit.text_changed`.
    #[func]
    fn on_text_change(&mut self, text: GString) {
        self.text_change_calls += 1;
        let text_str = text.to_string();
        self.room_name = text;
        if let Some(live) = self.live_host.as_ref().and_then(std::rc::Weak::upgrade) {
            if let Ok(mut guard) = live.try_borrow_mut() {
                self.core.on_text_change(&mut guard.adapter(&self.entry_scenes), &text_str);
            }
        } else {
            // Standalone signal fixture without a client or a room.
            self.force_title_update();
        }
    }

    /// Refreshes the room title / `RoomNameLineEdit` text from the current room configuration.
    #[func]
    fn force_title_update(&mut self) {
        self.title_update_calls += 1;
        let names = self.options.names();
        self.title = GString::from(names.join(" ").as_str());
        if let Some(live) = self.live_host.as_ref().and_then(std::rc::Weak::upgrade) {
            if let Ok(mut guard) = live.try_borrow_mut() {
                self.core.force_title_update(&mut guard.adapter(&self.entry_scenes));
            }
        }
    }

    /// Runs the 9-stage `process` synchronization against an explicit `host`.
    pub fn process_with_host<H: setup::SetupControlHost>(&mut self, host: &mut H) {
        self.core.process(host);
    }

    /// Runs `clear_state` against an explicit `host`.
    pub fn clear_state_with_host<H: setup::SetupControlHost>(&mut self, host: &mut H) {
        self.core.clear_state(host);
    }

    /// Clears `ChatBox`, resets both chat button icons to closed, and hides `ChatPopUp`.
    pub fn clear_state(&mut self) {
        if let Some(live) = self.live_host.as_ref().and_then(std::rc::Weak::upgrade) {
            self.core.clear_state(&mut live.borrow_mut().adapter(&self.entry_scenes));
            return;
        }
        // Fallback path for standalone signal tests without a live scene adapter.
        if let Some(node) = self
            .base()
            .find_child_ex(setup::CLEAR_STATE_CHAT_NODE)
            .owned(false)
            .done()
        {
            match node.try_cast::<RichTextLabel>() {
                Ok(mut label) => label.clear(),
                Err(_) => self.missing.borrow_mut().push(format!(
                    "{}: not a RichTextLabel",
                    setup::CLEAR_STATE_CHAT_NODE
                )),
            }
        }
        let reset = setup::clear_state_pure(&mut self.chat_log, &mut self.icon_keys);
        assert_eq!(reset, setup::CLEAR_STATE_ICON_BUTTON_OFFSETS.len());
    }

    /// Handles `ChatLineEdit.text_submitted`, sending the message over the active client and clearing the input.
    #[func]
    fn on_chat_submitted(&mut self, text: GString) {
        self.chat_submitted_calls += 1;
        let text_str = text.to_string();
        if self.chat_log.len() >= 8 {
            self.chat_log.remove(0);
        }
        self.chat_log.push(text_str.clone());
        if let Some(live) = self.live_host.as_ref().and_then(std::rc::Weak::upgrade) {
            if let Ok(mut guard) = live.try_borrow_mut() {
                self.core.on_chat_submitted(&mut guard.adapter(&self.entry_scenes), &text_str);
            }
        }

        #[cfg(not(feature = "player-build"))]
        self.emit_chat_message(&text);
    }

    /// Updates `title` and emits `options_changed` in diagnostic builds, returning the current axis discriminant.
    #[cfg(not(feature = "player-build"))]
    fn after_options_changed(&mut self) -> i64 {
        self.force_title_update();
        self.options_changed_calls += 1;
        let axis = self.options.axis.as_u8() as i64;
        let function = self.options.function.as_u8() as i64;
        let turns = self.options.turns.as_u8() as i64;
        let time = self.options.time.as_u8() as i64;
        self.signals()
            .options_changed()
            .emit(axis, function, turns, time);
        axis
    }

    #[cfg(not(feature = "player-build"))]
    fn emit_start_requested(&mut self) {
        self.signals().start_requested().emit();
    }

    #[cfg(not(feature = "player-build"))]
    fn emit_exit_requested(&mut self) {
        self.signals().exit_requested().emit();
    }

    #[cfg(not(feature = "player-build"))]
    fn emit_chat_message(&mut self, text: &GString) {
        let payload = text.clone();
        self.signals().chat_message().emit(&payload);
    }
}

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/graphwar_setup_control_diagnostics.rs");

/// Maps raw team ID `2` to `Team::Two` and all other values to `Team::One`.
fn team_of(raw: i64) -> Team {
    if raw == 2 {
        Team::Two
    } else {
        Team::One
    }
}

#[allow(dead_code)]
fn cycle_probe() -> (AxisMode, FunctionMode, TurnMode, TimeMode) {
    (
        AxisMode::EveryUnit.next(),
        FunctionMode::NormalFunction.next(),
        TurnMode::SequentialTurns.next(),
        TimeMode::Timer1m.next(),
    )
}

#[cfg(all(test, not(feature = "player-build")))]
mod tests { include!("../re/scaffold/unit_tests/graphwar_setup_control__d1_tests.rs"); }
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;

/// Live Godot scene host adapter binding `GraphwarSetupControl` to `game_setup.tscn`,
/// `play_screen.tscn`, and `chat_pop_up.tscn`.
#[cfg(feature = "gdext-bindings")]
pub mod godot_host {
    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr, UdpSocket};
    use std::rc::Rc;

    use godot::builtin::{Color, GString, VarArray, VarDictionary};
    use godot::classes::file_access::ModeFlags;
    use godot::classes::{
        BaseButton, Button, CanvasItem, Control, FileAccess, Label, LineEdit, Node, PackedScene,
        HBoxContainer, RichTextLabel, Texture2D, TextureRect, VBoxContainer,
    };
    use godot::obj::Gd;
    use godot::prelude::ToGodot;

    use super::{
        ChatButtonSlot, ChatIconState, EntryButtonKind, GraphwarSetupControl, PlayerGraphicsNames,
        SetupBoundNodes, SetupButtonTarget, SetupControlCore, SetupControlHost, SetupModeButton,
        SetupOptions, SetupSignalSource, Team, ROOM_DEFAULT_OPTIONS,
    };
    use crate::events::Event;
    use crate::graphwar_backend::GraphwarBackend;
    use crate::graphwar_button::GraphwarButton;
    use crate::graphwar_campaign_control::LiveCampaignControl;
    use crate::graphwar_nodes::GraphwarNodes;
    use crate::graphwar_local_player_manager::{
        GraphwarLocalPlayerManager, LocalPlayerProfile,
    };
    use crate::graphwar_player_config::GraphwarPlayerConfig;
    use crate::graphwar_rank_manager::GraphwarRankManager;
    use crate::graphwar_event::{self as ge, GraphwarEvent};
    use crate::graphwar_remote_event_handler::INITIAL_PLAYER_SOLDIERS;
    use crate::graphwar_texture_loader::{
        load_texture_resource, GodotTextureLoader, DEFAULT_ASSETS_ROOT, FACES, HATS, SKINS,
    };

    /// Default local server port displayed on `GameIpLabel` and advertised over LAN multicast.
    pub const DEFAULT_LOCAL_SERVER_PORT: u16 = 35245;

    /// Six-color palettes assigned to Team 1 and Team 2 players for display and chat sender names.
    const TEAM1_PALETTE: [[u8; 3]; 6] = [
        [186, 42, 32],
        [238, 114, 0],
        [125, 104, 0],
        [122, 160, 0],
        [149, 5, 62],
        [234, 0, 219],
    ];
    const TEAM2_PALETTE: [[u8; 3]; 6] = [
        [107, 0, 234],
        [17, 0, 108],
        [21, 83, 221],
        [0, 203, 163],
        [0, 116, 26],
        [2, 85, 63],
    ];

    use crate::graphwar_color_manager::GraphwarColor;
    pub use crate::graphwar_game_client::live_runtime::LivePlayerRecord as LiveSetupPlayer;
    use crate::graphwar_team_manager::GraphwarTeam;

    /// Cached Godot scene node handles across `game_setup.tscn`, `play_screen.tscn`, and `chat_pop_up.tscn`.
    #[derive(Default)]
    pub struct GodotSetupSceneNodes {
        pub room_name_line_edit: Option<Gd<LineEdit>>,
        pub axis_mode_button: Option<Gd<GraphwarButton>>,
        pub function_mode_button: Option<Gd<GraphwarButton>>,
        pub turn_mode_button: Option<Gd<GraphwarButton>>,
        pub turn_time_button: Option<Gd<GraphwarButton>>,
        pub lock_button: Option<Gd<GraphwarButton>>,
        pub chat_button_setup: Option<Gd<GraphwarButton>>,
        pub chat_button_play: Option<Gd<GraphwarButton>>,
        pub chat_pop_up: Option<Gd<Control>>,
        pub chat_box: Option<Gd<RichTextLabel>>,
        pub chat_line_edit: Option<Gd<LineEdit>>,
        pub team1_container: Option<Gd<VBoxContainer>>,
        pub team2_container: Option<Gd<VBoxContainer>>,
        pub player_list_container: Option<Gd<HBoxContainer>>,
        pub game_ip_label: Option<Gd<Label>>,
    }

    impl GodotSetupSceneNodes {
        /// Resolves all setup, team, and chat controls by name from the active scene tree root.
        pub fn bind_from_scene(setup_control: &Gd<Control>) -> Self {
            let node = setup_control.clone().upcast::<Node>();
            use GraphwarNodes as Nodes;

            Self {
                room_name_line_edit: Nodes::get_node_by_name(node.clone(), "RoomNameLineEdit"),
                axis_mode_button: Nodes::get_node_by_name(node.clone(), "AxisModeButton"),
                function_mode_button: Nodes::get_node_by_name(node.clone(), "FunctionModeButton"),
                turn_mode_button: Nodes::get_node_by_name(node.clone(), "TurnModeButton"),
                turn_time_button: Nodes::get_node_by_name(node.clone(), "TurnTimeButton"),
                lock_button: Nodes::get_node_by_name(node.clone(), "LockButton"),
                chat_button_setup: Nodes::get_node_by_name(node.clone(), "ChatButtonSetup"),
                chat_button_play: Nodes::get_node_by_name(node.clone(), "ChatButtonPlay"),
                chat_pop_up: Nodes::get_node_by_name(node.clone(), "ChatPopUp"),
                chat_box: Nodes::get_node_by_name(node.clone(), "ChatBox"),
                chat_line_edit: Nodes::get_node_by_name(node.clone(), "ChatLineEdit"),
                team1_container: Nodes::get_node_by_name(node.clone(), "Team1Container"),
                team2_container: Nodes::get_node_by_name(node.clone(), "Team2Container"),
                player_list_container: Nodes::get_node_by_name(node.clone(), "PlayerListContainer"),
                game_ip_label: Nodes::get_node_by_name(node, "GameIpLabel"),
            }
        }

        /// Builds the boolean node-presence summary consumed by [`super::SetupControlCore`].
        pub fn bound_summary(&self) -> SetupBoundNodes {
            SetupBoundNodes {
                room_name_line_edit: self.room_name_line_edit.is_some(),
                axis_mode_button: self.axis_mode_button.is_some(),
                function_mode_button: self.function_mode_button.is_some(),
                turn_mode_button: self.turn_mode_button.is_some(),
                turn_time_button: self.turn_time_button.is_some(),
                lock_button: self.lock_button.is_some(),
                chat_button_setup: self.chat_button_setup.is_some(),
                chat_button_play: self.chat_button_play.is_some(),
                chat_pop_up: self.chat_pop_up.is_some(),
                chat_box: self.chat_box.is_some(),
                chat_line_edit: self.chat_line_edit.is_some(),
            }
        }

        /// Updates the icon texture on `button`.
        pub fn set_mode_button_icon(
            &mut self,
            button: SetupModeButton,
            icon_path: &str,
            loader: &GodotTextureLoader,
        ) {
            let slot = match button {
                SetupModeButton::Axis => self.axis_mode_button.as_mut(),
                SetupModeButton::Function => self.function_mode_button.as_mut(),
                SetupModeButton::Turn => self.turn_mode_button.as_mut(),
                SetupModeButton::Time => self.turn_time_button.as_mut(),
            };
            if let (Some(btn), Some(tex)) = (slot, resolve_setup_texture(loader, icon_path)) {
                btn.set_button_icon(&tex);
            }
        }

        /// Updates the icon texture on `LockButton`.
        pub fn set_lock_button_icon(&mut self, icon_path: &str, loader: &GodotTextureLoader) {
            if let (Some(btn), Some(tex)) = (
                self.lock_button.as_mut(),
                resolve_setup_texture(loader, icon_path),
            ) {
                btn.set_button_icon(&tex);
            }
        }

        /// Updates the icon texture on the specified chat toggle button `slot`.
        pub fn set_chat_button_icon(
            &mut self,
            slot: ChatButtonSlot,
            icon_path: &str,
            loader: &GodotTextureLoader,
        ) {
            let target = match slot {
                ChatButtonSlot::Setup => self.chat_button_setup.as_mut(),
                ChatButtonSlot::Play => self.chat_button_play.as_mut(),
            };
            if let (Some(btn), Some(tex)) = (target, resolve_setup_texture(loader, icon_path)) {
                btn.set_button_icon(&tex);
            }
        }

        /// Recursively sets `disabled` on all `Button` descendants under `PlayerListContainer`.
        pub fn set_player_list_buttons_disabled(&self, disabled: bool) {
            if let Some(container) = self.player_list_container.as_ref() {
                let node = container.clone().upcast::<Node>();
                for mut btn in GraphwarNodes::get_node_by_type_rec::<Button>(node) {
                    btn.upcast_mut::<BaseButton>().set_disabled(disabled);
                }
            }
        }

        /// Converts an `[r, g, b, a]` float array into a Godot `Color`.
        pub fn rgba_to_color(rgba: [f32; 4]) -> Color {
            Color::from_rgba(rgba[0], rgba[1], rgba[2], rgba[3])
        }
    }

    /// Resolves a texture by `res://` path from `GodotTextureLoader`'s preloaded tables,
    /// falling back to on-disk resource loading if uncached.
    pub fn resolve_setup_texture(
        loader: &GodotTextureLoader,
        res_path: &str,
    ) -> Option<Gd<Texture2D>> {
        if res_path == super::EMPTY_RANK_FALLBACK_ICON_PATH {
            return loader.get_empty_texture();
        }
        let stripped = res_path.strip_prefix("res://").unwrap_or(res_path);
        let without_ext = stripped.strip_suffix(".svg").unwrap_or(stripped);
        let normalized = without_ext.replace("//", "/");
        if let Some(key) = normalized.strip_prefix("skins/") {
            if let Some(tex) = loader.get_skin_texture(key) {
                return Some(tex);
            }
        } else if let Some(key) = normalized.strip_prefix("faces/") {
            if let Some(tex) = loader.get_face_texture(key) {
                return Some(tex);
            }
        } else if let Some(key) = normalized.strip_prefix("hats/") {
            if let Some(tex) = loader.get_hat_texture(key) {
                return Some(tex);
            }
        } else if let Some(key) = normalized.strip_prefix("ranks/") {
            if let Some(tex) = loader.get_rank_texture_by_name(key) {
                return Some(tex);
            }
        } else if !normalized.contains('/') {
            if let Some(tex) = loader.get_ui_texture(&normalized) {
                return Some(tex);
            }
        }
        load_texture_resource(DEFAULT_ASSETS_ROOT, res_path)
    }

    /// Reads the `user://local_ip.config` canary file via `FileAccess`.
    pub fn read_local_ip_config(path: &str) -> Option<String> {
        let mut file = FileAccess::open(&GString::from(path), ModeFlags::READ)?;
        let text = file.get_as_text().to_string();
        file.close();
        Some(text)
    }

    /// Overwrites and closes the `user://local_ip.config` canary file via `FileAccess`.
    pub fn write_local_ip_config(path: &str, contents: &str) {
        if let Some(mut file) = FileAccess::open(&GString::from(path), ModeFlags::WRITE) {
            file.store_string(&GString::from(contents));
            file.close();
        }
    }

    /// Probes the preferred outbound IPv4 address without sending packets, falling back to `127.0.0.1`.
    pub fn probe_local_ipv4() -> Result<IpAddr, String> {
        if let Ok(sock) = UdpSocket::bind(SocketAddr::new(IpAddr::V4(Ipv4Addr::UNSPECIFIED), 0)) {
            if sock
                .connect(SocketAddr::new(IpAddr::V4(Ipv4Addr::new(192, 0, 2, 1)), 80))
                .is_ok()
            {
                if let Ok(local) = sock.local_addr() {
                    if !local.ip().is_unspecified() {
                        return Ok(local.ip());
                    }
                }
            }
        }
        Ok(IpAddr::V4(Ipv4Addr::LOCALHOST))
    }

    fn find_typed<T>(root: &Gd<impl godot::obj::Inherits<Node>>, name: &str) -> Option<Gd<T>>
    where
        T: godot::obj::Inherits<Node>,
    {
        GraphwarNodes::get_node_by_name_rec::<T>(root.clone().upcast::<Node>(), name)
    }

    // Look up the target as a `Control` first, then downcast to `TextureRect` for texture assignment.
    fn find_icon(root: &Gd<impl godot::obj::Inherits<Node>>, name: &str) -> Option<Gd<TextureRect>> {
        find_typed::<Control>(root, name)?.try_cast().ok()
    }

    fn team_color_for(team: GraphwarTeam, existing_in_team: usize) -> GraphwarColor {
        let palette = match team {
            GraphwarTeam::Team1 => &TEAM1_PALETTE,
            GraphwarTeam::Team2 => &TEAM2_PALETTE,
        };
        let [r, g, b] = palette[existing_in_team % palette.len()];
        GraphwarColor::new(r, g, b)
    }

    fn skin_index_by_name(name: &str) -> i64 {
        SKINS
            .iter()
            .position(|&s| s == name)
            .map(|i| i as i64)
            .unwrap_or(0)
    }

    fn face_index_by_name(name: &str) -> i64 {
        if name == "no_face" || name.is_empty() {
            return -1;
        }
        FACES
            .iter()
            .position(|&s| s == name)
            .map(|i| i as i64)
            .unwrap_or(-1)
    }

    fn hat_index_by_name(name: &str) -> i64 {
        if name == "no_hat" || name.is_empty() {
            return -1;
        }
        HATS.iter()
            .position(|&s| s == name)
            .map(|i| i as i64)
            .unwrap_or(-1)
    }

    /// Per-frame host adapter allowing [`SetupControlCore`] to mutate live Godot scene nodes and room state.
    pub(super) struct LiveSetupAdapter<'a> {
        backend: &'a Rc<RefCell<GraphwarBackend>>,
        state: &'a mut LiveSetupState,
        nodes: &'a mut GodotSetupSceneNodes,
        setup_node: &'a Gd<GraphwarSetupControl>,
        entry_scenes: &'a [Gd<PackedScene>; 2],
        texture_loader: &'a Rc<RefCell<GodotTextureLoader>>,
        team1_rows: &'a mut HashMap<u32, Gd<Control>>,
        team2_rows: &'a mut HashMap<u32, Gd<Control>>,
    }

    struct LiveSetupState {
        local_player_mgr: GraphwarLocalPlayerManager,
        rank_mgr: GraphwarRankManager,
        players: Vec<LiveSetupPlayer>,
        modes: SetupOptions,
        room_name: String,
        locked: bool,
        active_client: bool,
        has_local_server: bool,
        connection_addr: Option<SocketAddr>,
        last_game_ip_text: String,
        last_rank_requests_sent: u64,
        last_rank_value: Option<u32>,
    }

    impl LiveSetupAdapter<'_> {
        fn row_map(&self, team: Team) -> &HashMap<u32, Gd<Control>> {
            match team {
                Team::One => self.team1_rows,
                Team::Two => self.team2_rows,
            }
        }

        fn row_map_mut(&mut self, team: Team) -> &mut HashMap<u32, Gd<Control>> {
            match team {
                Team::One => self.team1_rows,
                Team::Two => self.team2_rows,
            }
        }
    }

    impl SetupControlHost for LiveSetupAdapter<'_> {
        fn bind_setup_nodes(&mut self) -> SetupBoundNodes {
            self.nodes.bound_summary()
        }

        fn connect_signal(
            &mut self,
            source: SetupSignalSource,
            signal_name: &str,
            handler_name: &str,
        ) -> bool {
            let node = match source {
                SetupSignalSource::Child("RoomNameLineEdit") => self.nodes.room_name_line_edit
                    .as_ref().map(|n| n.clone().upcast::<Node>()),
                SetupSignalSource::SelfNode => Some(self.setup_node.clone().upcast::<Node>()),
                SetupSignalSource::ParentDescendant("ChatLineEdit") => self.nodes.chat_line_edit
                    .as_ref().map(|n| n.clone().upcast::<Node>()),
                _ => None,
            };
            let Some(mut node) = node else { return false };
            let callable = self.setup_node.callable(handler_name);
            node.is_connected(signal_name, &callable)
                || node.connect(signal_name, &callable) == godot::global::Error::OK
        }

        fn setup_backend(&self) -> &Rc<RefCell<GraphwarBackend>> {
            self.backend
        }

        fn bind_setup_button_target(&mut self, target: SetupButtonTarget, callback: super::SetupButtonCallback) {
            let btn_opt = match target {
                SetupButtonTarget::Mode(SetupModeButton::Axis) => {
                    self.nodes.axis_mode_button.as_ref()
                }
                SetupButtonTarget::Mode(SetupModeButton::Function) => {
                    self.nodes.function_mode_button.as_ref()
                }
                SetupButtonTarget::Mode(SetupModeButton::Turn) => {
                    self.nodes.turn_mode_button.as_ref()
                }
                SetupButtonTarget::Mode(SetupModeButton::Time) => {
                    self.nodes.turn_time_button.as_ref()
                }
                SetupButtonTarget::Lock => self.nodes.lock_button.as_ref(),
                SetupButtonTarget::Chat(ChatButtonSlot::Setup) => {
                    self.nodes.chat_button_setup.as_ref()
                }
                SetupButtonTarget::Chat(ChatButtonSlot::Play) => {
                    self.nodes.chat_button_play.as_ref()
                }
            };
            let Some(mut gw_btn) = btn_opt.cloned() else {
                return;
            };
            gw_btn.bind_mut().add_pressed_callback(callback);
        }

        fn bind_chat_button(&mut self, slot: ChatButtonSlot) {
            let mut node = self.setup_node.clone();
            self.bind_setup_button_target(SetupButtonTarget::Chat(slot), Box::new(move |_| {
                node.bind_mut().on_chat_button_pressed(slot);
            }));
        }

        fn subscribe_backend_event(&mut self, event_name: &'static str) {
            // Event callbacks only borrow `setup_node` to avoid re-borrowing `Backend` mid-dispatch.
            let mut node = self.setup_node.clone();
            let mut backend = self.backend.borrow_mut();
            match event_name {
                super::GAME_STATE_INFO_EVENT_NAME => {
                    backend.subscribe_to_event(event_name, move |event| {
                        node.bind_mut().on_game_state_info_event(event);
                    })
                }
                super::CHAT_MESSAGE_EVENT_NAME => {
                    backend.subscribe_to_event(event_name, move |event| {
                        node.bind_mut().on_chat_message_event(event);
                    })
                }
                _ => unreachable!("unexpected setup event {event_name}"),
            };
        }

        fn call_deferred(&mut self, method_name: &str) {
            let callable = self.setup_node.callable(method_name);
            let _ = callable.call_deferred(&[]);
        }

        fn clear_chat_line_edit(&mut self) {
            if let Some(edit) = self.nodes.chat_line_edit.as_mut() {
                edit.clear();
            }
        }

        fn has_game_client(&self) -> bool {
            self.state.active_client
        }

        fn has_local_server(&self) -> bool {
            self.state.has_local_server
        }

        fn is_visible_in_tree(&self) -> bool {
            self.setup_node.is_visible_in_tree()
        }

        fn control_size_x(&self) -> f32 {
            self.setup_node.get_size().x
        }

        fn all_players(&self) -> Vec<(u32, u32)> {
            if let Some(client) = self.backend.borrow().client.as_ref() {
                let players = client.get_module::<crate::graphwar_player_manager::GraphwarPlayerManager>();
                return players.borrow().players.iter().map(|(&id, &conn)| (id, conn)).collect();
            }
            self.state
                .players
                .iter()
                .map(|p| (p.player_id, p.connection_id))
                .collect()
        }

        fn local_player_ids(&self) -> Vec<u32> {
            self.state.local_player_mgr.player_ids.clone()
        }

        fn player_team(&self, player_id: u32) -> Option<Team> {
            self.state
                .players
                .iter()
                .find(|p| p.player_id == player_id)
                .and_then(|p| p.team)
                .map(|team| match team {
                    GraphwarTeam::Team1 => Team::One,
                    GraphwarTeam::Team2 => Team::Two,
                })
        }

        fn player_soldier_count(&self, player_id: u32) -> usize {
            self.state
                .players
                .iter()
                .find(|p| p.player_id == player_id)
                .map(|p| usize::from(p.soldiers))
                .unwrap_or(0)
        }

        fn player_name(&self, player_id: u32) -> Option<String> {
            self.state
                .players
                .iter()
                .find(|p| p.player_id == player_id)
                .and_then(|p| p.name.clone())
        }

        fn player_rank(&self, player_id: u32) -> Option<u32> {
            self.state.rank_mgr.get_rank(player_id)
        }

        fn rank_texture_path(&self, rank: u32) -> Option<String> {
            self.texture_loader.borrow().get_rank_texture(rank)
                .map(|_| format!("res://ranks/rank_{rank}.svg"))
        }

        fn player_graphics(&self, player_id: u32) -> PlayerGraphicsNames {
            self.state
                .players
                .iter()
                .find(|p| p.player_id == player_id)
                .map(|p| PlayerGraphicsNames {
                    skin: p.skin.clone(),
                    face: p.face.clone(),
                    hat: p.hat.clone(),
                })
                .unwrap_or_default()
        }

        // Return raw resource keys so `set_entry_soldier_slot` queries `GodotTextureLoader` tables directly.
        fn skin_texture_path(&self, name: &str) -> Option<String> {
            Some(name.to_owned())
        }

        fn face_texture_path(&self, name: &str) -> Option<String> {
            Some(name.to_owned())
        }

        fn hat_texture_path(&self, name: &str) -> Option<String> {
            Some(name.to_owned())
        }

        fn player_color_rgb(&self, player_id: u32) -> Option<[u8; 3]> {
            self.state
                .players
                .iter()
                .find(|p| p.player_id == player_id)
                .and_then(|p| p.color)
                .map(|c| [c.r, c.g, c.b])
        }

        fn current_modes(&self) -> SetupOptions {
            self.state.modes
        }

        fn game_name(&self) -> String {
            // Read directly from the active client's `GraphwarGameStateManager` when connected.
            if let Some(client) = self.backend.borrow().client.as_ref() {
                let state = client.get_module::<crate::graphwar_game_state_manager::GraphwarGameStateManager>();
                return state.borrow().game_name.clone();
            }
            self.state.room_name.clone()
        }

        fn is_game_locked(&self) -> bool {
            self.state.locked
        }

        fn connection_socket_addr(&self) -> Option<SocketAddr> {
            self.state.connection_addr
        }

        fn instantiate_entry(&mut self, team: Team, scene_path: &str, player_id: u32) {
            let index = match team {
                Team::One => 0,
                Team::Two => 1,
            };
            debug_assert_eq!(scene_path, [super::TEAM1_ENTRY_SCENE_PATH, super::TEAM2_ENTRY_SCENE_PATH][index]);
            let row = self.entry_scenes[index].instantiate_as::<Control>();
            let container = match team {
                Team::One => self.nodes.team1_container.as_mut(),
                Team::Two => self.nodes.team2_container.as_mut(),
            };
            if let Some(container) = container {
                container.add_child(&row);
            }
            self.row_map_mut(team).insert(player_id, row);
        }

        fn retain_entries(&mut self, team: Team, mut keep: impl FnMut(u32) -> bool) {
            self.row_map_mut(team).retain(|&id, row| {
                let kept = keep(id);
                if !kept {
                    row.queue_free();
                }
                kept
            });
        }

        fn has_entry(&self, team: Team, player_id: u32) -> bool {
            self.row_map(team).contains_key(&player_id)
        }

        fn entry_soldier_slot_count(&self, team: Team, player_id: u32) -> usize {
            self.row_map(team)
                .get(&player_id)
                .and_then(|row| find_typed::<Node>(row, "SoldierIconContainer"))
                .map(|container| container.get_child_count().max(0) as usize)
                .unwrap_or(0)
        }

        fn bind_entry_button(
            &mut self,
            team: Team,
            player_id: u32,
            kind: EntryButtonKind,
            callback: super::SetupButtonCallback,
        ) {
            let Some(row) = self.row_map(team).get(&player_id) else {
                return;
            };
            let mut button = GraphwarNodes::get_child_node_by_name::<GraphwarButton>(
                row.clone().upcast::<Node>(),
                kind.node_name(),
            )
            .unwrap_or_else(|| panic!("missing setup row button {}", kind.node_name()));
            button.bind_mut().add_pressed_callback(callback);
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
            let Some(row) = self.row_map(team).get(&player_id).cloned() else {
                return;
            };
            let Some(container) = find_typed::<Node>(&row, "SoldierIconContainer") else {
                return;
            };
            let Some(slot_node) = container.get_child(slot_index as i32) else {
                return;
            };
            let loader = self.texture_loader.borrow();
            // Update visibility first, then assign any resolved cosmetic textures while preserving unmapped layers.
            for (icon, texture) in [
                ("SkinIcon", skin_tex.and_then(|name| loader.get_skin_texture(name))),
                ("FaceIcon", face_tex.and_then(|name| loader.get_face_texture(name))),
                ("HatIcon", hat_tex.and_then(|name| loader.get_hat_texture(name))),
            ] {
                if let Some(mut rect) = find_icon(&slot_node, icon) {
                    rect.upcast_mut::<CanvasItem>().set_visible(visible);
                    if let Some(tex) = texture {
                        rect.set_texture(&tex);
                    }
                }
            }
            if let Some(mut empty_rect) = find_icon(&slot_node, "EmptyIcon") {
                empty_rect.upcast_mut::<CanvasItem>().set_visible(!visible);
            }
        }

        fn set_entry_player_name(&mut self, team: Team, player_id: u32, name: &str) {
            if let Some(row) = self.row_map(team).get(&player_id).cloned() {
                if let Some(mut label) = find_typed::<Label>(&row, "PlayerNameLabel") {
                    label.set_text(&GString::from(name));
                }
            }
        }

        fn set_entry_rank_texture(&mut self, team: Team, player_id: u32, texture_path: &str) {
            if let Some(row) = self.row_map(team).get(&player_id).cloned() {
                if let Some(mut rank_rect) = find_icon(&row, "RankIcon") {
                    let loader = self.texture_loader.borrow();
                    if let Some(tex) = resolve_setup_texture(&loader, texture_path) {
                        rank_rect.set_texture(&tex);
                    }
                    rank_rect.set_meta(
                        "rank_texture_path",
                        &GString::from(texture_path).to_variant(),
                    );
                }
            }
        }

        fn set_player_list_buttons_disabled(&mut self, disabled: bool) {
            self.nodes.set_player_list_buttons_disabled(disabled);
        }

        fn set_mode_button_icon(&mut self, button: SetupModeButton, icon_path: &str) {
            let loader = self.texture_loader.borrow();
            self.nodes.set_mode_button_icon(button, icon_path, &loader);
        }

        fn set_room_name_editable(&mut self, editable: bool) {
            if let Some(edit) = self.nodes.room_name_line_edit.as_mut() {
                edit.set_editable(editable);
            }
        }

        fn set_room_name_text(&mut self, text: &str) {
            if let Some(edit) = self.nodes.room_name_line_edit.as_mut() {
                edit.set_text(&GString::from(text));
            }
        }

        fn set_lock_button_icon(&mut self, icon_path: &str) {
            let loader = self.texture_loader.borrow();
            self.nodes.set_lock_button_icon(icon_path, &loader);
        }

        fn set_chat_button_icon(&mut self, slot: ChatButtonSlot, icon_path: &str) {
            let loader = self.texture_loader.borrow();
            self.nodes.set_chat_button_icon(slot, icon_path, &loader);
        }

        fn set_play_chat_button_disabled(&mut self, disabled: bool) {
            if let Some(btn) = self.nodes.chat_button_play.as_mut() {
                btn.upcast_mut::<BaseButton>().set_disabled(disabled);
            }
        }

        fn is_chat_pop_up_visible(&self) -> bool {
            self.nodes
                .chat_pop_up
                .as_ref()
                .map(|p| p.is_visible())
                .unwrap_or(false)
        }

        fn set_chat_pop_up_visible(&mut self, visible: bool) {
            if let Some(popup) = self.nodes.chat_pop_up.as_mut() {
                popup.set_visible(visible);
            }
        }

        fn chat_box_clear(&mut self) {
            if let Some(chat_box) = self.nodes.chat_box.as_mut() {
                chat_box.clear();
            }
        }

        fn chat_box_push_font_size(&mut self, size: i32) {
            if let Some(chat_box) = self.nodes.chat_box.as_mut() {
                chat_box.push_font_size(size);
            }
        }

        fn chat_box_push_outline_size(&mut self, size: i32) {
            if let Some(chat_box) = self.nodes.chat_box.as_mut() {
                chat_box.push_outline_size(size);
            }
        }

        fn chat_box_push_outline_color(&mut self, rgba: [f32; 4]) {
            if let Some(chat_box) = self.nodes.chat_box.as_mut() {
                chat_box.push_outline_color(GodotSetupSceneNodes::rgba_to_color(rgba));
            }
        }

        fn chat_box_push_color(&mut self, rgba: [f32; 4]) {
            if let Some(chat_box) = self.nodes.chat_box.as_mut() {
                chat_box.push_color(GodotSetupSceneNodes::rgba_to_color(rgba));
            }
        }

        fn chat_box_append_text(&mut self, text: &str) {
            if let Some(chat_box) = self.nodes.chat_box.as_mut() {
                chat_box.append_text(&GString::from(text));
            }
        }

        fn chat_box_pop(&mut self) {
            if let Some(chat_box) = self.nodes.chat_box.as_mut() {
                chat_box.pop();
            }
        }

        fn has_game_ip_label(&self) -> bool {
            self.nodes.game_ip_label.is_some()
        }

        fn set_game_ip_label_text(&mut self, text: &str) {
            self.state.last_game_ip_text = text.to_owned();
            if let Some(label) = self.nodes.game_ip_label.as_mut() {
                label.set_text(&GString::from(text));
            }
        }

        fn read_local_ip_config(&self, path: &str) -> Option<String> {
            read_local_ip_config(path)
        }

        fn write_local_ip_config(&mut self, path: &str, contents: &str) {
            write_local_ip_config(path, contents);
        }

        fn probe_local_ip(&self) -> Result<IpAddr, String> {
            probe_local_ipv4()
        }
    }

    /// Live scene controller mounted on `game_setup.tscn`, `chat_pop_up.tscn`, and `play_screen.tscn`.
    pub struct LiveSetupControl {
        backend: Rc<RefCell<GraphwarBackend>>,
        nodes: GodotSetupSceneNodes,
        setup_node: Gd<GraphwarSetupControl>,
        texture_loader: Rc<RefCell<GodotTextureLoader>>,
        player_config: Rc<RefCell<GraphwarPlayerConfig>>,
        team1_rows: HashMap<u32, Gd<Control>>,
        team2_rows: HashMap<u32, Gd<Control>>,
        state: LiveSetupState,
    }

    impl LiveSetupControl {
        /// Initializes `LiveSetupControl` during `GraphwarSetupControl::ready` without re-borrowing `setup_node`.
        pub(crate) fn from_scene(
            setup_node: Gd<GraphwarSetupControl>,
            backend: Rc<RefCell<GraphwarBackend>>,
            texture_loader: Rc<RefCell<GodotTextureLoader>>,
            player_config: Rc<RefCell<GraphwarPlayerConfig>>,
        ) -> Rc<RefCell<Self>> {
            let nodes = GodotSetupSceneNodes::bind_from_scene(&setup_node.clone().upcast::<Control>());
            let cfg_profile = {
                let cfg = player_config.borrow();
                LocalPlayerProfile {
                    name: cfg.name.clone(),
                    skin: cfg.skin.clone(),
                    face: cfg.face.clone(),
                    hat: cfg.hat.clone(),
                }
            };

            Rc::new(RefCell::new(Self {
                backend,
                nodes,
                setup_node,
                texture_loader,
                player_config,
                team1_rows: HashMap::new(),
                team2_rows: HashMap::new(),
                state: LiveSetupState {
                    local_player_mgr: GraphwarLocalPlayerManager::standalone(cfg_profile),
                    rank_mgr: GraphwarRankManager::default(),
                    players: Vec::new(),
                    modes: ROOM_DEFAULT_OPTIONS,
                    room_name: "Graphwar Game".to_owned(),
                    locked: false,
                    active_client: false,
                    has_local_server: false,
                    connection_addr: None,
                    last_game_ip_text: String::new(),
                    last_rank_requests_sent: 0,
                    last_rank_value: None,
                },
            }))
        }

        /// Builds a [`LiveSetupAdapter`] when the caller already holds a mutable bind on `setup_node`.
        pub(super) fn adapter<'a>(
            &'a mut self,
            entry_scenes: &'a [Gd<PackedScene>; 2],
        ) -> LiveSetupAdapter<'a> {
            LiveSetupAdapter {
                entry_scenes,
                backend: &self.backend,
                state: &mut self.state,
                nodes: &mut self.nodes,
                setup_node: &self.setup_node,
                texture_loader: &self.texture_loader,
                team1_rows: &mut self.team1_rows,
                team2_rows: &mut self.team2_rows,
            }
        }

        fn with_adapter<R>(
            &mut self,
            f: impl FnOnce(&mut SetupControlCore, &mut LiveSetupAdapter<'_>) -> R,
        ) -> R {
            let mut node = self.setup_node.clone();
            let mut control = node.bind_mut();
            let (core, scenes) = control.core_and_scenes();
            f(core, &mut self.adapter(scenes))
        }

        /// Initializes a standalone offline local room probe and applies local campaign rank requests.
        pub fn create_local_room(&mut self, server_port: u16) {
            self.free_all_entry_rows();
            let profile = {
                let cfg = self.player_config.borrow();
                LocalPlayerProfile {
                    name: cfg.name.clone(),
                    skin: cfg.skin.clone(),
                    face: cfg.face.clone(),
                    hat: cfg.hat.clone(),
                }
            };
            let mut local_mgr = GraphwarLocalPlayerManager::standalone(profile.clone());
            local_mgr.handle_connected_to_server(&GraphwarEvent::ConnectedToServer(
                ge::ConnectedToServerEvent { connection_id: 1 },
            ));
            let mut rank_mgr = GraphwarRankManager::default();
            let pid = 1u32;
            local_mgr.standalone_player_info(
                &GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent { player_id: pid, connection_id: 1 }),
                LiveCampaignControl::get_current_level_from_disk,
            );
            let mut rank_reqs: u64 = 0;
            for req in local_mgr.take_requests() {
                if let GraphwarEvent::RankRequest(ge::RankRequestEvent { entity_id, rank }) = req {
                    rank_reqs += 1;
                    rank_mgr.set_rank(entity_id, rank);
                }
            }
            let applied_rank = rank_mgr.get_rank(pid);

            self.state.local_player_mgr = local_mgr;
            self.state.rank_mgr = rank_mgr;
            self.state.players = vec![LiveSetupPlayer {
                player_id: pid,
                connection_id: 1,
                name: Some(profile.name),
                team: Some(GraphwarTeam::Team1),
                soldiers: INITIAL_PLAYER_SOLDIERS as u8,
                is_bot: false,
                bot_tier: -1,
                skin: Some(profile.skin),
                face: Some(profile.face),
                hat: Some(profile.hat),
                color: Some(team_color_for(GraphwarTeam::Team1, 0)),
                rank: applied_rank,
            }];
            self.state.modes = ROOM_DEFAULT_OPTIONS;
            self.state.room_name = "Graphwar Game".to_owned();
            self.state.locked = false;
            self.state.active_client = true;
            self.state.has_local_server = true;
            self.state.connection_addr = Some(SocketAddr::new(
                IpAddr::V6(Ipv6Addr::LOCALHOST),
                server_port,
            ));
            self.state.last_rank_requests_sent = rank_reqs;
            self.state.last_rank_value = applied_rank;

            self.with_adapter(|core, _| {
                core.prev_is_leader_local = None;
                core.on_game_state_info_event(Event::GameStateInfo, super::GAME_STATE_SETUP_BYTE);
            });
            self.force_title_update();
        }

        /// Ends the active session while retaining hidden player row nodes until `process` prunes them on re-entry.
        pub fn stop_session(&mut self) {
            self.state.players.clear();
            self.state.active_client = false;
            self.state.has_local_server = false;
            self.state.connection_addr = None;
        }

        /// Synchronizes player snapshots, room modes, lock state, room name, ranks, and peer address from `LiveGameClient`.
        pub fn sync_from_live_client(
            &mut self,
            client: &crate::graphwar_game_client::live_runtime::LiveGameClient,
            has_local_server: bool,
            server_port: u16,
        ) {
            let was_active = self.state.active_client;

            self.state.active_client = true;
            self.state.has_local_server = has_local_server;
            self.state.connection_addr = client.remote_addr.or_else(|| {
                if has_local_server && server_port > 0 {
                    Some(SocketAddr::new(IpAddr::V6(Ipv6Addr::LOCALHOST), server_port))
                } else {
                    None
                }
            });
            self.state.local_player_mgr.connection_id = client.local_player_mgr.borrow().connection_id;
            self.state.local_player_mgr.player_ids = client.local_player_ids().to_vec();

            self.state.rank_mgr.ranks.clear();
            let rank_map = client.rank_map();
            for (&pid, &rank) in &rank_map {
                self.state.rank_mgr.ranks.insert(pid, rank);
            }
            let local_first_rank = self
                .state
                .local_player_mgr
                .player_ids
                .first()
                .and_then(|pid| rank_map.get(pid).copied());
            self.state.last_rank_value = local_first_rank;
            self.state.last_rank_requests_sent =
                if self.state.local_player_mgr.player_ids.is_empty() {
                    0
                } else {
                    1
                };

            self.state.modes = SetupOptions {
                axis: client.axis_mode(),
                function: client.function_mode(),
                turns: client.turn_mode(),
                time: client.time_mode(),
            };
            // `RoomNameLineEdit` refreshes on deferred `visibility_changed` for the leader, and every frame for guests.
            self.state.room_name = client.room_name();
            self.state.locked = client.is_locked();

            // Missing per-player fields remain `None` until their corresponding `*Info` events arrive.
            self.state.players = client.players_snapshot();
            if !was_active {
                self.setup_node.bind_mut().core_mut().prev_is_leader_local = None;
            }
        }

        fn free_all_entry_rows(&mut self) {
            for (_, mut row) in self.team1_rows.drain() {
                row.queue_free();
            }
            for (_, mut row) in self.team2_rows.drain() {
                row.queue_free();
            }
            let mut node = self.setup_node.bind_mut();
            let core = node.core_mut();
            core.prev_is_leader_local = None;
        }

        /// Triggers [`SetupControlCore::force_title_update`] on the live scene adapter.
        pub fn force_title_update(&mut self) {
            self.with_adapter(|core, adapter| {
                core.force_title_update(adapter);
            });
        }

        /// Injects a chat message directly in local probes.
        pub fn push_chat_message(&mut self, sender_connection_id: u32, message: String) {
            self.with_adapter(|core, adapter| {
                core.on_chat_message_event(adapter, Event::ChatMessage, sender_connection_id, message);
            });
        }

        /// Toggles the chat popup and chat button icon state.
        pub fn toggle_chat(&mut self, slot: ChatButtonSlot) {
            self.with_adapter(|core, adapter| {
                core.on_chat_button_pressed(adapter, slot);
            });
        }

        /// Requests a room lock toggle when the local client is the room leader.
        pub fn toggle_lock(&mut self) {
            if self.is_leader_local() {
                self.backend.borrow_mut().request_lock_change();
            }
        }

        /// Clears chat UI state, resets chat button icons, hides `ChatPopUp`, and ends the active session.
        pub fn clear_state(&mut self) {
            self.with_adapter(|core, adapter| {
                core.clear_state(adapter);
            });
            self.stop_session();
        }

        /// Updates `ChatButtonPlay` disabled state via [`SetupControlCore::enable_play_chat_button`].
        pub fn enable_play_chat_button(&mut self, enabled: bool) {
            self.with_adapter(|core, adapter| {
                core.enable_play_chat_button(adapter, enabled);
            });
        }

        /// Returns `true` if the local client is currently the room leader.
        pub fn is_leader_local(&self) -> bool {
            if let Some(client) = self.backend.borrow().client.as_ref() {
                return GraphwarSetupControl::is_leader_local(client);
            }
            if !self.state.active_client {
                return false;
            }
            let pairs: Vec<(u32, u32)> = self
                .state
                .players
                .iter()
                .map(|p| (p.player_id, p.connection_id))
                .collect();
            super::is_leader_local_from_players(&pairs, &self.state.local_player_mgr.player_ids)
        }

        /// Exports a Godot `VarDictionary` snapshot of the setup room state for diagnostic probes.
        pub fn snapshot_dict(&self) -> VarDictionary {
            let node = self.setup_node.bind();
            let core = node.core();
            let mut d = VarDictionary::new();
            d.set("active_client", self.state.active_client);
            d.set("has_local_server", self.state.has_local_server);
            d.set("is_leader_local", self.is_leader_local());
            d.set("room_name", &GString::from(self.state.room_name.as_str()));
            d.set("locked", self.state.locked);
            d.set("axis_mode", i64::from(self.state.modes.axis.as_u8()));
            d.set("function_mode", i64::from(self.state.modes.function.as_u8()));
            d.set("turn_mode", i64::from(self.state.modes.turns.as_u8()));
            d.set("time_mode", i64::from(self.state.modes.time.as_u8()));
            d.set("chat_icon_state", i64::from(core.chat_icon_state as u8));
            d.set(
                "chat_open",
                core.chat_icon_state == ChatIconState::Open,
            );
            d.set("chat_message_count", core.chat_messages.len() as i64);
            d.set("team1_row_count", self.team1_rows.len() as i64);
            d.set("team2_row_count", self.team2_rows.len() as i64);
            d.set(
                "game_ip_text",
                &GString::from(self.state.last_game_ip_text.as_str()),
            );
            d.set("rank_requests_sent", self.state.last_rank_requests_sent as i64);
            d.set(
                "local_rank",
                self.state.last_rank_value.map(i64::from).unwrap_or(-1),
            );

            let mut players = VarArray::new();
            for p in &self.state.players {
                let mut pd = VarDictionary::new();
                pd.set("player_id", i64::from(p.player_id));
                pd.set("has_name", p.name.is_some());
                pd.set("name", &GString::from(p.name.as_deref().unwrap_or_default()));
                pd.set("team", p.team.map_or(-1, |t| i64::from(t.as_byte())));
                pd.set("is_bot", p.is_bot);
                pd.set("bot_tier", i64::from(p.bot_tier));
                pd.set("soldiers", i64::from(p.soldiers));
                pd.set(
                    "skin",
                    if p.is_bot {
                        -1i64
                    } else {
                        p.skin.as_deref().map_or(-1, skin_index_by_name)
                    },
                );
                pd.set("face", p.face.as_deref().map_or(-1, face_index_by_name));
                pd.set("hat", p.hat.as_deref().map_or(-1, hat_index_by_name));
                pd.set("skin_name", &GString::from(p.skin.as_deref().unwrap_or_default()));
                pd.set("face_name", &GString::from(p.face.as_deref().unwrap_or_default()));
                pd.set("hat_name", &GString::from(p.hat.as_deref().unwrap_or_default()));
                pd.set(
                    "rank",
                    self.state
                        .rank_mgr
                        .get_rank(p.player_id)
                        .map(i64::from)
                        .unwrap_or(-1),
                );
                players.push(&pd);
            }
            d.set("players", &players);
            d
        }
    }
}

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_setup_control::*;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_setup_control__f3_landing_tests.rs"]
mod f3_landing_tests;

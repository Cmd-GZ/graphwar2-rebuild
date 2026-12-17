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
#[macro_use]
mod node_class {
use std::cell::RefCell;
use std::collections::HashMap;
use std::net::{IpAddr, Ipv6Addr, SocketAddr, TcpStream};
use std::rc::Rc;

use godot::builtin::{Color, GString, VarArray, VarDictionary};
use godot::classes::{
    BaseButton, Button, CanvasItem, Control, HBoxContainer, Label, LineEdit, Node, PackedScene,
    RichTextLabel, TextureRect, VBoxContainer,
};
use godot::prelude::*;

use crate::graphwar_backend::GraphwarBackend;
use crate::graphwar_button::GraphwarButton;
use crate::graphwar_campaign_control::LiveCampaignControl;
use crate::graphwar_client_connection_handler::GraphwarClientConnectionHandler;
use crate::graphwar_color_manager::{GraphwarColor, GraphwarColorManager};
use crate::graphwar_computer_player_manager::GraphwarComputerPlayerManager;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_game_client::GraphwarGameClient;
use crate::graphwar_game_state_manager::GraphwarGameStateManager;
use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use crate::graphwar_name_manager::GraphwarNameManager;
use crate::graphwar_nodes::GraphwarNodes;
use crate::graphwar_player_config::GraphwarPlayerConfig;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_rank_manager::GraphwarRankManager;
use crate::graphwar_remote_event_handler::INITIAL_PLAYER_SOLDIERS;
use crate::graphwar_root_node::GraphwarRootNode;
use crate::graphwar_setup_control::{self as setup, godot_host, Team};
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use crate::graphwar_texture_loader::GodotTextureLoader;
use crate::graphwar_turn_manager::{GraphwarTurnManager, TurnMode};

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
///
/// Field declaration order matches the binary drop order and exact 512-byte release layout.
#[derive(GodotClass)]
#[class(base = Control)]
pub struct GraphwarSetupControl {
    pub(super) base: Base<Control>,
    pub(super) team1_entry_scene: Gd<PackedScene>,
    pub(super) team2_entry_scene: Gd<PackedScene>,
    pub(super) team1_entries: HashMap<u32, Gd<Control>>,
    pub(super) team2_entries: HashMap<u32, Gd<Control>>,
    pub(super) room_name_line_edit: Option<Gd<LineEdit>>,
    pub(super) axis_mode_button: Option<Gd<GraphwarButton>>,
    pub(super) function_mode_button: Option<Gd<GraphwarButton>>,
    pub(super) turn_mode_button: Option<Gd<GraphwarButton>>,
    pub(super) turn_time_button: Option<Gd<GraphwarButton>>,
    pub(super) lock_button: Option<Gd<GraphwarButton>>,
    pub(super) chat_button_setup: Option<Gd<GraphwarButton>>,
    pub(super) chat_button_play: Option<Gd<GraphwarButton>>,
    pub(super) chat_pop_up: Option<Gd<Control>>,
    pub(super) chat_box: Option<Gd<RichTextLabel>>,
    pub(super) chat_line_edit: Option<Gd<LineEdit>>,
    pub(super) chat_messages: Vec<setup::ChatMessageEntry>,
    pub(super) prev_axis_mode: AxisMode,
    pub(super) prev_function_mode: FunctionMode,
    pub(super) prev_turn_mode: TurnMode,
    pub(super) prev_time_mode: TimeMode,
    pub(super) prev_locked: bool,
    pub(super) chat_dirty: bool,
    pub(super) ip_dirty: bool,
    pub(super) prev_is_leader_local: Option<bool>,
    pub(super) chat_icon_state: setup::ChatIconState,
}

/// Wrapper for a single chat message payload emitted to GDScript.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ChatMessage(pub String);

fn find_typed<T>(root: &Gd<impl godot::obj::Inherits<Node>>, name: &str) -> Option<Gd<T>>
where
    T: godot::obj::Inherits<Node>,
{
    GraphwarNodes::get_node_by_name_rec::<T>(root.clone().upcast::<Node>(), name)
}

fn find_icon(root: &Gd<impl godot::obj::Inherits<Node>>, name: &str) -> Option<Gd<TextureRect>> {
    find_typed::<Control>(root, name)?.try_cast().ok()
}

impl GraphwarSetupControl {
    /// Returns `true` when at least one of the 11 scene control handles has been bound.
    pub(super) fn has_bound_live_nodes(&self) -> bool {
        self.room_name_line_edit.is_some()
            || self.axis_mode_button.is_some()
            || self.function_mode_button.is_some()
            || self.turn_mode_button.is_some()
            || self.turn_time_button.is_some()
            || self.lock_button.is_some()
            || self.chat_button_setup.is_some()
            || self.chat_button_play.is_some()
            || self.chat_pop_up.is_some()
            || self.chat_box.is_some()
            || self.chat_line_edit.is_some()
    }

    /// Borrows the ancestor `GraphwarRootNode` transiently to clone its backend and texture loader.
    pub(super) fn live_root_handles(
        &self,
    ) -> Option<(Rc<RefCell<GraphwarBackend>>, Rc<RefCell<GodotTextureLoader>>)> {
        let myself = self.to_gd();
        if myself.get_name() != StringName::from("GraphwarSetupControl") {
            return None;
        }
        let node = myself.upcast::<Node>();
        let root = GraphwarNodes::get_node_by_name::<GraphwarRootNode>(
            node.clone(),
            "GraphwarRootNode",
        )?;
        if !root.is_ancestor_of(&node) {
            return None;
        }
        let guard = root.bind();
        let handles = (guard.get_graphwar_backend(), guard.get_texture_loader());
        drop(guard);
        Some(handles)
    }

    /// Borrows the ancestor `GraphwarRootNode` transiently to clone its player config.
    #[cfg(not(feature = "player-build"))]
    pub(super) fn live_root_player_config(&self) -> Option<Rc<RefCell<GraphwarPlayerConfig>>> {
        let myself = self.to_gd();
        let node = myself.upcast::<Node>();
        let root = GraphwarNodes::get_node_by_name::<GraphwarRootNode>(
            node.clone(),
            "GraphwarRootNode",
        )?;
        if !root.is_ancestor_of(&node) {
            return None;
        }
        let guard = root.bind();
        let cfg = guard.get_player_config();
        drop(guard);
        Some(cfg)
    }

    /// Binds all 11 scene controls directly onto `self`, connects 3 Godot signals, wires 7 buttons,
    /// and subscribes to `game_state_info_event` and `chat_message_event`.
    pub(super) fn bind_live_scene_and_wire(
        &mut self,
        myself: &Gd<GraphwarSetupControl>,
        backend: Rc<RefCell<GraphwarBackend>>,
        texture_loader: Rc<RefCell<GodotTextureLoader>>,
    ) -> [bool; 3] {
        let node = myself.clone().upcast::<Node>();
        self.room_name_line_edit = GraphwarNodes::get_node_by_name(node.clone(), "RoomNameLineEdit");
        self.axis_mode_button = GraphwarNodes::get_node_by_name(node.clone(), "AxisModeButton");
        self.function_mode_button = GraphwarNodes::get_node_by_name(node.clone(), "FunctionModeButton");
        self.turn_mode_button = GraphwarNodes::get_node_by_name(node.clone(), "TurnModeButton");
        self.turn_time_button = GraphwarNodes::get_node_by_name(node.clone(), "TurnTimeButton");
        self.lock_button = GraphwarNodes::get_node_by_name(node.clone(), "LockButton");
        self.chat_button_setup = GraphwarNodes::get_node_by_name(node.clone(), "ChatButtonSetup");
        self.chat_button_play = GraphwarNodes::get_node_by_name(node.clone(), "ChatButtonPlay");
        self.chat_pop_up = GraphwarNodes::get_node_by_name(node.clone(), "ChatPopUp");
        self.chat_box = GraphwarNodes::get_node_by_name(node.clone(), "ChatBox");
        self.chat_line_edit = GraphwarNodes::get_node_by_name(node, "ChatLineEdit");

        let mut connected = [false; 3];
        if let Some(edit) = self.room_name_line_edit.as_mut() {
            let (_, sig, handler) = setup::READY_SIGNAL_WIRINGS[0];
            let callable = myself.callable(handler);
            connected[0] = edit.is_connected(sig, &callable)
                || edit.connect(sig, &callable) == godot::global::Error::OK;
        }
        {
            let (_, sig, handler) = setup::READY_SIGNAL_WIRINGS[1];
            let callable = myself.callable(handler);
            let mut self_node = myself.clone().upcast::<Node>();
            connected[1] = self_node.is_connected(sig, &callable)
                || self_node.connect(sig, &callable) == godot::global::Error::OK;
        }

        if let Some(mut btn) = self.axis_mode_button.clone() {
            let b = backend.clone();
            btn.bind_mut().add_pressed_callback(Box::new(move |_| {
                b.borrow_mut().request_axis_mode_change();
            }));
        }
        if let Some(mut btn) = self.function_mode_button.clone() {
            let b = backend.clone();
            btn.bind_mut().add_pressed_callback(Box::new(move |_| {
                b.borrow_mut().request_function_mode_change();
            }));
        }
        if let Some(mut btn) = self.turn_mode_button.clone() {
            let b = backend.clone();
            btn.bind_mut().add_pressed_callback(Box::new(move |_| {
                b.borrow_mut().request_turn_mode_change();
            }));
        }
        if let Some(mut btn) = self.turn_time_button.clone() {
            let b = backend.clone();
            btn.bind_mut().add_pressed_callback(Box::new(move |_| {
                b.borrow_mut().request_time_mode_change();
            }));
        }
        if let Some(mut btn) = self.lock_button.clone() {
            let b = backend.clone();
            btn.bind_mut().add_pressed_callback(Box::new(move |_| {
                b.borrow_mut().request_lock_change();
            }));
        }
        if let Some(mut btn) = self.chat_button_setup.clone() {
            let mut ctrl = myself.clone();
            let loader = texture_loader.clone();
            btn.bind_mut().add_pressed_callback(Box::new(move |_| {
                if ctrl.is_instance_valid() {
                    ctrl.bind_mut()
                        .on_chat_button_pressed_with_loader(setup::ChatButtonSlot::Setup, &loader.borrow());
                }
            }));
        }
        if let Some(mut btn) = self.chat_button_play.clone() {
            let mut ctrl = myself.clone();
            let loader = texture_loader.clone();
            btn.bind_mut().add_pressed_callback(Box::new(move |_| {
                if ctrl.is_instance_valid() {
                    ctrl.bind_mut()
                        .on_chat_button_pressed_with_loader(setup::ChatButtonSlot::Play, &loader.borrow());
                }
            }));
        }

        if let Some(edit) = self.chat_line_edit.as_mut() {
            let (_, sig, handler) = setup::READY_SIGNAL_WIRINGS[2];
            let callable = myself.callable(handler);
            connected[2] = edit.is_connected(sig, &callable)
                || edit.connect(sig, &callable) == godot::global::Error::OK;
        }

        {
            let mut b = backend.borrow_mut();
            let mut ctrl_state = myself.clone();
            b.subscribe_to_event(setup::GAME_STATE_INFO_EVENT_NAME, move |event| {
                if ctrl_state.is_instance_valid() {
                    ctrl_state.bind_mut().on_game_state_info_event(event);
                }
            });
            let mut ctrl_chat = myself.clone();
            let loader = texture_loader;
            b.subscribe_to_event(setup::CHAT_MESSAGE_EVENT_NAME, move |event| {
                if ctrl_chat.is_instance_valid() {
                    ctrl_chat
                        .bind_mut()
                        .on_chat_message_event_with_loader(event, &loader.borrow());
                }
            });
        }
        connected
    }

    /// Updates `PlayerNameLabel` on `row` only when `GraphwarNameManager` has a name for `player_id`.
    pub fn update_name(client: &GraphwarGameClient, player_id: u32, row: &Gd<Control>) {
        let name = client
            .get_module::<GraphwarNameManager>()
            .borrow()
            .get_name(player_id);
        if let Some(name) = name {
            if let Some(mut label) = find_typed::<Label>(row, "PlayerNameLabel") {
                label.set_text(&GString::from(name.as_str()));
            }
        }
    }

    /// Updates `RankIcon` on `row`, falling back to the empty icon when `player_id` has no rank.
    pub fn update_rank(
        client: &GraphwarGameClient,
        loader: &GodotTextureLoader,
        player_id: u32,
        row: &Gd<Control>,
    ) {
        let ranks = client.get_module::<GraphwarRankManager>();
        let rank = ranks.borrow().get_rank(player_id);
        let texture_path = setup::resolve_rank_icon(rank, |r| {
            loader
                .get_rank_texture(r)
                .map(|_| format!("res://ranks/rank_{r}.svg"))
        });
        if let Some(mut rank_rect) = find_icon(row, "RankIcon") {
            if let Some(tex) = godot_host::resolve_setup_texture(loader, &texture_path) {
                rank_rect.set_texture(&tex);
            }
            rank_rect.set_meta(
                "rank_texture_path",
                &GString::from(texture_path.as_str()).to_variant(),
            );
        }
    }

    /// Refreshes soldier icon slot visibility and cosmetic layer textures on `row`.
    pub fn update_soldiers(
        client: &GraphwarGameClient,
        loader: &GodotTextureLoader,
        player_id: u32,
        row: &Gd<Control>,
    ) {
        let teams = client.get_module::<GraphwarTeamManager>();
        let actual_team = teams.borrow().get_team(player_id).map(|t| match t {
            GraphwarTeam::Team1 => Team::One,
            GraphwarTeam::Team2 => Team::Two,
        });
        let soldiers = client.get_module::<SoldierTable>();
        let soldier_count = soldiers.borrow().get_soldiers_from_owner(player_id).len();
        let Some(container) = find_typed::<Node>(row, "SoldierIconContainer") else {
            return;
        };
        let slot_count = container.get_child_count().max(0) as usize;
        let visibility = setup::soldier_slot_visibility(actual_team, soldier_count, slot_count);

        let graphics = client.get_module::<GraphwarGraphicsManager>();
        let gfx = graphics.borrow();
        let skin_tex = gfx
            .get_skin_graphics(player_id)
            .and_then(|name| loader.get_skin_texture(name));
        let face_tex = gfx
            .get_face_graphics(player_id)
            .and_then(|name| loader.get_face_texture(name));
        let hat_tex = gfx
            .get_hat_graphics(player_id)
            .and_then(|name| loader.get_hat_texture(name));

        for (slot_index, visible) in visibility.into_iter().enumerate() {
            let Some(slot_node) = container.get_child(slot_index as i32) else {
                continue;
            };
            for (icon, texture) in [
                ("SkinIcon", skin_tex.as_ref()),
                ("FaceIcon", face_tex.as_ref()),
                ("HatIcon", hat_tex.as_ref()),
            ] {
                if let Some(mut rect) = find_icon(&slot_node, icon) {
                    rect.upcast_mut::<CanvasItem>().set_visible(visible);
                    if let Some(tex) = texture {
                        rect.set_texture(tex);
                    }
                }
            }
            if let Some(mut empty_rect) = find_icon(&slot_node, "EmptyIcon") {
                empty_rect.upcast_mut::<CanvasItem>().set_visible(!visible);
            }
        }
    }

    /// Wires the four action buttons on a newly instantiated player row and invalidates leader gating.
    pub fn connect_entry_buttons(
        &mut self,
        backend: &Rc<RefCell<GraphwarBackend>>,
        player_id: u32,
        row: &Gd<Control>,
    ) {
        let row_node = row.clone().upcast::<Node>();
        for kind in setup::EntryButtonKind::ALL {
            let mut button = GraphwarNodes::get_child_node_by_name::<GraphwarButton>(
                row_node.clone(),
                kind.node_name(),
            )
            .unwrap_or_else(|| panic!("missing setup row button {}", kind.node_name()));
            let b = backend.clone();
            let cb: setup::SetupButtonCallback = match kind {
                setup::EntryButtonKind::ChangeTeam => Box::new(move |_| {
                    b.borrow_mut().request_team_change(player_id);
                }),
                setup::EntryButtonKind::RemovePlayer => Box::new(move |_| {
                    b.borrow_mut().request_remove_player(player_id);
                }),
                setup::EntryButtonKind::AddSoldier => Box::new(move |_| {
                    b.borrow_mut().request_add_soldier(player_id);
                }),
                setup::EntryButtonKind::RemoveSoldier => Box::new(move |_| {
                    b.borrow_mut().request_remove_soldier(player_id);
                }),
            };
            button.bind_mut().add_pressed_callback(cb);
        }
        self.prev_is_leader_local = None;
    }

    /// Prunes cached team rows whose player was removed or moved to the opposing team.
    pub(super) fn remove_old_players(&mut self, client: &GraphwarGameClient) {
        let players = client.get_module::<GraphwarPlayerManager>();
        let players = players.borrow();
        let teams = client.get_module::<GraphwarTeamManager>();
        let teams = teams.borrow();
        self.team1_entries.retain(|&id, row| {
            let valid = row.is_instance_valid();
            let keep =
                valid && players.is_player(id) && teams.get_team(id) == Some(GraphwarTeam::Team1);
            if !keep && valid {
                row.queue_free();
            }
            keep
        });
        self.team2_entries.retain(|&id, row| {
            let valid = row.is_instance_valid();
            let keep =
                valid && players.is_player(id) && teams.get_team(id) == Some(GraphwarTeam::Team2);
            if !keep && valid {
                row.queue_free();
            }
            keep
        });
    }

    /// Releases all currently tracked team entry rows and invalidates cached leader gating.
    pub(crate) fn free_all_entry_rows(&mut self) {
        for (_, mut row) in self.team1_entries.drain() {
            if row.is_instance_valid() {
                row.queue_free();
            }
        }
        for (_, mut row) in self.team2_entries.drain() {
            if row.is_instance_valid() {
                row.queue_free();
            }
        }
        self.prev_is_leader_local = None;
    }

    /// Contract 1 hook called when the active session stops so no stale player rows survive restart.
    pub(crate) fn on_root_session_stopped(&mut self) {
        self.free_all_entry_rows();
    }

    /// Contract 1 transition hook retained as a no-op because `process` reads `backend.client` directly.
    pub(crate) fn on_root_client_sync(
        &mut self,
        _client: &crate::graphwar_game_client::live_runtime::LiveGameClient,
        _has_local_server: bool,
        _server_port: u16,
    ) {
    }

    /// Contract 1 `clear_state`: clears `ChatBox`, resets both chat toggle icons and state, and hides `ChatPopUp`.
    pub fn clear_state_with_loader(&mut self, loader: &GodotTextureLoader) {
        if let Some(chat_box) = self.chat_box.as_mut() {
            chat_box.clear();
        }
        let closed_icon = setup::ChatIconState::ClosedNoUnread.icon_path();
        if let Some(tex) = godot_host::resolve_setup_texture(loader, closed_icon) {
            if let Some(btn) = self.chat_button_setup.as_mut() {
                btn.set_button_icon(&tex);
            }
            if let Some(btn) = self.chat_button_play.as_mut() {
                btn.set_button_icon(&tex);
            }
        }
        self.chat_icon_state = setup::ChatIconState::ClosedNoUnread;
        if let Some(popup) = self.chat_pop_up.as_mut() {
            popup.set_visible(false);
        }
    }

    /// Toggles `ChatPopUp` visibility and updates the clicked chat button's icon texture.
    pub(crate) fn on_chat_button_pressed_with_loader(
        &mut self,
        slot: setup::ChatButtonSlot,
        loader: &GodotTextureLoader,
    ) {
        let new_open = self.chat_icon_state.toggled_open();
        let next_state = self.chat_icon_state.toggled_state();
        let target = match slot {
            setup::ChatButtonSlot::Setup => self.chat_button_setup.as_mut(),
            setup::ChatButtonSlot::Play => self.chat_button_play.as_mut(),
        };
        if let (Some(btn), Some(tex)) = (
            target,
            godot_host::resolve_setup_texture(loader, next_state.icon_path()),
        ) {
            btn.set_button_icon(&tex);
        }
        self.chat_icon_state = next_state;
        if let Some(popup) = self.chat_pop_up.as_mut() {
            popup.set_visible(new_open);
        }
    }

    /// Appends a received `ChatMessage` and marks closed chat buttons unread.
    pub(crate) fn push_chat_message_with_loader(
        &mut self,
        sender_connection_id: u32,
        message: String,
        loader: &GodotTextureLoader,
    ) {
        self.chat_messages.push(setup::ChatMessageEntry {
            sender_connection_id,
            cached_sender_name: None,
            text: message,
        });
        self.chat_dirty = true;
        if self.chat_icon_state == setup::ChatIconState::ClosedNoUnread {
            let unread_icon = setup::ChatIconState::ClosedUnread.icon_path();
            if let Some(tex) = godot_host::resolve_setup_texture(loader, unread_icon) {
                if let Some(btn) = self.chat_button_setup.as_mut() {
                    btn.set_button_icon(&tex);
                }
                if let Some(btn) = self.chat_button_play.as_mut() {
                    btn.set_button_icon(&tex);
                }
            }
            self.chat_icon_state = setup::ChatIconState::ClosedUnread;
        }
    }

    /// Handles a subscribed `ChatMessage` backend event.
    pub(super) fn on_chat_message_event_with_loader(
        &mut self,
        event: &GraphwarEvent,
        loader: &GodotTextureLoader,
    ) {
        let GraphwarEvent::ChatMessage(ge::ChatMessageEvent { entity_id, message }) = event
        else {
            panic!()
        };
        self.push_chat_message_with_loader(*entity_id, message.clone(), loader);
    }

    /// Marks `ip_dirty` when a subscribed `GameStateInfo` event reports `Setup`.
    pub(super) fn on_game_state_info_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state }) = event else {
            panic!()
        };
        if game_state.index() == setup::GAME_STATE_SETUP_BYTE {
            self.ip_dirty = true;
        }
    }

    /// Runs the 9-stage per-frame synchronization directly against `backend.client` and `texture_loader`.
    pub(super) fn process_live_with_handles(
        &mut self,
        backend: &Rc<RefCell<GraphwarBackend>>,
        texture_loader: &Rc<RefCell<GodotTextureLoader>>,
    ) {
        let self_node = self.to_gd().upcast::<Node>();
        let visible_in_tree = self.to_gd().is_visible_in_tree();

        {
            let backend_ref = backend.borrow();
            if let Some(client) = backend_ref.client.as_ref() {
                if visible_in_tree {
                    // 1. Prune stale rows across both teams before reading active players.
                    self.remove_old_players(client);

                    // 2. Instantiate missing rows and refresh soldiers, names, and rank icons.
                    let mut team1_container = GraphwarNodes::get_node_by_name::<VBoxContainer>(
                        self_node.clone(),
                        "Team1Container",
                    );
                    let mut team2_container = GraphwarNodes::get_node_by_name::<VBoxContainer>(
                        self_node.clone(),
                        "Team2Container",
                    );
                    let player_ids: Vec<u32> = {
                        let players = client.get_module::<GraphwarPlayerManager>();
                        let ids = players.borrow().players.keys().copied().collect();
                        ids
                    };
                    let teams_mod = client.get_module::<GraphwarTeamManager>();
                    let loader = texture_loader.borrow();
                    for pid in player_ids {
                        let team = teams_mod.borrow().get_team(pid);
                        match team {
                            Some(GraphwarTeam::Team1) => {
                                if !self.team1_entries.contains_key(&pid) {
                                    let Some(container) = team1_container.as_mut() else {
                                        continue;
                                    };
                                    let row = self.team1_entry_scene.instantiate_as::<Control>();
                                    container.add_child(&row);
                                    self.team1_entries.insert(pid, row.clone());
                                    self.connect_entry_buttons(backend, pid, &row);
                                }
                                if let Some(row) = self.team1_entries.get(&pid).cloned() {
                                    Self::update_soldiers(client, &loader, pid, &row);
                                    Self::update_name(client, pid, &row);
                                    Self::update_rank(client, &loader, pid, &row);
                                }
                            }
                            Some(GraphwarTeam::Team2) => {
                                if !self.team2_entries.contains_key(&pid) {
                                    let Some(container) = team2_container.as_mut() else {
                                        continue;
                                    };
                                    let row = self.team2_entry_scene.instantiate_as::<Control>();
                                    container.add_child(&row);
                                    self.team2_entries.insert(pid, row.clone());
                                    self.connect_entry_buttons(backend, pid, &row);
                                }
                                if let Some(row) = self.team2_entries.get(&pid).cloned() {
                                    Self::update_soldiers(client, &loader, pid, &row);
                                    Self::update_name(client, pid, &row);
                                    Self::update_rank(client, &loader, pid, &row);
                                }
                            }
                            None => {}
                        }
                    }
                    drop(loader);

                    // 3. Apply leader button gating whenever leader ownership changes or a row was added.
                    let leader = GraphwarSetupControl::is_leader_local(client);
                    if self.prev_is_leader_local != Some(leader) {
                        self.prev_is_leader_local = Some(leader);
                        if let Some(container) = GraphwarNodes::get_node_by_name::<HBoxContainer>(
                            self_node.clone(),
                            "PlayerListContainer",
                        ) {
                            let disabled = !leader;
                            for mut btn in
                                GraphwarNodes::get_node_by_type_rec::<Button>(container.upcast::<Node>())
                            {
                                btn.upcast_mut::<BaseButton>().set_disabled(disabled);
                            }
                        }
                    }

                    // 4. Refresh any changed mode button icons.
                    let (axis, function, time) = {
                        let modes = client.get_module::<GraphwarModeManager>();
                        let m = modes.borrow();
                        (m.axis_mode, m.function_mode, m.time_mode)
                    };
                    let turns = client
                        .get_module::<GraphwarTurnManager>()
                        .borrow()
                        .get_turn_mode();
                    {
                        let loader = texture_loader.borrow();
                        if axis != self.prev_axis_mode {
                            self.prev_axis_mode = axis;
                            if let (Some(btn), Some(tex)) = (
                                self.axis_mode_button.as_mut(),
                                godot_host::resolve_setup_texture(&loader, axis.icon_path()),
                            ) {
                                btn.set_button_icon(&tex);
                            }
                        }
                        if function != self.prev_function_mode {
                            self.prev_function_mode = function;
                            if let (Some(btn), Some(tex)) = (
                                self.function_mode_button.as_mut(),
                                godot_host::resolve_setup_texture(&loader, function.icon_path()),
                            ) {
                                btn.set_button_icon(&tex);
                            }
                        }
                        if turns != self.prev_turn_mode {
                            self.prev_turn_mode = turns;
                            if let (Some(btn), Some(tex)) = (
                                self.turn_mode_button.as_mut(),
                                godot_host::resolve_setup_texture(&loader, turns.icon_path()),
                            ) {
                                btn.set_button_icon(&tex);
                            }
                        }
                        if time != self.prev_time_mode {
                            self.prev_time_mode = time;
                            if let (Some(btn), Some(tex)) = (
                                self.turn_time_button.as_mut(),
                                godot_host::resolve_setup_texture(&loader, time.icon_path()),
                            ) {
                                btn.set_button_icon(&tex);
                            }
                        }
                    }

                    // 5. Update `RoomNameLineEdit` editability and mirror the room name on non-leader clients.
                    if let Some(edit) = self.room_name_line_edit.as_mut() {
                        let leader_now = GraphwarSetupControl::is_leader_local(client);
                        edit.set_editable(leader_now);
                        if !leader_now {
                            let room_name = client
                                .get_module::<GraphwarGameStateManager>()
                                .borrow()
                                .game_name
                                .clone();
                            edit.set_text(&GString::from(room_name.as_str()));
                        }
                    }

                    // 6. Refresh `LockButton` icon when the room lock state changes.
                    if let Some(lock_btn) = self.lock_button.as_mut() {
                        let locked = client.get_module::<GraphwarGameStateManager>().borrow().lock;
                        if locked != self.prev_locked {
                            self.prev_locked = locked;
                            let loader = texture_loader.borrow();
                            if let Some(tex) = godot_host::resolve_setup_texture(
                                &loader,
                                setup::lock_option_icon_path(locked),
                            ) {
                                lock_btn.set_button_icon(&tex);
                            }
                        }
                    }
                }

                // 7. Re-render `ChatBox` in reverse chronological order (runs even while setup is hidden).
                if self.chat_dirty {
                    self.chat_dirty = false;
                    let font_size = setup::chat_font_size_for_width(self.base().get_size().x);
                    if let Some(chat_box) = self.chat_box.as_mut() {
                        chat_box.clear();
                        let players_mod = client.get_module::<GraphwarPlayerManager>();
                        let names_mod = client.get_module::<GraphwarNameManager>();
                        let colors_mod = client.get_module::<GraphwarColorManager>();
                        let players = players_mod.borrow();
                        let names = names_mod.borrow();
                        let colors = colors_mod.borrow();
                        let outline_color = Color::from_rgba(
                            setup::CHAT_OUTLINE_COLOR[0],
                            setup::CHAT_OUTLINE_COLOR[1],
                            setup::CHAT_OUTLINE_COLOR[2],
                            setup::CHAT_OUTLINE_COLOR[3],
                        );
                        let body_color = Color::from_rgba(
                            setup::CHAT_BODY_COLOR[0],
                            setup::CHAT_BODY_COLOR[1],
                            setup::CHAT_BODY_COLOR[2],
                            setup::CHAT_BODY_COLOR[3],
                        );
                        for entry in self.chat_messages.iter_mut().rev() {
                            let min_pid = players
                                .get_players_from_connection(entry.sender_connection_id)
                                .into_iter()
                                .min();
                            let sender_rgb = match min_pid {
                                None => Some(setup::CHAT_FALLBACK_SENDER_RGB),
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
                                chat_box.push_outline_size(setup::CHAT_OUTLINE_SIZE);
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

                // 8. Reset chat button icons if `ChatPopUp` was hidden externally.
                if self.chat_pop_up.as_ref().is_some_and(|p| !p.is_visible())
                    && self.chat_icon_state == setup::ChatIconState::Open
                {
                    let closed_icon = setup::ChatIconState::ClosedNoUnread.icon_path();
                    let loader = texture_loader.borrow();
                    if let Some(tex) = godot_host::resolve_setup_texture(&loader, closed_icon) {
                        if let Some(btn) = self.chat_button_setup.as_mut() {
                            btn.set_button_icon(&tex);
                        }
                        if let Some(btn) = self.chat_button_play.as_mut() {
                            btn.set_button_icon(&tex);
                        }
                    }
                    self.chat_icon_state = setup::ChatIconState::ClosedNoUnread;
                }
            }

            // 9. Update `GameIpLabel` using the `user://local_ip.config` crash canary when hosting locally.
            if self.ip_dirty {
                if let (Some(mut label), Some(client)) = (
                    GraphwarNodes::get_node_by_name::<Label>(self_node, "GameIpLabel"),
                    backend_ref.client.as_ref(),
                ) {
                    let mut addr = client
                        .get_module::<GraphwarClientConnectionHandler<TcpStream>>()
                        .borrow()
                        .addr;
                    let has_local_server = backend_ref.local_server_port().is_some();
                    if addr.port() > 0 || has_local_server {
                        if has_local_server {
                            let prev_crashed =
                                godot_host::read_local_ip_config(setup::LOCAL_IP_CONFIG_PATH)
                                    .as_deref()
                                    == Some("0");
                            if !prev_crashed {
                                godot_host::write_local_ip_config(
                                    setup::LOCAL_IP_CONFIG_PATH,
                                    "0",
                                );
                                if let Ok(local_ip) = godot_host::probe_local_ipv4() {
                                    addr.set_ip(local_ip);
                                }
                                godot_host::write_local_ip_config(
                                    setup::LOCAL_IP_CONFIG_PATH,
                                    "1",
                                );
                            }
                        }
                        label.set_text(&GString::from(addr.to_string().as_str()));
                    }
                }
                self.ip_dirty = false;
            }
        }
    }

    /// Exports a Godot `VarDictionary` snapshot directly from `self` and `backend.client`.
    pub(crate) fn snapshot_dict_with_backend(&self, backend: &GraphwarBackend) -> VarDictionary {
        let mut d = VarDictionary::new();
        let game_ip_text = GraphwarNodes::get_node_by_name::<Label>(
            self.to_gd().upcast::<Node>(),
            "GameIpLabel",
        )
        .map(|l| l.get_text())
        .unwrap_or_default();

        if let Some(client) = backend.client.as_ref() {
            let state_mod = client.get_module::<GraphwarGameStateManager>();
            let mode_mod = client.get_module::<GraphwarModeManager>();
            let turn_mod = client.get_module::<GraphwarTurnManager>();
            let local_mod = client.get_module::<GraphwarLocalPlayerManager>();
            let player_mod = client.get_module::<GraphwarPlayerManager>();
            let soldier_mod = client.get_module::<SoldierTable>();
            let team_mod = client.get_module::<GraphwarTeamManager>();
            let name_mod = client.get_module::<GraphwarNameManager>();
            let gfx_mod = client.get_module::<GraphwarGraphicsManager>();
            let rank_mod = client.get_module::<GraphwarRankManager>();
            let bot_mod = client.get_module::<GraphwarComputerPlayerManager>();

            let state = state_mod.borrow();
            let modes = mode_mod.borrow();
            let turns = turn_mod.borrow();
            let local = local_mod.borrow();
            let players_mgr = player_mod.borrow();
            let soldiers = soldier_mod.borrow();
            let teams = team_mod.borrow();
            let names = name_mod.borrow();
            let graphics = gfx_mod.borrow();
            let ranks = rank_mod.borrow();
            let bots = bot_mod.borrow();

            let local_first_rank = local
                .player_ids
                .first()
                .and_then(|&pid| ranks.get_rank(pid));
            let rank_reqs: i64 = if local.player_ids.is_empty() { 0 } else { 1 };

            d.set("active_client", true);
            d.set("has_local_server", backend.local_server_port().is_some());
            d.set("is_leader_local", GraphwarSetupControl::is_leader_local(client));
            d.set("room_name", &GString::from(state.game_name.as_str()));
            d.set("locked", state.lock);
            d.set("axis_mode", i64::from(modes.axis_mode.as_u8()));
            d.set("function_mode", i64::from(modes.function_mode.as_u8()));
            d.set("turn_mode", i64::from(turns.get_turn_mode().as_u8()));
            d.set("time_mode", i64::from(modes.time_mode.as_u8()));
            d.set("chat_icon_state", i64::from(self.chat_icon_state as u8));
            d.set("chat_open", self.chat_icon_state == setup::ChatIconState::Open);
            d.set("chat_message_count", self.chat_messages.len() as i64);
            d.set("team1_row_count", self.team1_entries.len() as i64);
            d.set("team2_row_count", self.team2_entries.len() as i64);
            d.set("game_ip_text", &game_ip_text);
            d.set("rank_requests_sent", rank_reqs);
            d.set("local_rank", local_first_rank.map(i64::from).unwrap_or(-1));

            let mut pids: Vec<u32> = players_mgr.players.keys().copied().collect();
            pids.sort_unstable();
            let mut players = VarArray::new();
            for pid in pids {
                let is_bot = bots.is_computer_player(pid)
                    || graphics
                        .skins
                        .get(&pid)
                        .is_some_and(|s| s.starts_with("bot_"));
                let bot_tier = bots
                    .get(pid)
                    .map(|b| i32::from(b.params.tier()))
                    .unwrap_or_else(|| if is_bot { 0 } else { -1 });
                let name = names.get_name(pid);
                let team = teams.get_team(pid);
                let soldier_count = soldiers.get_soldiers_from_owner(pid).len() as i64;
                let skin = graphics.get_skin_graphics(pid).cloned();
                let face = graphics.get_face_graphics(pid).cloned();
                let hat = graphics.get_hat_graphics(pid).cloned();

                let mut pd = VarDictionary::new();
                pd.set("player_id", i64::from(pid));
                pd.set("has_name", name.is_some());
                pd.set("name", &GString::from(name.as_deref().unwrap_or_default()));
                pd.set("team", team.map_or(-1, |t| i64::from(t.as_byte())));
                pd.set("is_bot", is_bot);
                pd.set("bot_tier", i64::from(bot_tier));
                pd.set("soldiers", soldier_count);
                pd.set(
                    "skin",
                    if is_bot {
                        -1i64
                    } else {
                        skin.as_deref().map_or(-1, godot_host::skin_index_by_name)
                    },
                );
                pd.set("face", face.as_deref().map_or(-1, godot_host::face_index_by_name));
                pd.set("hat", hat.as_deref().map_or(-1, godot_host::hat_index_by_name));
                pd.set("skin_name", &GString::from(skin.as_deref().unwrap_or_default()));
                pd.set("face_name", &GString::from(face.as_deref().unwrap_or_default()));
                pd.set("hat_name", &GString::from(hat.as_deref().unwrap_or_default()));
                pd.set("rank", ranks.get_rank(pid).map(i64::from).unwrap_or(-1));
                players.push(&pd);
            }
            d.set("players", &players);
        } else {
            let defaults = setup::ROOM_DEFAULT_OPTIONS;
            d.set("active_client", false);
            d.set("has_local_server", false);
            d.set("is_leader_local", false);
            d.set("room_name", &GString::from("Graphwar Game"));
            d.set("locked", false);
            d.set("axis_mode", i64::from(defaults.axis.as_u8()));
            d.set("function_mode", i64::from(defaults.function.as_u8()));
            d.set("turn_mode", i64::from(defaults.turns.as_u8()));
            d.set("time_mode", i64::from(defaults.time.as_u8()));
            d.set("chat_icon_state", i64::from(self.chat_icon_state as u8));
            d.set("chat_open", self.chat_icon_state == setup::ChatIconState::Open);
            d.set("chat_message_count", self.chat_messages.len() as i64);
            d.set("team1_row_count", self.team1_entries.len() as i64);
            d.set("team2_row_count", self.team2_entries.len() as i64);
            d.set("game_ip_text", &game_ip_text);
            d.set("rank_requests_sent", 0i64);
            d.set("local_rank", -1i64);
            d.set("players", &VarArray::new());
        }
        d
    }

    /// Initializes an offline local room directly on `backend.client` for diagnostic probes.
    pub(crate) fn create_local_room_with_handles(
        &mut self,
        server_port: u16,
        backend: &Rc<RefCell<GraphwarBackend>>,
        player_config: &Rc<RefCell<GraphwarPlayerConfig>>,
    ) {
        self.free_all_entry_rows();
        let (name, skin, face, hat) = {
            let cfg = player_config.borrow();
            (
                cfg.name.clone(),
                cfg.skin.clone(),
                cfg.face.clone(),
                cfg.hat.clone(),
            )
        };
        let addr = SocketAddr::new(IpAddr::V6(Ipv6Addr::LOCALHOST), server_port);
        let mut client = GraphwarGameClient::with_transport::<TcpStream>(
            Some(addr),
            Some(player_config.clone()),
            Some(Box::new(LiveCampaignControl::get_current_level_from_disk)),
        );
        let pid = 1u32;
        client.inject_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent {
            connection_id: 1,
        }));
        client.process_events();
        client.inject_event(GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: pid,
            connection_id: 1,
        }));
        client.inject_event(GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
            entity_id: pid,
            team: GraphwarTeam::Team1,
        }));
        client.inject_event(GraphwarEvent::NameInfo(ge::NameInfoEvent {
            entity_id: pid,
            name,
        }));
        client.inject_event(GraphwarEvent::SkinGraphicsInfo(
            ge::SkinGraphicsInfoEvent {
                entity_id: pid,
                graphics_str: skin,
            },
        ));
        client.inject_event(GraphwarEvent::FaceGraphicsInfo(
            ge::FaceGraphicsInfoEvent {
                entity_id: pid,
                graphics_str: face,
            },
        ));
        client.inject_event(GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent {
            entity_id: pid,
            graphics_str: hat,
        }));
        client.inject_event(GraphwarEvent::ColorInfo(ge::ColorInfoEvent {
            entity_id: pid,
            color: GraphwarColor::new(186, 42, 32),
        }));
        for idx in 0..INITIAL_PLAYER_SOLDIERS {
            client.inject_event(GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
                soldier_id: 100 + idx as u32,
                player_id: pid,
            }));
        }
        client.inject_event(GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent {
            game_name: "Graphwar Game".to_owned(),
        }));
        client.inject_event(GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent {
            game_state: crate::graphwar_game_state_manager::GraphwarGameState::Setup,
        }));
        client.process_events();
        let rank_events: Vec<GraphwarEvent> = client
            .event_queue
            .borrow_mut()
            .drain_entries()
            .into_iter()
            .filter_map(|e| match e {
                GraphwarEvent::RankRequest(ge::RankRequestEvent { entity_id, rank }) => {
                    Some(GraphwarEvent::RankInfo(ge::RankInfoEvent {
                        entity_id,
                        rank,
                    }))
                }
                _ => None,
            })
            .collect();
        for ev in rank_events {
            client.inject_event(ev);
        }
        client.process_events();
        {
            let mut b = backend.borrow_mut();
            b.client = Some(client);
            b.resubscribe_to_events();
        }
        self.prev_is_leader_local = None;
        self.ip_dirty = true;
        if let Some(edit) = self.room_name_line_edit.as_mut() {
            edit.set_text(&GString::from("Graphwar Game"));
        }
    }
}
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;

impl GraphwarSetupControl {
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
        players
            .get_players_from_connection(connection)
            .first()
            .is_some_and(|player| local.is_local_player(*player))
    }
}

#[cfg(feature = "gdext-bindings")]
mod live {
#[cfg(not(feature = "player-build"))]
use std::cell::RefCell;
#[cfg(not(feature = "player-build"))]
use std::rc::Rc;

use godot::classes::{BaseButton, Control, IControl, LineEdit, RichTextLabel};
use godot::prelude::*;

use super::*;
use crate::graphwar_setup_control as setup;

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
        let deferred = self.to_gd().callable(setup::DEFERRED_FORCE_TITLE_UPDATE);
        let _ = deferred.call_deferred(&[]);
    }

    /// Enables or disables `ChatButtonPlay` (`set_disabled(!enabled)`).
    pub fn enable_play_chat_button(&mut self, enabled: bool) {
        if let Some(button) = self.chat_button_play.as_mut() {
            button
                .upcast_mut::<BaseButton>()
                .set_disabled(setup::play_chat_button_disabled(enabled));
            return;
        }
        let Some(node) = self
            .base()
            .find_child_ex(setup::PLAY_CHAT_BUTTON_NODE)
            .owned(false)
            .done()
        else {
            #[cfg(not(feature = "player-build"))]
            self.diag_push_missing(setup::PLAY_CHAT_BUTTON_NODE.to_owned());
            return;
        };
        let Ok(mut button) = node.try_cast::<BaseButton>() else {
            #[cfg(not(feature = "player-build"))]
            self.diag_push_missing(format!(
                "{}: not a BaseButton",
                setup::PLAY_CHAT_BUTTON_NODE
            ));
            return;
        };
        button.set_disabled(setup::play_chat_button_disabled(enabled));
    }

    /// Handles `RoomNameLineEdit.text_changed`.
    #[func]
    fn on_text_change(&mut self, text: GString) {
        let text_str = text.to_string();
        #[cfg(not(feature = "player-build"))]
        self.diag_on_text_change(text);
        if self.has_bound_live_nodes() {
            if let Some((backend, _)) = self.live_root_handles() {
                backend.borrow_mut().set_game_name(text_str);
            }
        } else {
            // Standalone signal fixture without a client or a room.
            #[cfg(not(feature = "player-build"))]
            self.force_title_update();
        }
    }

    /// Refreshes the room title / `RoomNameLineEdit` text from the active client room state.
    #[func]
    pub(crate) fn force_title_update(&mut self) {
        #[cfg(not(feature = "player-build"))]
        self.diag_on_force_title_update();
        if self.room_name_line_edit.is_some() {
            if let Some((backend, _)) = self.live_root_handles() {
                let name = backend.borrow().client.as_ref().map(|client| {
                    client
                        .get_module::<crate::graphwar_game_state_manager::GraphwarGameStateManager>()
                        .borrow()
                        .game_name
                        .clone()
                });
                if let (Some(edit), Some(name)) = (self.room_name_line_edit.as_mut(), name) {
                    edit.set_text(&GString::from(name.as_str()));
                }
            }
        }
    }

    /// Clears `ChatBox`, resets both chat button icons to closed, and hides `ChatPopUp`.
    pub fn clear_state(&mut self) {
        if self.has_bound_live_nodes() {
            // Avoid re-borrowing `GraphwarRootNode` when invoked mid-frame from Root's command bus.
            if let Some(chat_box) = self.chat_box.as_mut() {
                chat_box.clear();
            }
            let closed_tex = crate::graphwar_texture_loader::load_texture_resource(
                crate::graphwar_texture_loader::DEFAULT_ASSETS_ROOT,
                setup::ChatIconState::ClosedNoUnread.icon_path(),
            );
            if let Some(tex) = closed_tex.as_ref() {
                if let Some(btn) = self.chat_button_setup.as_mut() {
                    btn.set_button_icon(tex);
                }
                if let Some(btn) = self.chat_button_play.as_mut() {
                    btn.set_button_icon(tex);
                }
            }
            self.chat_icon_state = setup::ChatIconState::ClosedNoUnread;
            if let Some(popup) = self.chat_pop_up.as_mut() {
                popup.set_visible(false);
            }
            return;
        }
        // Fallback path for standalone signal tests without bound live scene nodes.
        if let Some(node) = self
            .base()
            .find_child_ex(setup::CLEAR_STATE_CHAT_NODE)
            .owned(false)
            .done()
        {
            match node.try_cast::<RichTextLabel>() {
                Ok(mut label) => label.clear(),
                Err(_) => {
                    #[cfg(not(feature = "player-build"))]
                    self.diag_push_missing(format!(
                        "{}: not a RichTextLabel",
                        setup::CLEAR_STATE_CHAT_NODE
                    ));
                }
            }
        }
        #[cfg(not(feature = "player-build"))]
        self.diag_clear_state_pure();
    }

    /// Handles `ChatLineEdit.text_submitted`, sending the message over the active client and clearing the input.
    #[func]
    fn on_chat_submitted(&mut self, text: GString) {
        let text_str = text.to_string();
        #[cfg(not(feature = "player-build"))]
        self.diag_on_chat_submitted(&text_str);
        if self.has_bound_live_nodes() {
            if let Some((backend, _)) = self.live_root_handles() {
                let mut b = backend.borrow_mut();
                if let Some(client) = &mut b.client {
                    client.send_chat_message(text_str);
                }
            }
            if let Some(edit) = self.chat_line_edit.as_mut() {
                edit.clear();
            }
        }

        #[cfg(not(feature = "player-build"))]
        self.emit_chat_message(&text);
    }

    /// Updates `title` and emits `options_changed` in diagnostic builds, returning the current axis discriminant.
    #[cfg(not(feature = "player-build"))]
    fn after_options_changed(&mut self) -> i64 {
        self.force_title_update();
        let (axis, function, turns, time) = self.diag_bump_options_changed();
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

#[godot_api]
impl IControl for GraphwarSetupControl {
    fn init(base: Base<Control>) -> Self {
        #[cfg(not(feature = "player-build"))]
        reset_setup_diagnostics(base.obj_sys() as usize);
        Self {
            base,
            team1_entry_scene: load(setup::TEAM1_ENTRY_SCENE_PATH),
            team2_entry_scene: load(setup::TEAM2_ENTRY_SCENE_PATH),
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
            chat_icon_state: setup::ChatIconState::ClosedNoUnread,
        }
    }

    /// Binds directly to the live scene tree under `GraphwarRootNode`, or wires standalone signals.
    fn ready(&mut self) {
        #[cfg(not(feature = "player-build"))]
        self.diag_inc_ready();
        use setup::SetupSignalSource::{Child, ParentDescendant, SelfNode};
        let myself = self.to_gd();
        // Standalone test fixtures without a live `GraphwarRootNode` ancestor skip backend registration.
        if myself.get_name() == StringName::from("GraphwarSetupControl") {
            use crate::graphwar_nodes::GraphwarNodes;
            use crate::graphwar_root_node::GraphwarRootNode;
            let node = myself.clone().upcast::<Node>();
            let handles = GraphwarNodes::get_node_by_name::<GraphwarRootNode>(
                node.clone(),
                "GraphwarRootNode",
            )
            .filter(|root| root.is_ancestor_of(&node))
            .and_then(|mut root| {
                let mut guard = root.bind_mut();
                guard.register_setup_control(myself.clone()).map(|_| {
                    (guard.get_graphwar_backend(), guard.get_texture_loader())
                })
            });
            if let Some((backend, texture_loader)) = handles {
                let connected = self.bind_live_scene_and_wire(&myself, backend, texture_loader);
                #[cfg(not(feature = "player-build"))]
                self.diag_record_connected(connected);
                #[cfg(feature = "player-build")]
                let _ = connected;
                return;
            }
        }
        for (source, signal, handler) in setup::READY_SIGNAL_WIRINGS {
            let (name, target) = match source {
                SelfNode => ("self", Some(myself.clone().upcast::<Node>())),
                Child(name) | ParentDescendant(name) => {
                    let entry = crate::graphwar_nodes::GraphwarNodes::get_node_by_name::<LineEdit>(
                        myself.clone().upcast::<Node>(),
                        name,
                    );
                    (name, entry.map(|edit| edit.upcast::<Node>()))
                }
            };
            let Some(mut node) = target else {
                #[cfg(not(feature = "player-build"))]
                self.diag_push_missing(name.to_owned());
                #[cfg(feature = "player-build")]
                let _ = name;
                continue;
            };
            let callable = myself.callable(handler);
            let err = node.connect(signal, &callable);
            if err == godot::global::Error::OK {
                #[cfg(not(feature = "player-build"))]
                self.diag_inc_wired();
            } else {
                #[cfg(not(feature = "player-build"))]
                self.diag_push_missing(format!("{name}.{signal}: {err:?}"));
                #[cfg(feature = "player-build")]
                let _ = (name, err);
            }
        }
    }

    /// Drives per-frame row, icon, chat, and local IP synchronization directly against `GraphwarBackend`.
    fn process(&mut self, _delta: f64) {
        if !self.has_bound_live_nodes() {
            return;
        }
        let Some((backend, texture_loader)) = self.live_root_handles() else {
            return;
        };
        self.process_live_with_handles(&backend, &texture_loader);
    }
}

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/graphwar_setup_control_diagnostics.rs");

/// Maps raw team ID `2` to `Team::Two` and all other values to `Team::One`.
#[cfg(not(feature = "player-build"))]
fn team_of(raw: i64) -> Team {
    if raw == 2 {
        Team::Two
    } else {
        Team::One
    }
}

#[cfg(not(feature = "player-build"))]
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

/// Godot resource helpers and thin compatibility shim for `GraphwarRootNode` until Contract 1 cutover.
#[cfg(feature = "gdext-bindings")]
pub mod godot_host {
    use std::cell::RefCell;
    use std::net::{IpAddr, Ipv4Addr, SocketAddr, UdpSocket};
    use std::rc::Rc;

    use godot::builtin::{GString, VarDictionary};
    use godot::classes::file_access::ModeFlags;
    use godot::classes::{FileAccess, Texture2D};
    use godot::obj::Gd;

    use super::{ChatButtonSlot, GraphwarSetupControl};
    use crate::graphwar_backend::GraphwarBackend;
    use crate::graphwar_player_config::GraphwarPlayerConfig;
    use crate::graphwar_texture_loader::{
        load_texture_resource, GodotTextureLoader, DEFAULT_ASSETS_ROOT, FACES, HATS, SKINS,
    };

    /// Default local server port displayed on `GameIpLabel` and advertised over LAN multicast.
    pub const DEFAULT_LOCAL_SERVER_PORT: u16 = 35245;

    pub use crate::graphwar_game_client::live_runtime::LivePlayerRecord as LiveSetupPlayer;

    /// Resolves a texture by `res://` path from `GodotTextureLoader` preloaded tables,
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

    pub(super) fn skin_index_by_name(name: &str) -> i64 {
        SKINS
            .iter()
            .position(|&s| s == name)
            .map(|i| i as i64)
            .unwrap_or(0)
    }

    pub(super) fn face_index_by_name(name: &str) -> i64 {
        if name == "no_face" || name.is_empty() {
            return -1;
        }
        FACES
            .iter()
            .position(|&s| s == name)
            .map(|i| i as i64)
            .unwrap_or(-1)
    }

    pub(super) fn hat_index_by_name(name: &str) -> i64 {
        if name == "no_hat" || name.is_empty() {
            return -1;
        }
        HATS.iter()
            .position(|&s| s == name)
            .map(|i| i as i64)
            .unwrap_or(-1)
    }

    /// Thin compatibility wrapper delegating `GraphwarRootNode` calls directly onto `GraphwarSetupControl`.
    ///
    /// All 11 widget handles, team row maps, chat messages, and mode/icon flags live directly
    /// on `GraphwarSetupControl`; this handle holds no duplicated scene state.
    pub struct LiveSetupControl {
        backend: Rc<RefCell<GraphwarBackend>>,
        setup_node: Gd<GraphwarSetupControl>,
        texture_loader: Rc<RefCell<GodotTextureLoader>>,
        player_config: Rc<RefCell<GraphwarPlayerConfig>>,
    }

    impl LiveSetupControl {
        /// Wraps `setup_node` during `GraphwarSetupControl::ready` without re-borrowing `setup_node`.
        pub(crate) fn from_scene(
            setup_node: Gd<GraphwarSetupControl>,
            backend: Rc<RefCell<GraphwarBackend>>,
            texture_loader: Rc<RefCell<GodotTextureLoader>>,
            player_config: Rc<RefCell<GraphwarPlayerConfig>>,
        ) -> Rc<RefCell<Self>> {
            Rc::new(RefCell::new(Self {
                backend,
                setup_node,
                texture_loader,
                player_config,
            }))
        }

        /// Initializes an offline local room probe directly on `backend.client`.
        pub fn create_local_room(&mut self, server_port: u16) {
            if self.setup_node.is_instance_valid() {
                self.setup_node.bind_mut().create_local_room_with_handles(
                    server_port,
                    &self.backend,
                    &self.player_config,
                );
            }
        }

        /// Releases tracked setup row nodes when a match or room session ends.
        pub fn stop_session(&mut self) {
            if self.setup_node.is_instance_valid() {
                self.setup_node.bind_mut().on_root_session_stopped();
            }
        }

        /// Compatibility no-op forwarding to `GraphwarSetupControl::on_root_client_sync`.
        pub fn sync_from_live_client(
            &mut self,
            client: &crate::graphwar_game_client::live_runtime::LiveGameClient,
            has_local_server: bool,
            server_port: u16,
        ) {
            if self.setup_node.is_instance_valid() {
                self.setup_node
                    .bind_mut()
                    .on_root_client_sync(client, has_local_server, server_port);
            }
        }

        /// Triggers `GraphwarSetupControl::force_title_update`.
        pub fn force_title_update(&mut self) {
            if self.setup_node.is_instance_valid() {
                self.setup_node.bind_mut().force_title_update();
            }
        }

        /// Injects a chat message directly in local probes.
        pub fn push_chat_message(&mut self, sender_connection_id: u32, message: String) {
            if self.setup_node.is_instance_valid() {
                let loader = self.texture_loader.borrow();
                self.setup_node.bind_mut().push_chat_message_with_loader(
                    sender_connection_id,
                    message,
                    &loader,
                );
            }
        }

        /// Toggles the chat popup and chat button icon state.
        pub fn toggle_chat(&mut self, slot: ChatButtonSlot) {
            if self.setup_node.is_instance_valid() {
                let loader = self.texture_loader.borrow();
                self.setup_node
                    .bind_mut()
                    .on_chat_button_pressed_with_loader(slot, &loader);
            }
        }

        /// Requests a room lock toggle when the local client is the room leader.
        pub fn toggle_lock(&mut self) {
            if self.is_leader_local() {
                self.backend.borrow_mut().request_lock_change();
            }
        }

        /// Clears chat UI state, resets chat button icons, hides `ChatPopUp`, and releases stale rows.
        pub fn clear_state(&mut self) {
            if self.setup_node.is_instance_valid() {
                let loader = self.texture_loader.borrow();
                let mut node = self.setup_node.bind_mut();
                node.clear_state_with_loader(&loader);
                node.on_root_session_stopped();
            }
        }

        /// Updates `ChatButtonPlay` disabled state directly on `GraphwarSetupControl`.
        pub fn enable_play_chat_button(&mut self, enabled: bool) {
            if self.setup_node.is_instance_valid() {
                self.setup_node.bind_mut().enable_play_chat_button(enabled);
            }
        }

        /// Returns `true` if the local client is currently the room leader.
        pub fn is_leader_local(&self) -> bool {
            self.backend
                .borrow()
                .client
                .as_ref()
                .is_some_and(GraphwarSetupControl::is_leader_local)
        }

        /// Exports a Godot `VarDictionary` snapshot directly from `GraphwarSetupControl` and `backend.client`.
        pub fn snapshot_dict(&self) -> VarDictionary {
            if !self.setup_node.is_instance_valid() {
                return VarDictionary::new();
            }
            let backend = self.backend.borrow();
            self.setup_node.bind().snapshot_dict_with_backend(&backend)
        }
    }
}

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_setup_control::*;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_setup_control__f3_landing_tests.rs"]
mod f3_landing_tests;

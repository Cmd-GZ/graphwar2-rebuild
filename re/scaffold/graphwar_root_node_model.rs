// Offline screen and popup hosts, command tables and raw game-state projections.

/// Named UI button command subset recognized by the root command dispatcher.
///
/// Full command classification across all 39 + 2 branches is provided by [`classify_button_command`].
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Command {
    PlayerSettings,
    StartLevel,
    Multiplayer,
    CreateGame,
    ToggleMute,
    ExitCampaign,
    AskExitPlay,
    CancelAddBot,
    ExitLanLobby,
    CancelJoinIp,
    AddBot,
    JoinIp,
}

impl Command {
    /// Returns the string key for this command.
    pub const fn as_str(self) -> &'static str {
        match self {
            Command::PlayerSettings => "player_settings",
            Command::StartLevel => "start_level",
            Command::Multiplayer => "multiplayer",
            Command::CreateGame => "create_game",
            Command::ToggleMute => "toggle_mute",
            Command::ExitCampaign => "exit_campaign",
            Command::AskExitPlay => "ask_exit_play",
            Command::CancelAddBot => "cancel_add_bot",
            Command::ExitLanLobby => "exit_lan_lobby",
            Command::CancelJoinIp => "cancel_join_ip",
            Command::AddBot => "add_bot",
            Command::JoinIp => "join_ip",
        }
    }

    /// Returns the UTF-8 byte length of this command key.
    pub const fn len(self) -> u8 {
        match self {
            Command::PlayerSettings => 15,
            Command::StartLevel => 11,
            Command::Multiplayer => 11,
            Command::CreateGame => 11,
            Command::ToggleMute => 11,
            Command::ExitCampaign => 13,
            Command::AskExitPlay => 13,
            Command::CancelAddBot => 14,
            Command::ExitLanLobby => 14,
            Command::CancelJoinIp => 14,
            Command::AddBot => 7,
            Command::JoinIp => 7,
        }
    }

    /// Looks up a [`Command`] by its exact string key.
    pub fn from_name(name: &str) -> Option<Command> {
        ALL_COMMANDS.iter().copied().find(|c| c.as_str() == name)
    }
}

/// All 12 [`Command`] variants in declaration order.
pub const ALL_COMMANDS: [Command; 12] = [
    Command::PlayerSettings,
    Command::StartLevel,
    Command::Multiplayer,
    Command::CreateGame,
    Command::ToggleMute,
    Command::ExitCampaign,
    Command::AskExitPlay,
    Command::CancelAddBot,
    Command::ExitLanLobby,
    Command::CancelJoinIp,
    Command::AddBot,
    Command::JoinIp,
];

impl core::fmt::Display for Command {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.write_str(self.as_str())
    }
}

/// All 40 fixed button command keys (38 handled by `process_button_pressed` plus 2 backend fallbacks).
pub const STATIC_BUTTON_COMMAND_KEYS: [&str; 40] = [
    "player_settings",
    "exit_player_settings",
    "campaign",
    CMD_NEXT_CHECKPOINT,
    "replay",
    CMD_PREV_CHECKPOINT,
    "add_bot",
    "join_ip",
    "exit_play",
    "add_bot_0",
    "add_bot_1",
    "add_bot_2",
    "add_bot_3",
    "add_bot_4",
    "add_bot_5",
    "save_clip",
    "play_pause",
    "start_level",
    "multiplayer",
    "create_game",
    "toggle_mute",
    "cancel_level",
    "join_join_ip",
    "toggle_names",
    "save_summary",
    "unlock_skins",
    "exit_campaign",
    "ask_exit_play",
    "cancel_add_bot",
    "exit_lan_lobby",
    "cancel_join_ip",
    "exit_game_setup",
    "ok_disconnected",
    "save_screenshot",
    "cancel_exit_play",
    "exit_replay_lobby",
    "cancel_connecting",
    "toggle_view_functions",
    "start_game",
    "fire",
];

/// Evaluates [`screen_swap`] across `entries` in slice order.
pub fn screen_swap_plan<'a>(
    entries: &'a [&'a str],
    queried: &str,
    ads_slot: bool,
    play_screen_visible: bool,
) -> Vec<(&'a str, ScreenSwap)> {
    entries
        .iter()
        .map(|e| (*e, screen_swap(e, queried, ads_slot, play_screen_visible)))
        .collect()
}

/// Host abstraction for applying `show_screen` visibility and deferred ad-banner calls.
pub trait ScreenHost {
    /// Sets the visibility of `screen`.
    fn set_visible(&mut self, screen: &str, visible: bool);
    /// Schedules a deferred `method` call on `Ad_holder`.
    fn call_deferred(&mut self, method: &str);
    /// Queries whether `PlayScreen` is currently visible.
    fn play_screen_visible(&self) -> bool;
}

/// Applies a single [`ScreenSwap`] decision to `host`, invoking `call_deferred` before `set_visible`.
pub fn apply_screen_swap<H: ScreenHost + ?Sized>(host: &mut H, entry: &str, swap: ScreenSwap) {
    if let Some(method) = swap.deferred_method() {
        host.call_deferred(method);
    }
    if let Some(visible) = swap.visible() {
        host.set_visible(entry, visible);
    }
}

/// Executes a full `show_screen` pass across `entries`, querying `play_screen_visible` only for `PlayScreen`.
pub fn apply_show_screen<H: ScreenHost + ?Sized>(
    host: &mut H,
    entries: &[&str],
    queried: &str,
    ads_slot: bool,
) {
    for entry in entries {
        let needs_play_visible = *entry == SPECIAL_MAP_KEYS[1];
        let play_visible = needs_play_visible && host.play_screen_visible();
        let swap = screen_swap(entry, queried, ads_slot, play_visible);
        apply_screen_swap(host, entry, swap);
    }
}

/// Target visibility passed to `CanvasItem::set_visible` when opening an overlay popup.
pub const SHOW_POP_UP_VISIBLE: bool = true;

/// Host abstraction for looking up and revealing an overlay popup by name.
pub trait PopUpHost {
    /// Handle to a popup scene node.
    type Node: Copy;

    /// Looks up a popup node by its exact name.
    fn popup_by_name(&mut self, name: &str) -> Option<Self::Node>;

    /// Upcasts the matched popup handle to `CanvasItem`.
    fn upcast_canvas_item(&mut self, node: Self::Node) -> Self::Node;

    /// Sets the visibility of the popup node.
    fn set_visible(&mut self, node: Self::Node, visible: bool);
}

/// Looks up `name` in `host` and sets its visibility to `true` without hiding underlying screens.
pub fn show_pop_up<H: PopUpHost + ?Sized>(host: &mut H, name: &str) -> bool {
    let Some(node) = host.popup_by_name(name) else {
        return false;
    };
    let node = host.upcast_canvas_item(node);
    host.set_visible(node, SHOW_POP_UP_VISIBLE);
    true
}

/// Single-byte niche encoding for `Option<GraphwarGameState>::None`.
pub const GAME_STATE_NONE_NICHE: u8 = 8;

/// All 8 valid [`GraphwarGameState`] variants in ascending discriminant order.
pub const ALL_GAME_STATES: [GraphwarGameState; 8] = GraphwarGameState::VARIANTS;

/// Decodes a 1-byte niche representation of `Option<GraphwarGameState>` (`0..=7 => Some`, `8 => None`).
pub const fn decode_optional_game_state(raw: u8) -> Result<Option<GraphwarGameState>, u8> {
    match GraphwarGameState::from_u8(raw) {
        Some(st) => Ok(Some(st)),
        None if raw == GAME_STATE_NONE_NICHE => Ok(None),
        None => Err(raw),
    }
}

/// Encodes `Option<GraphwarGameState>` into its 1-byte representation (`None => 8`).
pub const fn encode_optional_game_state(state: Option<GraphwarGameState>) -> u8 {
    match state {
        Some(st) => st.as_u8(),
        None => GAME_STATE_NONE_NICHE,
    }
}

/// Offline mirror of the root node's control fields.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RootControlState {
    /// Active top-level application mode.
    pub app_mode: AppMode,
    /// Client game state observed on the previous frame.
    pub previous_game_state: Option<GraphwarGameState>,
    /// Currently selected campaign level key (for example, `"level_0"`).
    pub selected_level: Option<String>,
    /// Whether a summary video export is currently running.
    pub is_saving_summary: bool,
    /// Target end tick when recording a video clip or summary.
    pub video_end_tick: Option<u32>,
    /// Whether screenshot or video capture is awaiting an OS permissions callback.
    pub waiting_for_permissions: bool,
    /// Whether a screenshot or summary frame capture is active.
    pub capture_active: bool,
    /// Number of frames remaining to wait before capturing the viewport.
    pub capture_countdown: u32,
    /// Deadline after which the media save status message is cleared.
    pub clear_media_message_at: Option<std::time::Instant>,
}

impl RootControlState {
    /// Creates a control state with default initial values.
    pub fn new() -> Self {
        Self {
            app_mode: AppMode::DEFAULT_INIT,
            previous_game_state: None,
            selected_level: None,
            is_saving_summary: false,
            video_end_tick: None,
            waiting_for_permissions: false,
            capture_active: false,
            capture_countdown: 0,
            clear_media_message_at: None,
        }
    }
}

impl Default for RootControlState {
    fn default() -> Self {
        Self::new()
    }
}

impl RootControlState {
    /// Logs the permission callback outcome and clears `waiting_for_permissions`.
    pub fn finish_permissions_request(
        &mut self,
        log: impl FnOnce(String),
        stamp: &str,
        result: &PermissionsResult,
    ) {
        log(format!(
            "[{stamp}] src/graphwar_root_node.rs:861 - {}{} = {}.",
            PERMISSIONS_RESULT_PREFIX, result.permission, result.granted
        ));
        self.waiting_for_permissions = false;
    }
}

//! Main scene root node (`GraphwarRootNode`) coordinating screens, popups,
//! UI button command routing, game-state transitions, media capture, and CLI arguments.

/// Identifier for each of the 15 UI screen and popup controls under `ScreensControl`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Screen {
    MainMenu,
    Campaign,
    LanLobby,
    GameSetup,
    /// Active match screen; toggling its visibility defers ad-view creation or destruction.
    PlayScreen,
    ReplayLobby,
    PlayerScreen,
    ChatPopUp,
    JoinIpPopUp,
    AddBotPopUp,
    ConfirmPlayExitPopUp,
    JoinLevelPopUp,
    ConnectingPopUp,
    EndGamePopUp,
    DisconnectedPopUp,
}

/// All 15 screens under `ScreensControl` (7 base screens and 8 overlay popups).
pub const ALL_SCREENS: [Screen; 15] = [
    Screen::MainMenu,
    Screen::Campaign,
    Screen::LanLobby,
    Screen::GameSetup,
    Screen::PlayScreen,
    Screen::ReplayLobby,
    Screen::PlayerScreen,
    Screen::ChatPopUp,
    Screen::JoinIpPopUp,
    Screen::AddBotPopUp,
    Screen::ConfirmPlayExitPopUp,
    Screen::JoinLevelPopUp,
    Screen::ConnectingPopUp,
    Screen::EndGamePopUp,
    Screen::DisconnectedPopUp,
];

impl Screen {
    /// Returns the scene node name of this screen.
    pub const fn name(self) -> &'static str {
        match self {
            Screen::MainMenu => "MainMenu",
            Screen::Campaign => "Campaign",
            Screen::LanLobby => "LanLobby",
            Screen::GameSetup => "GameSetup",
            Screen::PlayScreen => "PlayScreen",
            Screen::ReplayLobby => "ReplayLobby",
            Screen::PlayerScreen => "PlayerScreen",
            Screen::ChatPopUp => "ChatPopUp",
            Screen::JoinIpPopUp => "JoinIpPopUp",
            Screen::AddBotPopUp => "AddBotPopUp",
            Screen::ConfirmPlayExitPopUp => "ConfirmPlayExitPopUp",
            Screen::JoinLevelPopUp => "JoinLevelPopUp",
            Screen::ConnectingPopUp => "ConnectingPopUp",
            Screen::EndGamePopUp => "EndGamePopUp",
            Screen::DisconnectedPopUp => "DisconnectedPopUp",
        }
    }

    /// Returns the UTF-8 byte length of this screen's node name.
    pub const fn len(self) -> u32 {
        match self {
            Screen::MainMenu => 8,
            Screen::Campaign => 8,
            Screen::LanLobby => 8,
            Screen::GameSetup => 9,
            Screen::PlayScreen => 10,
            Screen::ReplayLobby => 11,
            Screen::PlayerScreen => 12,
            Screen::ChatPopUp => 9,
            Screen::JoinIpPopUp => 11,
            Screen::AddBotPopUp => 11,
            Screen::ConfirmPlayExitPopUp => 20,
            Screen::JoinLevelPopUp => 14,
            Screen::ConnectingPopUp => 15,
            Screen::EndGamePopUp => 12,
            Screen::DisconnectedPopUp => 17,
        }
    }

    /// Parses a screen node name without panicking on unknown input.
    pub fn from_name(name: &str) -> Result<Screen, UnknownScreenName> {
        ALL_SCREENS
            .iter()
            .copied()
            .find(|s| s.name() == name)
            .ok_or(UnknownScreenName)
    }

    /// Returns `true` if this screen is one of the 8 overlay popups stacked above base screens.
    pub const fn is_popup_by_name(self) -> bool {
        matches!(
            self,
            Screen::ChatPopUp
                | Screen::JoinIpPopUp
                | Screen::AddBotPopUp
                | Screen::ConfirmPlayExitPopUp
                | Screen::JoinLevelPopUp
                | Screen::ConnectingPopUp
                | Screen::EndGamePopUp
                | Screen::DisconnectedPopUp
        )
    }
}

impl core::str::FromStr for Screen {
    type Err = UnknownScreenName;
    fn from_str(s: &str) -> Result<Self, Self::Err> {
        Screen::from_name(s)
    }
}

impl TryFrom<&str> for Screen {
    type Error = UnknownScreenName;
    fn try_from(s: &str) -> Result<Self, Self::Error> {
        Screen::from_name(s)
    }
}

impl core::fmt::Display for Screen {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.write_str(self.name())
    }
}

/// Error returned when a string does not match any of the 15 registered [`Screen`] names.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct UnknownScreenName;

impl core::fmt::Display for UnknownScreenName {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.write_str("not one of the 15 graphwar_root_node screen names")
    }
}

impl std::error::Error for UnknownScreenName {}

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

/// Visibility and ad-banner transition decided for a single screen map entry during `show_screen`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ScreenSwap {
    /// Leaves visibility untouched (used for an unselected `"background"` entry).
    Leave,
    /// Hides the screen (`set_visible(false)`).
    Hide,
    /// Shows the screen (`set_visible(true)`).
    Show,
    /// Defers `"create_ad_view"` on `Ad_holder` and hides `PlayScreen` when leaving a visible match.
    HideAndCreateAdView,
    /// Defers `"destroy_ad_view"` on `Ad_holder` and shows `PlayScreen` when entering from hidden.
    ShowAndDestroyAdView,
}

impl ScreenSwap {
    /// Returns the target visibility written to the screen node, or `None` if left untouched.
    pub const fn visible(self) -> Option<bool> {
        match self {
            ScreenSwap::Leave => None,
            ScreenSwap::Hide | ScreenSwap::HideAndCreateAdView => Some(false),
            ScreenSwap::Show | ScreenSwap::ShowAndDestroyAdView => Some(true),
        }
    }

    /// Returns the deferred `Ad_holder` method triggered before changing visibility, if any.
    pub const fn deferred_method(self) -> Option<&'static str> {
        match self {
            ScreenSwap::HideAndCreateAdView => Some(AD_VIEW_METHODS[0]),
            ScreenSwap::ShowAndDestroyAdView => Some(AD_VIEW_METHODS[1]),
            _ => None,
        }
    }
}

/// Deferred method names invoked on `Ad_holder` when leaving or entering `PlayScreen`.
pub const AD_VIEW_METHODS: [&str; 2] = ["create_ad_view", "destroy_ad_view"];

/// Screen map keys handled specially during `show_screen`.
pub const SPECIAL_MAP_KEYS: [&str; 2] = ["background", "PlayScreen"];

/// Computes the [`ScreenSwap`] action for `entry` when switching exclusively to `queried`.
pub fn screen_swap(
    entry: &str,
    queried: &str,
    ads_slot: bool,
    play_screen_visible: bool,
) -> ScreenSwap {
    let hit = entry == queried;
    let is_play = entry == SPECIAL_MAP_KEYS[1];
    let is_background = entry == SPECIAL_MAP_KEYS[0];

    if hit {
        if is_play && ads_slot && !play_screen_visible {
            ScreenSwap::ShowAndDestroyAdView
        } else {
            ScreenSwap::Show
        }
    } else if is_background {
        ScreenSwap::Leave
    } else if is_play && ads_slot && play_screen_visible {
        ScreenSwap::HideAndCreateAdView
    } else {
        ScreenSwap::Hide
    }
}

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

/// Top-level application mode tracked by `GraphwarRootNode`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[repr(u8)]
pub enum AppMode {
    MainMenu = 0,
    Campaign = 1,
    Multiplayer = 2,
    PlayerSettings = 3,
    Replay = 4,
}

impl AppMode {
    /// Initial mode assigned during root node construction before menu commands run.
    pub const DEFAULT_INIT: Self = Self::Campaign;

    /// Returns the raw `u8` discriminant (`0..=4`).
    pub const fn as_u8(self) -> u8 {
        self as u8
    }

    /// Decodes a raw `u8` discriminant into [`AppMode`].
    pub const fn from_u8(raw: u8) -> Option<Self> {
        match raw {
            0 => Some(Self::MainMenu),
            1 => Some(Self::Campaign),
            2 => Some(Self::Multiplayer),
            3 => Some(Self::PlayerSettings),
            4 => Some(Self::Replay),
            _ => None,
        }
    }

    /// Returns the target screen navigated to when exiting a match, setup lobby, or disconnect dialog.
    pub const fn exit_screen(self) -> Screen {
        match self {
            Self::Campaign => Screen::Campaign,
            Self::Multiplayer => Screen::LanLobby,
            Self::Replay => Screen::ReplayLobby,
            Self::MainMenu | Self::PlayerSettings => Screen::MainMenu,
        }
    }
}

pub use crate::graphwar_game_state_manager::GraphwarGameState;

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

/// Fallback message displayed on `DisconnectedPopUp` when no specific reason was provided.
pub const DEFAULT_DISCONNECT_REASON: &str = "You have been disconnected.";

/// Control-plane state owned by `GraphwarRootNode`.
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

/// Host callbacks invoked when [`process_game_state_transition`] observes a state change.
pub trait GameStateTransitionHost {
    fn on_show_screen(&mut self, screen: Screen);
    fn on_show_pop_up(&mut self, popup: Screen);
    fn on_check_save_level(&mut self, _state: &RootControlState) {}
    fn on_stop_client(&mut self) {}
    fn on_stop_server(&mut self) {}
    fn on_stop_lan_broadcaster(&mut self) {}
    fn on_stop_server_broker_handler(&mut self) {}
    fn on_drop_replay_player(&mut self) {}
    fn on_plane_clear_state(&mut self) {}
    fn on_update_end_game_pop_up(&mut self) {}
    fn on_save_game(&mut self) {}
    fn on_disconnect_reason(&self) -> Option<String> {
        None
    }
    fn on_set_disconnected_label(&mut self, _text: &str) {}
}

/// Applies side effects when the observed client game state changes, updating `state.previous_game_state`.
pub fn process_game_state_transition<H: GameStateTransitionHost + ?Sized>(
    state: &mut RootControlState,
    host: &mut H,
    current: Option<GraphwarGameState>,
) -> bool {
    let prev = state.previous_game_state;
    if current == prev {
        return false;
    }
    match current {
        Some(GraphwarGameState::Connecting) => {
            host.on_show_pop_up(Screen::ConnectingPopUp);
        }
        Some(GraphwarGameState::Setup) => {
            match state.app_mode {
                AppMode::Campaign => {
                    host.on_check_save_level(state);
                    if prev == Some(GraphwarGameState::EndingGame) {
                        host.on_stop_client();
                        host.on_stop_server();
                        host.on_show_screen(Screen::Campaign);
                    }
                }
                AppMode::Multiplayer => {
                    host.on_show_screen(Screen::GameSetup);
                }
                AppMode::Replay => {
                    host.on_show_screen(Screen::PlayScreen);
                }
                AppMode::MainMenu | AppMode::PlayerSettings => {}
            }
            host.on_plane_clear_state();
        }
        Some(st) if st.is_in_match() => {
            // Switch to PlayScreen (closing stacked popups) on match entry or during replay playback.
            if matches!(
                prev,
                Some(GraphwarGameState::Connecting | GraphwarGameState::Setup | GraphwarGameState::Disconnected)
            ) || state.app_mode == AppMode::Replay
            {
                host.on_show_screen(Screen::PlayScreen);
            }
        }
        Some(GraphwarGameState::EndingGame) => {
            if matches!(state.app_mode, AppMode::Campaign | AppMode::Multiplayer) {
                host.on_update_end_game_pop_up();
                host.on_show_pop_up(Screen::EndGamePopUp);
            }
        }
        Some(GraphwarGameState::Disconnected) => {
            let in_playable_mode = matches!(state.app_mode, AppMode::Campaign | AppMode::Multiplayer);
            if in_playable_mode {
                host.on_save_game();
            }
            let reason = host
                .on_disconnect_reason()
                .unwrap_or_else(|| DEFAULT_DISCONNECT_REASON.to_owned());
            host.on_stop_client();
            host.on_drop_replay_player();
            host.on_stop_server();
            host.on_stop_lan_broadcaster();
            host.on_stop_server_broker_handler();
            host.on_set_disconnected_label(&reason);
            if in_playable_mode {
                host.on_show_pop_up(Screen::DisconnectedPopUp);
            }
        }
        None => {}
        Some(_) => {}
    }
    state.previous_game_state = current;
    true
}

/// AI search strength tiers corresponding to `add_bot_0..=add_bot_5`.
pub const ADD_BOT_STRENGTHS: [u32; 6] = [3, 10, 25, 100, 250, 1000];

/// Replay next-checkpoint button command string (`U+23ED`).
pub const CMD_NEXT_CHECKPOINT: &str = "\u{23ed}";

/// Replay previous-checkpoint button command string (`U+23EE U+FE0E`).
pub const CMD_PREV_CHECKPOINT: &str = "\u{23ee}\u{fe0e}";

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

/// Exhaustive button command classification for `GraphwarRootNode::process_button_pressed`
/// and `GraphwarBackend::button_pressed`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ButtonCommand<'a> {
    PlayerSettings,
    ExitPlayerSettings,
    Campaign,
    Level(&'a str),
    NextCheckpoint,
    Replay,
    PrevCheckpoint,
    AddBot,
    JoinIp,
    ExitPlay,
    AddBotTier(u8),
    SaveClip,
    PlayPause,
    StartLevel,
    Multiplayer,
    CreateGame,
    ToggleMute,
    CancelLevel,
    JoinJoinIp,
    ToggleNames,
    SaveSummary,
    UnlockSkins,
    ExitCampaign,
    AskExitPlay,
    CancelAddBot,
    ExitLanLobby,
    CancelJoinIp,
    ExitGameSetup,
    OkDisconnected,
    SaveScreenshot,
    CancelExitPlay,
    ExitReplayLobby,
    CancelConnecting,
    ToggleViewFunctions,
    BackendStartGame,
    BackendFire,
    Unhandled(&'a str),
}

/// Classifies a button command key following the precedence order of `process_button_pressed`.
pub fn classify_button_command(cmd: &str) -> ButtonCommand<'_> {
    match cmd {
        "player_settings" => return ButtonCommand::PlayerSettings,
        "exit_player_settings" => return ButtonCommand::ExitPlayerSettings,
        "campaign" => return ButtonCommand::Campaign,
        _ => {}
    }
    if cmd.contains("level_") {
        return ButtonCommand::Level(cmd);
    }
    match cmd {
        CMD_NEXT_CHECKPOINT => ButtonCommand::NextCheckpoint,
        "replay" => ButtonCommand::Replay,
        CMD_PREV_CHECKPOINT => ButtonCommand::PrevCheckpoint,
        "add_bot" => ButtonCommand::AddBot,
        "join_ip" => ButtonCommand::JoinIp,
        "exit_play" => ButtonCommand::ExitPlay,
        "add_bot_0" => ButtonCommand::AddBotTier(0),
        "add_bot_1" => ButtonCommand::AddBotTier(1),
        "add_bot_2" => ButtonCommand::AddBotTier(2),
        "add_bot_3" => ButtonCommand::AddBotTier(3),
        "add_bot_4" => ButtonCommand::AddBotTier(4),
        "add_bot_5" => ButtonCommand::AddBotTier(5),
        "save_clip" => ButtonCommand::SaveClip,
        "play_pause" => ButtonCommand::PlayPause,
        "start_level" => ButtonCommand::StartLevel,
        "multiplayer" => ButtonCommand::Multiplayer,
        "create_game" => ButtonCommand::CreateGame,
        "toggle_mute" => ButtonCommand::ToggleMute,
        "cancel_level" => ButtonCommand::CancelLevel,
        "join_join_ip" => ButtonCommand::JoinJoinIp,
        "toggle_names" => ButtonCommand::ToggleNames,
        "save_summary" => ButtonCommand::SaveSummary,
        "unlock_skins" => ButtonCommand::UnlockSkins,
        "exit_campaign" => ButtonCommand::ExitCampaign,
        "ask_exit_play" => ButtonCommand::AskExitPlay,
        "cancel_add_bot" => ButtonCommand::CancelAddBot,
        "exit_lan_lobby" => ButtonCommand::ExitLanLobby,
        "cancel_join_ip" => ButtonCommand::CancelJoinIp,
        "exit_game_setup" => ButtonCommand::ExitGameSetup,
        "ok_disconnected" => ButtonCommand::OkDisconnected,
        "save_screenshot" => ButtonCommand::SaveScreenshot,
        "cancel_exit_play" => ButtonCommand::CancelExitPlay,
        "exit_replay_lobby" => ButtonCommand::ExitReplayLobby,
        "cancel_connecting" => ButtonCommand::CancelConnecting,
        "toggle_view_functions" => ButtonCommand::ToggleViewFunctions,
        "start_game" => ButtonCommand::BackendStartGame,
        "fire" => ButtonCommand::BackendFire,
        other => ButtonCommand::Unhandled(other),
    }
}

/// Host callbacks invoked while dispatching UI button commands.
pub trait CommandBusHost {
    fn on_show_screen(&mut self, screen: Screen);
    fn on_show_pop_up(&mut self, popup: Screen);
    fn on_populate_join_level_popup(&mut self, _level_key: &str) {}
    fn on_is_leader_local(&self) -> bool {
        false
    }
    fn on_start_server(&mut self) {}
    fn on_stop_server(&mut self) {}
    fn on_start_client_to_local_server(&mut self) {}
    fn on_start_client_to_remote_server(&mut self, _addr: std::net::SocketAddr) {}
    fn on_stop_client(&mut self) {}
    fn on_setup_level(&mut self, _level_key: &str) {}
    fn on_check_save_level(&mut self, _state: &RootControlState) {}
    fn on_save_game(&mut self) {}
    fn on_start_lan_broadcaster(&mut self) {}
    fn on_stop_lan_broadcaster(&mut self) {}
    fn on_start_server_broker_handler(&mut self) {}
    fn on_stop_server_broker_handler(&mut self) {}
    fn on_request_add_bot(&mut self, _strength: u32) {}
    fn on_read_join_ip_text(&self) -> String {
        String::new()
    }
    fn on_toggle_mute(&mut self) {}
    fn on_set_hidden_muted(&mut self, _muted: bool) {}
    fn on_toggle_names(&mut self) {}
    fn on_toggle_view_functions(&mut self) {}
    fn on_replay_update(&mut self) {}
    fn on_replay_toggle_pause(&mut self) {}
    fn on_replay_is_paused(&self) -> bool {
        false
    }
    fn on_replay_next_checkpoint(&mut self) {}
    fn on_replay_prev_checkpoint(&mut self) {}
    fn on_replay_first_checkpoint(&mut self) {}
    fn on_enable_replay_buttons(&mut self) {}
    fn on_disable_replay_buttons(&mut self) {}
    fn on_enable_play_chat_button(&mut self, _enabled: bool) {}
    fn on_setup_clear_state(&mut self) {}
    fn on_plane_clear_state(&mut self) {}
    fn on_plane_update_entities(&mut self) {}
    fn on_plane_queue_redraw(&mut self) {}
    fn on_play_screen_clear_state(&mut self) {}
    fn on_play_screen_queue_redraw(&mut self) {}
    fn on_request_permissions(&mut self) -> bool {
        true
    }
    fn on_replay_pause(&mut self) {}
    fn on_video_end_tick(&self, _summary: bool) -> Option<u32> {
        None
    }
    fn on_start_video_clip(&mut self) {}
    fn on_start_video_summary(&mut self) {}
    fn on_drop_video_writer(&mut self) {}
    fn on_log(&mut self, _line: u32, _message: &str) {}
    fn on_iap_unlock_skins(&mut self) {}
    fn on_backend_button_pressed(&mut self, _cmd: &str) {}
}

fn show_exit_screen_for_mode<H: CommandBusHost + ?Sized>(app_mode: AppMode, host: &mut H) {
    match app_mode {
        AppMode::Campaign => host.on_show_screen(Screen::Campaign),
        AppMode::Multiplayer => {
            host.on_start_lan_broadcaster();
            host.on_start_server_broker_handler();
            host.on_show_screen(Screen::LanLobby);
        }
        AppMode::Replay => host.on_show_screen(Screen::ReplayLobby),
        AppMode::MainMenu | AppMode::PlayerSettings => host.on_show_screen(Screen::MainMenu),
    }
}

/// Dispatches a button command through `GraphwarRootNode::process_button_pressed` and returns the matched [`ButtonCommand`].
pub fn process_button_pressed<'a, H: CommandBusHost + ?Sized>(
    state: &mut RootControlState,
    host: &mut H,
    cmd: &'a str,
) -> ButtonCommand<'a> {
    let parsed = classify_button_command(cmd);
    match parsed {
        ButtonCommand::PlayerSettings => {
            state.app_mode = AppMode::PlayerSettings;
            host.on_show_screen(Screen::PlayerScreen);
        }
        ButtonCommand::ExitPlayerSettings => {
            state.app_mode = AppMode::MainMenu;
            host.on_show_screen(Screen::MainMenu);
        }
        ButtonCommand::Campaign => {
            state.app_mode = AppMode::Campaign;
            host.on_show_screen(Screen::Campaign);
        }
        ButtonCommand::Level(level_key) => {
            state.selected_level = Some(level_key.to_owned());
            host.on_populate_join_level_popup(level_key);
            host.on_show_pop_up(Screen::JoinLevelPopUp);
        }
        ButtonCommand::NextCheckpoint => {
            if state.app_mode == AppMode::Replay {
                host.on_replay_next_checkpoint();
            }
        }
        ButtonCommand::Replay => {
            host.on_replay_update();
            host.on_enable_replay_buttons();
            host.on_enable_play_chat_button(false);
            state.app_mode = AppMode::Replay;
            host.on_show_screen(Screen::ReplayLobby);
        }
        ButtonCommand::PrevCheckpoint => {
            if state.app_mode == AppMode::Replay {
                host.on_plane_clear_state();
                host.on_play_screen_clear_state();
                host.on_replay_prev_checkpoint();
                host.on_plane_queue_redraw();
            }
        }
        ButtonCommand::AddBot => {
            if host.on_is_leader_local() {
                host.on_show_pop_up(Screen::AddBotPopUp);
            }
        }
        ButtonCommand::JoinIp => {
            host.on_show_pop_up(Screen::JoinIpPopUp);
        }
        ButtonCommand::ExitPlay => {
            match state.app_mode {
                AppMode::Campaign => {
                    host.on_check_save_level(state);
                    host.on_show_screen(Screen::Campaign);
                }
                AppMode::Multiplayer => {
                    host.on_start_lan_broadcaster();
                    host.on_start_server_broker_handler();
                    host.on_show_screen(Screen::LanLobby);
                }
                AppMode::Replay => {
                    host.on_show_screen(Screen::ReplayLobby);
                }
                AppMode::MainMenu | AppMode::PlayerSettings => {
                    host.on_show_screen(Screen::MainMenu);
                }
            }
            if matches!(state.app_mode, AppMode::Campaign | AppMode::Multiplayer) {
                host.on_save_game();
            }
            host.on_set_hidden_muted(false);
            state.selected_level = None;
            host.on_stop_client();
            host.on_stop_server();
            host.on_drop_video_writer();
        }
        ButtonCommand::AddBotTier(tier) => {
            let strength = ADD_BOT_STRENGTHS[tier as usize];
            host.on_request_add_bot(strength);
            host.on_show_screen(Screen::GameSetup);
        }
        ButtonCommand::SaveClip => {
            host.on_start_video_clip();
            host.on_disable_replay_buttons();
            host.on_play_screen_queue_redraw();
            host.on_plane_queue_redraw();
            // Mute and pause playback first, then resolve the next clip checkpoint strictly after the current tick.
            host.on_set_hidden_muted(true);
            host.on_replay_pause();
            state.video_end_tick = host.on_video_end_tick(false);
            if state.video_end_tick.is_none() {
                host.on_drop_video_writer();
                host.on_enable_replay_buttons();
                host.on_set_hidden_muted(false);
            }
        }
        ButtonCommand::PlayPause => {
            if state.app_mode == AppMode::Replay {
                host.on_replay_toggle_pause();
                let paused = host.on_replay_is_paused();
                host.on_set_hidden_muted(paused);
            }
        }
        ButtonCommand::StartLevel => {
            if let Some(level_key) = state.selected_level.clone() {
                host.on_start_server();
                host.on_start_client_to_local_server();
                host.on_setup_level(&level_key);
            }
        }
        ButtonCommand::Multiplayer => {
            host.on_start_lan_broadcaster();
            host.on_start_server_broker_handler();
            state.app_mode = AppMode::Multiplayer;
            host.on_show_screen(Screen::LanLobby);
        }
        ButtonCommand::CreateGame => {
            host.on_start_server();
            host.on_start_client_to_local_server();
        }
        ButtonCommand::ToggleMute => {
            host.on_toggle_mute();
        }
        ButtonCommand::CancelLevel => {
            state.selected_level = None;
            host.on_show_screen(Screen::Campaign);
        }
        ButtonCommand::JoinJoinIp => {
            let text = host.on_read_join_ip_text();
            if let Ok(addr) = text.parse::<std::net::SocketAddr>() {
                host.on_start_client_to_remote_server(addr);
            }
        }
        ButtonCommand::ToggleNames => {
            host.on_toggle_names();
            host.on_plane_update_entities();
        }
        ButtonCommand::SaveSummary => {
            state.capture_active = true;
            state.capture_countdown = 1;
            state.is_saving_summary = true;
            if !host.on_request_permissions() {
                host.on_log(532, "Waiting for permissions.");
                state.waiting_for_permissions = true;
            }
            host.on_start_video_summary();
            host.on_replay_first_checkpoint();
            host.on_plane_clear_state();
            host.on_disable_replay_buttons();
            host.on_play_screen_queue_redraw();
            host.on_plane_queue_redraw();
            // Summary export targets the final clip checkpoint while stepping across regular checkpoints.
            state.video_end_tick = host.on_video_end_tick(true);
            if state.video_end_tick.is_none() {
                host.on_drop_video_writer();
                host.on_enable_replay_buttons();
                state.is_saving_summary = false;
            }
        }
        ButtonCommand::UnlockSkins => {
            host.on_log(613, "unlock_skins");
            host.on_iap_unlock_skins();
        }
        ButtonCommand::ExitCampaign => {
            state.selected_level = None;
            state.app_mode = AppMode::MainMenu;
            host.on_show_screen(Screen::MainMenu);
        }
        ButtonCommand::AskExitPlay => match state.app_mode {
            AppMode::Campaign | AppMode::Multiplayer => {
                host.on_show_pop_up(Screen::ConfirmPlayExitPopUp);
            }
            AppMode::Replay => {
                host.on_show_screen(Screen::ReplayLobby);
                host.on_set_hidden_muted(false);
                state.selected_level = None;
                host.on_stop_client();
                host.on_stop_server();
                host.on_drop_video_writer();
            }
            AppMode::MainMenu | AppMode::PlayerSettings => {}
        },
        ButtonCommand::CancelAddBot => {
            host.on_show_screen(Screen::GameSetup);
        }
        ButtonCommand::ExitLanLobby => {
            host.on_stop_lan_broadcaster();
            host.on_stop_server_broker_handler();
            state.app_mode = AppMode::MainMenu;
            host.on_show_screen(Screen::MainMenu);
        }
        ButtonCommand::CancelJoinIp => {
            host.on_start_lan_broadcaster();
            host.on_start_server_broker_handler();
            host.on_show_screen(Screen::LanLobby);
        }
        ButtonCommand::ExitGameSetup => {
            host.on_stop_client();
            host.on_stop_server();
            host.on_setup_clear_state();
            show_exit_screen_for_mode(state.app_mode, host);
        }
        ButtonCommand::OkDisconnected => {
            host.on_stop_client();
            host.on_stop_server();
            show_exit_screen_for_mode(state.app_mode, host);
        }
        ButtonCommand::SaveScreenshot => {
            state.capture_active = true;
            state.capture_countdown = 1;
            if !host.on_request_permissions() {
                host.on_log(513, "Waiting for permissions.");
                state.waiting_for_permissions = true;
            }
            host.on_disable_replay_buttons();
            host.on_play_screen_queue_redraw();
            host.on_plane_queue_redraw();
        }
        ButtonCommand::CancelExitPlay => {
            host.on_show_screen(Screen::PlayScreen);
        }
        ButtonCommand::ExitReplayLobby => {
            host.on_disable_replay_buttons();
            host.on_enable_play_chat_button(true);
            state.app_mode = AppMode::MainMenu;
            host.on_show_screen(Screen::MainMenu);
        }
        ButtonCommand::CancelConnecting => {
            host.on_stop_client();
            host.on_stop_server();
            host.on_start_lan_broadcaster();
            host.on_start_server_broker_handler();
            host.on_show_screen(Screen::LanLobby);
        }
        ButtonCommand::ToggleViewFunctions => {
            host.on_toggle_view_functions();
            host.on_plane_update_entities();
        }
        ButtonCommand::BackendStartGame
        | ButtonCommand::BackendFire
        | ButtonCommand::Unhandled(_) => {
            host.on_backend_button_pressed(cmd);
        }
    }
    parsed
}

/// Outcome payload delivered to `GraphwarRootNode::request_permissions_result`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PermissionsResult {
    /// Requested OS permission identifier.
    pub permission: String,
    /// Whether the permission was granted.
    pub granted: bool,
}

const PICTURES_SYSTEM_DIR: i32 = 6;
const IOS_OS_NAME: &str = "iOS";
const IOS_MEDIA_DIR: &str = "user://graphwar_media/";
const MEDIA_DIR_SUFFIX: &str = "/Graphwar";
const PERMISSIONS_RESULT_PREFIX: &str = "Request permissions returned. ";

/// Host interface for resolving platform media storage directories and logging.
pub trait MediaPathHost {
    fn media_log(&mut self, line: String);
    fn system_dir(&mut self, dir: i32, shared_storage: bool) -> String;
    fn utc_now_text(&mut self) -> String;
    fn os_name(&mut self) -> String;
    fn globalize_media_dir(&mut self, path: &str) -> String;
}

/// The Godot class and the engine-free build share the same associated methods.
#[cfg(not(feature = "gdext-bindings"))]
pub struct GraphwarRootNode;


/// Host interface for screenshot capture and media status banner expiration.
pub trait MediaCaptureHost: MediaPathHost {
    type Image;
    fn capture_state(&mut self) -> &mut RootControlState;
    fn call_album_holder(&mut self, holder: &str, method: &str, path: &str);
    fn viewport_image(&mut self) -> Option<Self::Image>;
    fn make_directory(&mut self, dir: &str);
    fn unix_seconds(&mut self) -> u64;
    fn save_png(&mut self, image: &Self::Image, path: &str) -> &'static str;
    fn show_save_result(&mut self, message: String);
    fn enable_replay_buttons(&mut self);
    fn clear_message(&mut self);
    fn now(&self) -> std::time::Instant;
}

/// Host interface for frame-by-frame video clip and summary capture.
pub trait VideoCaptureHost: MediaCaptureHost {
    fn add_video_frame(&mut self, image: &Self::Image) -> std::io::Result<()>;
    fn current_tick(&self) -> u32;
    fn next_checkpoint(&mut self);
    fn next_tick(&mut self);
    fn write_video(&mut self, path: &str) -> std::io::Result<()>;
    fn drop_writer(&mut self);
    fn set_hidden_muted(&mut self, hidden: bool);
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

impl GraphwarRootNode {
    /// Publishes a saved image or video file path to the iOS or Android media album holder.
    fn publish_media(host: &mut impl MediaCaptureHost, method: &str, path: &str) {
        if host.os_name() == IOS_OS_NAME {
            host.call_album_holder("IOS_album_holder", method, path);
        }
        if host.os_name() == "Android" {
            host.call_album_holder("Android_mediastore_holder", method, path);
        }
    }

    /// Processes pending screenshot capture and clears expired media status messages at the start of a frame.
    pub fn process_capture(host: &mut impl MediaCaptureHost) {
        let state = host.capture_state();
        if !state.is_saving_summary && state.capture_active {
            if state.capture_countdown != 0 {
                state.capture_countdown -= 1;
            } else if !state.waiting_for_permissions {
                if let Some(image) = host.viewport_image() {
                    let dir = Self::get_media_storage_path(host);
                    host.make_directory(&dir);
                    let path = format!("{dir}/graphwar_{}.png", host.unix_seconds());
                    let result = host.save_png(&image, &path);
                    let stamp = host.utc_now_text();
                    host.media_log(format!(
                        "[{stamp}] src/graphwar_root_node.rs:939 - saving {path} = {result}."
                    ));
                    Self::publish_media(host, "publish_image_to_album", &path);
                    host.show_save_result(if result == "OK" {
                        path
                    } else {
                        format!("Error saving image {result}")
                    });
                }
                Self::finish_capture(host);
            }
        }

        // Clear the status message strictly after the expiration instant has passed.
        let expires = host.capture_state().clear_media_message_at;
        if expires.is_some_and(|end| host.now() > end) {
            host.clear_message();
            host.capture_state().clear_media_message_at = None;
        }
    }

    /// Captures the previous frame's viewport into the active video encoder before advancing replay ticks.
    pub fn process_video_capture(host: &mut impl VideoCaptureHost) {
        let state = host.capture_state();
        let Some(end) = state.video_end_tick else { return };
        let summary = state.is_saving_summary;
        if summary {
            if !state.capture_active {
                return;
            }
            if state.capture_countdown != 0 {
                state.capture_countdown -= 1;
                return;
            }
            if state.waiting_for_permissions {
                return;
            }
        }

        if let Some(image) = host.viewport_image() {
            if let Err(err) = host.add_video_frame(&image) {
                // Abort cleanly if the viewport was resized mid-recording.
                Self::finish_video(host, format!("Error saving clip {err}."));
                return;
            }
        }
        if host.current_tick() < end {
            if summary {
                host.next_checkpoint();
                host.capture_state().capture_countdown = 1;
            } else {
                host.next_tick();
            }
            return;
        }

        let dir = Self::get_media_storage_path(host);
        host.make_directory(&dir);
        let path = format!("{dir}/graphwar_{}.mp4", host.unix_seconds());
        let result = host.write_video(&path);
        let line = if summary { 1022 } else { 1096 };
        let stamp = host.utc_now_text();
        host.media_log(format!(
            "[{stamp}] src/graphwar_root_node.rs:{line} - saving {path} = {result:?}."
        ));
        Self::publish_media(host, "publish_video_to_album", &path);
        Self::finish_video(host, if result.is_ok() {
            path
        } else {
            format!("Error saving clip {result:?}.")
        });
    }

    fn finish_video(host: &mut impl VideoCaptureHost, message: String) {
        host.capture_state().video_end_tick = None;
        host.drop_writer();
        host.show_save_result(message);
        Self::finish_capture(host);
        if !host.capture_state().is_saving_summary {
            host.set_hidden_muted(false);
        }
        host.capture_state().is_saving_summary = false;
    }

    fn finish_capture(host: &mut impl MediaCaptureHost) {
        host.capture_state().clear_media_message_at = Some(host.now() + std::time::Duration::from_secs(3));
        host.enable_replay_buttons();
        host.capture_state().capture_active = false;
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_root_node__media_path_tests.rs"]
mod media_path_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_root_node__tests.rs"]
mod tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_root_node__t71_tests.rs"]
mod t71_tests;


#[cfg(feature = "gdext-bindings")]
#[macro_use]
mod node_class {
//! Godot `Node` implementation for `GraphwarRootNode`, binding scene screens,
//! UI controllers, live match/replay runtimes, audio, and deferred ad callbacks.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;
use std::sync::mpsc::Receiver;

use godot::classes::{
    Button, Control, DirAccess, DisplayServer, Image, Os,
    Label, LineEdit, Node, ProjectSettings, TextEdit, VBoxContainer,
};
use godot::prelude::*;

#[cfg(not(feature = "player-build"))]
use crate::_scaffold::player_config_file::GodotPlayerConfigEnv;
use crate::_scaffold::player_config_file::GodotPlayerConfigFile;
use crate::button_manager::ButtonManager;
use crate::function_button_manager::FunctionButtonManager;
use crate::graphwar_button::GraphwarButton;
#[cfg(not(feature = "player-build"))]
use crate::graphwar_audio_control::godot_host::{ActiveFunctionSnapshot, AudioPlayedRecord};
use crate::graphwar_audio_control::{godot_host::GodotAudioControl, MUTE_BUTTON_NODE};
use crate::graphwar_backend::{BackendProcessHost, GraphwarBackend};
use crate::graphwar_campaign_control::{
    CampaignLevelNodes, GodotCampaignFileAccess, GraphwarCampaignControl, LiveCampaignControl,
    CAMPAIGN_LEVEL_COUNT,
};
use crate::graphwar_client_connection_handler::ConnectionState;
use crate::graphwar_computer_player_manager::ComputerPlayers;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_function_input::GraphwarFunctionInput;
use crate::graphwar_game_client::GraphwarGameClient;
use crate::graphwar_game_client::live_runtime::team_overview_from;
use crate::graphwar_game_server::ServerThreadConfig;
use crate::graphwar_game_state_manager::{GraphwarGameState, GraphwarGameStateManager};
use crate::graphwar_lan_vbox::RoomSnapshot;
use crate::graphwar_level_manager::GraphwarLevelManager;
use crate::graphwar_lobby_control::godot_host::LiveLobbyControl;
use crate::graphwar_logger::GraphwarLogger;
use crate::graphwar_mode_manager::GraphwarModeManager;
use crate::graphwar_server_broker_handler::{BrokerEndpoint, DEFAULT_BROKER_URL};
#[cfg(not(feature = "player-build"))]
use crate::graphwar_module_container::{self, MODULES};
use crate::graphwar_nodes::GraphwarNodes;
use crate::graphwar_play_screen_control::{
    extract_backend_endgame_data, LivePlayScreenControl,
};
use crate::graphwar_player_config::GraphwarPlayerConfig;
use crate::graphwar_player_screen_control::{
    GodotPlayerScreenHost, GraphwarPlayerScreenControl, SKINS_VBOX,
};
use crate::graphwar_replay_control::{LiveReplayScreenControl, LoadedGame};
use crate::graphwar_replay_player::{GraphwarReplayPlayer, ReplayInjectTarget};
use crate::graphwar_replay_reader::load_game_at;
use crate::graphwar_root_node::{
    screen_swap, process_button_pressed as dispatch_button_pressed,
    process_game_state_transition, AppMode, ButtonCommand,
    CommandBusHost, GameStateTransitionHost, RootControlState,
    Screen,
};
#[cfg(not(feature = "player-build"))]
use crate::graphwar_root_node::ALL_SCREENS;
use crate::graphwar_setup_control::GraphwarSetupControl;
use crate::graphwar_texture_loader::GodotTextureLoader;
use crate::graphwar_tick_handler::GraphwarTickHandler;

#[cfg(not(feature = "player-build"))]
use crate::entity_drawer::EntityDrawer;
use crate::graphwar_ad_switch::GraphwarAdSwitch;
use crate::graphwar_plane::GraphwarPlane;
#[cfg(not(feature = "player-build"))]
use crate::_scaffold::root_wiring::{RootWiring, DEMO_SOLDIERS};
use crate::graphwar_root_node::{MediaCaptureHost, MediaPathHost};

/// Scene node names of the three top-level holder nodes queried during `ready`.
pub const HOLDER_NAMES: [&str; 3] = ["ScreensControl", "IAP_holder", "Ad_holder"];

/// Child class name under `Ad_holder` storing ad-free purchase ownership.
pub const AD_HOLDER_CLASS: &str = crate::graphwar_ad_switch::CLASS;

/// Number of modules registered by `GraphwarGameClient::new`.
#[cfg(not(feature = "player-build"))]
pub const MANAGER_REGISTRATION_COUNT: usize = graphwar_module_container::REGISTRATION_SITES[0].count;

/// Node name of the room setup screen (`GameSetup`).
pub const SETUP_SCREEN_NAME: &str = "GameSetup";

/// Node name of the active match screen (`PlayScreen`).
pub const GAME_SCREEN_NAME: &str = "PlayScreen";

/// Node name of the game board control inside `PlayScreen`.
pub const PLANE_NODE_NAME: &str = "GraphwarPlane";

/// Default viewport dimensions used when instantiating a standalone synthetic scene graph.
pub const VIEWPORT_SIZE: (f32, f32) = (1600.0, 900.0);

pub(super) type ScreenMap = HashMap<String, Gd<Control>>;

/// No-op campaign node sink used when saving progress outside an attached scene tree.
struct NoopCampaignNodes;

impl CampaignLevelNodes for NoopCampaignNodes {
    fn set_level_visible(&mut self, _node_name: &str, _visible: bool) -> Option<()> {
        Some(())
    }
}

/// Deferred runtime operations executed on `GraphwarRootNode` after command dispatch completes.
#[derive(Debug, Clone, PartialEq, Eq)]
enum RootRuntimeOp {
    StartServer,
    ConnectLocalServer,
    SetupLevel(String),
    ConnectRemote(std::net::SocketAddr),
    StopSession,
    ReplayNextCheckpoint,
    ReplayPrevCheckpoint,
    ReplayFirstCheckpoint,
    ReplayTogglePause,
    ReplayPause,
    StartVideo { summary: bool },
    DropVideoWriter,
    PlayScreenQueueRedraw,
    EnableReplayButtons(bool),
    PlaneClearState,
    PlayScreenClearState,
    PlaneQueueRedraw,
    PlaneUpdateEntities,
    SetHiddenMuted(bool),
    SaveGame,
}

/// Drains queued client events directly on `GraphwarGameClient`, cancelling pending bot workers
/// on return to `Setup` and forwarding dev-only observations into the diagnostics sidecar.
pub(super) fn drain_root_client_events(
    root_key: usize,
    is_replay: bool,
    core: &mut GraphwarGameClient,
) {
    #[cfg(feature = "player-build")]
    {
        let _ = root_key;
        while let Some((entry, _)) = core.event_handler.process_next_event_if(|_| true) {
            if !is_replay
                && matches!(
                    entry,
                    GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent {
                        game_state: GraphwarGameState::Setup,
                    })
                )
            {
                core.get_module::<ComputerPlayers>()
                    .borrow_mut()
                    .cancel_pending();
            }
        }
    }
    #[cfg(not(feature = "player-build"))]
    {
        let probe = diag_session_receive_probe(root_key);
        if let Some(probe) = probe {
            probe.during(|| drain_root_client_events_diag(root_key, is_replay, core));
        } else {
            drain_root_client_events_diag(root_key, is_replay, core);
        }
    }
}

/// Runs one 60 Hz catch-up step on `core`, draining events after each tick.
pub(super) fn process_root_client_frame(
    root_key: usize,
    is_replay: bool,
    core: &mut GraphwarGameClient,
) -> u32 {
    core.process_with(|client| {
        #[cfg(not(feature = "player-build"))]
        diag_record_client_tick(root_key);
        drain_root_client_events(root_key, is_replay, client);
    })
    .ticks
}

/// Direct [`ReplayInjectTarget`] wrapper over `GraphwarGameClient` for `GraphwarBackend`.
pub(super) struct RootReplayTarget<'a> {
    pub(super) root_key: usize,
    pub(super) core: &'a mut GraphwarGameClient,
}

impl ReplayInjectTarget for RootReplayTarget<'_> {
    fn dispatch_replay_event(&mut self, ev: &crate::graphwar_game_recorder::EventInfo) {
        #[cfg(not(feature = "player-build"))]
        diag_observe_replay_event(self.root_key, &ev.event);
        self.core.inject_event(ev.event.clone());
    }

    fn process_replay_events(&mut self) {
        drain_root_client_events(self.root_key, true, self.core);
    }

    fn game_state_byte(&self) -> u8 {
        self.core.game_state_byte()
    }

    fn tick_handler_tick(&self) -> u32 {
        self.core.tick_handler_tick()
    }

    fn set_tick_handler_tick(&mut self, tick: u32) {
        self.core.set_tick_handler_tick(tick);
    }

    fn tick_handler_step(&mut self) {
        self.core.tick_handler_step();
        #[cfg(not(feature = "player-build"))]
        diag_record_client_tick(self.root_key);
    }

    fn game_client_step(&mut self) {
        self.core.tick();
        #[cfg(not(feature = "player-build"))]
        diag_record_client_tick(self.root_key);
    }

    fn sync_tick_clock(&mut self) {
        self.core.sync_tick_clock();
    }

    fn tick_handler_base_nanos(&self) -> u32 {
        self.core.tick_handler_base_nanos()
    }

    fn freeze_tick_handler(&mut self) {
        self.core.freeze_tick_handler();
    }

    fn toggle_tick_clock(&mut self) {
        self.core.toggle_tick_clock();
    }
}

/// Connects the live replay and game client event pumps directly to `GraphwarBackend::process`.
struct LiveRootBackendHost {
    root_key: usize,
    is_replay: bool,
    ticks_stepped: u32,
}

impl BackendProcessHost for LiveRootBackendHost {
    fn process_replay_player(
        &mut self,
        player: &mut GraphwarReplayPlayer,
        core: &mut GraphwarGameClient,
    ) {
        player.process(&mut RootReplayTarget {
            root_key: self.root_key,
            core,
        });
    }

    fn process_game_client(&mut self, core: &mut GraphwarGameClient) {
        self.ticks_stepped = process_root_client_frame(self.root_key, self.is_replay, core);
    }
}

/// Buffers state-transition side effects so multiple subsystems are not mutably borrowed simultaneously.
#[derive(Default)]
struct TransitionActions {
    disconnect_reason: Option<String>,
    show_screens: Vec<Screen>,
    show_popups: Vec<Screen>,
    save_game: bool,
    stop_session: bool,
    stop_lan_and_broker: bool,
    plane_clear_state: bool,
    update_endgame_popup: bool,
    disconnected_label: Option<String>,
}

struct TransitionCollector<'a> {
    actions: &'a mut TransitionActions,
    backend: &'a RefCell<GraphwarBackend>,
    campaign_control: Option<&'a RefCell<LiveCampaignControl>>,
}

impl GameStateTransitionHost for TransitionCollector<'_> {
    fn on_show_screen(&mut self, screen: Screen) {
        self.actions.show_screens.push(screen);
    }

    fn on_show_pop_up(&mut self, popup: Screen) {
        self.actions.show_popups.push(popup);
    }

    fn on_check_save_level(&mut self, state: &RootControlState) {
        GraphwarRootNode::check_save_level(
            state, self.backend, self.campaign_control, &mut GodotCampaignFileAccess::new(),
        );
    }

    fn on_stop_client(&mut self) {
        self.actions.stop_session = true;
    }

    fn on_stop_server(&mut self) {
        self.actions.stop_session = true;
    }

    fn on_stop_lan_broadcaster(&mut self) {
        self.actions.stop_lan_and_broker = true;
    }

    fn on_stop_server_broker_handler(&mut self) {
        self.actions.stop_lan_and_broker = true;
    }

    fn on_drop_replay_player(&mut self) {
        self.actions.stop_session = true;
    }

    fn on_plane_clear_state(&mut self) {
        self.actions.plane_clear_state = true;
    }

    fn on_update_end_game_pop_up(&mut self) {
        self.actions.update_endgame_popup = true;
    }

    fn on_save_game(&mut self) {
        self.actions.save_game = true;
    }

    fn on_disconnect_reason(&self) -> Option<String> {
        self.actions.disconnect_reason.clone()
    }

    fn on_set_disconnected_label(&mut self, text: &str) {
        self.actions.disconnected_label = Some(text.to_owned());
    }
}

/// Bridge action record returned from diagnostic command dispatch calls.
#[derive(Debug, Clone, PartialEq, Eq)]
enum AppBridgeAction {
    ShowScreen(&'static str),
    ShowPopUp(&'static str),
    SelectLevel(String),
    StartLevel(String),
    CreateGame,
    ConnectRemote(String),
    StopMatch,
    StartLanAndBroker,
    StopLanAndBroker,
    AddBot(u32),
    ToggleMute(bool),
    ToggleNames(bool),
    ToggleViewFunctions(bool),
    ReplayUpdate,
    PlayReplay(String),
    SyncSetupState,
    BackendButton(String),
}

impl AppBridgeAction {
    fn to_variant_dict(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        match self {
            Self::ShowScreen(screen) => {
                d.set("op", &GString::from("show_screen"));
                d.set("screen", &GString::from(*screen));
            }
            Self::ShowPopUp(popup) => {
                d.set("op", &GString::from("show_pop_up"));
                d.set("popup", &GString::from(*popup));
            }
            Self::SelectLevel(key) => {
                d.set("op", &GString::from("select_level"));
                d.set("key", &GString::from(key.as_str()));
            }
            Self::StartLevel(key) => {
                d.set("op", &GString::from("start_level"));
                d.set("key", &GString::from(key.as_str()));
            }
            Self::CreateGame => {
                d.set("op", &GString::from("create_game"));
            }
            Self::ConnectRemote(addr) => {
                d.set("op", &GString::from("connect_remote"));
                d.set("addr", &GString::from(addr.as_str()));
            }
            Self::StopMatch => {
                d.set("op", &GString::from("stop_match"));
            }
            Self::StartLanAndBroker => {
                d.set("op", &GString::from("start_lan_and_broker"));
            }
            Self::StopLanAndBroker => {
                d.set("op", &GString::from("stop_lan_and_broker"));
            }
            Self::AddBot(strength) => {
                d.set("op", &GString::from("add_bot"));
                d.set("strength", *strength as i64);
            }
            Self::ToggleMute(muted) => {
                d.set("op", &GString::from("toggle_mute"));
                d.set("muted", *muted);
            }
            Self::ToggleNames(show_names) => {
                d.set("op", &GString::from("toggle_names"));
                d.set("show_names", *show_names);
            }
            Self::ToggleViewFunctions(view_functions) => {
                d.set("op", &GString::from("toggle_view_functions"));
                d.set("view_functions", *view_functions);
            }
            Self::ReplayUpdate => {
                d.set("op", &GString::from("replay_update"));
            }
            Self::PlayReplay(path) => {
                d.set("op", &GString::from("play_replay"));
                d.set("path", &GString::from(path.as_str()));
            }
            Self::SyncSetupState => {
                d.set("op", &GString::from("sync_setup_state"));
            }
            Self::BackendButton(cmd) => {
                d.set("op", &GString::from("backend_button"));
                d.set("cmd", &GString::from(cmd.as_str()));
            }
        }
        d
    }
}

/// Populates `JoinLevelPopUp` labels, mode icons, and optional turn-limit text for `level_key`.
fn populate_join_level_popup_nodes(
    screens: &ScreenMap,
    texture_loader: &Rc<RefCell<GodotTextureLoader>>,
    level_manager: &GraphwarLevelManager,
    level_key: &str,
) -> bool {
    let Some(level) = level_manager.get_level_data(level_key) else {
        return false;
    };
    let Some(popup_ctrl) = screens.get(Screen::JoinLevelPopUp.name()) else {
        return false;
    };
    let popup_node = popup_ctrl.clone().upcast::<Node>();

    if let Some(mut title) =
        GraphwarNodes::get_node_by_name_rec::<Label>(popup_node.clone(), "LevelTitleLabel")
    {
        title.set_text(&GString::from(level.title.as_str()));
    }
    if let Some(mut desc) =
        GraphwarNodes::get_node_by_name_rec::<TextEdit>(popup_node.clone(), "LevelDescriptionEdit")
    {
        desc.set_text(&GString::from(level.description.as_str()));
    }

    let (axis_tex, func_tex, turn_tex, time_tex) = {
        let loader = texture_loader.borrow();
        (
            loader.get_axis_mode_texture(level.modes.axis()),
            loader.get_function_mode_texture(level.modes.function()),
            loader.get_turn_mode_texture(level.modes.turn()),
            if level.turn_limit.is_none() {
                loader.get_time_mode_texture(level.modes.time())
            } else {
                None
            },
        )
    };
    if let Some(mut axis_btn) =
        GraphwarNodes::get_node_by_name_rec::<Button>(popup_node.clone(), "AxisModeButton")
    {
        if let Some(tex) = axis_tex.as_ref() {
            axis_btn.set_button_icon(tex);
        }
    }
    if let Some(mut func_btn) =
        GraphwarNodes::get_node_by_name_rec::<Button>(popup_node.clone(), "FunctionModeButton")
    {
        if let Some(tex) = func_tex.as_ref() {
            func_btn.set_button_icon(tex);
        }
    }
    if let Some(mut turn_btn) =
        GraphwarNodes::get_node_by_name_rec::<Button>(popup_node.clone(), "TurnModeButton")
    {
        if let Some(tex) = turn_tex.as_ref() {
            turn_btn.set_button_icon(tex);
        }
    }
    if let Some(mut time_btn) =
        GraphwarNodes::get_node_by_name_rec::<Button>(popup_node, "TimeModeButton")
    {
        match level.turn_limit {
            Some(n) => {
                time_btn.call("set_button_icon", &[Variant::nil()]);
                let text = n.to_string();
                time_btn.set_text(&GString::from(text.as_str()));
            }
            None => {
                if let Some(tex) = time_tex.as_ref() {
                    time_btn.set_button_icon(tex);
                }
                time_btn.set_text(&GString::new());
            }
        }
    }
    true
}

/// Live [`CommandBusHost`] implementation wired to the active `GraphwarRootNode` scene and controllers.
struct LiveCommandBusHost<'a> {
    self_node: Gd<Node>,
    screens: &'a mut ScreenMap,
    iap_holder: Option<Gd<Control>>,
    ad_holder: Option<Gd<Control>>,
    root_key: usize,
    texture_loader: &'a Rc<RefCell<GodotTextureLoader>>,
    level_manager: &'a GraphwarLevelManager,
    player_config: &'a Rc<RefCell<GraphwarPlayerConfig>>,
    backend: &'a Rc<RefCell<GraphwarBackend>>,
    campaign_control: Option<&'a RefCell<LiveCampaignControl>>,
    lobby_control: Option<&'a Rc<RefCell<LiveLobbyControl>>>,
    replay_screen_control: Option<&'a RefCell<LiveReplayScreenControl>>,
    play_screen_control: Option<&'a Rc<RefCell<LivePlayScreenControl>>>,
    audio_control: Option<&'a Rc<RefCell<GodotAudioControl>>>,
    lan_listen_port: u16,
    broker_address: Option<std::net::SocketAddr>,
    from_button_channel: bool,
    live_replay_paused: bool,
    logger: &'a RefCell<GraphwarLogger>,
    actions: Vec<AppBridgeAction>,
    runtime_ops: Vec<RootRuntimeOp>,
}

impl LiveCommandBusHost<'_> {
    fn push_stop_match_once(&mut self) {
        // Coalesce paired `stop_client` and `stop_server` callbacks into a single session teardown.
        if !matches!(self.runtime_ops.last(), Some(RootRuntimeOp::StopSession)) {
            self.runtime_ops.push(RootRuntimeOp::StopSession);
        }
        if !matches!(self.actions.last(), Some(AppBridgeAction::StopMatch)) {
            self.actions.push(AppBridgeAction::StopMatch);
        }
    }
}

#[cfg(feature = "video-codecs")]
use crate::graphwar_video_writer::{FrameFormat, GraphwarVideoWriter};

impl MediaPathHost for GraphwarRootNode {
    fn media_log(&mut self, line: String) {
        self.logger.borrow_mut().log(line);
    }

    fn system_dir(&mut self, dir: i32, shared_storage: bool) -> String {
        let pictures = godot::classes::os::SystemDir::PICTURES;
        debug_assert_eq!(pictures.ord(), dir);
        Os::singleton().get_system_dir_ex(pictures)
            .shared_storage(shared_storage)
            .done()
            .to_string()
    }

    fn utc_now_text(&mut self) -> String {
        chrono::Utc::now().to_string()
    }

    fn os_name(&mut self) -> String {
        Os::singleton().get_name().to_string()
    }

    fn globalize_media_dir(&mut self, path: &str) -> String {
        ProjectSettings::singleton().globalize_path(path).to_string()
    }
}

/// Short-lived proxy adapting `GraphwarRootNode`'s flat control fields to [`MediaCaptureHost`] and [`VideoCaptureHost`].
struct RootCaptureProxy<'a> {
    root: &'a mut GraphwarRootNode,
    state: RootControlState,
}

impl MediaPathHost for RootCaptureProxy<'_> {
    fn media_log(&mut self, line: String) {
        self.root.media_log(line);
    }

    fn system_dir(&mut self, dir: i32, shared_storage: bool) -> String {
        self.root.system_dir(dir, shared_storage)
    }

    fn utc_now_text(&mut self) -> String {
        self.root.utc_now_text()
    }

    fn os_name(&mut self) -> String {
        self.root.os_name()
    }

    fn globalize_media_dir(&mut self, path: &str) -> String {
        self.root.globalize_media_dir(path)
    }
}

impl MediaCaptureHost for RootCaptureProxy<'_> {
    type Image = Gd<Image>;

    fn capture_state(&mut self) -> &mut RootControlState {
        &mut self.state
    }

    fn call_album_holder(&mut self, holder: &str, method: &str, path: &str) {
        let root = self.root.to_gd().upcast::<Node>();
        if let Some(mut node) = GraphwarNodes::get_node_by_name::<Control>(root, holder) {
            node.call_deferred(method, &[path.to_variant()]);
        }
    }

    fn viewport_image(&mut self) -> Option<Self::Image> {
        self.root.viewport_image_live()
    }

    fn make_directory(&mut self, dir: &str) {
        let _ = DirAccess::make_dir_recursive_absolute(dir);
    }

    fn unix_seconds(&mut self) -> u64 {
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs()
    }

    fn save_png(&mut self, image: &Self::Image, path: &str) -> &'static str {
        image.save_png(path).as_str()
    }

    fn show_save_result(&mut self, message: String) {
        self.root.show_save_result_live(message);
    }

    fn enable_replay_buttons(&mut self) {
        if let Some(panel) = self.root.play_screen_control.as_ref() {
            panel.borrow_mut().enable_replay_buttons();
        }
    }

    fn clear_message(&mut self) {
        if let Some(panel) = self.root.play_screen_control.as_ref() {
            panel.borrow_mut().clear_state_live();
        }
    }

    fn now(&self) -> std::time::Instant {
        std::time::Instant::now()
    }
}

impl GraphwarRootNode {
    fn viewport_image_live(&self) -> Option<Gd<Image>> {
        if DisplayServer::singleton().get_name() == "headless" {
            return None;
        }
        self.screens
            .get(Screen::PlayScreen.name())?
            .get_viewport()?
            .get_texture()?
            .get_image()
    }

    fn show_save_result_live(&self, message: String) {
        if let Some(panel) = self.play_screen_control.as_ref() {
            let mut panel = panel.borrow_mut();
            panel.clear_state_live();
            panel.append_debug_text(message);
        }
    }

    fn has_video_writer(&self) -> bool {
        #[cfg(feature = "video-codecs")]
        {
            self.video_writer.is_some()
        }
        #[cfg(not(feature = "video-codecs"))]
        {
            false
        }
    }

    fn take_control_state(&mut self) -> RootControlState {
        #[cfg(feature = "video-codecs")]
        let video_end_tick = self.video_writer.is_some().then_some(self.video_end_tick);
        #[cfg(not(feature = "video-codecs"))]
        let video_end_tick = None;
        RootControlState {
            app_mode: self.app_mode,
            previous_game_state: self.previous_game_state,
            selected_level: self.selected_level.take(),
            is_saving_summary: self.is_saving_summary,
            video_end_tick,
            waiting_for_permissions: self.waiting_for_permissions,
            capture_active: self.capture_countdown.is_some(),
            capture_countdown: self.capture_countdown.unwrap_or(0),
            clear_media_message_at: self.clear_media_message_at,
        }
    }

    fn restore_control_state(&mut self, state: RootControlState) {
        self.app_mode = state.app_mode;
        self.previous_game_state = state.previous_game_state;
        self.selected_level = state.selected_level;
        self.is_saving_summary = state.is_saving_summary;
        self.video_end_tick = state.video_end_tick.unwrap_or(0);
        self.waiting_for_permissions = state.waiting_for_permissions;
        self.capture_countdown = state.capture_active.then_some(state.capture_countdown);
        self.clear_media_message_at = state.clear_media_message_at;
    }

    fn finish_capture_live(&mut self) {
        self.clear_media_message_at =
            Some(std::time::Instant::now() + std::time::Duration::from_secs(3));
        if let Some(panel) = self.play_screen_control.as_ref() {
            panel.borrow_mut().enable_replay_buttons();
        }
        self.capture_countdown = None;
    }

    #[cfg(feature = "video-codecs")]
    fn start_video(&mut self, summary: bool) -> Result<(), &'static str> {
        let image = self.viewport_image_live().ok_or("No viewport image")?;
        let writer = GraphwarVideoWriter::new(image.get_width(), image.get_height(), summary)
            .map_err(|_| "Could not initialize video encoder")?;
        self.video_writer = Some(writer);
        Ok(())
    }

    #[cfg(not(feature = "video-codecs"))]
    fn start_video(&mut self, _summary: bool) -> Result<(), &'static str> {
        Err("Video export requires a build with video-codecs")
    }
}

#[cfg(feature = "video-codecs")]
impl super::VideoCaptureHost for RootCaptureProxy<'_> {
    fn add_video_frame(&mut self, image: &Self::Image) -> std::io::Result<()> {
        let Some(format) = FrameFormat::from_godot(image.get_format().ord()) else {
            return Ok(());
        };
        let writer = self
            .root
            .video_writer
            .as_mut()
            .ok_or_else(|| std::io::Error::other("No video writer"))?;
        writer
            .add_frame(
                format,
                image.get_width() as usize,
                image.get_height() as usize,
                image.get_data().as_slice(),
            )
            .map_err(|_| std::io::Error::other("Viewport dimensions changed"))
    }

    fn current_tick(&self) -> u32 {
        self.root.live_backend_current_tick().unwrap_or(0)
    }

    fn next_checkpoint(&mut self) {
        self.root.replay_next_checkpoint_live();
    }

    fn next_tick(&mut self) {
        self.root.replay_next_tick_live();
    }

    fn write_video(&mut self, path: &str) -> std::io::Result<()> {
        use godot::classes::{file_access::ModeFlags, FileAccess};
        let writer = self
            .root
            .video_writer
            .as_ref()
            .ok_or_else(|| std::io::Error::other("No video writer"))?;
        writer
            .write_video(path, |path, bytes| {
                if let Some(mut file) = FileAccess::open(path, ModeFlags::WRITE) {
                    let _ = file.store_buffer(&PackedByteArray::from(bytes));
                    let error = file.get_error();
                    if error.ord() != 0 {
                        return Err(error.as_str().to_owned());
                    }
                }
                let error = FileAccess::get_open_error();
                if error.ord() == 0 {
                    Ok(())
                } else {
                    Err(error.as_str().to_owned())
                }
            })
            .map_err(std::io::Error::other)
    }

    fn drop_writer(&mut self) {
        self.root.video_writer = None;
    }

    fn set_hidden_muted(&mut self, hidden: bool) {
        if let Some(audio) = self.root.audio_control.as_ref() {
            audio.borrow_mut().set_hidden_muted(hidden);
        }
    }
}

impl CommandBusHost for LiveCommandBusHost<'_> {
    fn on_request_permissions(&mut self) -> bool {
        Os::singleton().request_permissions()
    }

    fn on_play_screen_queue_redraw(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::PlayScreenQueueRedraw);
    }

    fn on_replay_pause(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::ReplayPause);
    }

    fn on_start_video_clip(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::StartVideo { summary: false });
    }

    fn on_start_video_summary(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::StartVideo { summary: true });
    }

    fn on_drop_video_writer(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::DropVideoWriter);
    }

    fn on_video_end_tick(&self, summary: bool) -> Option<u32> {
        let backend = self.backend.borrow();
        if summary {
            backend.replay.as_ref()?.clip_checkpoints.last().copied()
        } else {
            let clock = backend.client.as_ref()?.get_module::<crate::graphwar_tick_handler::GraphwarTickHandler>();
            let tick = clock.borrow().current_tick();
            backend.get_next_clip_checkpoint(tick)
        }
    }

    fn on_show_screen(&mut self, screen: Screen) {
        let writes = GraphwarRootNode::show_screen(
            self.screens, screen.name(), &mut self.ad_holder, self.root_key,
        );
        #[cfg(not(feature = "player-build"))]
        record_root_show_screen(self.root_key, writes, screen.name());
        #[cfg(feature = "player-build")]
        let _ = writes;
        self.actions.push(AppBridgeAction::ShowScreen(screen.name()));
    }
    fn on_show_pop_up(&mut self, popup: Screen) {
        let shown = GraphwarRootNode::show_pop_up(self.screens, popup.name());
        #[cfg(not(feature = "player-build"))]
        record_root_visibility_writes(self.root_key, i64::from(shown));
        #[cfg(feature = "player-build")]
        let _ = shown;
        self.actions.push(AppBridgeAction::ShowPopUp(popup.name()));
    }
    fn on_populate_join_level_popup(&mut self, level_key: &str) {
        populate_join_level_popup_nodes(
            self.screens,
            self.texture_loader,
            self.level_manager,
            level_key,
        );
        self.actions
            .push(AppBridgeAction::SelectLevel(level_key.to_owned()));
    }

    fn on_is_leader_local(&self) -> bool {
        self.backend.borrow().client.as_ref()
            .is_some_and(crate::graphwar_setup_control::GraphwarSetupControl::is_leader_local)
    }

    fn on_start_server(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::StartServer);
    }

    fn on_start_client_to_local_server(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::ConnectLocalServer);
    }

    fn on_setup_level(&mut self, level_key: &str) {
        self.runtime_ops
            .push(RootRuntimeOp::SetupLevel(level_key.to_owned()));
        self.actions
            .push(AppBridgeAction::StartLevel(level_key.to_owned()));
    }

    fn on_read_join_ip_text(&self) -> String {
        let found = if self.self_node.is_inside_tree() {
            GraphwarNodes::get_node_by_name::<LineEdit>(self.self_node.clone(), "JoinIpIpLineEdit")
        } else {
            GraphwarNodes::get_node_by_name_rec::<LineEdit>(
                self.self_node.clone(),
                "JoinIpIpLineEdit",
            )
        };
        found
            .map(|edit| edit.get_text().to_string())
            .unwrap_or_default()
    }

    fn on_start_client_to_remote_server(&mut self, addr: std::net::SocketAddr) {
        self.runtime_ops.push(RootRuntimeOp::ConnectRemote(addr));
        self.actions
            .push(AppBridgeAction::ConnectRemote(addr.to_string()));
    }

    fn on_stop_client(&mut self) {
        self.push_stop_match_once();
    }

    fn on_stop_server(&mut self) {
        self.push_stop_match_once();
    }

    fn on_start_lan_broadcaster(&mut self) {
        let _ = self.backend.borrow_mut().start_lan_broadcaster(self.lan_listen_port);
        self.actions.push(AppBridgeAction::StartLanAndBroker);
    }

    fn on_stop_lan_broadcaster(&mut self) {
        self.backend.borrow_mut().stop_lan_broadcaster();
        if let Some(lobby) = self.lobby_control {
            if !lobby.borrow().show_global() {
                lobby.borrow().lan_vbox().bind_mut().clear_live_rows();
            }
        }
        self.actions.push(AppBridgeAction::StopLanAndBroker);
    }

    fn on_start_server_broker_handler(&mut self) {
        start_broker(self.backend, self.broker_address, self.root_key);
    }

    fn on_stop_server_broker_handler(&mut self) {
        let _ = self.backend.borrow_mut().stop_server_broker_handler();
        if let Some(lobby) = self.lobby_control {
            if lobby.borrow().show_global() {
                lobby.borrow().lan_vbox().bind_mut().clear_live_rows();
            }
        }
    }

    fn on_request_add_bot(&mut self, strength: u32) {
        self.backend.borrow_mut().request_add_bot(strength);
        self.actions.push(AppBridgeAction::AddBot(strength));
        self.actions.push(AppBridgeAction::SyncSetupState);
    }

    fn on_toggle_mute(&mut self) {
        let Some(audio) = self.audio_control else {
            return;
        };
        let next = !audio.borrow().muted;
        audio.borrow_mut().set_muted(next);
        let mut file = GodotPlayerConfigFile::default();
        self.player_config.borrow_mut().set_muted(next, &mut file);
        self.actions.push(AppBridgeAction::ToggleMute(next));
    }

    fn on_toggle_names(&mut self) {
        let show_names = if let Some(psc) = self.play_screen_control {
            psc.borrow_mut().toggle_names()
        } else {
            true
        };
        self.actions.push(AppBridgeAction::ToggleNames(show_names));
    }

    fn on_toggle_view_functions(&mut self) {
        let view_functions = if let Some(psc) = self.play_screen_control {
            psc.borrow_mut().toggle_view_functions()
        } else {
            false
        };
        self.actions
            .push(AppBridgeAction::ToggleViewFunctions(view_functions));
    }

    fn on_replay_update(&mut self) {
        if let Some(replay_ctrl) = self.replay_screen_control {
            replay_ctrl.borrow_mut().update_live();
        }
        self.actions.push(AppBridgeAction::ReplayUpdate);
    }

    fn on_enable_replay_buttons(&mut self) {
        self.runtime_ops
            .push(RootRuntimeOp::EnableReplayButtons(true));
    }

    fn on_disable_replay_buttons(&mut self) {
        self.runtime_ops
            .push(RootRuntimeOp::EnableReplayButtons(false));
    }

    fn on_replay_next_checkpoint(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::ReplayNextCheckpoint);
    }

    fn on_replay_prev_checkpoint(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::ReplayPrevCheckpoint);
    }

    fn on_replay_first_checkpoint(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::ReplayFirstCheckpoint);
    }

    fn on_replay_toggle_pause(&mut self) {
        self.live_replay_paused = !self.live_replay_paused;
        self.runtime_ops.push(RootRuntimeOp::ReplayTogglePause);
    }

    fn on_replay_is_paused(&self) -> bool {
        self.live_replay_paused
    }

    fn on_plane_clear_state(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::PlaneClearState);
    }

    fn on_play_screen_clear_state(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::PlayScreenClearState);
    }

    fn on_plane_queue_redraw(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::PlaneQueueRedraw);
    }

    fn on_plane_update_entities(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::PlaneUpdateEntities);
    }

    fn on_set_hidden_muted(&mut self, hidden: bool) {
        self.runtime_ops.push(RootRuntimeOp::SetHiddenMuted(hidden));
    }

    fn on_save_game(&mut self) {
        self.runtime_ops.push(RootRuntimeOp::SaveGame);
    }

    fn on_check_save_level(&mut self, state: &RootControlState) {
        GraphwarRootNode::check_save_level(
            state, self.backend, self.campaign_control, &mut GodotCampaignFileAccess::new(),
        );
    }

    fn on_enable_play_chat_button(&mut self, enabled: bool) {
        let setup = if self.self_node.is_inside_tree() {
            GraphwarNodes::get_node_by_name::<GraphwarSetupControl>(
                self.self_node.clone(),
                "GraphwarSetupControl",
            )
        } else {
            GraphwarNodes::get_node_by_name_rec::<GraphwarSetupControl>(
                self.self_node.clone(),
                "GraphwarSetupControl",
            )
        };
        if let Some(mut setup) = setup {
            setup.bind_mut().enable_play_chat_button(enabled);
        }
    }

    fn on_setup_clear_state(&mut self) {
        let setup = if self.self_node.is_inside_tree() {
            GraphwarNodes::get_node_by_name::<GraphwarSetupControl>(
                self.self_node.clone(),
                "GraphwarSetupControl",
            )
        } else {
            GraphwarNodes::get_node_by_name_rec::<GraphwarSetupControl>(
                self.self_node.clone(),
                "GraphwarSetupControl",
            )
        };
        if let Some(mut setup) = setup {
            let mut node = setup.bind_mut();
            node.clear_state_live(self.texture_loader);
            node.on_root_session_stopped();
        }
    }

    fn on_log(&mut self, line: u32, message: &str) {
        self.logger.borrow_mut().log(format!(
            "[{}] src/graphwar_root_node.rs:{line} - {message}", chrono::Utc::now()
        ));
    }

    fn on_iap_unlock_skins(&mut self) {
        let holder = self.iap_holder.clone().map(Gd::upcast::<Node>).or_else(|| {
            GraphwarNodes::get_node_by_name_rec::<Node>(self.self_node.clone(), HOLDER_NAMES[1])
        });
        if let Some(mut iap) = holder {
            if iap.has_method("purchase_graphwar_support") {
                iap.call_deferred("purchase_graphwar_support", &[]);
            }
        }
    }

    fn on_backend_button_pressed(&mut self, cmd: &str) {
        if self.from_button_channel
            && matches!(
                cmd,
                "show_local" | "show_global" | "lock_game" | "toggle_chat" | "play_replay"
            )
        {
            return;
        }
        match cmd {
            "start_game" | "fire" => {
                self.backend.borrow_mut().button_pressed(cmd);
            }
            _ => {
                self.actions
                    .push(AppBridgeAction::BackendButton(cmd.to_owned()));
            }
        }
    }
}

/// Short diagnostic tag name for [`ButtonCommand`].
fn button_command_tag(cmd: ButtonCommand<'_>) -> &'static str {
    match cmd {
        ButtonCommand::PlayerSettings => "player_settings",
        ButtonCommand::ExitPlayerSettings => "exit_player_settings",
        ButtonCommand::Campaign => "campaign",
        ButtonCommand::Level(_) => "level",
        ButtonCommand::NextCheckpoint => "next_checkpoint",
        ButtonCommand::Replay => "replay",
        ButtonCommand::PrevCheckpoint => "prev_checkpoint",
        ButtonCommand::AddBot => "add_bot",
        ButtonCommand::JoinIp => "join_ip",
        ButtonCommand::ExitPlay => "exit_play",
        ButtonCommand::AddBotTier(_) => "add_bot_tier",
        ButtonCommand::SaveClip => "save_clip",
        ButtonCommand::PlayPause => "play_pause",
        ButtonCommand::StartLevel => "start_level",
        ButtonCommand::Multiplayer => "multiplayer",
        ButtonCommand::CreateGame => "create_game",
        ButtonCommand::ToggleMute => "toggle_mute",
        ButtonCommand::CancelLevel => "cancel_level",
        ButtonCommand::JoinJoinIp => "join_join_ip",
        ButtonCommand::ToggleNames => "toggle_names",
        ButtonCommand::SaveSummary => "save_summary",
        ButtonCommand::UnlockSkins => "unlock_skins",
        ButtonCommand::ExitCampaign => "exit_campaign",
        ButtonCommand::AskExitPlay => "ask_exit_play",
        ButtonCommand::CancelAddBot => "cancel_add_bot",
        ButtonCommand::ExitLanLobby => "exit_lan_lobby",
        ButtonCommand::CancelJoinIp => "cancel_join_ip",
        ButtonCommand::ExitGameSetup => "exit_game_setup",
        ButtonCommand::OkDisconnected => "ok_disconnected",
        ButtonCommand::SaveScreenshot => "save_screenshot",
        ButtonCommand::CancelExitPlay => "cancel_exit_play",
        ButtonCommand::ExitReplayLobby => "exit_replay_lobby",
        ButtonCommand::CancelConnecting => "cancel_connecting",
        ButtonCommand::ToggleViewFunctions => "toggle_view_functions",
        ButtonCommand::BackendStartGame => "start_game",
        ButtonCommand::BackendFire => "fire",
        ButtonCommand::Unhandled(_) => "unhandled",
    }
}

/// Main scene root `Node` driving UI screens, controllers, and the 60 Hz backend runtime.
#[derive(GodotClass)]
#[class(base = Node)]
pub struct GraphwarRootNode {
    /// Base Godot `Node` handle.
    pub(super) base: Base<Node>,

    /// Live `GraphwarFunctionInput` node inside `PlayScreen`.
    pub(super) function_input: Option<Gd<GraphwarFunctionInput>>,

    /// Live `GraphwarPlane` node inside `PlayScreen`.
    pub(super) play_plane: Option<Gd<GraphwarPlane>>,

    /// In-app purchase holder (`IAP_holder`), ad banner container (`Ad_holder`), and ownership node (`GraphwarAdSwitch`).
    pub(super) iap_holder: Option<Gd<Control>>,
    pub(super) ad_holder: Option<Gd<Control>>,
    pub(super) ad_switch: Option<Gd<GraphwarAdSwitch>>,

    /// Scene-wide button manager forwarding commands to `button_rx`.
    pub(super) button_manager: Option<Rc<RefCell<ButtonManager<Gd<GraphwarButton>>>>>,

    /// Receiver drained each frame in `process` and routed through `process_button_pressed`.
    pub(super) button_rx: Option<Receiver<String>>,

    /// Channel receiving loaded replay events from `ReplayLobby`.
    pub(super) replay_events_rx: Option<Receiver<LoadedGame>>,

    /// Math keypad button manager scoped to `PlayScreen` descendants.
    pub(super) function_button_manager: Option<Rc<RefCell<FunctionButtonManager<Gd<GraphwarButton>, Gd<GraphwarFunctionInput>>>>>,

    /// Screen and popup `Control` nodes collected under `ScreensControl`.
    pub(super) screens: ScreenMap,

    /// Shared backend managing sessions, LAN UDP discovery, and global broker connections.
    pub(crate) backend: Rc<RefCell<GraphwarBackend>>,

    /// Active match HUD and end-game popup controller mounted in `ready`.
    pub(super) play_screen_control: Option<Rc<RefCell<LivePlayScreenControl>>>,

    /// Campaign progress and level-button controller mounted in `ready`.
    pub(super) campaign_control: Option<Rc<RefCell<LiveCampaignControl>>>,

    /// Multiplayer lobby source toggle controller mounted in `ready`.
    pub(super) lobby_control: Option<Rc<RefCell<LiveLobbyControl>>>,

    /// Player customization screen controller mounted in `ready`.
    pub(super) player_screen_control: Option<Rc<RefCell<GraphwarPlayerScreenControl>>>,

    /// Replay browser controller loading replay entries incrementally per frame.
    pub(super) replay_screen_control: Option<Rc<RefCell<LiveReplayScreenControl>>>,

    /// Match audio and mute controller mounted in `ready`.
    pub(super) audio_control: Option<Rc<RefCell<GodotAudioControl>>>,

    /// Currently selected campaign level key (for example, `"level_0"`).
    pub(super) selected_level: Option<String>,

    /// Campaign level metadata table initialized in `init`.
    pub(super) level_manager: GraphwarLevelManager,

    /// Shared texture loader handle initialized in `init`.
    pub(super) texture_loader: Rc<RefCell<GodotTextureLoader>>,

    /// Shared player configuration handle (`user://player.config`) initialized in `init`.
    pub(super) player_config: Rc<RefCell<GraphwarPlayerConfig>>,

    /// Active video encoder while recording a clip or match summary.
    #[cfg(feature = "video-codecs")]
    pub(super) video_writer: Option<GraphwarVideoWriter>,

    /// Remaining frame delay before capturing a screenshot or summary frame.
    pub(super) capture_countdown: Option<u32>,

    /// Deadline after which the media save status message is cleared.
    pub(super) clear_media_message_at: Option<std::time::Instant>,

    /// A direct address bypasses global directory lookup.
    pub(super) broker_address: Option<std::net::SocketAddr>,

    /// Optional crash report collector endpoint parsed from CLI options.
    #[allow(dead_code)]
    pub(super) crash_report_address: Option<std::net::SocketAddr>,

    /// Optional local server listen port requested via `--server-port`.
    pub(super) requested_server_port: Option<u16>,

    /// Target end tick for the active video clip or summary export.
    pub(super) video_end_tick: u32,

    /// Active LAN UDP discovery broadcast/listen port.
    pub(super) lan_listen_port: u16,

    /// Whether a summary video export is currently running.
    pub(super) is_saving_summary: bool,

    /// Whether screenshot or video capture is awaiting an OS permissions callback.
    pub(super) waiting_for_permissions: bool,

    /// Active top-level application mode.
    pub(super) app_mode: AppMode,

    /// Client game state observed on the previous frame.
    pub(super) previous_game_state: Option<GraphwarGameState>,

    /// Shared HTTP debug logger instance also registered as `GLOBAL_LOGGER`.
    pub(super) logger: Rc<RefCell<GraphwarLogger>>,
}

impl GraphwarRootNode {
    #[cfg(feature = "player-build")]
    fn has_demo_wiring(&self) -> bool {
        false
    }

    pub fn get_texture_loader(&self) -> Rc<RefCell<GodotTextureLoader>> {
        Rc::clone(&self.texture_loader)
    }

    pub fn get_player_config(&self) -> Rc<RefCell<GraphwarPlayerConfig>> {
        Rc::clone(&self.player_config)
    }

    pub fn get_graphwar_backend(&self) -> Rc<RefCell<GraphwarBackend>> {
        Rc::clone(&self.backend)
    }

    /// Discovers existing `ScreensControl`, `IAP_holder`, and `Ad_holder` nodes in `main.tscn`, or constructs
    /// a synthetic scene graph when `GraphwarRootNode` is instantiated standalone in tests.
    pub(super) fn ensure_scene_graph(&mut self) -> i64 {
        if !self.screens.is_empty() {
            return self.child_slot_count();
        }

        let self_node = self.to_gd().upcast::<Node>();
        if let Some(existing_screens) =
            GraphwarNodes::get_node_by_name_rec::<Node>(self_node.clone(), HOLDER_NAMES[0])
        {
            self.screens.clear();
            #[cfg(not(feature = "player-build"))]
            self.diag_clear_screen_order();
            for child in existing_screens.get_children().iter_shared() {
                if let Ok(ctrl) = child.try_cast::<Control>() {
                    let name = ctrl.get_name().to_string();
                    #[cfg(not(feature = "player-build"))]
                    if !self.screens.contains_key(&name) {
                        self.diag_push_screen_order(name.clone());
                    }
                    self.screens.insert(name, ctrl);
                }
            }
            self.iap_holder = GraphwarNodes::get_node_by_name_rec::<Control>(
                self_node.clone(),
                HOLDER_NAMES[1],
            );
            self.ad_holder = GraphwarNodes::get_node_by_name_rec::<Control>(
                self_node.clone(),
                HOLDER_NAMES[2],
            );
            self.ad_switch = GraphwarNodes::get_node_by_name_rec::<GraphwarAdSwitch>(
                self_node,
                AD_HOLDER_CLASS,
            );
            return self.child_slot_count();
        }

        #[cfg(not(feature = "player-build"))]
        {
            self.build_synthetic_scene_graph()
        }
        #[cfg(feature = "player-build")]
        {
            self.child_slot_count()
        }
    }

    /// Returns a shared handle to the root texture loader.
    pub fn texture_loader(&self) -> Rc<RefCell<GodotTextureLoader>> {
        self.get_texture_loader()
    }

    /// Returns a shared handle to the root player configuration.
    pub fn player_config(&self) -> Rc<RefCell<GraphwarPlayerConfig>> {
        self.get_player_config()
    }

    /// Returns a shared handle to the active `PlayScreen` HUD controller, if mounted.
    pub fn play_screen_control(&self) -> Option<Rc<RefCell<LivePlayScreenControl>>> {
        self.play_screen_control.clone()
    }

    /// Returns a shared handle to the audio controller, if mounted.
    pub fn audio_control(&self) -> Option<Rc<RefCell<GodotAudioControl>>> {
        self.audio_control.clone()
    }

    /// Mounts `LivePlayScreenControl` and the live `GraphwarPlane` drawers when `PlayScreen` is present.
    pub(super) fn mount_play_screen_control_if_present(&mut self) {
        if self.play_screen_control.is_some() || self.has_demo_wiring() {
            return;
        }
        let Some(play_screen) = self.screens.get(Screen::PlayScreen.name()).cloned() else {
            return;
        };
        if let Some(mut plane) = GraphwarNodes::get_node_by_name_rec::<crate::graphwar_plane::GraphwarPlane>(
            play_screen.clone().upcast::<Node>(),
            "GraphwarPlane",
        ) {
            plane.bind_mut().mount_live_drawers();
            self.play_plane = Some(plane);
        }
        let self_node = self.to_gd().upcast::<Node>();
        if let Some(ctrl) = LivePlayScreenControl::mount_live_rc(
            self_node,
            &self.backend,
            self.texture_loader.clone(),
        ) {
            self.play_screen_control = Some(ctrl);
        }
    }

    /// Mounts `GodotAudioControl`, binds `MuteButton`, and applies the persisted mute setting.
    pub(super) fn mount_audio_control_if_present(&mut self) {
        if self.audio_control.is_some() || self.has_demo_wiring() {
            return;
        }
        if !self.screens.contains_key(Screen::PlayScreen.name()) {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        let button = GraphwarNodes::get_node_by_name_rec::<Button>(self_node.clone(), MUTE_BUTTON_NODE);
        let audio = GodotAudioControl::new(
            Some(&mut self.backend.borrow_mut()),
            self_node,
            self.texture_loader.clone(),
            button,
            None,
        );
        let audio = self.audio_control.insert(audio);
        audio.borrow_mut().set_muted(self.player_config.borrow().muted);
    }

    fn pump_audio_frame(&mut self) {
        if let Some(audio) = &self.audio_control {
            #[cfg(not(feature = "player-build"))]
            {
                let (audio_tick, manual_funcs) = self.diag_audio_snapshot();
                let mut played = Vec::new();
                {
                    let backend = self.backend.borrow();
                    audio.borrow_mut().process(
                        &backend,
                        (!backend.has_client() || !manual_funcs.is_empty()).then_some(audio_tick),
                        &manual_funcs,
                        &mut played,
                    );
                }
                if !played.is_empty() {
                    self.diag_extend_audio_plays(played);
                }
            }
            #[cfg(feature = "player-build")]
            {
                let mut played = Vec::new();
                audio
                    .borrow_mut()
                    .process(&self.backend.borrow(), None, &[], &mut played);
            }
        }
    }

    /// Mounts `LiveCampaignControl` and loads unlocked campaign level visibility from disk.
    pub(super) fn mount_campaign_control_if_present(&mut self) {
        if self.campaign_control.is_some() {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        if GraphwarNodes::get_node_by_name_rec::<Button>(self_node.clone(), "level_0").is_none()
        {
            return;
        }
        let ctrl = Rc::new(RefCell::new(LiveCampaignControl::new_live(self_node)));
        ctrl.borrow_mut().load_current_level_from_disk();
        self.campaign_control = Some(ctrl);
    }

    /// Populates `VersionLabel` on the main menu with the compiled game version string.
    pub(super) fn apply_version_label_if_present(&self) {
        let self_node = self.to_gd().upcast::<Node>();
        let Some(mut label) =
            GraphwarNodes::get_node_by_name_rec::<Label>(self_node, "VersionLabel")
        else {
            return;
        };
        let version = crate::graphwar_version::graphwar_version_get_full_version();
        label.set_text(&GString::from(&version));
    }

    /// Mounts `LiveLobbyControl` binding the LAN/global lobby source buttons.
    pub(super) fn mount_lobby_control_if_present(&mut self) {
        if self.lobby_control.is_some() || self.has_demo_wiring() {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        let Some(ctrl) = LiveLobbyControl::new(self_node) else {
            return;
        };
        self.lobby_control = Some(ctrl);
    }

    /// Mounts `LiveReplayScreenControl` for incremental replay browser loading.
    pub(super) fn mount_replay_screen_if_present(&mut self) {
        if self.replay_screen_control.is_some() || self.has_demo_wiring() {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        let Some((ctrl, events_rx)) = LiveReplayScreenControl::mount(&self_node) else {
            return;
        };
        #[cfg(not(feature = "player-build"))]
        {
            let path_rx = ctrl.borrow().install_path_channel();
            self.diag_set_replay_path_rx(path_rx);
        }
        self.replay_screen_control = Some(ctrl);
        self.replay_events_rx = Some(events_rx);
    }

    /// Resolves the live `GraphwarSetupControl` node directly from the scene tree.
    pub(super) fn find_setup_control(&self) -> Option<Gd<GraphwarSetupControl>> {
        if self.has_demo_wiring() {
            return None;
        }
        let self_node = self.to_gd().upcast::<Node>();
        if self_node.is_inside_tree() {
            GraphwarNodes::get_node_by_name::<GraphwarSetupControl>(
                self_node,
                "GraphwarSetupControl",
            )
        } else {
            GraphwarNodes::get_node_by_name_rec::<GraphwarSetupControl>(
                self_node,
                "GraphwarSetupControl",
            )
        }
    }

    /// Converts a discovered room snapshot into a Godot `VarDictionary` for inspection.
    fn room_snapshot_to_dict(
        sender_addr: std::net::SocketAddr,
        snap: &RoomSnapshot,
    ) -> VarDictionary {
        let mut d = VarDictionary::new();
        d.set("room_name", &GString::from(snap.room_name.as_str()));
        d.set("game_state", &GString::from("Setup"));
        d.set("current_player_count", i64::from(snap.current_player_count));
        d.set("players", i64::from(snap.current_player_count));
        let addr_str = snap
            .address
            .map(|a| a.to_string())
            .unwrap_or_else(|| sender_addr.to_string());
        d.set("address", &GString::from(addr_str.as_str()));
        d.set(
            "sender_address",
            &GString::from(sender_addr.to_string().as_str()),
        );
        d.set("axis_mode", &GString::from(snap.axis_mode.as_str()));
        d.set("function_mode", &GString::from(snap.function_mode.as_str()));
        d.set("turn_mode", &GString::from(snap.turn_mode.as_str()));
        d.set("time_mode", &GString::from(snap.time_mode.as_str()));
        d.set("locked", snap.locked);
        d
    }

    /// Dispatches a button command through the 39 + 2 command bus and applies resulting runtime operations.
    pub(super) fn dispatch_command_collecting_actions(
        &mut self,
        cmd: &str,
        from_button_channel: bool,
    ) -> VarArray {
        self.ensure_scene_graph();
        if cmd.is_empty() {
            return VarArray::new();
        }
        let self_node = self.to_gd().upcast::<Node>();
        let lan_listen_port = self.lan_listen_port;
        let live_replay_paused = self.backend.borrow().is_paused();
        let root_key = self.base.obj_sys() as usize;
        let mut state = self.take_control_state();
        let (matched_tag, actions, runtime_ops) = {
            let mut host = LiveCommandBusHost {
                self_node,
                screens: &mut self.screens,
                iap_holder: self.iap_holder.clone(),
                ad_holder: self.ad_holder.clone(),
                root_key,
                texture_loader: &self.texture_loader,
                level_manager: &self.level_manager,
                player_config: &self.player_config,
                backend: &self.backend,
                campaign_control: self.campaign_control.as_deref(),
                lobby_control: self.lobby_control.as_ref(),
                replay_screen_control: self.replay_screen_control.as_deref(),
                play_screen_control: self.play_screen_control.as_ref(),
                audio_control: self.audio_control.as_ref(),
                lan_listen_port,
                broker_address: self.broker_address,
                from_button_channel,
                live_replay_paused,
                logger: &self.logger,
                actions: Vec::new(),
                runtime_ops: Vec::new(),
            };
            let matched = dispatch_button_pressed(&mut state, &mut host, cmd);
            (button_command_tag(matched), host.actions, host.runtime_ops)
        };
        self.restore_control_state(state);
        #[cfg(not(feature = "player-build"))]
        self.diag_set_last_command(matched_tag);
        #[cfg(feature = "player-build")]
        let _ = matched_tag;
        self.apply_runtime_ops(runtime_ops);

        let mut out = VarArray::new();
        for action in actions {
            out.push(&action.to_variant_dict());
        }
        out
    }

    /// Shows `queried` exclusively while hiding all other screens and scheduling deferred ad-view transitions.
    fn show_screen(
        screens: &mut ScreenMap,
        queried: &str,
        ad_holder: &mut Option<Gd<Control>>,
        root_key: usize,
    ) -> i64 {
        #[cfg(feature = "player-build")]
        let _ = root_key;
        let mut writes = 0;
        for (name, node) in screens {
            let play_visible = name == GAME_SCREEN_NAME && node.is_visible();
            let swap = screen_swap(name, queried, ad_holder.is_some(), play_visible);
            if let (Some(method), Some(holder)) = (swap.deferred_method(), ad_holder.as_mut()) {
                if holder.has_method(method) {
                    holder.call_deferred(method, &[]);
                }
                #[cfg(not(feature = "player-build"))]
                record_root_deferred(root_key, method);
            }
            if let Some(visible) = swap.visible() {
                node.set_visible(visible);
                writes += 1;
            }
        }
        writes
    }

    /// Makes the named overlay popup visible without hiding underlying screens.
    fn show_pop_up(screens: &mut ScreenMap, name: &str) -> bool {
        let Some(node) = screens.get_mut(name) else { return false };
        node.set_visible(true);
        true
    }

    fn switch_to(&mut self, name: &str) -> i64 {
        let root_key = self.base.obj_sys() as usize;
        let writes = Self::show_screen(
            &mut self.screens, name, &mut self.ad_holder, root_key,
        );
        #[cfg(not(feature = "player-build"))]
        record_root_show_screen(root_key, writes, name);
        writes
    }

    fn open_popup(&mut self, name: &str) -> bool {
        let shown = Self::show_pop_up(&mut self.screens, name);
        #[cfg(not(feature = "player-build"))]
        record_root_visibility_writes(self.base.obj_sys() as usize, i64::from(shown));
        shown
    }

    fn set_disconnected_label_text(&mut self, reason: &str) {
        #[cfg(not(feature = "player-build"))]
        self.diag_set_last_disconnect_reason(reason);
        if let Some(popup) = self.screens.get(Screen::DisconnectedPopUp.name()).cloned() {
            if let Some(mut label) =
                GraphwarNodes::get_node_by_name_rec::<Label>(popup.upcast::<Node>(), "DisconnectedLabel")
            {
                label.set_text(&GString::from(reason));
            }
        }
    }

    fn clear_plane_state(&mut self) {
        if let Some(plane) = &mut self.play_plane {
            plane.bind_mut().clear_state();
        }
    }

    fn clear_live_play_visuals(&mut self) {
        self.clear_plane_state();
        if let Some(plane) = &mut self.play_plane {
            let mut drawer = plane.bind().entity_drawer();
            drawer.bind_mut().clear_live_nodes();
        }
        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().reset_for_match();
        }
    }

    fn discard_video(&mut self) {
        #[cfg(feature = "video-codecs")]
        {
            self.video_writer = None;
        }
        self.video_end_tick = 0;
        if self.is_saving_summary {
            self.capture_countdown = None;
            self.is_saving_summary = false;
        }
    }

    fn live_backend_current_tick(&self) -> Option<u32> {
        let backend = self.backend.borrow();
        let client = backend.client.as_ref()?;
        Some(client.get_module::<GraphwarTickHandler>().borrow().current_tick())
    }

    fn live_backend_game_state(&self) -> Option<GraphwarGameState> {
        let backend = self.backend.borrow();
        let client = backend.client.as_ref()?;
        Some(
            client
                .get_module::<GraphwarGameStateManager>()
                .borrow()
                .game_state(),
        )
    }

    fn save_live_game(&self) {
        let recorder = {
            let backend = self.backend.borrow();
            if backend.is_replay_active() {
                return;
            }
            let Some(client) = backend.client.as_ref() else {
                return;
            };
            client.get_module::<crate::graphwar_game_recorder::GraphwarGameRecorder>()
        };
        recorder
            .borrow_mut()
            .save_game(&crate::_scaffold::replay_store::GameFiles);
    }

    fn replay_first_checkpoint_live(&self) {
        let root_key = self.base.obj_sys() as usize;
        self.backend
            .borrow_mut()
            .go_to_first_replay_checkpoint(|core| RootReplayTarget { root_key, core });
    }

    fn replay_next_checkpoint_live(&self) {
        let root_key = self.base.obj_sys() as usize;
        self.backend
            .borrow_mut()
            .go_to_next_replay_checkpoint(|core| RootReplayTarget { root_key, core });
    }

    fn replay_prev_checkpoint_live(&self) {
        let root_key = self.base.obj_sys() as usize;
        self.backend
            .borrow_mut()
            .go_to_previous_replay_checkpoint(|core| RootReplayTarget { root_key, core });
    }

    #[cfg(feature = "video-codecs")]
    fn replay_next_tick_live(&self) {
        let root_key = self.base.obj_sys() as usize;
        self.backend
            .borrow_mut()
            .advance_replay_tick(|core| RootReplayTarget { root_key, core });
    }

    fn wait_failed(root_key: usize, core: &GraphwarGameClient) -> bool {
        #[cfg(not(feature = "player-build"))]
        if !diag_session_request_player(root_key) {
            return true;
        }
        #[cfg(feature = "player-build")]
        let _ = root_key;
        matches!(
            core.get_connection_state(),
            ConnectionState::Disconnected | ConnectionState::Failed
        ) || core
            .get_module::<GraphwarGameStateManager>()
            .borrow()
            .disconnection_reason
            .is_some()
    }

    fn process_wait_frame(root_key: usize, core: &mut GraphwarGameClient) -> bool {
        if Self::wait_failed(root_key, core) {
            return false;
        }
        process_root_client_frame(root_key, false, core) == 0 || !Self::wait_failed(root_key, core)
    }

    fn stop_live_session(&mut self) {
        self.discard_video();
        {
            let mut backend = self.backend.borrow_mut();
            if let Some(client) = backend.client.as_ref() {
                client
                    .get_module::<ComputerPlayers>()
                    .borrow_mut()
                    .cancel_pending();
            }
            backend.stop_client();
            backend.stop_server();
            let _ = backend.clear_live_lan_room_info();
        }
        #[cfg(not(feature = "player-build"))]
        self.diag_clear_session();
        if let Some(mut setup) = self.find_setup_control() {
            setup.bind_mut().on_root_session_stopped();
        }
        #[cfg(not(feature = "player-build"))]
        self.diag_clear_manual_audio_functions();
        if let Some(audio) = &self.audio_control {
            let mut a = audio.borrow_mut();
            a.stop_all();
            a.set_hidden_muted(false);
        }
        self.clear_live_play_visuals();
        self.previous_game_state = None;
    }

    fn diagnostic_campaign_seed(&self, level_idx: usize) -> Option<[u8; 32]> {
        let clamped = (level_idx as u64).min((CAMPAIGN_LEVEL_COUNT as u64).saturating_sub(1));
        let base = 0x9e37_79b9u64.wrapping_mul(clamped + 1) & 0xffff_ffff;
        let deterministic = godot::classes::Os::singleton()
            .get_cmdline_user_args()
            .as_slice()
            .iter()
            .any(|a| {
                let s = a.to_string();
                s == "--selftest" || s == "--dump-tree" || s.starts_with("--shots=")
            });
        deterministic.then(|| {
            let mut seed = [0u8; 32];
            for chunk in seed.chunks_exact_mut(8) {
                chunk.copy_from_slice(&base.to_le_bytes());
            }
            seed
        })
    }

    fn start_live_campaign_level(&mut self, level_key: &str) -> bool {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        self.mount_audio_control_if_present();
        self.mount_campaign_control_if_present();

        let Some(level_idx) = GraphwarCampaignControl::get_level_as_int(level_key) else {
            return false;
        };
        self.stop_live_session();
        self.app_mode = AppMode::Campaign;
        self.selected_level = Some(level_key.to_owned());

        let cfg = ServerThreadConfig {
            room_name: format!("Level {level_idx}"),
            seed: self.diagnostic_campaign_seed(level_idx as usize),
            virtual_clock: false,
            ..ServerThreadConfig::default()
        };
        let root_key = self.base.obj_sys() as usize;
        let connected = {
            let mut backend = self.backend.borrow_mut();
            backend.start_server(self.requested_server_port, cfg);
            let mut connected = false;
            backend.start_client_to_local_server(|addr, config| {
                connected = true;
                let mut client = GraphwarGameClient::new(Some(addr), Some(config));
                client.start_game_recorder();
                client.connect();
                client
            });
            if !connected {
                backend.stop_server();
            }
            connected
        };
        if !connected {
            return false;
        }
        #[cfg(not(feature = "player-build"))]
        self.diag_attach_live_session(true);

        let ready = self
            .backend
            .borrow_mut()
            .setup_level(level_key, |core| Self::process_wait_frame(root_key, core));
        if !ready {
            {
                let mut backend = self.backend.borrow_mut();
                if let Some(client) = backend.client.as_ref() {
                    client
                        .get_module::<ComputerPlayers>()
                        .borrow_mut()
                        .cancel_pending();
                }
                backend.stop_client();
                backend.stop_server();
            }
            #[cfg(not(feature = "player-build"))]
            self.diag_clear_session();
            return false;
        }

        {
            let mut backend = self.backend.borrow_mut();
            let _ = backend.clear_live_lan_room_info();
        }
        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().disable_replay_buttons();
        }
        if let Some(mut setup) = self.find_setup_control() {
            setup.bind_mut().enable_play_chat_button(false);
        }
        true
    }

    fn start_live_host_session(&mut self) -> bool {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        self.mount_audio_control_if_present();

        self.stop_live_session();
        self.app_mode = AppMode::Multiplayer;
        self.selected_level = None;

        let connected = {
            let mut backend = self.backend.borrow_mut();
            backend.start_server(self.requested_server_port, ServerThreadConfig::default());
            let mut connected = false;
            backend.start_client_to_local_server(|addr, config| {
                connected = true;
                let mut client = GraphwarGameClient::new(Some(addr), Some(config));
                client.start_game_recorder();
                client.connect();
                client
            });
            if !connected {
                backend.stop_server();
            }
            connected
        };
        if !connected {
            return false;
        }
        #[cfg(not(feature = "player-build"))]
        self.diag_attach_live_session(true);

        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().disable_replay_buttons();
        }
        if let Some(mut setup) = self.find_setup_control() {
            setup.bind_mut().enable_play_chat_button(true);
        }
        true
    }

    /// Connects a new client to a remote room server selected from the lobby list.
    pub(crate) fn process_join_button_pressed(&mut self, addr: std::net::SocketAddr) {
        self.start_live_remote_session(addr, true);
    }

    fn start_live_remote_session(&mut self, addr: std::net::SocketAddr, request_player: bool) {
        self.backend
            .borrow_mut()
            .start_client_to_remote_server(&addr, |endpoint, config| {
                let mut client = GraphwarGameClient::new(Some(endpoint), Some(config));
                client.start_game_recorder();
                client.connect();
                client
            });
        #[cfg(not(feature = "player-build"))]
        self.diag_attach_live_session(request_player);
        #[cfg(feature = "player-build")]
        let _ = request_player;

        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().disable_replay_buttons();
        }
        if let Some(mut setup) = self.find_setup_control() {
            setup.bind_mut().enable_play_chat_button(true);
        }
    }

    pub(super) fn start_live_replay_events(&mut self, events: LoadedGame, path: Option<String>) -> bool {
        self.ensure_scene_graph();
        self.mount_play_screen_control_if_present();
        self.mount_audio_control_if_present();

        if self.backend.borrow().is_replay_active() {
            self.clear_live_play_visuals();
        } else {
            self.stop_live_session();
        }
        self.app_mode = AppMode::Replay;
        self.selected_level = None;
        #[cfg(not(feature = "player-build"))]
        {
            if let Some(p) = &path {
                self.diag_set_last_selected_replay_path(p);
            }
            self.diag_init_replay_session();
        }
        #[cfg(feature = "player-build")]
        let _ = path;

        let root_key = self.base.obj_sys() as usize;
        let (paused, cur_state) = {
            let mut backend = self.backend.borrow_mut();
            backend.start_client_to_replay(events, |core| RootReplayTarget { root_key, core });
            let _ = backend.clear_live_lan_room_info();
            let paused = backend.is_paused();
            let cur_state = backend.client.as_ref().map(|c| {
                c.get_module::<GraphwarGameStateManager>()
                    .borrow()
                    .game_state()
            });
            (paused, cur_state)
        };
        if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().enable_replay_buttons();
        }
        if let Some(mut setup) = self.find_setup_control() {
            setup.bind_mut().enable_play_chat_button(false);
        }
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_hidden_muted(paused);
        }

        self.previous_game_state = cur_state;
        self.switch_to(Screen::PlayScreen.name());
        self.sync_live_client_to_scene();
        true
    }

    fn start_live_replay_path(&mut self, path: &str) -> bool {
        let global = ProjectSettings::singleton()
            .globalize_path(&GString::from(path))
            .to_string();
        let Ok(bytes) = std::fs::read(&global).or_else(|_| std::fs::read(path)) else {
            return false;
        };
        let Ok(events) = load_game_at(&global, &bytes) else {
            return false;
        };
        self.start_live_replay_events(events, Some(path.to_owned()))
    }

    fn apply_runtime_ops(&mut self, ops: Vec<RootRuntimeOp>) {
        let mut wants_start_server = false;
        let mut wants_connect_local = false;
        let mut setup_level_key: Option<String> = None;

        for op in ops {
            match op {
                RootRuntimeOp::StartServer => {
                    wants_start_server = true;
                }
                RootRuntimeOp::ConnectLocalServer => {
                    wants_connect_local = true;
                }
                RootRuntimeOp::SetupLevel(key) => {
                    setup_level_key = Some(key);
                }
                RootRuntimeOp::ConnectRemote(addr) => {
                    self.start_live_remote_session(addr, true);
                }
                RootRuntimeOp::StopSession => {
                    self.stop_live_session();
                }
                RootRuntimeOp::StartVideo { summary } => {
                    if let Err(reason) = self.start_video(summary) {
                        self.video_end_tick = 0;
                        self.is_saving_summary = false;
                        self.show_save_result_live(reason.to_owned());
                        self.finish_capture_live();
                        return;
                    }
                }
                RootRuntimeOp::DropVideoWriter => self.discard_video(),
                RootRuntimeOp::ReplayPause => {
                    self.backend.borrow_mut().pause_replay();
                }
                RootRuntimeOp::PlayScreenQueueRedraw => {
                    if let Some(screen) = self.screens.get_mut(Screen::PlayScreen.name()) {
                        screen.queue_redraw();
                    }
                }
                RootRuntimeOp::ReplayNextCheckpoint => {
                    self.replay_next_checkpoint_live();
                    self.sync_live_client_to_scene();
                }
                RootRuntimeOp::ReplayFirstCheckpoint => {
                    self.replay_first_checkpoint_live();
                }
                RootRuntimeOp::ReplayPrevCheckpoint => {
                    self.replay_prev_checkpoint_live();
                    self.sync_live_client_to_scene();
                }
                RootRuntimeOp::ReplayTogglePause => {
                    let paused = {
                        let mut backend = self.backend.borrow_mut();
                        backend.toggle_replay_pause();
                        backend.is_paused()
                    };
                    if let Some(audio) = &self.audio_control {
                        audio.borrow_mut().set_hidden_muted(paused);
                    }
                    self.sync_live_client_to_scene();
                }
                RootRuntimeOp::EnableReplayButtons(enabled) => {
                    if let Some(psc) = &self.play_screen_control {
                        psc.borrow_mut().set_replay_buttons(enabled);
                    }
                }
                RootRuntimeOp::PlaneClearState => {
                    self.clear_plane_state();
                }
                RootRuntimeOp::PlayScreenClearState => {
                    if let Some(psc) = &self.play_screen_control {
                        psc.borrow_mut().reset_for_match();
                    }
                }
                RootRuntimeOp::PlaneQueueRedraw => {
                    if let Some(plane) = &mut self.play_plane {
                        plane.queue_redraw();
                    }
                }
                RootRuntimeOp::PlaneUpdateEntities => {
                    if let Some(plane) = &mut self.play_plane {
                        plane.bind_mut().update_entities();
                    }
                }
                RootRuntimeOp::SetHiddenMuted(hidden) => {
                    if let Some(audio) = &self.audio_control {
                        audio.borrow_mut().set_hidden_muted(hidden);
                    }
                }
                RootRuntimeOp::SaveGame => {
                    self.save_live_game();
                }
            }
        }

        if let Some(level_key) = setup_level_key {
            let _ = self.start_live_campaign_level(&level_key);
        } else if wants_start_server && wants_connect_local {
            let _ = self.start_live_host_session();
        }
    }

    fn populate_live_endgame_popup(&mut self) {
        let Some(psc) = self.play_screen_control.clone() else {
            return;
        };
        let Some(data) = extract_backend_endgame_data(&self.backend.borrow()) else {
            return;
        };
        let _ = psc.borrow().update_end_game_pop_up_from_data(data);
    }

    fn sync_live_client_to_scene(&mut self) {
        let Some((now_tick, is_replay, axis_mode, overview)) = ({
            let backend = self.backend.borrow();
            backend.client.as_ref().map(|client| {
                (
                    client
                        .get_module::<GraphwarTickHandler>()
                        .borrow()
                        .current_tick(),
                    backend.replay.is_some(),
                    client.get_module::<GraphwarModeManager>().borrow().axis_mode,
                    team_overview_from(client).packed(),
                )
            })
        }) else {
            return;
        };

        // Update board transform and the five drawing layers (Axis, Obstacle, Entity, Function, Effect).
        if let Some(plane) = &mut self.play_plane {
            let mirror_x = crate::entity_drawer::team_mirror(overview);
            {
                let mut board = plane.bind_mut();
                board.begin_live_frame(mirror_x);
                board.set_axis_mode(i64::from(axis_mode.as_u8()));
            }
            plane.bind_mut().feed_and_sync_transform();
        }

        if let Some(play_node) = self.screens.get(GAME_SCREEN_NAME).cloned() {
            if let Some(mut fire_btn) = GraphwarNodes::get_node_by_name_rec::<Button>(
                play_node.upcast::<Node>(),
                "FireButton",
            ) {
                fire_btn.set_disabled(is_replay);
            }
        }

        // Update PlayScreen HUD controls (Timer, ViewFunctions, PlayPause, YButton) without holding backend borrows across Godot FFI.
        if let Some(psc) = self.play_screen_control.clone() {
            let snap = {
                let backend = self.backend.borrow();
                psc.borrow().snapshot_for_backend(&backend)
            };
            let _ = psc.borrow_mut().process_snapshot(&snap);
        }

        // Drain queued audio events once per frame.
        #[cfg(not(feature = "player-build"))]
        self.diag_set_audio_tick(now_tick);
        #[cfg(feature = "player-build")]
        let _ = now_tick;
        self.pump_audio_frame();
    }

    pub(super) fn pump_live_backend_frame(&mut self) -> u32 {
        let root_key = self.base.obj_sys() as usize;
        let is_replay = self.backend.borrow().is_replay_active();
        let mut host = LiveRootBackendHost {
            root_key,
            is_replay,
            ticks_stepped: 0,
        };
        let _steps = self.backend.borrow_mut().process(&mut host);
        let ticks_stepped = host.ticks_stepped;
        #[cfg(not(feature = "player-build"))]
        self.diag_record_backend_pump(ticks_stepped);

        if let Some(replay_ctrl) = self.replay_screen_control.clone() {
            replay_ctrl.borrow_mut().process_live(&self.texture_loader);
        }

        let (current_state, disconnect_reason) = {
            let backend = self.backend.borrow();
            match backend.client.as_ref() {
                Some(client) => {
                    let gsm = client.get_module::<GraphwarGameStateManager>();
                    let gsm = gsm.borrow();
                    (Some(gsm.game_state()), gsm.disconnection_reason.clone())
                }
                None => (None, None),
            }
        };
        let mut collector = TransitionActions {
            disconnect_reason,
            ..TransitionActions::default()
        };
        let mut state = self.take_control_state();
        let transitioned = process_game_state_transition(
            &mut state,
            &mut TransitionCollector {
                actions: &mut collector,
                backend: &self.backend,
                campaign_control: self.campaign_control.as_deref(),
            },
            current_state,
        );
        self.restore_control_state(state);
        if transitioned {
            if collector.plane_clear_state {
                self.clear_plane_state();
            }
            if collector.update_endgame_popup {
                self.populate_live_endgame_popup();
            }
            if collector.save_game {
                self.save_live_game();
            }
            if let Some(reason) = collector.disconnected_label {
                self.set_disconnected_label_text(&reason);
            }
            if collector.stop_session {
                self.stop_live_session();
            }
            if collector.stop_lan_and_broker {
                let mut backend = self.backend.borrow_mut();
                backend.stop_lan_broadcaster();
                let _ = backend.stop_server_broker_handler();
            }
            for scr in collector.show_screens {
                self.switch_to(scr.name());
            }
            for pop in collector.show_popups {
                self.open_popup(pop.name());
            }
        }

        if self.backend.borrow().has_client() {
            self.sync_live_client_to_scene();
        } else if let Some(audio) = &self.audio_control {
            #[cfg(not(feature = "player-build"))]
            let has_funcs = self.diag_has_manual_audio_functions();
            #[cfg(feature = "player-build")]
            let has_funcs = false;
            let needs_pump = {
                let a = audio.borrow();
                a.pending() > 0 || has_funcs || a.has_active_humm_players()
            };
            if needs_pump {
                #[cfg(not(feature = "player-build"))]
                if has_funcs {
                    self.diag_inc_audio_tick();
                }
                self.pump_audio_frame();
            }
        }

        ticks_stepped
    }

    /// Mounts `GraphwarPlayerScreenControl`, loads cosmetic item grids, and connects `IAP_holder` signals.
    pub(super) fn mount_player_screen_if_present(&mut self) {
        if self.player_screen_control.is_some() {
            return;
        }
        let self_node = self.to_gd().upcast::<Node>();
        if GraphwarNodes::get_node_by_name_rec::<VBoxContainer>(self_node.clone(), SKINS_VBOX)
            .is_none()
        {
            return;
        }
        let psc = GraphwarPlayerScreenControl::bind(self_node.clone(), self.player_config.clone());
        {
            let mut ctrl = psc.borrow_mut();
            let mut host = GodotPlayerScreenHost::new(&ctrl, Some(self.texture_loader.clone()));
            #[cfg(not(any(target_os = "android", target_os = "ios")))]
            ctrl.unlock(&mut host);
            ctrl.load_items(&mut host);
        }
        self.player_screen_control = Some(psc);

        let iap_holder = self.iap_holder.clone().map(Gd::upcast::<Node>).or_else(|| {
            GraphwarNodes::get_node_by_name_rec::<Node>(self_node, HOLDER_NAMES[1])
        });
        if let Some(mut iap) = iap_holder {
            let myself = self.to_gd();
            for sig in ["purchase_confirmed", "purchase_denied", "purchase_pending"] {
                if iap.has_signal(sig) {
                    let cb = myself.callable(sig);
                    if !iap.is_connected(sig, &cb) {
                        let _ = iap.connect(sig, &cb);
                    }
                }
            }
        }
    }

    /// Runs pending screenshot and video capture processing for the current frame.
    pub(super) fn process_media_capture_frame(&mut self) {
        if self.capture_countdown.is_none()
            && !self.has_video_writer()
            && self.clear_media_message_at.is_none()
        {
            return;
        }
        let state = self.take_control_state();
        let mut proxy = RootCaptureProxy { root: self, state };
        Self::process_capture(&mut proxy);
        #[cfg(feature = "video-codecs")]
        Self::process_video_capture(&mut proxy);
        let state = proxy.state;
        self.restore_control_state(state);
    }

    /// Associated-function entry point for `GraphwarRootNode::process_button_pressed`.
    pub fn process_button_pressed<'a, H: CommandBusHost + ?Sized>(
        state: &mut RootControlState,
        host: &mut H,
        cmd: &'a str,
    ) -> ButtonCommand<'a> {
        dispatch_button_pressed(state, host, cmd)
    }

    /// Returns whether entity name labels are currently enabled on `PlayScreen`.
    pub(crate) fn play_screen_show_names(&self) -> bool {
        self.play_screen_control
            .as_ref()
            .map(|p| p.borrow().show_names())
            .unwrap_or(true)
    }

    /// Returns the number of direct child nodes under `GraphwarRootNode`.
    fn child_slot_count(&self) -> i64 {
        self.base().get_child_count() as i64
    }

    pub(crate) fn is_demo_wired(&self) -> bool {
        self.has_demo_wiring()
    }

    #[cfg(not(feature = "player-build"))]
    pub(super) fn record_diag_ready(&self) {
        self.diag_inc_ready();
    }

    #[cfg(not(feature = "player-build"))]
    pub(super) fn record_diag_process(&self) {
        self.diag_inc_process();
    }
}

#[cfg(not(feature = "player-build"))]
pub(super) fn reset_diagnostics_for_base(base: &Base<Node>) {
    reset_root_diagnostics(base.obj_sys() as usize);
}

fn diagnostic_arg(arg: &str) -> bool {
    arg == "--selftest" || arg == "--dump-tree" || arg.starts_with("--shots=")
}

pub(super) fn initial_options(mut argv: Vec<String>) -> super::StartupOptions {
    argv.retain(|arg| !diagnostic_arg(arg));
    super::Args::startup_from(argv, |line, message| {
        println!("[{}] src/graphwar_root_node.rs:{line} - {message}", chrono::Utc::now());
    })
}

/// Only a missing direct address needs the directory policy.
fn start_broker(
    backend: &RefCell<GraphwarBackend>,
    address: Option<std::net::SocketAddr>,
    _root_key: usize,
) -> bool {
    #[cfg(not(feature = "player-build"))]
    if broker_disabled(_root_key) {
        return false;
    }
    if backend.borrow().live_broker_running() {
        return true;
    }
    let endpoint = broker_endpoint(
        address,
        std::env::var("GW2_BROKER_ADDR").ok().as_deref(),
        std::env::var("GW2_BROKER_URL").ok().as_deref(),
        || DisplayServer::singleton().get_name() == "headless"
            || GraphwarRootNode::user_args().iter().any(|arg| diagnostic_arg(arg)),
    );
    endpoint.is_some_and(|endpoint| backend.borrow_mut().start_broker_endpoint(&endpoint))
}

fn broker_endpoint(
    address: Option<std::net::SocketAddr>,
    configured: Option<&str>,
    directory: Option<&str>,
    offline: impl FnOnce() -> bool,
) -> Option<BrokerEndpoint> {
    if let Some(address) = address {
        return Some(BrokerEndpoint::Direct(address));
    }
    if let Some(s) = configured {
        return s.trim().parse().ok().map(BrokerEndpoint::Direct);
    }
    if let Some(url) = directory {
        return (!url.trim().is_empty()).then(|| BrokerEndpoint::Directory(url.trim().to_owned()));
    }
    (!offline()).then(|| BrokerEndpoint::Directory(DEFAULT_BROKER_URL.to_owned()))
}

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/graphwar_root_node_diagnostics.rs");

#[cfg(all(test, not(feature = "player-build")))]
mod tests { include!("../re/scaffold/unit_tests/graphwar_root_node__d1_tests.rs"); }
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;

impl GraphwarRootNode {
    /// Saves campaign progress when leaving `EndingGame` if `Team1` won the selected level.
    pub fn check_save_level<N: crate::graphwar_campaign_control::CampaignLevelNodes>(
        state: &RootControlState,
        backend: &std::cell::RefCell<crate::graphwar_backend::GraphwarBackend>,
        campaign: Option<&std::cell::RefCell<crate::graphwar_campaign_control::GraphwarCampaignControl<N>>>,
        file: &mut impl crate::graphwar_campaign_control::CampaignFileAccess,
    ) {
        use crate::graphwar_game_state_manager::{GraphwarGameResult, GraphwarGameStateManager};
        let Some(level) = state.selected_level.as_deref() else { return };
        if state.previous_game_state != Some(GraphwarGameState::EndingGame) {
            return;
        }
        {
            let backend = backend.borrow();
            let Some(client) = backend.client.as_ref() else { return };
            let manager = client.get_module::<GraphwarGameStateManager>();
            if manager.borrow().winner != Some(GraphwarGameResult::Team1) {
                return;
            }
        }
        if let Some(ctrl) = campaign {
            ctrl.borrow_mut().save_current_level(level, file);
        }
    }
}

#[cfg(feature = "gdext-bindings")]
#[godot::prelude::godot_api]
impl GraphwarRootNode {
    /// Callback invoked by `MainLoop.on_request_permissions_result`.
    #[func]
    pub fn request_permissions_result(&mut self, permission: godot::builtin::GString, granted: bool) {
        self.logger.borrow_mut().log(format!(
            "[{}] src/graphwar_root_node.rs:861 - {}{} = {}.",
            chrono::Utc::now(),
            PERMISSIONS_RESULT_PREFIX,
            permission,
            granted
        ));
        self.waiting_for_permissions = false;
    }

    /// Appends `message` to the global debug logger without re-borrowing `GraphwarRootNode`.
    #[func(gd_self)]
    fn log(_this: godot::obj::Gd<Self>, message: String) {
        crate::graphwar_logger::log_global(&message);
    }

    /// Unlocks cosmetic items, persists unlock state, updates `GraphwarAdSwitch`, and destroys active ad views.
    #[func]
    fn purchase_confirmed(&mut self) {
        self.ensure_scene_graph();
        if let Some(psc) = &self.player_screen_control {
            let mut ctrl = psc.borrow_mut();
            let mut host = crate::graphwar_player_screen_control::GodotPlayerScreenHost::new(&ctrl, None);
            ctrl.unlock(&mut host);
        }
        self.player_config.borrow_mut().unlock();
        if let Some(switch) = &mut self.ad_switch {
            switch.bind_mut().write_owned(true);
        }
        if let Some(holder) = &mut self.ad_holder {
            if holder.has_method(AD_VIEW_METHODS[1]) {
                holder.call_deferred(AD_VIEW_METHODS[1], &[]);
            }
        }
    }

    /// Displays `PendingBlock` on the player customization screen and locks cosmetic submission.
    #[func]
    fn purchase_pending(&mut self) {
        self.ensure_scene_graph();
        if let Some(psc) = &self.player_screen_control {
            let mut ctrl = psc.borrow_mut();
            let mut host = crate::graphwar_player_screen_control::GodotPlayerScreenHost::new(&ctrl, None);
            ctrl.pending(&mut host);
        }
        self.player_config.borrow_mut().lock();
    }

    /// Locks cosmetic items, persists locked state, and clears `GraphwarAdSwitch`.
    #[func]
    fn purchase_denied(&mut self) {
        self.ensure_scene_graph();
        if let Some(psc) = &self.player_screen_control {
            let mut ctrl = psc.borrow_mut();
            let mut host = crate::graphwar_player_screen_control::GodotPlayerScreenHost::new(&ctrl, None);
            ctrl.lock(&mut host);
        }
        self.player_config.borrow_mut().lock();
        if let Some(switch) = &mut self.ad_switch {
            switch.bind_mut().write_owned(false);
        }
    }
}

impl GraphwarRootNode {
    /// Resolves and logs the output directory used for saving screenshots and video clips.
    pub fn get_media_storage_path<H: MediaPathHost + ?Sized>(host: &mut H) -> String {
        let mut dir = host.system_dir(PICTURES_SYSTEM_DIR, false);
        let stamp = host.utc_now_text();
        host.media_log(format!(
            "[{stamp}] src/graphwar_root_node.rs:904 - save_path = {dir}."
        ));
        if host.os_name() == IOS_OS_NAME {
            host.globalize_media_dir(IOS_MEDIA_DIR)
        } else {
            dir.push_str(MEDIA_DIR_SUFFIX);
            dir
        }
    }
}

#[cfg(feature = "gdext-bindings")]
#[godot::prelude::godot_api]
impl godot::classes::INode for GraphwarRootNode {
    fn init(base: godot::obj::Base<godot::classes::Node>) -> Self {
        use std::cell::RefCell;
        use std::rc::Rc;
        use crate::_scaffold::player_config_file::{GodotPlayerConfigEnv, GodotPlayerConfigFile};
        use crate::graphwar_backend::GraphwarBackend;
        use crate::graphwar_level_manager::GraphwarLevelManager;
        use crate::graphwar_logger::GraphwarLogger;
        use crate::graphwar_player_config::GraphwarPlayerConfig;
        use crate::graphwar_texture_loader::GodotTextureLoader;

        let mut cfg_file = GodotPlayerConfigFile::default();
        let mut cfg_env = GodotPlayerConfigEnv;
        let player_config = Rc::new(RefCell::new(GraphwarPlayerConfig::new(
            &mut cfg_file,
            &mut cfg_env,
        )));
        let options = node_class::initial_options(Self::user_args());
        let logger = Rc::new(RefCell::new(GraphwarLogger::new(options.logger_port)));
        crate::graphwar_logger::set_global_logger(Rc::clone(&logger));
        let screens = node_class::ScreenMap::new();
        let backend = Rc::new(RefCell::new(GraphwarBackend::new(Rc::clone(&player_config))));
        let level_manager = GraphwarLevelManager::new();
        let texture_loader = Rc::new(RefCell::new(GodotTextureLoader::new()));

        #[cfg(not(feature = "player-build"))]
        node_class::reset_diagnostics_for_base(&base);
        Self {
            base,
            button_manager: None,
            button_rx: None,
            replay_events_rx: None,
            function_button_manager: None,
            screens,
            backend,
            play_screen_control: None,
            campaign_control: None,
            lobby_control: None,
            player_screen_control: None,
            replay_screen_control: None,
            audio_control: None,
            function_input: None,
            play_plane: None,
            iap_holder: None,
            ad_holder: None,
            ad_switch: None,
            selected_level: None,
            level_manager,
            texture_loader,
            player_config,
            broker_address: options.broker_address,
            crash_report_address: options.crash_report_address,
            #[cfg(feature = "video-codecs")]
            video_writer: None,
            capture_countdown: None,
            clear_media_message_at: None,
            requested_server_port: options.server_port,
            video_end_tick: 0,
            lan_listen_port: options.broadcast_port,
            is_saving_summary: false,
            waiting_for_permissions: false,
            app_mode: AppMode::DEFAULT_INIT,
            previous_game_state: None,
            logger,
        }
    }

    /// Installs the panic log hook, connects permissions callbacks, discovers `ScreensControl` children,
    /// wires `ButtonManager` and `FunctionButtonManager`, and mounts all screen controllers.
    fn ready(&mut self) {
        use std::sync::mpsc;
        use godot::classes::{Node, Os, ProjectSettings};
        use godot::obj::{Singleton, WithBaseField};
        use crate::button_manager::ButtonManager;
        use crate::function_button_manager::FunctionButtonManager;
        use crate::graphwar_function_input::GraphwarFunctionInput;
        use crate::graphwar_nodes::GraphwarNodes;

        crate::backtracer::Backtracer::install_panic_log_hook(
            ProjectSettings::singleton().globalize_path(crate::backtracer::USER_LOG_PATH).to_string(),
            Os::singleton().get_name().to_string(),
        );
        self.logger.borrow_mut().log(format!(
            "[{}] src/graphwar_root_node.rs:1302 - Root node ready", chrono::Utc::now()
        ));
        {
            let mut tree = self.base().get_tree();
            let callback = self.to_gd().callable("request_permissions_result");
            if !tree.is_connected("on_request_permissions_result", &callback) {
                tree.connect("on_request_permissions_result", &callback);
            }
        }
        #[cfg(not(feature = "player-build"))]
        self.record_diag_ready();
        self.ensure_scene_graph();
        if !self.is_demo_wired() && self.button_manager.is_none() {
            let play_screen = self.screens.get(Screen::PlayScreen.name()).cloned();
            let mut play_input = play_screen.as_ref().and_then(|screen| {
                GraphwarNodes::get_node_by_name_rec::<GraphwarFunctionInput>(
                    screen.clone().upcast::<Node>(), "GraphwarFunctionInput",
                )
            });
            if let Some(input) = play_input.as_mut() {
                let mut node = input.bind_mut();
                let backend = self.backend.clone();
                node.set_update_callback(Box::new(move |text| {
                    backend.borrow_mut().function_text_update(text);
                }));
                let backend = self.backend.clone();
                node.set_button_callback(Box::new(move |command| {
                    backend.borrow_mut().button_pressed(command);
                }));
            }
            self.function_input = play_input.clone();
            let (tx, rx) = mpsc::channel();
            self.button_rx = Some(rx);
            self.button_manager = Some(ButtonManager::new(
                self.to_gd().upcast::<Node>(),
                Box::new(move |command| {
                    let _ = tx.send(command.to_owned());
                }),
            ));
            if let (Some(screen), Some(input)) = (play_screen, play_input) {
                let backend = self.backend.clone();
                self.function_button_manager = Some(FunctionButtonManager::new(
                    screen.upcast::<Node>(),
                    input,
                    Box::new(move |command| {
                        backend.borrow_mut().button_pressed(command);
                    }),
                ));
            }
        }
        self.mount_campaign_control_if_present();
        self.mount_play_screen_control_if_present();
        self.mount_audio_control_if_present();
        self.mount_player_screen_if_present();
        self.mount_lobby_control_if_present();
        self.mount_replay_screen_if_present();
        self.apply_version_label_if_present();
    }

    /// Per-frame driver handling media capture, queued UI button commands, replay selection,
    /// the 60 Hz backend runtime, state transitions, and HTTP debug logger polling.
    fn process(&mut self, _delta: f64) {
        #[cfg(not(feature = "player-build"))]
        self.record_diag_process();
        self.process_media_capture_frame();

        let mut pending_cmds = Vec::new();
        if let Some(rx) = &self.button_rx {
            while let Ok(cmd) = rx.try_recv() {
                pending_cmds.push(cmd);
            }
        }
        for cmd in pending_cmds {
            let _ = self.dispatch_command_collecting_actions(&cmd, true);
        }

        let mut pending_replays = Vec::new();
        if let Some(rx) = &self.replay_events_rx {
            while let Ok(events) = rx.try_recv() {
                #[cfg(not(feature = "player-build"))]
                let path = self.diag_try_recv_replay_path();
                #[cfg(feature = "player-build")]
                let path = None;
                pending_replays.push((events, path));
            }
        }
        for (events, path) in pending_replays {
            self.start_live_replay_events(events, path);
        }

        if !self.is_demo_wired() {
            let _ = self.pump_live_backend_frame();
        }
        self.logger.borrow_mut().process();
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

/// Synthetic `argv[0]` prepended before user arguments forwarded after `--`.
pub const USER_ARGS_PROGRAM_NAME: &str = "graphwar";

/// Engine user-argument separator token (`"--"`).
pub const USER_ARGS_SEPARATOR: &str = "--";

/// Extracts arguments following the first `"--"` separator, prefixed with [`USER_ARGS_PROGRAM_NAME`].
pub fn user_args_from<I>(argv: I) -> Vec<String>
where
    I: IntoIterator<Item = String>,
{
    let all: Vec<String> = argv.into_iter().collect();
    let mut out: Vec<String> = Vec::with_capacity(1 + all.len());
    out.push(USER_ARGS_PROGRAM_NAME.to_string());
    if let Some(pos) = all.iter().position(|a| a == USER_ARGS_SEPARATOR) {
        out.extend(all[pos + 1..].iter().cloned());
    }
    out
}

/// Command-line arguments accepted after the Godot `--` user-argument separator.
#[derive(Debug, clap::Parser)]
#[command(name = CLI_COMMAND_NAME, version = CLI_VERSION, about = CLI_COMMAND_NAME)]
pub struct Args {
    #[arg(
        long,
        alias = "broker_address",
        help = "Address of the broker server to connect (e.g. 127.0.0.1:42970). If not specified, the address is fetched from https://graphwar.com/graphwar_II_ip.txt"
    )]
    pub broker_address: Option<String>,
    #[arg(
        long,
        alias = "broadcast_port",
        help = "Port used for LAN game discovery broadcasts",
        default_value_t = crate::graphwar_lan_broadcaster_v6::DEFAULT_BROADCAST_PORT
    )]
    pub broadcast_port: u16,
    #[arg(
        long,
        alias = "logger_port",
        help = "Port used for the debug logger",
        default_value_t = crate::graphwar_logger::DEFAULT_LOGGER_PORT
    )]
    pub logger_port: u16,
    #[arg(
        long,
        alias = "server_port",
        help = "Port the game server listens on when hosting a game. If not specified, the OS picks a free port"
    )]
    pub server_port: Option<u16>,
    #[arg(
        long,
        alias = "crash_report_address",
        help = "Address of the crash report collector server (e.g. 127.0.0.1:42972). If not specified, the game's global server address is reused with CRASH_REPORT_PORT"
    )]
    pub crash_report_address: Option<String>,
}

/// Validated runtime startup options resolved from [`Args`].
#[derive(Debug, PartialEq, Eq)]
pub struct StartupOptions {
    pub broker_address: Option<std::net::SocketAddr>,
    pub broadcast_port: u16,
    pub logger_port: u16,
    pub server_port: Option<u16>,
    pub crash_report_address: Option<std::net::SocketAddr>,
}

impl Args {
    /// Parses `argv` into [`StartupOptions`], logging parse failures and falling back to defaults.
    pub fn startup_from(argv: Vec<String>, mut log: impl FnMut(u32, String)) -> StartupOptions {
        use clap::Parser;
        let args = Self::try_parse_from(argv).unwrap_or_else(|error| {
            log(1215, format!("Failed to parse command line arguments: {error}"));
            Self {
                broker_address: None,
                broadcast_port: crate::graphwar_lan_broadcaster_v6::DEFAULT_BROADCAST_PORT,
                logger_port: crate::graphwar_logger::DEFAULT_LOGGER_PORT,
                server_port: None,
                crash_report_address: None,
            }
        });
        let mut socket = |line, name: &str, input: Option<String>| {
            input.and_then(|value| match value.parse() {
                Ok(addr) => Some(addr),
                Err(_) => {
                    log(line, format!("Failed to parse --{name}: {value}."));
                    None
                }
            })
        };
        StartupOptions {
            broker_address: socket(1223, "broker_address", args.broker_address),
            broadcast_port: args.broadcast_port,
            logger_port: args.logger_port,
            server_port: args.server_port,
            crash_report_address: socket(1234, "crash_report_address", args.crash_report_address),
        }
    }
}

impl GraphwarRootNode {
    /// Collects process arguments located after the first `"--"` separator.
    pub fn user_args() -> Vec<String> {
        user_args_from(std::env::args())
    }

    /// Prints CLI `--help` or `--version` output and terminates immediately during GDExtension core init.
    pub fn print_help_and_exit_if_requested() {
        use clap::{error::ErrorKind, Parser};
        use std::io::Write;
        if let Err(error) = Args::try_parse_from(Self::user_args()) {
            if matches!(error.kind(), ErrorKind::DisplayHelp | ErrorKind::DisplayVersion) {
                let _ = error.print();
                let _ = std::io::stdout().flush();
                // SAFETY: Flushes all C stdio streams and exits immediately at Core init stage
                // before any engine scene nodes or worker threads are spawned.
                unsafe {
                    libc::fflush(std::ptr::null_mut());
                    libc::_exit(0);
                }
            }
        }
    }
}

/// Application name configured on the `clap` command parser.
pub const CLI_COMMAND_NAME: &str = "Graphwar II";

/// Crate version reported by `--version` on the `clap` command parser.
pub const CLI_VERSION: &str = "0.1.0";

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_root_node::*;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_root_node__user_args_tests.rs"]
mod user_args_tests;

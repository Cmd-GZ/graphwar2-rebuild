//! Main scene root node (`GraphwarRootNode`) coordinating screens, popups,
//! UI button command routing, game-state transitions, media capture, and CLI arguments.

use std::time::{SystemTime, UNIX_EPOCH};

#[cfg(feature = "gdext-bindings")]
use std::{
    cell::RefCell,
    collections::HashMap,
    rc::Rc,
    sync::mpsc::{self, Receiver},
};

#[cfg(feature = "gdext-bindings")]
use godot::{
    classes::{
        object::ConnectFlags, window::LayoutDirection, Button, CanvasItem, Control, DirAccess,
        DisplayServer, INode, Image, Label, LineEdit, Node, Os, ProjectSettings, TextEdit,
    },
    prelude::*,
};

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
use crate::graphwar_player_screen_control::GodotPlayerScreenHost;

#[cfg(feature = "gdext-bindings")]
use crate::{
    button_manager::ButtonManager,
    function_button_manager::FunctionButtonManager,
    graphwar_ad_switch::GraphwarAdSwitch,
    graphwar_audio_control::GraphwarAudioControl,
    graphwar_backend::GraphwarBackend,
    graphwar_campaign_control::GraphwarCampaignControl,
    graphwar_function_input::GraphwarFunctionInput,
    graphwar_game_recorder::GraphwarGameRecorder,
    graphwar_game_state_manager::GraphwarGameStateManager,
    graphwar_level_manager::GraphwarLevelManager,
    graphwar_lobby_control::GraphwarLobbyControl,
    graphwar_logger::GraphwarLogger,
    graphwar_nodes::GraphwarNodes,
    graphwar_plane::GraphwarPlane,
    graphwar_play_screen_control::GraphwarPlayScreenControl,
    graphwar_player_config::GraphwarPlayerConfig,
    graphwar_player_screen_control::GraphwarPlayerScreenControl,
    graphwar_replay_control::{GraphwarReplayScreenControl, LoadedGame},
    graphwar_server_broker_handler::{BrokerEndpoint, DEFAULT_BROKER_URL},
    graphwar_setup_control::GraphwarSetupControl,
    graphwar_texture_loader::GraphwarTextureLoader,
    graphwar_tick_handler::GraphwarTickHandler,
};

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

/// Fallback message displayed on `DisconnectedPopUp` when no specific reason was provided.
pub const DEFAULT_DISCONNECT_REASON: &str = "You have been disconnected.";

/// Host callbacks invoked when [`process_game_state_transition`] observes a state change.
pub trait GameStateTransitionHost {
    fn current_app_mode(&self) -> AppMode;
    fn previous_game_state_mut(&mut self) -> &mut Option<GraphwarGameState>;
    fn on_show_screen(&mut self, screen: Screen);
    fn on_show_pop_up(&mut self, popup: Screen);
    fn on_check_save_level(&mut self) {}
    fn on_stop_client(&mut self) {}
    fn on_stop_server(&mut self) {}
    fn on_plane_clear_state(&mut self) {}
    fn on_update_end_game_pop_up(&mut self) {}
    fn on_disconnect(&mut self) -> Option<String> {
        None
    }
    fn on_set_disconnected_label(&mut self, _reason: Option<String>) {}
}

/// Apply a changed game state and write it back after the callbacks.
pub fn process_game_state_transition<H: GameStateTransitionHost + ?Sized>(
    host: &mut H,
    current: Option<GraphwarGameState>,
) -> bool {
    let prev = *host.previous_game_state_mut();
    if current == prev {
        return false;
    }
    match current {
        Some(GraphwarGameState::Connecting) => {
            host.on_show_pop_up(Screen::ConnectingPopUp);
        }
        Some(GraphwarGameState::Setup) => {
            match host.current_app_mode() {
                AppMode::Campaign => {
                    host.on_check_save_level();
                    if *host.previous_game_state_mut() == Some(GraphwarGameState::EndingGame) {
                        host.on_stop_client();
                        host.on_stop_server();
                        host.on_show_screen(Screen::Campaign);
                    }
                }
                AppMode::Replay => host.on_show_screen(Screen::PlayScreen),
                AppMode::MainMenu | AppMode::Multiplayer | AppMode::PlayerSettings => {
                    host.on_show_screen(Screen::GameSetup);
                }
            }
            host.on_plane_clear_state();
        }
        Some(st) if st.is_in_match() => {
            // Switch to PlayScreen (closing stacked popups) on match entry or during replay playback.
            if matches!(
                prev,
                Some(GraphwarGameState::Connecting | GraphwarGameState::Setup | GraphwarGameState::Disconnected)
            ) || host.current_app_mode() == AppMode::Replay
            {
                host.on_show_screen(Screen::PlayScreen);
            }
        }
        Some(GraphwarGameState::EndingGame) => {
            if matches!(host.current_app_mode(), AppMode::Campaign | AppMode::Multiplayer) {
                host.on_update_end_game_pop_up();
                host.on_show_pop_up(Screen::EndGamePopUp);
            }
        }
        Some(GraphwarGameState::Disconnected) => {
            let reason = host.on_disconnect();
            host.on_set_disconnected_label(reason);
            if matches!(host.current_app_mode(), AppMode::Campaign | AppMode::Multiplayer) {
                host.on_show_pop_up(Screen::DisconnectedPopUp);
            }
        }
        None => {}
        Some(_) => {}
    }
    *host.previous_game_state_mut() = current;
    true
}

/// AI search strength tiers corresponding to `add_bot_0..=add_bot_5`.
pub const ADD_BOT_STRENGTHS: [u32; 6] = [3, 10, 25, 100, 250, 1000];

/// Replay next-checkpoint button command string (`U+23ED`).
pub const CMD_NEXT_CHECKPOINT: &str = "\u{23ed}";

/// Replay previous-checkpoint button command string (`U+23EE U+FE0E`).
pub const CMD_PREV_CHECKPOINT: &str = "\u{23ee}\u{fe0e}";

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
    type VideoFrame;

    fn on_show_screen(&mut self, screen: Screen);
    fn on_show_pop_up(&mut self, popup: Screen);
    fn on_populate_join_level_popup(&mut self, _level_key: &str) {}
    fn app_mode_mut(&mut self) -> &mut AppMode;
    fn selected_level_mut(&mut self) -> &mut Option<String>;
    fn on_open_join_level_popup(&mut self, level_key: &str) {
        self.on_populate_join_level_popup(level_key);
        self.on_show_pop_up(Screen::JoinLevelPopUp);
    }
    fn on_open_add_bot_popup(&mut self) {}
    fn on_create_game(&mut self);
    fn on_stop_server(&mut self) {}
    fn on_start_client_to_remote_server(&mut self, _addr: std::net::SocketAddr) {}
    fn on_stop_client(&mut self) {}
    fn on_start_level(&mut self);
    fn on_check_save_level(&mut self) {}
    fn on_finish_play(&mut self, save_if_playing: bool);
    fn on_start_lan_broadcaster(&mut self) {}
    fn on_stop_lan_broadcaster(&mut self) {}
    fn on_start_server_broker_handler(&mut self) {}
    fn on_stop_server_broker_handler(&mut self) {}
    #[track_caller]
    fn on_request_add_bot(&mut self, _strength: u32) {}
    fn on_join_address(&mut self) -> Option<std::net::SocketAddr> {
        None
    }
    fn on_toggle_mute(&mut self) {}
    fn on_set_hidden_muted(&mut self, _muted: bool) {}
    fn on_toggle_names(&mut self) {}
    fn on_toggle_view_functions(&mut self) {}
    fn on_replay_update(&mut self) {}
    fn on_replay_toggle_pause(&mut self) {}
    fn on_update_replay_mute(&mut self) {}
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
    fn arm_capture(&mut self);
    fn summary_mut(&mut self) -> &mut bool;
    fn permission_wait_mut(&mut self) -> &mut bool;
    fn on_request_permissions(&mut self) -> bool {
        true
    }
    fn on_replay_pause(&mut self) {}
    fn on_start_video(&mut self, summary: bool) -> Option<Self::VideoFrame>;
    fn on_video_target(&mut self, summary: bool);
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
    host: &mut H,
    cmd: &'a str,
) -> ButtonCommand<'a> {
    let parsed = classify_button_command(cmd);
    match parsed {
        ButtonCommand::PlayerSettings => {
            *host.app_mode_mut() = AppMode::PlayerSettings;
            host.on_show_screen(Screen::PlayerScreen);
        }
        ButtonCommand::ExitPlayerSettings => {
            *host.app_mode_mut() = AppMode::MainMenu;
            host.on_show_screen(Screen::MainMenu);
        }
        ButtonCommand::Campaign => {
            *host.app_mode_mut() = AppMode::Campaign;
            host.on_show_screen(Screen::Campaign);
        }
        ButtonCommand::Level(level_key) => {
            *host.selected_level_mut() = Some(level_key.to_owned());
            host.on_open_join_level_popup(level_key);
        }
        ButtonCommand::NextCheckpoint => {
            if *host.app_mode_mut() == AppMode::Replay {
                host.on_replay_next_checkpoint();
            }
        }
        ButtonCommand::Replay => {
            host.on_replay_update();
            host.on_enable_replay_buttons();
            host.on_enable_play_chat_button(false);
            *host.app_mode_mut() = AppMode::Replay;
            host.on_show_screen(Screen::ReplayLobby);
        }
        ButtonCommand::PrevCheckpoint => {
            if *host.app_mode_mut() == AppMode::Replay {
                host.on_plane_clear_state();
                host.on_play_screen_clear_state();
                host.on_replay_prev_checkpoint();
                host.on_plane_queue_redraw();
            }
        }
        ButtonCommand::AddBot => {
            host.on_open_add_bot_popup();
        }
        ButtonCommand::JoinIp => {
            host.on_show_pop_up(Screen::JoinIpPopUp);
        }
        ButtonCommand::ExitPlay => {
            match *host.app_mode_mut() {
                AppMode::Campaign => {
                    host.on_check_save_level();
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
            host.on_finish_play(true);
        }
        ButtonCommand::AddBotTier(0) => {
            host.on_request_add_bot(ADD_BOT_STRENGTHS[0]);
            host.on_show_screen(Screen::GameSetup);
        }
        ButtonCommand::AddBotTier(1) => {
            host.on_request_add_bot(ADD_BOT_STRENGTHS[1]);
            host.on_show_screen(Screen::GameSetup);
        }
        ButtonCommand::AddBotTier(2) => {
            host.on_request_add_bot(ADD_BOT_STRENGTHS[2]);
            host.on_show_screen(Screen::GameSetup);
        }
        ButtonCommand::AddBotTier(3) => {
            host.on_request_add_bot(ADD_BOT_STRENGTHS[3]);
            host.on_show_screen(Screen::GameSetup);
        }
        ButtonCommand::AddBotTier(4) => {
            host.on_request_add_bot(ADD_BOT_STRENGTHS[4]);
            host.on_show_screen(Screen::GameSetup);
        }
        ButtonCommand::AddBotTier(5) => {
            host.on_request_add_bot(ADD_BOT_STRENGTHS[5]);
            host.on_show_screen(Screen::GameSetup);
        }
        ButtonCommand::SaveClip => {
            let Some(_image) = host.on_start_video(false) else {
                return parsed;
            };
            host.on_plane_queue_redraw();
            // Mute and pause playback first, then resolve the next clip checkpoint strictly after the current tick.
            host.on_set_hidden_muted(true);
            host.on_replay_pause();
            host.on_video_target(false);
        }
        ButtonCommand::PlayPause => {
            if *host.app_mode_mut() == AppMode::Replay {
                host.on_replay_toggle_pause();
                host.on_update_replay_mute();
            }
        }
        ButtonCommand::StartLevel => host.on_start_level(),
        ButtonCommand::Multiplayer => {
            host.on_start_lan_broadcaster();
            host.on_start_server_broker_handler();
            *host.app_mode_mut() = AppMode::Multiplayer;
            host.on_show_screen(Screen::LanLobby);
        }
        ButtonCommand::CreateGame => host.on_create_game(),
        ButtonCommand::ToggleMute => {
            host.on_toggle_mute();
        }
        ButtonCommand::CancelLevel => {
            *host.selected_level_mut() = None;
            host.on_show_screen(Screen::Campaign);
        }
        ButtonCommand::JoinJoinIp => {
            if let Some(addr) = host.on_join_address() {
                host.on_start_client_to_remote_server(addr);
            }
        }
        ButtonCommand::ToggleNames => {
            host.on_toggle_names();
            host.on_plane_update_entities();
        }
        ButtonCommand::SaveSummary => {
            host.arm_capture();
            *host.summary_mut() = true;
            if !host.on_request_permissions() {
                host.on_log(532, "Waiting for permissions.");
                *host.permission_wait_mut() = true;
            }
            let Some(_image) = host.on_start_video(true) else {
                return parsed;
            };
            host.on_replay_first_checkpoint();
            host.on_plane_clear_state();
            host.on_disable_replay_buttons();
            host.on_play_screen_queue_redraw();
            host.on_plane_queue_redraw();
            // Summary export targets the final clip checkpoint while stepping across regular checkpoints.
            host.on_video_target(true);
        }
        ButtonCommand::UnlockSkins => {
            host.on_log(613, "unlock_skins");
            host.on_iap_unlock_skins();
        }
        ButtonCommand::ExitCampaign => {
            *host.selected_level_mut() = None;
            *host.app_mode_mut() = AppMode::MainMenu;
            host.on_show_screen(Screen::MainMenu);
        }
        ButtonCommand::AskExitPlay => match *host.app_mode_mut() {
            AppMode::Campaign | AppMode::Multiplayer => {
                host.on_show_pop_up(Screen::ConfirmPlayExitPopUp);
            }
            AppMode::Replay => {
                host.on_show_screen(Screen::ReplayLobby);
                host.on_finish_play(false);
            }
            AppMode::MainMenu | AppMode::PlayerSettings => {}
        },
        ButtonCommand::CancelAddBot => {
            host.on_show_screen(Screen::GameSetup);
        }
        ButtonCommand::ExitLanLobby => {
            host.on_stop_lan_broadcaster();
            host.on_stop_server_broker_handler();
            *host.app_mode_mut() = AppMode::MainMenu;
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
            show_exit_screen_for_mode(*host.app_mode_mut(), host);
        }
        ButtonCommand::OkDisconnected => {
            host.on_stop_client();
            host.on_stop_server();
            show_exit_screen_for_mode(*host.app_mode_mut(), host);
        }
        ButtonCommand::SaveScreenshot => {
            host.arm_capture();
            if !host.on_request_permissions() {
                host.on_log(513, "Waiting for permissions.");
                *host.permission_wait_mut() = true;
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
            *host.app_mode_mut() = AppMode::MainMenu;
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
        ButtonCommand::AddBotTier(_)
        | ButtonCommand::BackendStartGame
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
    type Directory: std::fmt::Display;
    fn media_log(&mut self, line: u32, message: std::fmt::Arguments<'_>);
    fn system_dir(&mut self, dir: i32, shared_storage: bool) -> Self::Directory;
    fn os_name(&mut self) -> String;
    fn globalize_media_dir(&mut self, path: &str) -> String;
}

/// The Godot class and the engine-free build share the same associated methods.
#[cfg(not(feature = "gdext-bindings"))]
pub struct GraphwarRootNode;


/// Host interface for screenshot capture and media status banner expiration.
pub trait MediaCaptureHost {
    type Image;
    fn media_paths(&mut self) -> &mut impl MediaPathHost;
    fn path_owner(&mut self) -> impl MediaPathHost + '_;
    fn is_saving_summary(&self) -> bool;
    fn capture_countdown_mut(&mut self) -> Option<&mut u32>;
    fn clear_capture_countdown(&mut self);
    fn waiting_for_permissions(&self) -> bool;
    fn media_deadline_mut(&mut self) -> &mut Option<std::time::Instant>;
    fn call_album_holder(&mut self, holder: &str, method: &str, path: &str);
    fn viewport_image(&mut self) -> Option<Self::Image>;
    fn make_directory(&mut self, dir: &str);
    fn capture_time(&mut self) -> SystemTime;
    fn save_png(&mut self, image: &Self::Image, path: &str) -> &'static str;
    fn show_save_result(&mut self, message: impl FnOnce() -> String);
    fn enable_replay_buttons(&mut self);
    fn clear_message(&mut self);
    fn now(&self) -> std::time::Instant;
}

/// Resources borrowed while recording one frame, until the last encoder use.
pub trait RecordingFrame {
    type Image;
    fn video_image(&mut self) -> Option<Self::Image>;
    fn add_video_frame(&mut self, image: &Self::Image);
    fn current_tick(&self) -> u32;
    fn video_end_tick(&self) -> u32;
    fn video_destination(&mut self) -> (String, SystemTime);
    fn write_video(&mut self, path: String) -> std::io::Result<()>;
}

/// Host interface for frame-by-frame video clip and summary capture.
pub trait VideoCaptureHost: MediaCaptureHost {
    fn recording(&mut self, summary: bool) -> Option<impl RecordingFrame + '_>;
    fn has_capture_panel(&self) -> bool;
    fn clear_summary(&mut self);
    fn advance_summary(&mut self);
    fn next_tick(&mut self);
    fn drop_writer(&mut self);
    fn set_hidden_muted(&mut self, hidden: bool);
}

impl GraphwarRootNode {
    /// Publishes a saved image or video file path to the iOS or Android media album holder.
    fn publish_media(host: &mut impl MediaCaptureHost, method: &str, path: &str) {
        if host.media_paths().os_name() == IOS_OS_NAME {
            host.call_album_holder("IOS_album_holder", method, path);
        }
        if host.media_paths().os_name() == "Android" {
            host.call_album_holder("Android_mediastore_holder", method, path);
        }
    }

    fn capture_due(delay: Option<&mut u32>) -> bool {
        let Some(delay) = delay else {
            return false;
        };
        if *delay != 0 {
            *delay -= 1;
            return false;
        }
        true
    }

    /// A summary needs both a countdown and a writer before consuming any delay.
    pub fn active_writer<'a, 'b, W>(
        summary: bool,
        countdown: impl FnOnce() -> Option<&'b mut u32>,
        writer: &'a mut Option<W>,
        waiting: &bool,
    ) -> Option<&'a mut W> {
        if !summary {
            return writer.as_mut();
        }
        let delay = countdown()?;
        let writer = writer.as_mut()?;
        (Self::capture_due(Some(delay)) && !*waiting).then_some(writer)
    }

    /// Processes pending screenshot capture and clears expired media status messages at the start of a frame.
    pub fn process_capture(host: &mut impl MediaCaptureHost) {
        if !host.is_saving_summary()
            && Self::capture_due(host.capture_countdown_mut())
            && !host.waiting_for_permissions()
        {
            if let Some(image) = host.viewport_image() {
                let dir = Self::get_media_storage_path(host.path_owner());
                host.make_directory(&dir);
                let seconds = host.capture_time().duration_since(UNIX_EPOCH).unwrap().as_secs();
                let path = format!("{dir}/graphwar_{seconds}.png");
                let result = host.save_png(&image, &path);
                host.media_paths().media_log(939, format_args!("saving {path} = {result}."));
                Self::publish_media(host, "publish_image_to_album", &path);
                host.show_save_result(|| {
                    if result == "OK" {
                        path.clone()
                    } else {
                        format!("Error saving image {result}")
                    }
                });
            }
            *host.media_deadline_mut() = Some(host.now() + std::time::Duration::from_secs(3));
            host.enable_replay_buttons();
            host.clear_capture_countdown();
        }

        // Clear the status message strictly after the expiration instant has passed.
        let expires = *host.media_deadline_mut();
        if expires.is_some_and(|end| host.now() > end) {
            host.clear_message();
            *host.media_deadline_mut() = None;
        }
    }

    /// Captures the previous frame's viewport into the active video encoder before advancing replay ticks.
    pub fn process_video_capture(host: &mut impl VideoCaptureHost) {
        // A pending screenshot can overlap clip recording. Check both paths in order.
        Self::capture_video_frame(host, true);
        if !host.is_saving_summary() {
            Self::capture_video_frame(host, false);
        }
    }

    #[inline(always)]
    #[track_caller]
    fn capture_video_frame(host: &mut impl VideoCaptureHost, summary: bool) {
        let Some(mut frame) = host.recording(summary) else {
            return;
        };
        if let Some(image) = frame.video_image() {
            frame.add_video_frame(&image);
        }
        if frame.current_tick() < frame.video_end_tick() {
            drop(frame);
            if summary {
                host.advance_summary();
            } else {
                host.next_tick();
            }
            return;
        }

        let (dir, time) = frame.video_destination();
        let seconds = time.duration_since(UNIX_EPOCH).unwrap().as_secs();
        let path = format!("{dir}/graphwar_{seconds}.mp4");
        let result = frame.write_video(path.clone());
        drop(frame);
        if summary {
            host.media_paths().media_log(1022, format_args!("saving {path} = {result:?}."));
        } else {
            host.media_paths().media_log(1096, format_args!("saving {path} = {result:?}."));
        }
        Self::publish_media(host, "publish_video_to_album", &path);
        Self::finish_video(host, summary, || {
            if result.is_ok() {
                path
            } else {
                format!("Error saving clip {result:?}.")
            }
        });
    }

    fn finish_video(
        host: &mut impl VideoCaptureHost,
        summary: bool,
        message: impl FnOnce() -> String,
    ) {
        host.drop_writer();
        if summary {
            if host.has_capture_panel() {
                host.show_save_result(message);
                *host.media_deadline_mut() = Some(host.now() + std::time::Duration::from_secs(3));
                host.enable_replay_buttons();
            }
            host.clear_capture_countdown();
            host.clear_summary();
        } else {
            if host.has_capture_panel() {
                host.show_save_result(message);
                *host.media_deadline_mut() = Some(host.now() + std::time::Duration::from_secs(3));
                host.enable_replay_buttons();
            }
            host.set_hidden_muted(false);
        }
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
/// Scene node names of the three top-level holder nodes queried during `ready`.
pub const HOLDER_NAMES: [&str; 3] = ["ScreensControl", "IAP_holder", "Ad_holder"];

#[cfg(feature = "gdext-bindings")]
/// Child class name under `Ad_holder` storing ad-free purchase ownership.
pub const AD_HOLDER_CLASS: &str = crate::graphwar_ad_switch::CLASS;

#[cfg(feature = "gdext-bindings")]
/// Node name of the room setup screen (`GameSetup`).
pub const SETUP_SCREEN_NAME: &str = "GameSetup";

#[cfg(feature = "gdext-bindings")]
/// Node name of the active match screen (`PlayScreen`).
pub const GAME_SCREEN_NAME: &str = "PlayScreen";

#[cfg(feature = "gdext-bindings")]
/// Node name of the game board control inside `PlayScreen`.
pub const PLANE_NODE_NAME: &str = "GraphwarPlane";

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
/// Default viewport dimensions used when instantiating a standalone synthetic scene graph.
pub const VIEWPORT_SIZE: (f32, f32) = (1600.0, 900.0);

#[cfg(feature = "gdext-bindings")]
type ScreenMap = HashMap<String, Gd<CanvasItem>>;

#[cfg(feature = "gdext-bindings")]
impl GameStateTransitionHost for GraphwarRootNode {
    fn current_app_mode(&self) -> AppMode {
        self.app_mode
    }

    fn previous_game_state_mut(&mut self) -> &mut Option<GraphwarGameState> {
        &mut self.previous_game_state
    }

    fn on_show_screen(&mut self, screen: Screen) {
        self.switch_to(screen.name());
    }

    fn on_show_pop_up(&mut self, popup: Screen) {
        self.open_popup(popup.name());
    }

    fn on_check_save_level(&mut self) {
        self.check_save_level();
    }

    fn on_stop_client(&mut self) {
        self.backend.borrow_mut().stop_client();
        #[cfg(not(feature = "player-build"))]
        {
            self.diag_clear_session();
            self.diag_clear_manual_audio_functions();
        }
    }

    fn on_stop_server(&mut self) {
        self.backend.borrow_mut().stop_server();
    }

    fn on_plane_clear_state(&mut self) {
        self.clear_plane_state();
    }

    fn on_update_end_game_pop_up(&mut self) {
        if let Some(panel) = &self.play_screen_control {
            let mut backend = self.backend.borrow_mut();
            if let Some(client) = backend.client.as_mut() {
                panel.borrow_mut().update_end_game_pop_up(client);
            }
        }
    }

    fn on_disconnect(&mut self) -> Option<String> {
        let mut backend = self.backend.borrow_mut();
        let reason = backend.client.as_ref().and_then(|client| {
            if matches!(self.app_mode, AppMode::Campaign | AppMode::Multiplayer) {
                let recorder = client.get_module::<GraphwarGameRecorder>();
                recorder.borrow_mut().save_game();
            }
            client
                .get_module::<GraphwarGameStateManager>()
                .borrow()
                .get_disconnect_reason()
                .map(str::to_owned)
        });
        backend.stop_client();
        backend.stop_server();
        backend.stop_lan_broadcaster();
        backend.stop_server_broker_handler();
        #[cfg(not(feature = "player-build"))]
        {
            self.diag_clear_session();
            self.diag_clear_manual_audio_functions();
        }
        reason
    }

    fn on_set_disconnected_label(&mut self, reason: Option<String>) {
        let mut label = GraphwarNodes::get_node_by_name::<Label>(
            self.base_mut().clone().upcast::<Node>(),
            "DisconnectedLabel",
        )
        .unwrap();
        #[cfg(not(feature = "player-build"))]
        self.diag_set_last_disconnect_reason(reason.as_deref().unwrap_or(DEFAULT_DISCONNECT_REASON));
        match reason {
            Some(reason) => label.set_text(&reason),
            None => label.set_text(DEFAULT_DISCONNECT_REASON),
        }
    }
}

#[cfg(feature = "gdext-bindings")]
/// Populates `JoinLevelPopUp` labels, mode icons, and optional turn-limit text for `level_key`.
fn populate_join_level_popup_nodes(
    screens: &mut ScreenMap,
    texture_loader: &Rc<RefCell<GraphwarTextureLoader>>,
    level_manager: &GraphwarLevelManager,
    level_key: &str,
) -> bool {
    use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use crate::graphwar_turn_manager::TurnMode;

    let Some(popup) = screens.get_mut(Screen::JoinLevelPopUp.name()) else {
        return false;
    };
    let Some(level) = level_manager.get_level_data(level_key) else {
        return false;
    };
    let modes = level.modes;
    let mut title = GraphwarNodes::get_node_by_name_rec::<Label>(
        popup.clone().upcast::<Node>(),
        "LevelTitleLabel",
    )
    .unwrap();
    title.set_text(&level.title);
    let mut desc = GraphwarNodes::get_node_by_name_rec::<TextEdit>(
        popup.clone().upcast::<Node>(),
        "LevelDescriptionEdit",
    )
    .unwrap();
    desc.set_text(&level.description);

    let mut axis = GraphwarNodes::get_node_by_name_rec::<Button>(
        popup.clone().upcast::<Node>(),
        "AxisModeButton",
    )
    .unwrap();
    if let Some(tex) = texture_loader
        .borrow()
        .get_axis_mode_texture(&AxisMode::ALL[modes.axis() as usize])
    {
        axis.set_button_icon(Some(&tex));
    }
    let mut function = GraphwarNodes::get_node_by_name_rec::<Button>(
        popup.clone().upcast::<Node>(),
        "FunctionModeButton",
    )
    .unwrap();
    if let Some(tex) = texture_loader
        .borrow()
        .get_function_mode_texture(&FunctionMode::ALL[modes.function() as usize])
    {
        function.set_button_icon(Some(&tex));
    }
    let mut turn = GraphwarNodes::get_node_by_name_rec::<Button>(
        popup.clone().upcast::<Node>(),
        "TurnModeButton",
    )
    .unwrap();
    if let Some(tex) = texture_loader
        .borrow()
        .get_turn_mode_texture(&TurnMode::ALL[modes.turn() as usize])
    {
        turn.set_button_icon(Some(&tex));
    }
    let mut time = GraphwarNodes::get_node_by_name_rec::<Button>(
        popup.clone().upcast::<Node>(),
        "TimeModeButton",
    )
    .unwrap();
    if let Some(n) = level.turn_limit {
        time.call("set_button_icon", &[Variant::nil()]);
        time.set_text(&n.to_string());
    } else if let Some(tex) = texture_loader
        .borrow()
        .get_time_mode_texture(&TimeMode::ALL[modes.time() as usize])
    {
        time.set_button_icon(Some(&tex));
        time.set_text("");
    }
    true
}

#[cfg(all(feature = "gdext-bindings", feature = "video-codecs"))]
use crate::graphwar_video_writer::GraphwarVideoWriter;

#[cfg(feature = "gdext-bindings")]
impl MediaPathHost for Rc<RefCell<GraphwarLogger>> {
    type Directory = GString;

    fn media_log(&mut self, line: u32, message: std::fmt::Arguments<'_>) {
        let prefix = format!("[{}] src/graphwar_root_node.rs:{line} - ", chrono::Utc::now());
        let message = message.to_string();
        self.borrow_mut().log(prefix + &message);
    }

    fn system_dir(&mut self, dir: i32, shared_storage: bool) -> GString {
        let pictures = godot::classes::os::SystemDir::PICTURES;
        debug_assert_eq!(pictures.ord(), dir);
        Os::singleton().get_system_dir_ex(pictures)
            .shared_storage(shared_storage)
            .done()
    }

    fn os_name(&mut self) -> String {
        Os::singleton().get_name().to_string()
    }

    fn globalize_media_dir(&mut self, path: &str) -> String {
        ProjectSettings::singleton().globalize_path(path).to_string()
    }
}

#[cfg(feature = "gdext-bindings")]
impl GraphwarRootNode {
    fn frame_image(screens: &ScreenMap) -> Option<Gd<Image>> {
        #[cfg(not(feature = "player-build"))]
        if DisplayServer::singleton().get_name() == "headless" {
            return None;
        }
        screens.get(Screen::PlayScreen.name()).map(|screen| {
            screen
                .get_viewport()
                .unwrap()
                .get_texture()
                .unwrap()
                .get_image()
                .unwrap()
        })
    }

    fn create_media_dir(dir: &str) {
        let _ = DirAccess::make_dir_recursive_absolute(dir);
    }
}

#[cfg(feature = "gdext-bindings")]
impl MediaCaptureHost for GraphwarRootNode {
    type Image = Gd<Image>;

    fn media_paths(&mut self) -> &mut impl MediaPathHost {
        &mut self.logger
    }

    fn path_owner(&mut self) -> impl MediaPathHost + '_ {
        Rc::clone(&self.logger)
    }

    fn is_saving_summary(&self) -> bool {
        self.is_saving_summary
    }

    fn capture_countdown_mut(&mut self) -> Option<&mut u32> {
        self.capture_countdown.as_mut()
    }

    fn clear_capture_countdown(&mut self) {
        self.capture_countdown = None;
    }

    fn waiting_for_permissions(&self) -> bool {
        self.waiting_for_permissions
    }

    fn media_deadline_mut(&mut self) -> &mut Option<std::time::Instant> {
        &mut self.clear_media_message_at
    }

    fn call_album_holder(&mut self, holder: &str, method: &str, path: &str) {
        let target = GraphwarNodes::get_node_by_name_rec::<Control>(
            self.base_mut().clone().upcast::<Node>(),
            holder,
        );
        if let Some(mut node) = target {
            node.call_deferred(method, &[path.to_variant()]);
        }
    }

    fn viewport_image(&mut self) -> Option<Self::Image> {
        Self::frame_image(&self.screens)
    }

    fn make_directory(&mut self, dir: &str) {
        Self::create_media_dir(dir);
    }

    fn capture_time(&mut self) -> SystemTime {
        SystemTime::now()
    }

    fn save_png(&mut self, image: &Self::Image, path: &str) -> &'static str {
        image.save_png(path).as_str()
    }

    fn show_save_result(&mut self, message: impl FnOnce() -> String) {
        if let Some(panel) = self.play_screen_control.as_ref() {
            panel.borrow_mut().clear_state();
            panel.borrow_mut().append_debug_text(message());
        }
    }

    fn enable_replay_buttons(&mut self) {
        if let Some(panel) = self.play_screen_control.as_ref() {
            panel.borrow_mut().enable_replay_buttons();
        }
    }

    fn clear_message(&mut self) {
        if let Some(panel) = self.play_screen_control.as_ref() {
            panel.borrow_mut().clear_state();
            panel.borrow_mut().request_function_refresh();
        }
    }

    fn now(&self) -> std::time::Instant {
        std::time::Instant::now()
    }
}

#[cfg(feature = "gdext-bindings")]
impl GraphwarRootNode {
    #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
    fn start_local_server(
        &self,
        #[cfg(not(feature = "player-build"))] level: Option<&str>,
    ) {
        let mut backend = self.backend.borrow_mut();
        #[cfg(not(feature = "player-build"))]
        if let Some(index) = level.and_then(GraphwarCampaignControl::get_level_as_int) {
            return GraphwarRootNode::start_campaign_server(
                &mut backend, self.requested_server_port, index as usize,
            );
        }
        backend.start_server(self.requested_server_port);
    }

    #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
    fn start_local_client(&self) {
        let _started = self.backend.borrow_mut()
            .try_local_client(GraphwarBackend::network_client);
        #[cfg(not(feature = "player-build"))]
        if _started {
            GraphwarRootNode::diag_attach_live_session(self.base.obj_sys() as usize, &self.backend, true);
        }
    }

    #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
    fn start_selected_level(&self) {
        if self.selected_level.is_none() {
            return;
        }
        self.start_local_server(
            #[cfg(not(feature = "player-build"))]
            self.selected_level.as_deref().filter(|_| self.app_mode == AppMode::Campaign),
        );
        self.start_local_client();
        self.backend.borrow_mut().setup_level(
            self.selected_level.as_deref().unwrap(),
            |core| {
                #[cfg(feature = "player-build")]
                core.process();
                #[cfg(not(feature = "player-build"))]
                self.diag_process_client(core, false);
            },
        );
        #[cfg(not(feature = "player-build"))]
        self.diag_action(|| AppBridgeAction::StartLevel(self.selected_level.clone().unwrap()));
    }

    #[cfg(not(all(feature = "video-codecs", feature = "player-build")))]
    fn finish_capture_live(&mut self, reason: &str) {
        self.show_save_result(|| reason.to_owned());
        self.clear_media_message_at =
            Some(std::time::Instant::now() + std::time::Duration::from_secs(3));
        if let Some(panel) = self.play_screen_control.as_ref() {
            panel.borrow_mut().enable_replay_buttons();
        }
        self.capture_countdown = None;
        self.is_saving_summary = false;
    }
}

#[cfg(all(feature = "gdext-bindings", feature = "video-codecs"))]
struct VideoFrame<'a> {
    writer: &'a mut GraphwarVideoWriter,
    screens: &'a ScreenMap,
    backend: &'a Rc<RefCell<GraphwarBackend>>,
    end_tick: &'a u32,
    logger: &'a Rc<RefCell<GraphwarLogger>>,
}

#[cfg(all(feature = "gdext-bindings", feature = "video-codecs"))]
impl VideoCaptureHost for GraphwarRootNode {
    fn recording(&mut self, summary: bool) -> Option<impl RecordingFrame + '_> {
        let writer = Self::active_writer(
            summary,
            || self.capture_countdown.as_mut(),
            &mut self.video_writer,
            &self.waiting_for_permissions,
        )?;
        Some(VideoFrame {
            writer,
            screens: &self.screens,
            backend: &self.backend,
            end_tick: &self.video_end_tick,
            logger: &self.logger,
        })
    }

    fn has_capture_panel(&self) -> bool {
        self.play_screen_control.is_some()
    }

    fn clear_summary(&mut self) {
        self.is_saving_summary = false;
    }

    fn advance_summary(&mut self) {
        self.replay_next_checkpoint_live();
        self.capture_countdown = Some(1);
    }

    fn next_tick(&mut self) {
        self.replay_next_tick_live();
    }

    fn drop_writer(&mut self) {
        self.video_writer = None;
    }

    fn set_hidden_muted(&mut self, hidden: bool) {
        if let Some(audio) = self.audio_control.as_ref() {
            audio.borrow_mut().set_hidden_muted(hidden);
        }
    }
}

#[cfg(all(feature = "gdext-bindings", feature = "video-codecs"))]
impl RecordingFrame for VideoFrame<'_> {
    type Image = Gd<Image>;

    fn video_end_tick(&self) -> u32 {
        *self.end_tick
    }

    fn video_image(&mut self) -> Option<Self::Image> {
        GraphwarRootNode::frame_image(self.screens)
    }

    fn add_video_frame(&mut self, image: &Self::Image) {
        let pixels = image.get_data().to_vec();
        let format = image.get_format().ord();
        self.writer.add_frame(pixels, format);
    }

    fn current_tick(&self) -> u32 {
        let backend = self.backend.borrow_mut();
        let Some(client) = &backend.client else { return 0 };
        let clock = client.get_module::<GraphwarTickHandler>();
        let tick = clock.borrow().current_tick();
        tick
    }

    fn video_destination(&mut self) -> (String, SystemTime) {
        let dir = GraphwarRootNode::get_media_storage_path(Rc::clone(self.logger));
        GraphwarRootNode::create_media_dir(&dir);
        (dir, SystemTime::now())
    }

    fn write_video(&mut self, path: String) -> std::io::Result<()> {
        self.writer.write_video(path)
    }
}

#[cfg(feature = "gdext-bindings")]
impl CommandBusHost for GraphwarRootNode {
    type VideoFrame = Gd<Image>;

    fn permission_wait_mut(&mut self) -> &mut bool {
        &mut self.waiting_for_permissions
    }

    fn arm_capture(&mut self) {
        self.capture_countdown = Some(1);
    }

    fn summary_mut(&mut self) -> &mut bool {
        &mut self.is_saving_summary
    }

    fn on_request_permissions(&mut self) -> bool {
        Os::singleton().request_permissions()
    }

    fn on_play_screen_queue_redraw(&mut self) {
        if let Some(screen) = self.screens.get_mut(Screen::PlayScreen.name()) {
            screen.queue_redraw();
        }
    }

    fn on_replay_pause(&mut self) {
        self.backend.borrow_mut().pause_replay();
    }

    fn on_start_video(&mut self, summary: bool) -> Option<Self::VideoFrame> {
        #[cfg(feature = "video-codecs")]
        {
            #[cfg(not(feature = "player-build"))]
            if DisplayServer::singleton().get_name() == "headless" {
                self.finish_capture_live("No viewport image");
                return None;
            }
            let screen = self.screens.get_mut(Screen::PlayScreen.name())?;
            if summary {
                let viewport_image = screen.get_viewport().unwrap().get_texture().unwrap().get_image().unwrap();
                let size = viewport_image.get_size();
                self.video_writer = Some(GraphwarVideoWriter::new(size.x, size.y, true));
                Some(viewport_image)
            } else {
                let viewport_image = screen.get_viewport().unwrap().get_texture().unwrap().get_image().unwrap();
                let size = viewport_image.get_size();
                self.video_writer = Some(GraphwarVideoWriter::new(size.x, size.y, false));
                if let Some(panel) = &self.play_screen_control {
                    panel.borrow_mut().disable_replay_buttons();
                }
                screen.queue_redraw();
                Some(viewport_image)
            }
        }
        #[cfg(not(feature = "video-codecs"))]
        {
            let _ = summary;
            self.finish_capture_live("Video export requires a build with video-codecs");
            None
        }
    }

    fn on_video_target(&mut self, summary: bool) {
        let backend = self.backend.borrow_mut();
        // Keep the clip clock alive through cleanup and release it before the backend.
        let clock;
        let target = if summary {
            backend
                .replay
                .as_ref()
                .and_then(|replay| replay.clip_checkpoints.last().copied())
        } else {
            // A clip requested after disconnect keeps the writer and the previous target.
            let Some(client) = &backend.client else { return };
            clock = client.get_module::<GraphwarTickHandler>();
            let tick = clock.borrow().current_tick();
            backend.get_next_clip_checkpoint(tick)
        };
        if let Some(end) = target {
            self.video_end_tick = end;
            return;
        }
        #[cfg(feature = "video-codecs")]
        {
            self.video_writer = None;
        }
        if let Some(panel) = &self.play_screen_control {
            panel.borrow_mut().enable_replay_buttons();
            if summary {
                self.is_saving_summary = false;
            }
        }
        if !summary {
            if let Some(audio) = &self.audio_control {
                audio.borrow_mut().set_hidden_muted(false);
            }
        }
    }

    fn on_show_screen(&mut self, screen: Screen) {
        self.switch_to(screen.name());
        #[cfg(not(feature = "player-build"))]
        self.diag_action(|| AppBridgeAction::ShowScreen(screen.name()));
    }

    fn on_show_pop_up(&mut self, popup: Screen) {
        self.open_popup(popup.name());
        #[cfg(not(feature = "player-build"))]
        self.diag_action(|| AppBridgeAction::ShowPopUp(popup.name()));
    }

    fn app_mode_mut(&mut self) -> &mut AppMode {
        &mut self.app_mode
    }

    fn selected_level_mut(&mut self) -> &mut Option<String> {
        &mut self.selected_level
    }

    fn on_populate_join_level_popup(&mut self, level_key: &str) {
        populate_join_level_popup_nodes(
            &mut self.screens, &self.texture_loader, &self.level_manager, level_key,
        );
        #[cfg(not(feature = "player-build"))]
        self.diag_action(|| AppBridgeAction::SelectLevel(level_key.to_owned()));
    }

    fn on_open_add_bot_popup(&mut self) {
        let backend = self.backend.borrow();
        if backend.client.as_ref()
            .is_some_and(crate::graphwar_setup_control::GraphwarSetupControl::is_leader_local)
        {
            let name = Screen::AddBotPopUp.name();
            let _shown = Self::show_pop_up(&mut self.screens, name);
            #[cfg(not(feature = "player-build"))]
            {
                record_root_visibility_writes(self.base.obj_sys() as usize, i64::from(_shown));
                self.diag_action(|| AppBridgeAction::ShowPopUp(name));
            }
        }
    }

    #[cfg(all(feature = "player-build", any(not(test), feature = "standalone")))]
    #[inline(always)]
    fn on_start_level(&mut self) {
        if let Some(level) = &self.selected_level {
            self.backend.borrow_mut().start_server(self.requested_server_port);
            self.backend.borrow_mut().start_client_to_local_server();

            self.backend.borrow_mut().setup_level(level);
        }
    }

    #[cfg(all(feature = "player-build", any(not(test), feature = "standalone")))]
    #[inline(always)]
    fn on_create_game(&mut self) {
        self.backend.borrow_mut().start_server(self.requested_server_port);
        self.backend.borrow_mut().start_client_to_local_server();
    }

    #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
    fn on_start_level(&mut self) {
        self.start_selected_level();
    }

    #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
    fn on_create_game(&mut self) {
        self.start_local_server(
            #[cfg(not(feature = "player-build"))]
            None,
        );
        self.start_local_client();
    }

    fn on_join_address(&mut self) -> Option<std::net::SocketAddr> {
        let edit = GraphwarNodes::get_node_by_name::<LineEdit>(
            self.base_mut().clone().upcast::<Node>(),
            "JoinIpIpLineEdit",
        ).unwrap();
        edit.get_text().to_string().parse().ok()
    }

    fn on_start_client_to_remote_server(&mut self, addr: std::net::SocketAddr) {
        self.backend.borrow_mut()
            .start_client_to_remote_server(
                addr,
                #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
                GraphwarBackend::network_client,
            );
        #[cfg(not(feature = "player-build"))]
        GraphwarRootNode::diag_attach_live_session(self.base.obj_sys() as usize, &self.backend, true);
        #[cfg(not(feature = "player-build"))]
        self.diag_action(|| AppBridgeAction::ConnectRemote(addr.to_string()));
    }

    fn on_stop_client(&mut self) {
        GameStateTransitionHost::on_stop_client(self);
        #[cfg(not(feature = "player-build"))]
        self.diag_action(|| AppBridgeAction::StopMatch);
    }

    fn on_stop_server(&mut self) {
        self.backend.borrow_mut().stop_server();
    }

    fn on_start_lan_broadcaster(&mut self) {
        {
            let mut backend = self.backend.borrow_mut();
            if backend.lan_broadcaster.is_none() {
                let _ = backend.start_lan_broadcaster(self.lan_listen_port);
            }
        }
        #[cfg(not(feature = "player-build"))]
        self.diag_action(|| AppBridgeAction::StartLanAndBroker);
    }

    fn on_stop_lan_broadcaster(&mut self) {
        self.backend.borrow_mut().stop_lan_broadcaster();
        #[cfg(not(feature = "player-build"))]
        self.diag_action(|| AppBridgeAction::StopLanAndBroker);
    }

    fn on_start_server_broker_handler(&mut self) {
        start_broker(&self.backend, self.broker_address, self.base.obj_sys() as usize);
    }

    fn on_stop_server_broker_handler(&mut self) {
        self.backend.borrow_mut().stop_server_broker_handler();
    }

    #[inline(always)]
    fn on_request_add_bot(&mut self, strength: u32) {
        self.backend.borrow_mut().request_add_bot(strength);
        #[cfg(not(feature = "player-build"))]
        self.diag_action(|| AppBridgeAction::AddBot(strength));
        #[cfg(not(feature = "player-build"))]
        self.diag_action(|| AppBridgeAction::SyncSetupState);
    }

    fn on_toggle_mute(&mut self) {
        let Some(audio) = &self.audio_control else {
            return;
        };
        let next = !audio.borrow().muted;
        audio.borrow_mut().set_muted(next);
        self.player_config.borrow_mut().set_muted(next);
        #[cfg(not(feature = "player-build"))]
        self.diag_action(|| AppBridgeAction::ToggleMute(next));
    }

    fn on_toggle_names(&mut self) {
        let _show_names = if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().toggle_names()
        } else {
            true
        };
        #[cfg(not(feature = "player-build"))]
        self.diag_action(|| AppBridgeAction::ToggleNames(_show_names));
    }

    fn on_toggle_view_functions(&mut self) {
        let _view_functions = if let Some(psc) = &self.play_screen_control {
            psc.borrow_mut().toggle_view_functions()
        } else {
            false
        };
        #[cfg(not(feature = "player-build"))]
        self.diag_action(|| AppBridgeAction::ToggleViewFunctions(_view_functions));
    }

    fn on_replay_update(&mut self) {
        if let Some(replay_ctrl) = &self.replay_screen_control {
            replay_ctrl.borrow_mut().update();
        }
        #[cfg(not(feature = "player-build"))]
        self.diag_action(|| AppBridgeAction::ReplayUpdate);
    }

    fn on_enable_replay_buttons(&mut self) {
        if let Some(panel) = &self.play_screen_control {
            panel.borrow_mut().enable_replay_buttons();
        }
    }

    fn on_disable_replay_buttons(&mut self) {
        if let Some(panel) = &self.play_screen_control {
            panel.borrow_mut().disable_replay_buttons();
        }
    }

    fn on_replay_next_checkpoint(&mut self) {
        self.replay_next_checkpoint_live();
    }

    fn on_replay_prev_checkpoint(&mut self) {
        self.replay_prev_checkpoint_live();
    }

    fn on_replay_first_checkpoint(&mut self) {
        self.replay_first_checkpoint_live();
    }

    fn on_replay_toggle_pause(&mut self) {
        self.backend.borrow_mut().toggle_replay_pause();
    }

    fn on_update_replay_mute(&mut self) {
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_hidden_muted(self.backend.borrow().is_paused());
        }
    }

    fn on_plane_clear_state(&mut self) {
        self.clear_plane_state();
    }

    fn on_play_screen_clear_state(&mut self) {
        if let Some(panel) = &self.play_screen_control {
            panel.borrow_mut().clear_state();
        }
    }

    fn on_plane_queue_redraw(&mut self) {
        if let Some(plane) = &mut self.play_plane {
            plane.queue_redraw();
        }
    }

    fn on_plane_update_entities(&mut self) {
        if let Some(plane) = &mut self.play_plane {
            plane.bind_mut().update_entities();
        }
    }

    fn on_set_hidden_muted(&mut self, hidden: bool) {
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_hidden_muted(hidden);
        }
    }

    fn on_finish_play(&mut self, save_if_playing: bool) {
        let mut backend = self.backend.borrow_mut();
        if let Some(client) = &backend.client {
            if save_if_playing && matches!(self.app_mode, AppMode::Campaign | AppMode::Multiplayer) {
                let recorder = client.get_module::<GraphwarGameRecorder>();
                recorder.borrow_mut().save_game();
            }
        }
        if let Some(audio) = &self.audio_control {
            audio.borrow_mut().set_hidden_muted(false);
        }
        self.selected_level = None;
        backend.stop_client();
        backend.stop_server();
        #[cfg(feature = "video-codecs")]
        {
            self.video_writer = None;
        }
        #[cfg(not(feature = "player-build"))]
        {
            self.diag_clear_session();
            self.diag_clear_manual_audio_functions();
            self.diag_action(|| AppBridgeAction::StopMatch);
        }
    }

    fn on_check_save_level(&mut self) {
        self.check_save_level();
    }

    fn on_enable_play_chat_button(&mut self, enabled: bool) {
        #[cfg(not(feature = "player-build"))]
        if self.has_demo_wiring() {
            return;
        }
        let mut setup = GraphwarNodes::get_node_by_name::<GraphwarSetupControl>(
            self.base_mut().clone(), "GraphwarSetupControl",
        ).unwrap();
        setup.bind_mut().enable_play_chat_button(enabled);
    }

    fn on_setup_clear_state(&mut self) {
        #[cfg(not(feature = "player-build"))]
        if self.has_demo_wiring() {
            return;
        }
        let mut setup = GraphwarNodes::get_node_by_name::<GraphwarSetupControl>(
            self.base_mut().clone(), "GraphwarSetupControl",
        ).unwrap();
        setup.bind_mut().clear_state(&self.texture_loader.borrow());
    }

    #[inline(always)]
    fn on_log(&mut self, line: u32, message: &str) {
        let prefix = format!("[{}] src/graphwar_root_node.rs:{line} - ", chrono::Utc::now());
        let message = format!("{message}");
        self.logger.borrow_mut().log(prefix + &message);
    }

    fn on_iap_unlock_skins(&mut self) {
        if let Some(holder) = &mut self.iap_holder {
            holder.call_deferred("purchase_graphwar_support", &[]);
        }
    }

    fn on_backend_button_pressed(&mut self, cmd: &str) {
        self.backend.borrow_mut().button_pressed(cmd);
        #[cfg(not(feature = "player-build"))]
        if !matches!(cmd, "start_game" | "fire") {
            self.diag_action(|| AppBridgeAction::BackendButton(cmd.to_owned()));
        }
    }
}

#[cfg(feature = "gdext-bindings")]
/// Main scene root `Node` driving UI screens, controllers, and the 60 Hz backend runtime.
#[derive(GodotClass)]
#[class(base = Node)]
pub struct GraphwarRootNode {
    /// Base Godot `Node` handle.
    base: Base<Node>,

    /// Live `GraphwarFunctionInput` node inside `PlayScreen`.
    function_input: Option<Gd<GraphwarFunctionInput>>,

    /// Live `GraphwarPlane` node inside `PlayScreen`.
    play_plane: Option<Gd<GraphwarPlane>>,

    /// In-app purchase holder (`IAP_holder`), ad banner container (`Ad_holder`), and ownership node (`GraphwarAdSwitch`).
    iap_holder: Option<Gd<Control>>,
    ad_holder: Option<Gd<Control>>,
    ad_switch: Option<Gd<GraphwarAdSwitch>>,

    /// Scene-wide button manager forwarding commands to `button_rx`.
    button_manager: Option<Rc<RefCell<ButtonManager>>>,

    /// Receiver drained each frame in `process` and routed through `process_button_pressed`.
    button_rx: Option<Receiver<String>>,

    /// Channel receiving loaded replay events from `ReplayLobby`.
    replay_events_rx: Option<Receiver<LoadedGame>>,

    /// Math keypad button manager scoped to `PlayScreen` descendants.
    function_button_manager: Option<Rc<RefCell<FunctionButtonManager>>>,

    /// Screen and popup items collected under `ScreensControl`.
    screens: ScreenMap,

    /// Shared backend managing sessions, LAN UDP discovery, and global broker connections.
    pub(crate) backend: Rc<RefCell<GraphwarBackend>>,

    /// Active match HUD and end-game popup controller mounted in `ready`.
    play_screen_control: Option<Rc<RefCell<GraphwarPlayScreenControl>>>,

    /// Campaign progress and level-button controller mounted in `ready`.
    campaign_control: Option<Rc<RefCell<GraphwarCampaignControl>>>,

    /// Multiplayer lobby source toggle controller mounted in `ready`.
    lobby_control: Option<Rc<RefCell<GraphwarLobbyControl>>>,

    /// Player customization screen controller mounted in `ready`.
    player_screen_control: Option<Rc<RefCell<GraphwarPlayerScreenControl>>>,

    /// Replay browser controller loading replay entries incrementally per frame.
    replay_screen_control: Option<Rc<RefCell<GraphwarReplayScreenControl>>>,

    /// Match audio and mute controller mounted in `ready`.
    audio_control: Option<Rc<RefCell<GraphwarAudioControl>>>,

    /// Currently selected campaign level key (for example, `"level_0"`).
    selected_level: Option<String>,

    /// Campaign level metadata table initialized in `init`.
    level_manager: GraphwarLevelManager,

    /// Shared texture loader handle initialized in `init`.
    texture_loader: Rc<RefCell<GraphwarTextureLoader>>,

    /// Shared player configuration handle (`user://player.config`) initialized in `init`.
    player_config: Rc<RefCell<GraphwarPlayerConfig>>,

    /// Active video encoder while recording a clip or match summary.
    #[cfg(feature = "video-codecs")]
    video_writer: Option<GraphwarVideoWriter>,

    /// Remaining frame delay before capturing a screenshot or summary frame.
    capture_countdown: Option<u32>,

    /// Deadline after which the media save status message is cleared.
    clear_media_message_at: Option<std::time::Instant>,

    /// A direct address bypasses global directory lookup.
    broker_address: Option<std::net::SocketAddr>,

    /// Optional crash report collector endpoint parsed from CLI options.
    crash_report_address: Option<std::net::SocketAddr>,

    /// Optional local server listen port requested via `--server-port`.
    requested_server_port: Option<u16>,

    /// Target end tick for the active video clip or summary export.
    video_end_tick: u32,

    /// Active LAN UDP discovery broadcast/listen port.
    lan_listen_port: u16,

    /// Whether a summary video export is currently running.
    is_saving_summary: bool,

    /// Whether screenshot or video capture is awaiting an OS permissions callback.
    waiting_for_permissions: bool,

    /// Active top-level application mode.
    app_mode: AppMode,

    /// Client game state observed on the previous frame.
    previous_game_state: Option<GraphwarGameState>,

    /// Shared HTTP debug logger instance also registered as `GLOBAL_LOGGER`.
    logger: Rc<RefCell<GraphwarLogger>>,
}

#[cfg(feature = "gdext-bindings")]
impl GraphwarRootNode {
    pub fn get_texture_loader(&self) -> Rc<RefCell<GraphwarTextureLoader>> {
        Rc::clone(&self.texture_loader)
    }

    pub fn get_player_config(&self) -> Rc<RefCell<GraphwarPlayerConfig>> {
        Rc::clone(&self.player_config)
    }

    pub fn get_graphwar_backend(&self) -> Rc<RefCell<GraphwarBackend>> {
        Rc::clone(&self.backend)
    }

    fn collect_screens(&mut self, screens: Gd<Control>) {
        for node in screens.get_children().iter_shared() {
            if let Ok(item) = node.clone().try_cast::<CanvasItem>() {
                let node_name = node.get_name();
                let name = node_name.to_string();
                #[cfg(not(feature = "player-build"))]
                if !self.screens.contains_key(&name) {
                    self.diag_push_screen_order(name.clone());
                }
                self.screens.insert(name, item);
            }
        }
    }

    /// Returns a shared handle to the root texture loader.
    pub fn texture_loader(&self) -> Rc<RefCell<GraphwarTextureLoader>> {
        self.get_texture_loader()
    }

    /// Returns a shared handle to the root player configuration.
    pub fn player_config(&self) -> Rc<RefCell<GraphwarPlayerConfig>> {
        self.get_player_config()
    }

    /// Returns a shared handle to the active `PlayScreen` HUD controller, if mounted.
    pub fn play_screen_control(&self) -> Option<Rc<RefCell<GraphwarPlayScreenControl>>> {
        self.play_screen_control.clone()
    }

    /// Returns a shared handle to the audio controller, if mounted.
    pub fn audio_control(&self) -> Option<Rc<RefCell<GraphwarAudioControl>>> {
        self.audio_control.clone()
    }

    fn mount_audio_control(&mut self, root: &Gd<Node>) {
        let audio = {
            let mut backend = self.backend.borrow_mut();
            let textures = self.texture_loader.clone();
            GraphwarAudioControl::new(root.clone(), &mut backend, textures)
        };
        let audio = self.audio_control.insert(audio);
        audio
            .borrow_mut()
            .set_muted(self.player_config.borrow().muted);
    }

    fn pump_audio_frame(&mut self) {
        if let Some(audio) = &self.audio_control {
            #[cfg(not(feature = "player-build"))]
            if self.diag_pump_manual_audio(audio) {
                return;
            }
            audio.borrow_mut().process(&self.backend.borrow());
        }
    }

    fn mount_replay_screen(&mut self, root: &Gd<Node>) {
        let (ctrl, events_rx) = GraphwarReplayScreenControl::new(root.clone());
        #[cfg(not(feature = "player-build"))]
        {
            let path_rx = ctrl.borrow().install_path_channel();
            self.diag_set_replay_path_rx(path_rx);
        }
        self.replay_screen_control = Some(ctrl);
        self.replay_events_rx = Some(events_rx);
    }

    /// Shows `queried` exclusively while hiding all other screens and scheduling deferred ad-view transitions.
    fn show_screen(
        screens: &mut ScreenMap,
        queried: &str,
        mut ad_holder: Option<Gd<Control>>,
        root_key: usize,
    ) -> i64 {
        #[cfg(feature = "player-build")]
        let _ = root_key;
        let mut writes = 0;
        for (name, node) in screens {
            let play_visible = name == GAME_SCREEN_NAME && node.is_visible();
            let swap = screen_swap(name, queried, ad_holder.is_some(), play_visible);
            if let (Some(method), Some(holder)) = (swap.deferred_method(), ad_holder.as_mut()) {
                holder.call_deferred(method, &[]);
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
            &mut self.screens, name, self.ad_holder.clone(), root_key,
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

    fn clear_plane_state(&mut self) {
        if let Some(plane) = &mut self.play_plane {
            plane.bind_mut().clear_state();
        }
    }

    fn live_backend_game_state(&self) -> Option<GraphwarGameState> {
        let backend = self.backend.borrow();
        let client = backend.client.as_ref()?;
        let state = client.get_module::<GraphwarGameStateManager>().borrow().game_state();
        Some(state)
    }

    fn replay_first_checkpoint_live(&self) {
        self.backend.borrow_mut().go_to_first_replay_checkpoint();
    }

    fn replay_next_checkpoint_live(&self) {
        self.backend.borrow_mut().go_to_next_replay_checkpoint();
    }

    fn replay_prev_checkpoint_live(&self) {
        self.backend.borrow_mut().go_to_previous_replay_checkpoint();
    }

    #[cfg(feature = "video-codecs")]
    fn replay_next_tick_live(&self) {
        self.backend.borrow_mut().advance_replay_tick();
    }

    /// Connects to a room selected from the lobby list.
    pub(crate) fn process_join_button_pressed(&mut self, addr: std::net::SocketAddr) {
        self.backend.borrow_mut()
            .start_client_to_remote_server(
                addr,
                #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
                GraphwarBackend::network_client,
            );
        #[cfg(not(feature = "player-build"))]
        Self::diag_attach_live_session(self.diag_key(), &self.backend, true);
    }

    fn process_replay_button_pressed(&mut self, events: LoadedGame) {
        #[cfg(not(feature = "player-build"))]
        self.diag_init_replay_session();
        self.backend.borrow_mut().start_client_to_replay(
            events,
            #[cfg(not(feature = "player-build"))]
            |client| self.diag_observe_replay(client),
        );
        if let Some(panel) = &self.play_screen_control {
            panel.borrow_mut().enable_replay_buttons();
        }
    }

    fn process_frame_controls(&mut self) {
        #[cfg(not(feature = "player-build"))]
        self.diag_prepare_frame();
        if let Some(panel) = &self.play_screen_control {
            panel.borrow_mut().process(&self.backend.borrow());
        }
        if let Some(lobby) = &self.replay_screen_control {
            lobby.borrow_mut().process(&self.texture_loader.borrow());
        }
        self.pump_audio_frame();
    }

    #[cfg_attr(feature = "player-build", inline(always))]
    fn pump_live_backend_frame(&mut self) {
        #[cfg(not(feature = "player-build"))]
        let mut ticks_stepped = 0;
        self.backend.borrow_mut().process(
            #[cfg(not(feature = "player-build"))]
            crate::graphwar_replay_player::GraphwarReplayPlayer::process,
            #[cfg(not(feature = "player-build"))]
            |core, replay| ticks_stepped = self.diag_process_client(core, replay),
        );
        #[cfg(not(feature = "player-build"))]
        self.diag_record_backend_pump(ticks_stepped);

        self.process_frame_controls();
        let current = self.live_backend_game_state();
        process_game_state_transition(self, current);
    }

    /// Runs pending screenshot and video capture processing for the current frame.
    fn process_media_capture_frame(&mut self) {
        Self::process_capture(self);
        #[cfg(feature = "video-codecs")]
        Self::process_video_capture(self);
    }

    #[cfg(not(feature = "player-build"))]
    pub(crate) fn is_demo_wired(&self) -> bool {
        self.has_demo_wiring()
    }
}

#[cfg(feature = "gdext-bindings")]
fn diagnostic_arg(arg: &str) -> bool {
    arg == "--selftest" || arg == "--dump-tree" || arg.starts_with("--shots=")
}

#[cfg(feature = "gdext-bindings")]
fn initial_options(argv: Vec<String>) -> StartupOptions {
    #[cfg(not(feature = "player-build"))]
    let argv = argv.into_iter().filter(|arg| !diagnostic_arg(arg)).collect();
    Args::startup_from(argv, |line, message| {
        println!("[{}] src/graphwar_root_node.rs:{line} - {message}", chrono::Utc::now());
    })
}

#[cfg(feature = "gdext-bindings")]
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
    let mut backend = backend.borrow_mut();
    if backend.live_broker_running() {
        return true;
    }
    if let Some(addr) = address {
        return backend.start_broker_endpoint(&BrokerEndpoint::Direct(addr));
    }
    let endpoint = broker_endpoint(
        None,
        std::env::var("GW2_BROKER_ADDR").ok().as_deref(),
        std::env::var("GW2_BROKER_URL").ok().as_deref(),
        || DisplayServer::singleton().get_name() == "headless"
            || GraphwarRootNode::user_args().iter().any(|arg| diagnostic_arg(arg)),
    );
    endpoint.is_some_and(|endpoint| backend.start_broker_endpoint(&endpoint))
}

#[cfg(feature = "gdext-bindings")]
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

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
include!("../re/scaffold/graphwar_root_node_diagnostics.rs");

#[cfg(all(test, feature = "gdext-bindings", not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_root_node__d1_tests.rs"]
mod live_tests;

impl GraphwarRootNode {
    /// Return the selected level after a Team 1 victory in a completed game.
    pub fn completed_level<'a>(
        selected: &'a Option<String>,
        previous: Option<GraphwarGameState>,
        backend: &std::cell::RefCell<crate::graphwar_backend::GraphwarBackend>,
    ) -> Option<&'a String> {
        use crate::graphwar_game_state_manager::{GraphwarGameResult, GraphwarGameStateManager};
        let level = selected.as_ref()?;
        if previous != Some(GraphwarGameState::EndingGame) {
            return None;
        }
        let backend = backend.borrow();
        let client = backend.client.as_ref()?;
        let manager = client.get_module::<GraphwarGameStateManager>();
        let winner = manager.borrow().winner;
        (winner == Some(GraphwarGameResult::Team1)).then_some(level)
    }
}

#[cfg_attr(feature = "gdext-bindings", godot_api)]
impl GraphwarRootNode {
    #[cfg(feature = "gdext-bindings")]
    /// Handle one button before receiving the next command.
    pub fn process_button_pressed(&mut self, cmd: &str) {
        let matched = process_button_pressed(self, cmd);
        #[cfg(not(feature = "player-build"))]
        self.diag_set_last_command(button_command_tag(matched));
        #[cfg(feature = "player-build")]
        let _ = matched;
    }

    #[cfg(feature = "gdext-bindings")]
    fn check_save_level(&self) {
        let Some(level) = Self::completed_level(
            &self.selected_level, self.previous_game_state, &self.backend,
        ) else { return };
        if let Some(control) = &self.campaign_control {
            control.borrow_mut().save_current_level(level);
        }
    }

    #[cfg(feature = "gdext-bindings")]
    /// Callback invoked by `MainLoop.on_request_permissions_result`.
    #[func]
    pub fn request_permissions_result(&mut self, permission: GString, granted: bool) {
        {
            let prefix = format!("[{}] src/graphwar_root_node.rs:861 - ", chrono::Utc::now());
            let message = format!("{PERMISSIONS_RESULT_PREFIX}{} = {granted}.", permission.to_string());
            self.logger.borrow_mut().log(prefix + &message);
        }
        self.waiting_for_permissions = false;
    }

    #[cfg(feature = "gdext-bindings")]
    /// Unlocks cosmetic items, persists unlock state, updates `GraphwarAdSwitch`, and destroys active ad views.
    #[func]
    fn purchase_confirmed(&mut self) {
        #[cfg(not(feature = "player-build"))]
        self.ensure_scene_graph();
        if let Some(psc) = &self.player_screen_control {
            let mut ctrl = psc.borrow_mut();
            let mut host = crate::graphwar_player_screen_control::GodotPlayerScreenHost::new(None);
            ctrl.unlock(&mut host);
        }
        self.player_config.borrow_mut().unlock();
        if let Some(switch) = &mut self.ad_switch {
            switch.bind_mut().write_owned(true);
        }
        if let Some(holder) = &mut self.ad_holder {
            holder.call_deferred(AD_VIEW_METHODS[1], &[]);
        }
    }

    #[cfg(feature = "gdext-bindings")]
    /// Displays `PendingBlock` on the player customization screen and locks cosmetic submission.
    #[func]
    fn purchase_pending(&mut self) {
        #[cfg(not(feature = "player-build"))]
        self.ensure_scene_graph();
        if let Some(psc) = &self.player_screen_control {
            let mut ctrl = psc.borrow_mut();
            let mut host = crate::graphwar_player_screen_control::GodotPlayerScreenHost::new(None);
            ctrl.pending(&mut host);
        }
        self.player_config.borrow_mut().lock();
    }

    #[cfg(feature = "gdext-bindings")]
    /// Locks cosmetic items, persists locked state, and clears `GraphwarAdSwitch`.
    #[func]
    fn purchase_denied(&mut self) {
        #[cfg(not(feature = "player-build"))]
        self.ensure_scene_graph();
        if let Some(psc) = &self.player_screen_control {
            let mut ctrl = psc.borrow_mut();
            let mut host = crate::graphwar_player_screen_control::GodotPlayerScreenHost::new(None);
            ctrl.lock(&mut host);
        }
        self.player_config.borrow_mut().lock();
        if let Some(switch) = &mut self.ad_switch {
            switch.bind_mut().write_owned(false);
        }
    }

    #[cfg(feature = "gdext-bindings")]
    /// Appends `message` to the global debug logger without re-borrowing `GraphwarRootNode`.
    #[func(gd_self)]
    fn log(_this: Gd<Self>, message: String) {
        crate::graphwar_logger::log_global(message);
    }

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

impl GraphwarRootNode {
    /// Resolves and logs the output directory used for saving screenshots and video clips.
    pub fn get_media_storage_path(mut host: impl MediaPathHost) -> String {
        let dir = host.system_dir(PICTURES_SYSTEM_DIR, false);
        host.media_log(904, format_args!("save_path = {dir}."));
        if host.os_name() == IOS_OS_NAME {
            host.globalize_media_dir(IOS_MEDIA_DIR)
        } else {
            format!("{dir}{MEDIA_DIR_SUFFIX}")
        }
    }
}

#[cfg(feature = "gdext-bindings")]
#[godot_api]
impl INode for GraphwarRootNode {
    fn init(base: Base<Node>) -> Self {
        let player_config = Rc::new(RefCell::new(GraphwarPlayerConfig::new()));
        let options = initial_options(Self::user_args());
        let logger = Rc::new(RefCell::new(GraphwarLogger::new(options.logger_port)));
        crate::graphwar_logger::set_global_logger(Rc::clone(&logger));
        let screens = ScreenMap::new();
        let backend = Rc::new(RefCell::new(GraphwarBackend::new(Rc::clone(&player_config))));
        let level_manager = GraphwarLevelManager::new();
        let texture_loader = Rc::new(RefCell::new(GraphwarTextureLoader::new()));

        #[cfg(not(feature = "player-build"))]
        reset_root_diagnostics(base.obj_sys() as usize);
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

    fn ready(&mut self) {
        #[cfg(target_os = "linux")]
        crate::linux_signals::install();
        crate::backtracer::Backtracer::install_panic_log_hook();
        crate::graphwar_crash_reporter::GraphwarCrashReporter::send_pending_report(
            self.crash_report_address,
        );
        let prefix = format!("[{}] src/graphwar_root_node.rs:1302 - ", chrono::Utc::now());
        self.logger.borrow_mut().log(prefix + "Root node ready");
        if let Some(mut window) = self.base_mut().get_tree().get_root() {
            window.set_layout_direction(LayoutDirection::LTR);
        }
        let root = self.base_mut().clone();

        #[cfg(not(feature = "player-build"))]
        {
            self.diag_inc_ready();
            if self.has_demo_wiring() || root.get_child_count() == 0 {
                self.ensure_scene_graph();
                return;
            }
        }

        self.function_input = Some(
            GraphwarNodes::get_node_by_name::<GraphwarFunctionInput>(
                root.clone().upcast::<Node>(),
                "GraphwarFunctionInput",
            )
            .unwrap(),
        );
        if let Some(mut input) = self.function_input.clone() {
            let backend = self.backend.clone();
            input.bind_mut().set_update_callback(Box::new(move |text| {
                backend.borrow_mut().function_text_update(text);
            }));
            let backend = self.backend.clone();
            input
                .bind_mut()
                .set_button_callback(Box::new(move |command| {
                    backend.borrow_mut().button_pressed(command);
                }));
        }
        self.play_plane = Some(
            GraphwarNodes::get_node_by_name::<GraphwarPlane>(
                root.clone().upcast::<Node>(),
                PLANE_NODE_NAME,
            )
            .unwrap(),
        );

        let (tx, rx) = mpsc::channel();
        self.button_rx = Some(rx);
        self.button_manager = Some(ButtonManager::new(
            root.clone(),
            Box::new(move |command| {
                tx.send(command.to_owned()).unwrap();
            }),
        ));
        let play = GraphwarNodes::get_node_by_name_rec::<Node>(
            root.clone().upcast::<Node>(),
            GAME_SCREEN_NAME,
        )
        .unwrap();
        let backend = self.backend.clone();
        self.function_button_manager = Some(FunctionButtonManager::new(
            play,
            self.function_input.clone().unwrap(),
            Box::new(move |command| {
                backend.borrow_mut().button_pressed(command);
            }),
        ));

        let screens = GraphwarNodes::get_node_by_name_rec::<Control>(
            root.clone().upcast::<Node>(),
            HOLDER_NAMES[0],
        )
        .unwrap();
        self.collect_screens(screens);
        self.play_screen_control = Some(GraphwarPlayScreenControl::new(
            root.clone(),
            self.backend.clone(),
            self.texture_loader.clone(),
        ));
        let campaign =
            self.campaign_control
                .insert(Rc::new(RefCell::new(GraphwarCampaignControl::new(
                    root.clone(),
                ))));
        campaign.borrow_mut().load_current_level();
        self.lobby_control = Some(GraphwarLobbyControl::new(root.clone()));

        let player = self
            .player_screen_control
            .insert(GraphwarPlayerScreenControl::new(
                root.clone(),
                self.player_config.clone(),
            ));
        {
            let mut ctrl = player.borrow_mut();
            let loader = self.texture_loader.borrow();
            #[cfg(feature = "player-build")]
            ctrl.load_items(&loader);
            #[cfg(not(feature = "player-build"))]
            {
                let mut host = GodotPlayerScreenHost::new(Some(&loader));
                ctrl.load_items(&mut host);
            }
        }
        self.mount_replay_screen(&root);

        self.iap_holder =
            GraphwarNodes::get_node_by_name_rec(root.clone().upcast::<Node>(), HOLDER_NAMES[1]);
        self.ad_holder =
            GraphwarNodes::get_node_by_name_rec(root.clone().upcast::<Node>(), HOLDER_NAMES[2]);
        self.ad_switch = Some(
            GraphwarNodes::get_node_by_name::<GraphwarAdSwitch>(
                root.clone().upcast::<Node>(),
                AD_HOLDER_CLASS,
            )
            .unwrap(),
        );
        self.mount_audio_control(&root);

        let permissions = self.base().callable("request_permissions_result");
        self.base_mut().get_tree().connect_flags(
            "on_request_permissions_result",
            &permissions,
            ConnectFlags::DEFERRED,
        );
        let confirmed = self.base().callable("purchase_confirmed");
        let pending = self.base().callable("purchase_pending");
        let denied = self.base().callable("purchase_denied");
        if let Some(holder) = &mut self.iap_holder {
            holder.connect_flags("purchase_confirmed", &confirmed, ConnectFlags::DEFERRED);
            holder.connect_flags("purchase_pending", &pending, ConnectFlags::DEFERRED);
            holder.connect_flags("purchase_denied", &denied, ConnectFlags::DEFERRED);
        }

        let mut label = GraphwarNodes::get_node_by_name_rec::<Label>(
            self.base_mut().clone().upcast::<Node>(),
            "VersionLabel",
        )
        .unwrap();
        label.set_text(&crate::graphwar_version::graphwar_version_get_full_version());
    }

    /// Per-frame driver handling media capture, queued UI button commands, replay selection,
    /// the 60 Hz backend runtime, state transitions, and HTTP debug logger polling.
    fn process(&mut self, _delta: f64) {
        #[cfg(target_os = "linux")]
        crate::linux_signals::dispatch(crate::backtracer::handle_interrupt);
        #[cfg(not(feature = "player-build"))]
        self.diag_inc_process();
        self.process_media_capture_frame();

        while let Some(cmd) = self.button_rx.as_ref().and_then(|rx| rx.try_recv().ok()) {
            self.process_button_pressed(&cmd);
        }
        while let Some(events) = self.replay_events_rx.as_ref().and_then(|rx| rx.try_recv().ok()) {
            #[cfg(not(feature = "player-build"))]
            self.diag_record_replay_path();
            self.process_replay_button_pressed(events);
        }

        #[cfg(feature = "player-build")]
        self.pump_live_backend_frame();
        #[cfg(not(feature = "player-build"))]
        if !self.is_demo_wired() {
            self.pump_live_backend_frame();
        }
        self.logger.borrow_mut().process();
    }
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
    let args = match all.iter().position(|arg| arg == USER_ARGS_SEPARATOR) {
        Some(pos) => all[pos + 1..].to_vec(),
        None => Vec::new(),
    };
    std::iter::once(USER_ARGS_PROGRAM_NAME.to_owned())
        .chain(args)
        .collect()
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

/// Application name configured on the `clap` command parser.
pub const CLI_COMMAND_NAME: &str = "Graphwar II";

/// Crate version reported by `--version` on the `clap` command parser.
pub const CLI_VERSION: &str = "0.1.0";

#[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
include!("../re/scaffold/graphwar_root_node_model.rs");

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_root_node__user_args_tests.rs"]
mod user_args_tests;

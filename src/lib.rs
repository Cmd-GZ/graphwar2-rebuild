//! Graphwar II core GDExtension library (`graphwarrust`).

#![allow(dead_code)]

#[cfg(feature = "gdext-bindings")]
use {
    godot::{classes::Node, prelude::Gd},
    graphwar_button::GraphwarButton,
    graphwar_function_input::GraphwarFunctionInput,
};

#[cfg(not(feature = "gdext-bindings"))]
use _scaffold::button_scene::{Gd, GraphwarButton, GraphwarFunctionInput, Node};

#[cfg(all(
    gw2_portable_mingw,
    not(all(
        target_os = "windows",
        target_arch = "x86_64",
        target_env = "gnu",
        feature = "player-build",
        not(feature = "video-codecs")
    ))
))]
compile_error!("Portable MinGW math requires a Windows x64 GNU player without video.");

#[cfg(any(
    all(target_os = "windows", target_arch = "x86_64", not(gw2_portable_mingw)),
    all(
        target_os = "linux",
        target_env = "gnu",
        target_arch = "x86_64",
        target_pointer_width = "64"
    )
))]
#[path = "../compat/math/mod.rs"]
mod function_math;
#[cfg(not(any(
    all(target_os = "windows", target_arch = "x86_64", not(gw2_portable_mingw)),
    all(
        target_os = "linux",
        target_env = "gnu",
        target_arch = "x86_64",
        target_pointer_width = "64"
    )
)))]
use std::primitive::f64 as function_math;

pub mod axis_drawer;
pub mod backtracer;
pub mod button_manager;
pub mod effect_drawer;
pub mod entity_drawer;
pub mod function_button_manager;
pub mod function_drawer;
pub mod function_history_recorder;
pub mod function_token;
pub mod graphwar_ad_switch;
pub mod graphwar_audio_control;
pub mod graphwar_backend;
pub mod graphwar_ban_list;
pub mod graphwar_button;
pub mod graphwar_campaign_control;
pub mod graphwar_client_connection_handler;
pub mod graphwar_color_manager;
pub mod graphwar_computer_player_manager;
pub mod graphwar_crash_reporter;
pub mod graphwar_draw_util;
pub mod graphwar_effect_manager;
pub mod graphwar_entity_effect_manager;
pub mod graphwar_event;
pub mod graphwar_event_handler;
pub mod graphwar_event_queue;
pub mod graphwar_function_evolutionator;
pub mod graphwar_function_input;
pub mod graphwar_function_manager;
pub mod graphwar_game_client;
pub mod graphwar_game_info;
pub mod graphwar_game_recorder;
pub mod graphwar_game_server;
pub mod graphwar_game_state_manager;
pub mod graphwar_graphics_manager;
pub mod graphwar_id_maker;
pub mod graphwar_lan_broadcaster_v6;
pub mod graphwar_lan_vbox;
pub mod graphwar_level_generator;
pub mod graphwar_level_manager;
pub mod graphwar_life_manager;
pub mod graphwar_lobby_control;
pub mod graphwar_local_player_manager;
pub mod graphwar_logger;
pub mod graphwar_long_press_animation;
pub mod graphwar_mode_manager;
pub mod graphwar_module_container;
pub mod graphwar_name_manager;
pub mod graphwar_nodes;
pub mod graphwar_obstacle_manager;
pub mod graphwar_path_calculator;
pub mod graphwar_plane;
pub mod graphwar_plane_pos_manager;
pub mod graphwar_play_screen_control;
pub mod graphwar_player_config;
pub mod graphwar_player_manager;
pub mod graphwar_player_screen_control;
pub mod graphwar_rank_manager;
pub mod graphwar_remote_event_handler;
pub mod graphwar_replay_control;
pub mod graphwar_replay_player;
pub mod graphwar_replay_reader;
pub mod graphwar_root_node;
pub mod graphwar_server_broker_handler;
pub mod graphwar_server_connection_handler;
pub mod graphwar_setup_control;
pub mod graphwar_shot_calculator;
pub mod graphwar_soldier_manager;
pub mod graphwar_stream_buffer;
pub mod graphwar_target_manager;
pub mod graphwar_team_manager;
pub mod graphwar_texture_loader;
pub mod graphwar_tick_handler;
pub mod graphwar_turn_manager;
pub mod graphwar_version;
#[cfg(feature = "video-codecs")]
pub mod graphwar_video_writer;
pub mod math_function;
pub mod obstacle_drawer;
pub mod player_showcase;
pub mod polish_notation_converter;
pub mod server_broker_request_connection;
pub mod time_probe;
pub mod weak_caller;

// Host lifetime guards for the dynamically loaded extension.
#[cfg(feature = "gdext-bindings")]
#[path = "../compat/runtime/bot_workers.rs"]
pub(crate) mod bot_workers;
#[cfg(all(target_os = "linux", any(feature = "gdext-bindings", test)))]
#[path = "../compat/runtime/linux_signals.rs"]
pub(crate) mod linux_signals;

#[cfg(feature = "gdext-bindings")]
struct GraphwarExtension;

#[cfg(feature = "gdext-bindings")]
#[godot::init::gdextension]
unsafe impl godot::init::ExtensionLibrary for GraphwarExtension {
    fn min_level() -> godot::init::InitLevel {
        godot::init::InitLevel::Core
    }

    fn on_stage_init(stage: godot::init::InitStage) {
        if stage == godot::init::InitStage::Core {
            graphwar_root_node::GraphwarRootNode::print_help_and_exit_if_requested();
        }
        if matches!(
            stage,
            godot::init::InitStage::MainLoop | godot::init::InitStage::Scene
        ) {
            bot_workers::WORKERS.start();
        }
    }

    fn on_stage_deinit(stage: godot::init::InitStage) {
        if matches!(
            stage,
            godot::init::InitStage::MainLoop | godot::init::InitStage::Scene
        ) {
            #[cfg(target_os = "linux")]
            linux_signals::restore();
            bot_workers::WORKERS.shutdown();
            graphwar_logger::clear_global_logger();
        }
    }
}

// Board and path-sampling constants shared across calculators and harnesses.
pub const MAX_ABS_X: f64 = 25.0;
pub const MAX_ABS_Y: f64 = 15.0;
pub const SERVER_STEP: f64 = 0.01;
pub const LENGTH_TOL: f64 = 0.001;
pub const TOTAL_LEN: f64 = 200.0;
pub const MAX_BISECT_STEPS: u32 = 100;
pub const STEP_DEFAULT: f64 = 0.01;
pub const PI: f64 = std::f64::consts::PI;
pub const E: f64 = std::f64::consts::E;

pub use function_token::FunctionToken as Token;

#[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
#[doc(hidden)]
#[path = "../re/scaffold/mod.rs"]
pub mod _scaffold;

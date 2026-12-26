//! Wave 1 static campaign level metadata views, RE setup anchor tables, and legacy save helpers.
//!
//! Extracted from `src/graphwar_level_manager.rs` so the original module contains only the live
//! `GraphwarLevelManager` (`new`, `get_level_data`, `setup_level`, and `setup_level_0..=20`)
//! and its terrain-acceptance predicates.

// Player tests use the tables without the library-private scatter sampler.
#[cfg(not(feature = "player-build"))]
use {
    crate::_scaffold::rng::{ChaCha12, WordRng},
    crate::graphwar_obstacle_manager::GraphwarObstacleManager,
    std::cell::RefCell,
};
use crate::graphwar_campaign_control::ObstacleMode;
use crate::graphwar_level_generator::Obstacle;
use crate::graphwar_level_manager::{LEVEL_COUNT, MAX_LEVEL_INDEX};
use crate::graphwar_mode_manager::{AxisMode, FunctionMode};
use crate::graphwar_turn_manager::TurnMode;

/// Four-byte game mode configuration associated with a campaign level.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LevelModes {
    pub function: FunctionMode,
    pub turns: TurnMode,
    pub axis: AxisMode,
    /// Encoded time-mode discriminant (`5` = `TimerInf` across all 21 campaign levels).
    pub time_byte: u8,
}

/// Time-mode byte used by all 21 campaign levels (`TimeMode::TimerInf`).
pub const TIME_BYTE_ALL_LEVELS: u8 = 0x05;

/// Static UI metadata and mode configuration for a campaign level.
#[derive(Debug, Clone, Copy)]
pub struct LevelInfo {
    /// Zero-based level index.
    pub index: u8,
    /// Save-file and dispatch key (`"level_0"` .. `"level_20"`).
    pub key: &'static str,
    /// Display title (`"Level 0"` .. `"Level 20"`).
    pub title: &'static str,
    /// Level briefing description (preserving original spelling such as `"writting"` in Level 16).
    pub description: &'static str,
    /// Byte length of `description`.
    pub description_len: usize,
    pub modes: LevelModes,
}

const fn modes(function: FunctionMode, turns: TurnMode, axis: AxisMode) -> LevelModes {
    LevelModes {
        function,
        turns,
        axis,
        time_byte: TIME_BYTE_ALL_LEVELS,
    }
}

/// Static metadata for all 21 campaign levels ordered by index.
pub const LEVELS: [LevelInfo; LEVEL_COUNT] = [
    LevelInfo {
        index: 0,
        key: "level_0",
        title: "Level 0",
        description: "Write a function of x to hit the target.",
        description_len: 40,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 1,
        key: "level_1",
        title: "Level 1",
        description: "A constant is always added to your function. You can see it on the bottom right corner of the screen. It makes sure the function is shot by your soldier.",
        description_len: 153,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 2,
        key: "level_2",
        title: "Level 2",
        description: "There are obstacles in the cartesian plane that don't let your function go through. Try to make a function that goes around them.",
        description_len: 129,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 3,
        key: "level_3",
        title: "Level 3",
        description: "You now have multiple soldiers in your team. At each turn you will shoot from a different one.",
        description_len: 94,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 4,
        key: "level_4",
        title: "Level 4",
        description: "Try going around a plane with more obstacles.",
        description_len: 45,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 5,
        key: "level_5",
        title: "Level 5",
        description: "Play against an opponent that shoots back.",
        description_len: 42,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 6,
        key: "level_6",
        title: "Level 6",
        description: "You must hit these targets in a single shot to destroy them.",
        description_len: 60,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 7,
        key: "level_7",
        title: "Level 7",
        description: "Destroy your target in your first try.",
        description_len: 38,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 8,
        key: "level_8",
        title: "Level 8",
        description: "Hit all targets in a single shot to destroy them.",
        description_len: 49,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 9,
        key: "level_9",
        title: "Level 9",
        description: "Play against a smarter opponent.",
        description_len: 32,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 10,
        key: "level_10",
        title: "Level 10",
        description: "Hit all targets in a single shot to destroy them. The finer grid lines are gone.",
        description_len: 80,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::EveryFive),
    },
    LevelInfo {
        index: 11,
        key: "level_11",
        title: "Level 11",
        description: "Play against an opponent on a plane with fewer grid lines. You and the opponent are also firing simultaneously.",
        description_len: 111,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SimultaneousTurns, AxisMode::EveryFive),
    },
    LevelInfo {
        index: 12,
        key: "level_12",
        title: "Level 12",
        description: "Most grid lines are gone. Try hitting a target.",
        description_len: 47,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::OnlyMain),
    },
    LevelInfo {
        index: 13,
        key: "level_13",
        title: "Level 13",
        description: "Destroy two targets in a single shot.",
        description_len: 37,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::OnlyMain),
    },
    LevelInfo {
        index: 14,
        key: "level_14",
        title: "Level 14",
        description: "Play against an opponent with almost no grids.",
        description_len: 46,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SimultaneousTurns, AxisMode::OnlyMain),
    },
    LevelInfo {
        index: 15,
        key: "level_15",
        title: "Level 15",
        description: "The main axes are gone. The opponent is smarter than ever.",
        description_len: 58,
        modes: modes(FunctionMode::NormalFunction, TurnMode::SequentialTurns, AxisMode::NoAxis),
    },
    LevelInfo {
        index: 16,
        key: "level_16",
        title: "Level 16",
        description: "You are now writting a differential equation instead of a function. Write a differential equation in terms of x and y. Your shot will be the solution to the differential equation using the position of the soldier that shot it as the initial condition.",
        description_len: 251,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 17,
        key: "level_17",
        title: "Level 17",
        description: "You must hit both targets in a single shot with a differential equation to destroy them.",
        description_len: 88,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 18,
        key: "level_18",
        title: "Level 18",
        description: "Fight an opponent with differential equations.",
        description_len: 46,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::EveryUnit),
    },
    LevelInfo {
        index: 19,
        key: "level_19",
        title: "Level 19",
        description: "Fight an opponent with differential equations with less grid lines.",
        description_len: 67,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::OnlyMain),
    },
    LevelInfo {
        index: 20,
        key: "level_20",
        title: "Level 20",
        description: "Fight an opponent with differential equations and no grid lines.",
        description_len: 64,
        modes: modes(FunctionMode::DiffEqFunction, TurnMode::SequentialTurns, AxisMode::NoAxis),
    },
];

/// Returns static UI metadata for campaign level `index`, or `None` if out of bounds.
pub fn level_info(index: usize) -> Option<&'static LevelInfo> {
    LEVELS.get(index)
}

/// Looks up static level metadata by exact key (`"level_0"` .. `"level_20"`).
pub fn level_by_key(key: &str) -> Option<&'static LevelInfo> {
    LEVELS.iter().find(|l| l.key == key)
}

/// Obstacle generation preset used when opening a campaign level.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ObstaclePreset {
    /// Clears obstacles and leaves the plane empty.
    None,
    /// Places a single obstacle at `(0.0, 0.0)` with uniform radius in `[3.0, 8.0)`.
    CentreSingle,
    /// Scatters `max(trunc(N(0, 1) * 7.0 + 15.0), min_count)` random obstacles.
    Scatter { min_count: i32 },
}

/// Match setup parameters and original ELF anchor addresses for a single campaign level.
#[derive(Debug, Clone, Copy)]
pub struct LevelSetup {
    /// Entry or inlined arm address of the level setup routine.
    pub start_fn: u32,
    /// Entry address of the obstacle-generation closure.
    pub preset_fn: u32,
    pub preset: ObstaclePreset,
    /// Entry address of the layout-acceptance predicate closure.
    pub second_fn: u32,
    /// Number of soldiers assigned to each team.
    pub soldiers: u32,
    /// Number of practice targets placed on Team 2.
    pub targets: u32,
    /// Bot difficulty (generation limit), or `None` for target-only levels.
    pub bot: Option<u32>,
    /// Turn limit before loss, or `None` for unlimited turns.
    pub turn_limit: Option<u32>,
    /// Whether surviving targets cause all targets to respawn at turn end.
    pub target_reset: bool,
}

pub const LEVEL_0: LevelSetup = LevelSetup {
    start_fn: 0x499957,
    preset_fn: 0x49e570,
    preset: ObstaclePreset::None,
    second_fn: 0x49e650,
    soldiers: 1,
    targets: 1,
    bot: None,
    turn_limit: None,
    target_reset: false,
};

pub const LEVEL_1: LevelSetup = LevelSetup {
    start_fn: 0x49a3f2,
    preset_fn: 0x49eab0,
    preset: ObstaclePreset::None,
    second_fn: 0x49e880,
    soldiers: 1,
    targets: 1,
    bot: None,
    turn_limit: Some(5),
    target_reset: false,
};

pub const LEVEL_2: LevelSetup = LevelSetup {
    start_fn: 0x49af3c,
    preset_fn: 0x49f1c0,
    preset: ObstaclePreset::CentreSingle,
    second_fn: 0x49eb90,
    soldiers: 1,
    targets: 1,
    bot: None,
    turn_limit: Some(5),
    target_reset: false,
};

pub const LEVEL_3: LevelSetup = LevelSetup {
    start_fn: 0x49bb63,
    preset_fn: 0x49f370,
    preset: ObstaclePreset::CentreSingle,
    second_fn: 0x49f360,
    soldiers: 2,
    targets: 3,
    bot: None,
    turn_limit: Some(10),
    target_reset: false,
};

pub const LEVEL_4: LevelSetup = LevelSetup {
    start_fn: 0x49f510,
    preset_fn: 0x49fe80,
    preset: ObstaclePreset::Scatter { min_count: 15 },
    second_fn: 0x49fea0,
    soldiers: 1,
    targets: 1,
    bot: None,
    turn_limit: Some(10),
    target_reset: false,
};

pub const LEVEL_5: LevelSetup = LevelSetup {
    start_fn: 0x4a04d0,
    preset_fn: 0x4a12f0,
    preset: ObstaclePreset::Scatter { min_count: 5 },
    second_fn: 0x4a0db0,
    soldiers: 2,
    targets: 0,
    bot: Some(3),
    turn_limit: None,
    target_reset: false,
};

pub const LEVEL_6: LevelSetup = LevelSetup {
    start_fn: 0x4a1310,
    preset_fn: 0x4a2410,
    preset: ObstaclePreset::Scatter { min_count: 10 },
    second_fn: 0x4a1cd0,
    soldiers: 1,
    targets: 2,
    bot: None,
    turn_limit: Some(6),
    target_reset: true,
};

pub const LEVEL_7: LevelSetup = LevelSetup {
    start_fn: 0x4a2430,
    preset_fn: 0x4a2da0,
    preset: ObstaclePreset::Scatter { min_count: 6 },
    second_fn: 0x4a2dc0,
    soldiers: 1,
    targets: 1,
    bot: None,
    turn_limit: Some(1),
    target_reset: false,
};

pub const LEVEL_8: LevelSetup = LevelSetup {
    start_fn: 0x4a33f0,
    preset_fn: 0x4a2410,
    preset: ObstaclePreset::Scatter { min_count: 10 },
    second_fn: 0x4a3df0,
    soldiers: 1,
    targets: 3,
    bot: None,
    turn_limit: Some(6),
    target_reset: true,
};

pub const LEVEL_9: LevelSetup = LevelSetup {
    start_fn: 0x4a43a0,
    preset_fn: 0x4a12f0,
    preset: ObstaclePreset::Scatter { min_count: 5 },
    second_fn: 0x4a4c80,
    soldiers: 3,
    targets: 0,
    bot: Some(25),
    turn_limit: None,
    target_reset: false,
};

pub const LEVEL_10: LevelSetup = LevelSetup {
    start_fn: 0x499e1e,
    preset_fn: 0x4a2410,
    preset: ObstaclePreset::Scatter { min_count: 10 },
    second_fn: 0x4a5390,
    soldiers: 1,
    targets: 2,
    bot: None,
    turn_limit: Some(6),
    target_reset: true,
};

pub const LEVEL_11: LevelSetup = LevelSetup {
    start_fn: 0x49a924,
    preset_fn: 0x4a12f0,
    preset: ObstaclePreset::Scatter { min_count: 5 },
    second_fn: 0x4a5940,
    soldiers: 3,
    targets: 0,
    bot: Some(50),
    turn_limit: None,
    target_reset: false,
};

pub const LEVEL_12: LevelSetup = LevelSetup {
    start_fn: 0x49b472,
    preset_fn: 0x4a5e80,
    preset: ObstaclePreset::CentreSingle,
    second_fn: 0x4a6020,
    soldiers: 1,
    targets: 1,
    bot: None,
    turn_limit: Some(5),
    target_reset: false,
};

pub const LEVEL_13: LevelSetup = LevelSetup {
    start_fn: 0x49bf41,
    preset_fn: 0x4a2410,
    preset: ObstaclePreset::Scatter { min_count: 10 },
    second_fn: 0x4a63d0,
    soldiers: 1,
    targets: 2,
    bot: None,
    turn_limit: Some(5),
    target_reset: true,
};

pub const LEVEL_14: LevelSetup = LevelSetup {
    start_fn: 0x4a6980,
    preset_fn: 0x4a12f0,
    preset: ObstaclePreset::Scatter { min_count: 5 },
    second_fn: 0x4a73b0,
    soldiers: 4,
    targets: 0,
    bot: Some(100),
    turn_limit: None,
    target_reset: false,
};

pub const LEVEL_15: LevelSetup = LevelSetup {
    start_fn: 0x4a78f0,
    preset_fn: 0x4a2410,
    preset: ObstaclePreset::Scatter { min_count: 10 },
    second_fn: 0x4a8320,
    soldiers: 5,
    targets: 0,
    bot: Some(250),
    turn_limit: None,
    target_reset: false,
};

pub const LEVEL_16: LevelSetup = LevelSetup {
    start_fn: 0x4a8860,
    preset_fn: 0x4a93e0,
    preset: ObstaclePreset::None,
    second_fn: 0x4a91b0,
    soldiers: 1,
    targets: 1,
    bot: None,
    turn_limit: None,
    target_reset: false,
};

pub const LEVEL_17: LevelSetup = LevelSetup {
    start_fn: 0x4a94c0,
    preset_fn: 0x4a2410,
    preset: ObstaclePreset::Scatter { min_count: 10 },
    second_fn: 0x4a9f00,
    soldiers: 1,
    targets: 2,
    bot: None,
    turn_limit: Some(6),
    target_reset: true,
};

pub const LEVEL_18: LevelSetup = LevelSetup {
    start_fn: 0x4aa640,
    preset_fn: 0x4a2410,
    preset: ObstaclePreset::Scatter { min_count: 10 },
    second_fn: 0x4aafc0,
    soldiers: 3,
    targets: 0,
    bot: Some(100),
    turn_limit: None,
    target_reset: false,
};

pub const LEVEL_19: LevelSetup = LevelSetup {
    start_fn: 0x4ab500,
    preset_fn: 0x4a2410,
    preset: ObstaclePreset::Scatter { min_count: 10 },
    second_fn: 0x4abf00,
    soldiers: 4,
    targets: 0,
    bot: Some(100),
    turn_limit: None,
    target_reset: false,
};

pub const LEVEL_20: LevelSetup = LevelSetup {
    start_fn: 0x4ac440,
    preset_fn: 0x49fe80,
    preset: ObstaclePreset::Scatter { min_count: 15 },
    second_fn: 0x4ace40,
    soldiers: 5,
    targets: 0,
    bot: Some(250),
    turn_limit: None,
    target_reset: false,
};

/// Static match-setup table for all 21 campaign levels.
pub const SETUPS: [LevelSetup; LEVEL_COUNT] = [
    LEVEL_0, LEVEL_1, LEVEL_2, LEVEL_3, LEVEL_4, LEVEL_5, LEVEL_6, LEVEL_7, LEVEL_8, LEVEL_9,
    LEVEL_10, LEVEL_11, LEVEL_12, LEVEL_13, LEVEL_14, LEVEL_15, LEVEL_16, LEVEL_17, LEVEL_18,
    LEVEL_19, LEVEL_20,
];

/// Returns the static match-setup parameters for campaign level `index`.
pub fn level_setup(index: usize) -> Option<&'static LevelSetup> {
    SETUPS.get(index)
}

/// Combined static UI modes and match setup parameters for a campaign level.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CampaignLevelRuntimeConfig {
    pub index: usize,
    pub key: &'static str,
    pub title: &'static str,
    pub preset: ObstaclePreset,
    pub human_soldiers: u32,
    pub bot_soldiers: u32,
    pub targets: u32,
    pub bot_difficulty: Option<u32>,
    pub turn_limit: Option<u32>,
    pub target_reset: bool,
    pub modes: LevelModes,
}

/// Resolves an exact campaign level key (`"level_0"` .. `"level_20"`) into `(index, LevelSetup)`.
pub fn setup_level_by_name(level_name: &str) -> Option<(usize, LevelSetup)> {
    let info = level_by_key(level_name)?;
    let index = info.index as usize;
    Some((index, SETUPS[index]))
}

/// Returns the combined UI mode configuration and match setup parameters for level `index`.
pub fn runtime_config(index: usize) -> Option<CampaignLevelRuntimeConfig> {
    let info = level_info(index)?;
    let setup = SETUPS[index];
    let bot_soldiers = if setup.bot.is_some() { setup.soldiers } else { 0 };
    Some(CampaignLevelRuntimeConfig {
        index,
        key: info.key,
        title: info.title,
        preset: setup.preset,
        human_soldiers: setup.soldiers,
        bot_soldiers,
        targets: setup.targets,
        bot_difficulty: setup.bot,
        turn_limit: setup.turn_limit,
        target_reset: setup.target_reset,
        modes: info.modes,
    })
}

/// Returns the combined runtime configuration for an exact level key (`"level_0"` .. `"level_20"`).
pub fn runtime_config_by_name(level_name: &str) -> Option<CampaignLevelRuntimeConfig> {
    let info = level_by_key(level_name)?;
    runtime_config(info.index as usize)
}

/// Generates obstacle placements according to level `index`'s [`ObstaclePreset`].
///
/// Callers are responsible for resetting the obstacle raster mask beforehand.
#[cfg(not(feature = "player-build"))]
pub fn generate_obstacles(index: usize, next: &mut dyn FnMut() -> u64) -> Option<Vec<Obstacle>> {
    let setup = level_setup(index)?;
    Some(match setup.preset {
        ObstaclePreset::None => Vec::new(),
        ObstaclePreset::CentreSingle => generate_center(next),
        ObstaclePreset::Scatter { min_count } => generate(next, min_count),
    })
}

/// Godot virtual file path storing the player's highest unlocked campaign level.
pub const CAMPAIGN_SAVE_PATH: &str = "user://campaign.save";

/// Parses the trailing decimal `u32` after the last `'_'` in `text` without trimming whitespace.
pub fn parse_level_key(text: &str) -> Option<u32> {
    text.rsplit('_').next()?.parse::<u32>().ok()
}

/// Decodes `campaign.save` contents into the unlocked zero-based level index, defaulting to `0` on missing or invalid text.
pub fn decode_save(content: Option<&str>) -> u32 {
    content.and_then(parse_level_key).unwrap_or(0)
}

/// Encodes a zero-based campaign level index as `"level_{level}"` without a trailing newline.
pub fn encode_save(level: u32) -> String {
    format!("level_{level}")
}

/// Decision for whether `campaign.save` should be overwritten.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SaveAction {
    Write,
    Skip,
}

/// Determines whether `new_text` should overwrite `existing` in `campaign.save`.
///
/// Writes occur monotonically (`new > old`), or whenever `existing` is missing or unparseable;
/// an invalid `new_text` never overwrites a valid `existing` value.
pub fn save_action(existing: Option<&str>, new_text: &str) -> SaveAction {
    let new = parse_level_key(new_text);
    let old = existing.and_then(parse_level_key);
    let skip = match (new, old) {
        (Some(n), Some(o)) => n <= o,
        (None, Some(_)) => true,
        (_, None) => false,
    };
    if skip {
        SaveAction::Skip
    } else {
        SaveAction::Write
    }
}

/// Returns `Some("level_{level}")` when saving `level` advances beyond `existing`, or `None` if skipped.
pub fn save_level(existing: Option<&str>, level: u32) -> Option<String> {
    let text = encode_save(level);
    match save_action(existing, &text) {
        SaveAction::Write => Some(text),
        SaveAction::Skip => None,
    }
}

/// Computes the campaign button unlock cutoff (`min(new_level + 1, MAX_LEVEL_INDEX)`) passed after saving.
pub fn refresh_index(new_level: u32) -> u32 {
    new_level.saturating_add(1).min(MAX_LEVEL_INDEX)
}

/// Returns `true` if zero-based `level` is unlocked when the saved progress index is `saved`.
pub fn is_unlocked(saved: u32, level: usize) -> bool {
    level as u32 <= saved
}

/// Generates a scattered obstacle layout with at least `min_count` obstacles.
#[cfg(not(feature = "player-build"))]
pub fn generate(next: &mut dyn FnMut() -> u64, min_count: i32) -> Vec<Obstacle> {
    let read = RefCell::new(next);
    GraphwarObstacleManager::scatter(|| WordRng(|| read.borrow_mut()()), min_count).collect()
}

/// Generates a single obstacle centered at the origin with radius in `[3.0, 8.0)`.
pub fn generate_center(next: &mut dyn FnMut() -> u64) -> Vec<Obstacle> {
    vec![Obstacle {
        x: 0.0,
        y: 0.0,
        r: center_radius(next),
    }]
}

fn center_radius(next: &mut dyn FnMut() -> u64) -> f64 {
    let u = ((next() >> 11) as f64) * (1.0 / 9007_199_254_740_992.0);
    u * 5.0 + 3.0
}

/// Scale factor `2^-53` converting a 53-bit integer into a uniform `[0.0, 1.0)` `f64`.
pub const TWO_M53: f64 = f64::from_bits(0x3ca0_0000_0000_0000);

/// Samples an unsigned horizontal coordinate `|x| = u * 23.0 + 1.0` in `[1.0, 24.0)`.
pub fn place_entity_x_abs(next: &mut dyn FnMut() -> u64) -> f64 {
    let t = ((next() >> 11) as f64) * TWO_M53;
    t * 23.0 + 1.0
}

/// Samples a vertical coordinate `y = (u + u) * 14.0 + (-14.0)` in `[-14.0, 14.0)`.
pub fn place_entity_y(next: &mut dyn FnMut() -> u64) -> f64 {
    let t = ((next() >> 11) as f64) * TWO_M53;
    (t + t) * 14.0 + (-14.0)
}

/// Obstacle preset and minimum scatter count for a campaign level.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ObstacleParams {
    pub mode: ObstacleMode,
    /// Minimum obstacle count for [`ObstacleMode::Scatter`]; `0` for other modes.
    pub min_count: i32,
}

/// Offline view of the campaign setup table.
pub const LEVEL_OBSTACLE_PARAMS: [ObstacleParams; LEVEL_COUNT] = {
    let mut levels = [ObstacleParams { mode: ObstacleMode::None, min_count: 0 }; LEVEL_COUNT];
    let mut i = 0;
    while i < LEVEL_COUNT {
        levels[i] = match SETUPS[i].preset {
            ObstaclePreset::None => ObstacleParams { mode: ObstacleMode::None, min_count: 0 },
            ObstaclePreset::CentreSingle => ObstacleParams { mode: ObstacleMode::Center, min_count: 0 },
            ObstaclePreset::Scatter { min_count } => ObstacleParams { mode: ObstacleMode::Scatter, min_count },
        };
        i += 1;
    }
    levels
};

/// Expands a 64-bit seed into a 32-byte ChaCha key using SplitMix64.
pub(crate) fn seed_key(seed: u64) -> [u8; 32] {
    let mut out = [0u8; 32];
    let mut s = seed;
    for chunk in out.chunks_mut(8) {
        s = s.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = s;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^= z >> 31;
        chunk.copy_from_slice(&z.to_le_bytes());
    }
    out
}

/// Returns the obstacle parameters for `level_index`, or `None` if out of range.
pub fn params_for_level(level_index: usize) -> Option<ObstacleParams> {
    LEVEL_OBSTACLE_PARAMS.get(level_index).copied()
}

/// Deterministically generates campaign obstacles for `(level_index, seed)`.
#[cfg(not(feature = "player-build"))]
pub fn obstacles_from_seed(level_index: usize, seed: u64) -> Option<Vec<Obstacle>> {
    let mut rng = ChaCha12::from_seed(&seed_key(seed));
    generate_obstacles(level_index, &mut || rng.next_u64())
}

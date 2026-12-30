// Campaign data for offline tests and the development Godot bridge.
/// Obstacle preset used when generating a campaign level.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ObstacleMode {
    /// Empty plane with no obstacles (`level_0`, `level_1`, `level_16`).
    None,
    /// Single obstacle centered at `(0, 0)` with radius in `[3, 8)` (`level_2`, `level_3`, `level_12`).
    Center,
    /// Randomly scattered obstacles with count clamped below by `min_count`.
    Scatter,
}

/// Enemy AI bot configuration for campaign levels with an opponent.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BotOpponent {
    /// Bot search difficulty parameter (`bot_added_event` level payload).
    pub difficulty: u32,
    /// Cosmetic `bot_<tier>` skin index.
    pub tier: u8,
}

/// Combined preview metadata and match parameters for one campaign level.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CampaignLevel {
    /// Zero-based level index (`0..=20`).
    pub index: u8,
    /// Command dispatch key (`"level_0"` through `"level_20"`).
    pub key: &'static str,
    /// Display title (`"Level 0"` through `"Level 20"`).
    pub title: &'static str,
    /// Original level description text (preserving original spelling such as `"writting"` in `level_16`).
    pub description: &'static str,
    /// Obstacle generator preset.
    pub obstacles: ObstacleMode,
    /// Lower bound on scattered obstacle count (`0` for non-scatter presets).
    pub min_count: u32,
    /// Number of friendly soldiers spawned for the human player.
    pub soldiers: u32,
    /// Number of static targets spawned on `Team2`.
    pub targets: u32,
    /// Optional AI opponent configuration.
    pub bot: Option<BotOpponent>,
    /// Match turn limit (`None` = unlimited turns).
    pub turn_limit: Option<u32>,
    /// Packed match mode bytes.
    pub modes: LevelModes,
}

impl CampaignLevel {
    /// Turn limit shown in `JoinLevelPopUp` (`level_10` displays `Some(4)` in preview data while starting with `Some(6)`).
    pub const fn popup_turn_limit(&self) -> Option<u32> {
        if self.index == 10 {
            Some(4)
        } else {
            self.turn_limit
        }
    }
}

const fn modes(mode_word: u32) -> LevelModes {
    LevelModes { mode_word }
}

const fn bot(difficulty: u32, tier: u8) -> Option<BotOpponent> {
    Some(BotOpponent { difficulty, tier })
}

/// Parameter table for all 21 campaign levels (`level_0` through `level_20`).
pub const LEVEL_INFO: [CampaignLevel; 21] = [
    CampaignLevel {
        index: 0,
        key: "level_0",
        title: "Level 0",
        description: "Write a function of x to hit the target.",
        obstacles: ObstacleMode::None,
        min_count: 0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: None,
        modes: modes(0x0503_0000),
    },
    CampaignLevel {
        index: 1,
        key: "level_1",
        title: "Level 1",
        description: "A constant is always added to your function. You can see it on the bottom right corner of the screen. It makes sure the function is shot by your soldier.",
        obstacles: ObstacleMode::None,
        min_count: 0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(5),
        modes: modes(0x0503_0000),
    },
    CampaignLevel {
        index: 2,
        key: "level_2",
        title: "Level 2",
        description: "There are obstacles in the cartesian plane that don't let your function go through. Try to make a function that goes around them.",
        obstacles: ObstacleMode::Center,
        min_count: 0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(5),
        modes: modes(0x0503_0000),
    },
    CampaignLevel {
        index: 3,
        key: "level_3",
        title: "Level 3",
        description: "You now have multiple soldiers in your team. At each turn you will shoot from a different one.",
        obstacles: ObstacleMode::Center,
        min_count: 0,
        soldiers: 2,
        targets: 3,
        bot: None,
        turn_limit: Some(10),
        modes: modes(0x0503_0000),
    },
    CampaignLevel {
        index: 4,
        key: "level_4",
        title: "Level 4",
        description: "Try going around a plane with more obstacles.",
        obstacles: ObstacleMode::Scatter,
        min_count: 15,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(10),
        modes: modes(0x0503_0000),
    },
    CampaignLevel {
        index: 5,
        key: "level_5",
        title: "Level 5",
        description: "Play against an opponent that shoots back.",
        obstacles: ObstacleMode::Scatter,
        min_count: 5,
        soldiers: 2,
        targets: 0,
        bot: bot(3, 0),
        turn_limit: None,
        modes: modes(0x0503_0000),
    },
    CampaignLevel {
        index: 6,
        key: "level_6",
        title: "Level 6",
        description: "You must hit these targets in a single shot to destroy them.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(6),
        modes: modes(0x0503_0000),
    },
    CampaignLevel {
        index: 7,
        key: "level_7",
        title: "Level 7",
        description: "Destroy your target in your first try.",
        obstacles: ObstacleMode::Scatter,
        min_count: 6,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(1),
        modes: modes(0x0503_0000),
    },
    CampaignLevel {
        index: 8,
        key: "level_8",
        title: "Level 8",
        description: "Hit all targets in a single shot to destroy them.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 1,
        targets: 3,
        bot: None,
        turn_limit: Some(6),
        modes: modes(0x0503_0000),
    },
    CampaignLevel {
        index: 9,
        key: "level_9",
        title: "Level 9",
        description: "Play against a smarter opponent.",
        obstacles: ObstacleMode::Scatter,
        min_count: 5,
        soldiers: 3,
        targets: 0,
        bot: bot(25, 2),
        turn_limit: None,
        modes: modes(0x0503_0000),
    },
    CampaignLevel {
        index: 10,
        key: "level_10",
        title: "Level 10",
        description: "Hit all targets in a single shot to destroy them. The finer grid lines are gone.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(6),
        modes: modes(0x0502_0000),
    },
    CampaignLevel {
        index: 11,
        key: "level_11",
        title: "Level 11",
        description: "Play against an opponent on a plane with fewer grid lines. You and the opponent are also firing simultaneously.",
        obstacles: ObstacleMode::Scatter,
        min_count: 5,
        soldiers: 3,
        targets: 0,
        bot: bot(50, 3),
        turn_limit: None,
        modes: modes(0x0502_0100),
    },
    CampaignLevel {
        index: 12,
        key: "level_12",
        title: "Level 12",
        description: "Most grid lines are gone. Try hitting a target.",
        obstacles: ObstacleMode::Center,
        min_count: 0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: Some(5),
        modes: modes(0x0501_0000),
    },
    CampaignLevel {
        index: 13,
        key: "level_13",
        title: "Level 13",
        description: "Destroy two targets in a single shot.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(5),
        modes: modes(0x0501_0000),
    },
    CampaignLevel {
        index: 14,
        key: "level_14",
        title: "Level 14",
        description: "Play against an opponent with almost no grids.",
        obstacles: ObstacleMode::Scatter,
        min_count: 5,
        soldiers: 4,
        targets: 0,
        bot: bot(100, 3),
        turn_limit: None,
        modes: modes(0x0501_0100),
    },
    CampaignLevel {
        index: 15,
        key: "level_15",
        title: "Level 15",
        description: "The main axes are gone. The opponent is smarter than ever.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 5,
        targets: 0,
        bot: bot(250, 4),
        turn_limit: None,
        modes: modes(0x0500_0000),
    },
    CampaignLevel {
        index: 16,
        key: "level_16",
        title: "Level 16",
        description: "You are now writting a differential equation instead of a function. Write a differential equation in terms of x and y. Your shot will be the solution to the differential equation using the position of the soldier that shot it as the initial condition.",
        obstacles: ObstacleMode::None,
        min_count: 0,
        soldiers: 1,
        targets: 1,
        bot: None,
        turn_limit: None,
        modes: modes(0x0503_0001),
    },
    CampaignLevel {
        index: 17,
        key: "level_17",
        title: "Level 17",
        description: "You must hit both targets in a single shot with a differential equation to destroy them.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 1,
        targets: 2,
        bot: None,
        turn_limit: Some(6),
        modes: modes(0x0503_0001),
    },
    CampaignLevel {
        index: 18,
        key: "level_18",
        title: "Level 18",
        description: "Fight an opponent with differential equations.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 3,
        targets: 0,
        bot: bot(100, 3),
        turn_limit: None,
        modes: modes(0x0503_0001),
    },
    CampaignLevel {
        index: 19,
        key: "level_19",
        title: "Level 19",
        description: "Fight an opponent with differential equations with less grid lines.",
        obstacles: ObstacleMode::Scatter,
        min_count: 10,
        soldiers: 4,
        targets: 0,
        bot: bot(100, 3),
        turn_limit: None,
        modes: modes(0x0501_0001),
    },
    CampaignLevel {
        index: 20,
        key: "level_20",
        title: "Level 20",
        description: "Fight an opponent with differential equations and no grid lines.",
        obstacles: ObstacleMode::Scatter,
        min_count: 15,
        soldiers: 5,
        targets: 0,
        bot: bot(250, 4),
        turn_limit: None,
        modes: modes(0x0500_0001),
    },
];

/// Rendering action for `TimeModeButton` inside `JoinLevelPopUp`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum JoinLevelTimeDisplay {
    /// Clears the button icon and displays the numeric turn limit.
    TurnLimit(u32),
    /// Displays the time-mode icon and clears the button text.
    TimeIcon(u8),
}

pub fn description_len(level: &CampaignLevel) -> usize {
    level.description.len()
}

pub fn has_opponent(level: &CampaignLevel) -> bool {
    level.bot.is_some()
}

/// Returns the `TimeModeButton` display state for `JoinLevelPopUp`.
pub const fn join_level_time_display(level: &CampaignLevel) -> JoinLevelTimeDisplay {
    match level.popup_turn_limit() {
        Some(n) => JoinLevelTimeDisplay::TurnLimit(n),
        None => JoinLevelTimeDisplay::TimeIcon(((level.modes.mode_word >> 24) & 0xff) as u8),
    }
}

// Keep the development bridge's method API when built alongside CampaignLevel.
#[cfg(not(feature = "player-build"))]
impl CampaignLevel {
    pub fn description_len(&self) -> usize {
        description_len(self)
    }

    pub fn has_opponent(&self) -> bool {
        has_opponent(self)
    }

    pub const fn join_level_time_display(&self) -> JoinLevelTimeDisplay {
        join_level_time_display(self)
    }
}

/// Looks up a campaign level by zero-based index.
pub fn level_info(index: usize) -> Option<&'static CampaignLevel> {
    LEVEL_INFO.get(index)
}

/// Looks up a campaign level by command key (`"level_0"` through `"level_20"`).
pub fn level_info_by_key(key: &str) -> Option<&'static CampaignLevel> {
    LEVEL_INFO.iter().find(|lv| lv.key == key)
}

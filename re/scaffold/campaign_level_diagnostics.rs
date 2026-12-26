// Projections of the live level table for tests and the development Godot bridge.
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

// In-memory projections for tests. The live controller reads and writes through FileAccess.
/// Extracts the level index from a level identifier string (`GraphwarCampaignControl::get_level_as_int`).
pub fn get_level_as_int(level: &str) -> Option<u32> {
    GraphwarCampaignControl::get_level_as_int(level)
}

/// Formats a campaign save string (`"level_<level>"`, without a trailing newline).
pub fn encode_save(level: u32) -> String {
    format!("level_{level}")
}

/// Returns the save string to write after clearing `level`, or `None` if progress did not advance.
pub fn save_level(existing: Option<&str>, level: u32) -> Option<String> {
    let text = encode_save(level);
    match save_action(existing, &text) {
        SaveAction::Write => Some(text),
        SaveAction::Skip => None,
    }
}

/// Clamped highest unlocked level index (`min(new_level + 1, 20)`).
pub fn refresh_index(new_level: u32) -> u32 {
    new_level.saturating_add(1).min(CAMPAIGN_LEVEL_COUNT - 1)
}

/// In-memory model of monotonic `campaign.save` state.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct CampaignSave {
    /// Zero-based index of the highest cleared level (`None` when missing or unparseable).
    pub last_cleared: Option<u32>,
}

impl CampaignSave {
    /// Parses optional save file text (`None` when the file cannot be opened).
    pub fn from_text(content: Option<&str>) -> Self {
        Self {
            last_cleared: content.and_then(GraphwarCampaignControl::get_level_as_int),
        }
    }

    /// Encodes the current progress for disk storage (`None` when no level has been cleared).
    pub fn text(&self) -> Option<String> {
        self.last_cleared.map(encode_save)
    }

    /// Computes the string to persist after clearing `level`, or `None` if progress would not increase.
    pub fn text_after_clearing(&self, level: u32) -> Option<String> {
        let existing = self.text();
        save_level(existing.as_deref(), level)
    }

    /// Highest unlocked zero-based level index (`0` when no save exists).
    pub fn highest_playable_level(&self) -> u32 {
        match self.last_cleared {
            Some(n) => refresh_index(n),
            None => 0,
        }
    }

    /// Returns `true` if the zero-based `level` is unlocked and within `0..21`.
    pub fn is_level_unlocked(&self, level: u32) -> bool {
        level <= self.highest_playable_level() && level < CAMPAIGN_LEVEL_COUNT
    }
}

/// Unlocked campaign progress helper.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct CampaignProgress {
    pub unlocked_through: u32,
}

impl CampaignProgress {
    pub fn from_save_text(text: &str) -> Self {
        Self {
            unlocked_through: get_level_as_int(text).unwrap_or(0),
        }
    }

    /// One-based level visibility check (`1..=21`) preserved for compatibility tests.
    pub fn is_level_visible(&self, level: u32) -> bool {
        level >= 1 && level <= CAMPAIGN_LEVEL_COUNT && level <= self.unlocked_through + 1
    }
}

/// Pure helper parsing the current level from optional save text (`None` when the file is absent).
pub fn get_current_level(existing: Option<&str>) -> Option<u32> {
    let text = existing?;
    get_level_as_int(text)
}

/// Pure helper returning `true` when `new_text` should overwrite `existing`.
pub fn save_current_level(existing: Option<&str>, new_text: &str) -> bool {
    save_action(existing, new_text) == SaveAction::Write
}

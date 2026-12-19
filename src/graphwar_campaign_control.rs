//! Campaign progress persistence (`user://campaign.save`), level visibility control, and the 21-level parameter table.

/// Total number of campaign levels (`level_0` through `level_20`).
pub const CAMPAIGN_LEVEL_COUNT: u32 = 21;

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

/// Packed 4-byte mode configuration word (`function`, `turn`, `axis`, `time` in little-endian order).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LevelModes {
    pub mode_word: u32,
}

impl LevelModes {
    /// `FunctionMode` byte: `0` = normal `f(x)`, `1` = differential equation (`level_16..=20`).
    pub fn function(self) -> u8 {
        (self.mode_word & 0xff) as u8
    }

    /// `TurnMode` byte: `0` = `SequentialTurns`, `1` = `SimultaneousTurns` (`level_11` and `level_14`).
    pub fn turn(self) -> u8 {
        ((self.mode_word >> 8) & 0xff) as u8
    }

    /// `AxisMode` byte: `3` = `EveryUnit`, `2` = `EveryFive`, `1` = `OnlyMain`, `0` = `NoAxis`.
    pub fn axis(self) -> u8 {
        ((self.mode_word >> 16) & 0xff) as u8
    }

    /// `TimeMode` byte (`5` = `TimerInf` across all 21 campaign levels).
    pub fn time(self) -> u8 {
        ((self.mode_word >> 24) & 0xff) as u8
    }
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

/// Rendering action for `TimeModeButton` inside `JoinLevelPopUp`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum JoinLevelTimeDisplay {
    /// Clears the button icon and displays the numeric turn limit.
    TurnLimit(u32),
    /// Displays the time-mode icon and clears the button text.
    TimeIcon(u8),
}

impl CampaignLevel {
    /// Byte length of [`Self::description`].
    pub fn description_len(&self) -> usize {
        self.description.len()
    }

    /// Returns `true` if this level spawns an enemy bot.
    pub fn has_opponent(&self) -> bool {
        self.bot.is_some()
    }

    /// Turn limit shown in `JoinLevelPopUp` (`level_10` displays `Some(4)` in preview data while starting with `Some(6)`).
    pub const fn popup_turn_limit(&self) -> Option<u32> {
        if self.index == 10 {
            Some(4)
        } else {
            self.turn_limit
        }
    }

    /// Returns the `TimeModeButton` display state for `JoinLevelPopUp`.
    pub const fn join_level_time_display(&self) -> JoinLevelTimeDisplay {
        match self.popup_turn_limit() {
            Some(n) => JoinLevelTimeDisplay::TurnLimit(n),
            None => JoinLevelTimeDisplay::TimeIcon(((self.modes.mode_word >> 24) & 0xff) as u8),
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

/// Looks up a campaign level by zero-based index.
pub fn level_info(index: usize) -> Option<&'static CampaignLevel> {
    LEVEL_INFO.get(index)
}

/// Looks up a campaign level by command key (`"level_0"` through `"level_20"`).
pub fn level_info_by_key(key: &str) -> Option<&'static CampaignLevel> {
    LEVEL_INFO.iter().find(|lv| lv.key == key)
}

/// Godot user path storing campaign progress.
pub const CAMPAIGN_SAVE_PATH: &str = "user://campaign.save";

/// Parses the trailing decimal `u32` after the last `'_'` in `text`.
/// Trailing whitespace or newlines are rejected by `u32::from_str`.
pub fn parse_level_key(text: &str) -> Option<u32> {
    text.rsplit('_').next()?.parse::<u32>().ok()
}

/// Extracts the level index from a level identifier string (`GraphwarCampaignControl::get_level_as_int`).
pub fn get_level_as_int(level: &str) -> Option<u32> {
    GraphwarCampaignControl::get_level_as_int(level)
}

/// Formats a campaign save string (`"level_<level>"`, without a trailing newline).
pub fn encode_save(level: u32) -> String {
    format!("level_{level}")
}

/// Monotonic save decision comparing a candidate level string against existing save contents.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SaveAction {
    Write,
    Skip,
}

/// Determines whether `new_text` should overwrite `existing`:
/// skips if `existing` parses to a valid level `>= new`, or if `new_text` is invalid while `existing` is valid.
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
            last_cleared: content.and_then(parse_level_key),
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

/// Godot `FileAccess::ModeFlags` values used by [`GraphwarCampaignControl`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u32)]
pub enum CampaignFileMode {
    Read = 1,
    Write = 2,
}

/// File I/O seam abstracting Godot `FileAccess` for `user://campaign.save`.
pub trait CampaignFileAccess {
    fn open(&mut self, path: &str, mode: CampaignFileMode) -> bool;
    fn get_as_text(&mut self) -> String;
    fn store_string(&mut self, text: &str);
    fn close(&mut self);
}

/// Scene-tree seam abstracting level button lookup and `CanvasItem::set_visible`.
pub trait CampaignLevelNodes {
    /// Locates `node_name` (`"level_0"`..`"level_20"`) and sets its visibility, returning `None` if missing.
    fn set_level_visible(&mut self, node_name: &str, visible: bool) -> Option<()>;
}

/// Campaign progress and level-button visibility controller attached to `GraphwarRootNode`.
#[repr(C)]
#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
pub struct GraphwarCampaignControl<N = ()> {
    pub root_node: N,
}

impl GraphwarCampaignControl {
    /// Splits `level_name` on `'_'` and parses the final segment as `u32`.
    pub fn get_level_as_int(level_name: &str) -> Option<u32> {
        level_name.split('_').next_back()?.parse::<u32>().ok()
    }

    /// Reads `user://campaign.save` and returns the parsed level index, or `None` on open/parse failure.
    pub fn get_current_level(fs: &mut impl CampaignFileAccess) -> Option<u32> {
        if !fs.open(CAMPAIGN_SAVE_PATH, CampaignFileMode::Read) {
            return None;
        }
        let text = fs.get_as_text();
        let level = Self::get_level_as_int(&text);
        fs.close();
        level
    }
}

impl<N> GraphwarCampaignControl<N> {
    pub const fn new(root_node: N) -> Self {
        Self { root_node }
    }
}

impl<N: CampaignLevelNodes> GraphwarCampaignControl<N> {
    /// Loads saved campaign progress and updates visibility for `level_0..=level_20`.
    pub fn load_current_level(&mut self, fs: &mut impl CampaignFileAccess) {
        let max_visible = GraphwarCampaignControl::get_current_level(fs)
            .map(|n| n.wrapping_add(1))
            .unwrap_or(0);
        self.show_hide_campaign_levels(max_visible);
    }

    /// Monotonically persists `level_name` to `user://campaign.save` (without a trailing newline)
    /// and updates level button visibility even if opening the file for writing fails.
    pub fn save_current_level(&mut self, level_name: &str, fs: &mut impl CampaignFileAccess) {
        let existing = if fs.open(CAMPAIGN_SAVE_PATH, CampaignFileMode::Read) {
            let text = fs.get_as_text();
            fs.close();
            Some(text)
        } else {
            None
        };

        if let Some(existing_text) = existing {
            let new_level = GraphwarCampaignControl::get_level_as_int(level_name);
            let old_level = GraphwarCampaignControl::get_level_as_int(&existing_text);
            let should_skip = match (new_level, old_level) {
                (Some(n), Some(o)) => n <= o,
                (None, Some(_)) => true,
                (_, None) => false,
            };
            if should_skip {
                return;
            }
        }

        if fs.open(CAMPAIGN_SAVE_PATH, CampaignFileMode::Write) {
            fs.store_string(level_name);
            fs.close();
        }

        if let Some(level) = GraphwarCampaignControl::get_level_as_int(level_name) {
            self.show_hide_campaign_levels(level.wrapping_add(1));
        }
    }

    /// Sets `CanvasItem::set_visible(i <= max_visible_level)` on `level_0..=level_20`, panicking if any button is missing.
    pub fn show_hide_campaign_levels(&mut self, max_visible_level: u32) {
        for i in 0..CAMPAIGN_LEVEL_COUNT {
            let node_name = format!("level_{i}");
            self.root_node
                .set_level_visible(&node_name, i <= max_visible_level)
                .unwrap();
        }
    }
}

#[cfg(feature = "gdext-bindings")]
#[allow(dead_code)]
mod godot_host {
    use crate::graphwar_nodes::GraphwarNodes;
    use godot::classes::file_access::ModeFlags;
    use godot::classes::{Button, FileAccess, Node};
    use godot::prelude::*;

    use super::{
        CampaignFileAccess, CampaignFileMode, CampaignLevelNodes, GraphwarCampaignControl,
    };

    /// Godot `FileAccess` implementation reading and writing `user://campaign.save`.
    #[derive(Default)]
    pub struct GodotCampaignFileAccess {
        file: Option<Gd<FileAccess>>,
        path_override: Option<String>,
    }

    impl GodotCampaignFileAccess {
        pub fn new() -> Self {
            Self::default()
        }

        /// Overrides the target save file path for isolated self-tests.
        pub fn with_path(path: impl Into<String>) -> Self {
            Self {
                file: None,
                path_override: Some(path.into()),
            }
        }
    }

    impl CampaignFileAccess for GodotCampaignFileAccess {
        fn open(&mut self, path: &str, mode: CampaignFileMode) -> bool {
            let target = self.path_override.as_deref().unwrap_or(path);
            let flags = match mode {
                CampaignFileMode::Read => ModeFlags::READ,
                CampaignFileMode::Write => ModeFlags::WRITE,
            };
            self.file = FileAccess::open(&GString::from(target), flags);
            self.file.is_some()
        }

        fn get_as_text(&mut self) -> String {
            self.file
                .as_ref()
                .map(|file| file.get_as_text().to_string())
                .unwrap_or_default()
        }

        fn store_string(&mut self, text: &str) {
            if let Some(file) = self.file.as_mut() {
                file.store_string(&GString::from(text));
            }
        }

        fn close(&mut self) {
            if let Some(mut file) = self.file.take() {
                file.close();
            }
        }
    }

    /// Godot scene-tree adapter locating `level_0..=level_20` buttons via `GraphwarNodes::get_node_by_name`.
    #[repr(transparent)]
    pub struct GodotCampaignLevelNodes {
        root_node: Gd<Node>,
    }

    impl GodotCampaignLevelNodes {
        pub fn new(root_node: Gd<Node>) -> Self {
            Self { root_node }
        }
    }

    impl CampaignLevelNodes for GodotCampaignLevelNodes {
        fn set_level_visible(&mut self, node_name: &str, visible: bool) -> Option<()> {
            let mut item =
                GraphwarNodes::get_node_by_name::<Button>(self.root_node.clone(), node_name)?;
            item.set_visible(visible);
            Some(())
        }
    }

    /// Live `GraphwarCampaignControl` bound to the Godot root scene node.
    pub type LiveCampaignControl = GraphwarCampaignControl<GodotCampaignLevelNodes>;

    impl LiveCampaignControl {
        /// Returns `(field_name, byte_offset, byte_size)` for layout truth verification.
        pub const fn field_layout() -> [(&'static str, usize, usize); 1] {
            use std::mem::{offset_of, size_of};
            [(
                "root_node",
                offset_of!(Self, root_node),
                size_of::<GodotCampaignLevelNodes>(),
            )]
        }

        pub fn new_live(root_node: Gd<Node>) -> Self {
            Self::new(GodotCampaignLevelNodes::new(root_node))
        }

        pub fn load_current_level_from_disk(&mut self) {
            let mut fs = GodotCampaignFileAccess::new();
            self.load_current_level(&mut fs);
        }

        pub fn save_current_level_to_disk(&mut self, level_name: &str) {
            let mut fs = GodotCampaignFileAccess::new();
            self.save_current_level(level_name, &mut fs);
        }

        pub fn get_current_level_from_disk() -> Option<u32> {
            let mut fs = GodotCampaignFileAccess::new();
            GraphwarCampaignControl::get_current_level(&mut fs)
        }
    }
}

#[cfg(feature = "gdext-bindings")]
#[allow(unused_imports)]
pub use godot_host::{GodotCampaignFileAccess, GodotCampaignLevelNodes, LiveCampaignControl};

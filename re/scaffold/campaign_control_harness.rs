//! Drive campaign save decisions with scripted I/O and node lookups.

use crate::graphwar_campaign_control::{
    save_action, GraphwarCampaignControl, SaveAction, CAMPAIGN_LEVEL_COUNT, CAMPAIGN_SAVE_PATH,
};

/// Godot `FileAccess::ModeFlags` values used by [`CampaignControlHarness`].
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

/// In-memory file and scene boundary for campaign trace tests.
#[repr(C)]
#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
pub struct CampaignControlHarness<N = ()> {
    pub root_node: N,
}

impl CampaignControlHarness {
    /// Reads `user://campaign.save` and returns the parsed level index, or `None` on open/parse failure.
    pub fn get_current_level(fs: &mut impl CampaignFileAccess) -> Option<u32> {
        if !fs.open(CAMPAIGN_SAVE_PATH, CampaignFileMode::Read) {
            return None;
        }
        let text = fs.get_as_text();
        let level = GraphwarCampaignControl::get_level_as_int(&text);
        fs.close();
        level
    }
}

impl<N> CampaignControlHarness<N> {
    pub const fn new(root_node: N) -> Self {
        Self { root_node }
    }
}

impl<N: CampaignLevelNodes> CampaignControlHarness<N> {
    /// Loads saved campaign progress and updates visibility for `level_0..=level_20`.
    pub fn load_current_level(&mut self, fs: &mut impl CampaignFileAccess) {
        let max_visible = CampaignControlHarness::get_current_level(fs)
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
            if save_action(Some(&existing_text), level_name) == SaveAction::Skip {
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

impl CampaignControlHarness {
    pub fn check_save_level_with<N: CampaignLevelNodes>(
        state: &crate::graphwar_root_node::RootControlState,
        backend: &std::cell::RefCell<crate::graphwar_backend::GraphwarBackend>,
        campaign: Option<&std::cell::RefCell<CampaignControlHarness<N>>>,
        file: &mut impl CampaignFileAccess,
    ) {
        let Some(level) = crate::graphwar_root_node::GraphwarRootNode::completed_level(
            &state.selected_level,
            state.previous_game_state,
            backend,
        ) else {
            return;
        };
        if let Some(control) = campaign {
            control.borrow_mut().save_current_level(level, file);
        }
    }
}

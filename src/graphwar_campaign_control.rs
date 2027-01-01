//! Campaign progress persistence (`user://campaign.save`) and level visibility control.

#[cfg(feature = "gdext-bindings")]
use crate::graphwar_nodes::GraphwarNodes;
#[cfg(feature = "gdext-bindings")]
use godot::{
    classes::{file_access::ModeFlags, Button, FileAccess, Node},
    prelude::Gd,
};

/// Total number of campaign levels (`level_0` through `level_20`).
pub const CAMPAIGN_LEVEL_COUNT: u32 = 21;

/// Godot user path storing campaign progress.
pub const CAMPAIGN_SAVE_PATH: &str = "user://campaign.save";

/// Monotonic save decision comparing a candidate level string against existing save contents.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SaveAction {
    Write,
    Skip,
}

/// Determines whether `new_text` should overwrite `existing`:
/// skips if `existing` parses to a valid level `>= new`, or if `new_text` is invalid while `existing` is valid.
pub fn save_action(existing: Option<&str>, new_text: &str) -> SaveAction {
    let new = GraphwarCampaignControl::get_level_as_int(new_text);
    let old = existing.and_then(GraphwarCampaignControl::get_level_as_int);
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

/// Campaign progress and level-button visibility on the root scene.
pub struct GraphwarCampaignControl {
    #[cfg(feature = "gdext-bindings")]
    root_node: Gd<Node>,
}

impl GraphwarCampaignControl {
    /// Parse the final underscore-separated field without trimming it.
    pub fn get_level_as_int(level_name: &str) -> Option<u32> {
        let parts = level_name.split("_").collect::<Vec<_>>();
        parts.last()?.parse::<u32>().ok()
    }

    #[cfg(feature = "gdext-bindings")]
    pub fn new(root_node: Gd<Node>) -> Self {
        Self { root_node }
    }

    #[cfg(feature = "gdext-bindings")]
    pub fn get_current_level() -> Option<u32> {
        Self::read_level_at(CAMPAIGN_SAVE_PATH)
    }

    #[cfg(feature = "gdext-bindings")]
    #[inline]
    pub(crate) fn read_level_at(path: &str) -> Option<u32> {
        let mut file = FileAccess::open(path, ModeFlags::READ)?;
        let level = Self::get_level_as_int(&file.get_as_text().to_string());
        file.close();
        level
    }

    #[cfg(feature = "gdext-bindings")]
    pub fn load_current_level(&mut self) {
        let limit = Self::get_current_level().map(|n| n.wrapping_add(1)).unwrap_or(0);
        self.show_hide_campaign_levels(limit);
    }

    #[cfg(feature = "gdext-bindings")]
    pub fn save_current_level(&mut self, level_name: &String) {
        if let Some(limit) = Self::write_level_at(CAMPAIGN_SAVE_PATH, level_name) {
            self.show_hide_campaign_levels(limit);
        }
    }

    #[cfg(feature = "gdext-bindings")]
    #[inline]
    pub(crate) fn write_level_at(path: &str, level_name: &str) -> Option<u32> {
        if let Some(mut file) = FileAccess::open(path, ModeFlags::READ) {
            let old = file.get_as_text();
            file.close();
            drop(file);
            if save_action(Some(&old.to_string()), level_name) == SaveAction::Skip {
                return None;
            }
        }

        if let Some(mut file) = FileAccess::open(path, ModeFlags::WRITE) {
            file.store_string(level_name);
            file.close();
        }
        Self::get_level_as_int(level_name).map(|n| n.wrapping_add(1))
    }

    #[cfg(feature = "gdext-bindings")]
    pub fn show_hide_campaign_levels(&mut self, max_visible_level: u32) {
        for i in 0..CAMPAIGN_LEVEL_COUNT {
            let name = String::from("level_") + &i.to_string();
            let mut button =
                GraphwarNodes::get_node_by_name::<Button>(self.root_node.clone(), &name).unwrap();
            button.set_visible(i <= max_visible_level);
        }
    }

    #[cfg(feature = "gdext-bindings")]
    pub const fn field_layout() -> [(&'static str, usize, usize); 1] {
        use std::mem::{offset_of, size_of};
        [("root_node", offset_of!(Self, root_node), size_of::<Gd<Node>>())]
    }
}

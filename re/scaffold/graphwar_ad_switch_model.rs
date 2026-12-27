//! Offline model for tests without a Godot scene.

use crate::graphwar_ad_switch::{ads_enabled_from_owned, unit_id, DEFAULT_OWNED};

/// Pure Rust state model of `GraphwarAdSwitch`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AdSwitch {
    owned: bool,
}

impl AdSwitch {
    /// Creates an `AdSwitch` initialized to `DEFAULT_OWNED`.
    pub const fn new() -> Self {
        Self {
            owned: DEFAULT_OWNED,
        }
    }

    /// Creates an `AdSwitch` with an explicit `owned` flag.
    pub const fn with_owned(owned: bool) -> Self {
        Self { owned }
    }

    /// Returns whether ads are enabled on the current target platform.
    pub const fn are_ads_enabled(&self) -> bool {
        ads_enabled_from_owned(self.owned)
    }

    /// Returns the platform's 38-byte AdMob unit ID literal.
    pub const fn get_ad_unit_id(&self) -> &'static str {
        unit_id()
    }

    /// Returns the current `owned` flag.
    pub const fn owned(&self) -> bool {
        self.owned
    }

    /// Marks the game as owned (`GraphwarRootNode::purchase_confirmed`).
    pub fn purchase_confirmed(&mut self) {
        self.owned = true;
    }

    /// Marks the game as unowned (`GraphwarRootNode::purchase_denied`).
    pub fn purchase_denied(&mut self) {
        self.owned = false;
    }
}

impl Default for AdSwitch {
    fn default() -> Self {
        Self::new()
    }
}

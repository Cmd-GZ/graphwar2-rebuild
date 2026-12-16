//! Ad toggle control (`GraphwarAdSwitch`) exposing read-only ad enablement and AdMob unit ID
//! queries to the Godot scene tree based on platform and purchase ownership state.

/// Registered Godot class name.
pub const CLASS: &str = "GraphwarAdSwitch";

/// AdMob banner unit ID returned on desktop builds.
pub const AD_UNIT_ID: &str = "ca-app-pub-3940256099942544/6300978111";

/// AdMob banner unit ID returned on Android builds.
pub const ANDROID_AD_UNIT_ID: &str = "ca-app-pub-2005941169362714/5433871375";

const fn unit_id() -> &'static str {
    if cfg!(target_os = "android") {
        ANDROID_AD_UNIT_ID
    } else {
        AD_UNIT_ID
    }
}

/// Byte offset of the `owned` field inside the GDExtension instance layout.
pub const OWNED_FIELD_OFFSET: usize = 0x18;

/// Initial ownership flag on construction (`true` keeps ads disabled until a purchase denial).
pub const DEFAULT_OWNED: bool = true;

/// Evaluates whether ads are enabled for the target platform given `owned`.
///
/// Desktop builds (Linux, Windows, macOS) always return `false`; mobile builds return `!owned`.
pub const fn ads_enabled_from_owned(owned: bool) -> bool {
    if cfg!(any(target_os = "linux", target_os = "windows", target_os = "macos")) {
        false
    } else {
        !owned
    }
}

/// Pure Rust state model of `GraphwarAdSwitch`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AdSwitch {
    owned: bool,
}

impl AdSwitch {
    /// Creates an `AdSwitch` initialized to `DEFAULT_OWNED`.
    pub const fn new() -> Self {
        Self { owned: DEFAULT_OWNED }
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

#[cfg(feature = "gdext-bindings")]
mod node_class {
    use godot::classes::{Control, IControl};
    use godot::prelude::*;

    use crate::graphwar_ad_switch;

    /// Initial value of `owned` (`true` suppresses ads on startup).
    pub const DEFAULT_OWNED: bool = graphwar_ad_switch::DEFAULT_OWNED;

    /// Godot `Control` node exposing `are_ads_enabled` and `get_ad_unit_id`.
    #[derive(GodotClass)]
    #[class(base = Control)]
    pub struct GraphwarAdSwitch {
        base: Base<Control>,
        owned: bool,
    }

    impl GraphwarAdSwitch {
        /// Updates `owned` from `GraphwarRootNode` purchase callbacks (not exported to ClassDB).
        pub fn write_owned(&mut self, owned: bool) {
            self.owned = owned;
        }
    }

    #[godot_api]
    impl IControl for GraphwarAdSwitch {
        fn init(base: Base<Control>) -> Self {
            Self {
                base,
                owned: DEFAULT_OWNED,
            }
        }
    }

    #[godot_api]
    impl GraphwarAdSwitch {
        /// Returns whether ads should be shown on the current platform.
        #[func]
        pub fn are_ads_enabled(&mut self) -> bool {
            graphwar_ad_switch::ads_enabled_from_owned(self.owned)
        }

        /// Returns the platform's fixed 38-byte AdMob unit ID string.
        #[func]
        fn get_ad_unit_id(&mut self) -> GString {
            GString::from(graphwar_ad_switch::unit_id())
        }
    }

    #[cfg(not(feature = "player-build"))]
    include!("../re/scaffold/graphwar_ad_switch_diagnostics.rs");

    #[cfg(all(test, not(feature = "player-build")))]
    mod tests {
        include!("../re/scaffold/unit_tests/graphwar_ad_switch__d1_tests.rs");
    }
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_ad_switch::*;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_ad_switch__tests.rs"]
mod tests;

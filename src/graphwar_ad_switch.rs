//! Ad toggle control (`GraphwarAdSwitch`) exposing read-only ad enablement and AdMob unit ID
//! queries to the Godot scene tree based on platform and purchase ownership state.

/// Registered Godot class name.
pub const CLASS: &str = "GraphwarAdSwitch";

/// AdMob banner unit ID returned on desktop builds.
pub const AD_UNIT_ID: &str = "ca-app-pub-3940256099942544/6300978111";

/// AdMob banner unit ID returned on Android builds.
pub const ANDROID_AD_UNIT_ID: &str = "ca-app-pub-2005941169362714/5433871375";

pub(crate) const fn unit_id() -> &'static str {
    if cfg!(target_os = "android") {
        ANDROID_AD_UNIT_ID
    } else {
        AD_UNIT_ID
    }
}

/// Observed ownership byte offset in the original 64-bit release builds.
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

#[cfg(feature = "gdext-bindings")]
use {
    crate::graphwar_ad_switch,
    godot::classes::{Control, IControl},
    godot::prelude::*,
};

#[cfg(feature = "gdext-bindings")]
/// Godot `Control` node exposing `are_ads_enabled` and `get_ad_unit_id`.
#[derive(GodotClass)]
#[class(base = Control)]
pub struct GraphwarAdSwitch {
    base: Base<Control>,
    owned: bool,
}

#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
const _: () = {
    use std::mem::{offset_of, size_of};
    let extra = size_of::<Gd<Control>>() - 16;
    assert!(offset_of!(GraphwarAdSwitch, base) == 0);
    assert!(offset_of!(GraphwarAdSwitch, owned) == OWNED_FIELD_OFFSET + extra);
    assert!(size_of::<GraphwarAdSwitch>() == 0x20 + extra);
    if !cfg!(debug_assertions) {
        assert!(extra == 0);
    }
};

#[cfg(feature = "gdext-bindings")]
impl GraphwarAdSwitch {
    /// Updates `owned` from `GraphwarRootNode` purchase callbacks (not exported to ClassDB).
    pub fn write_owned(&mut self, owned: bool) {
        self.owned = owned;
    }
}

#[cfg(feature = "gdext-bindings")]
#[godot_api]
impl IControl for GraphwarAdSwitch {
    fn init(base: Base<Control>) -> Self {
        Self {
            base,
            owned: DEFAULT_OWNED,
        }
    }
}

#[cfg(feature = "gdext-bindings")]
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

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
include!("../re/scaffold/graphwar_ad_switch_diagnostics.rs");

#[cfg(all(feature = "gdext-bindings", test, not(feature = "player-build")))]
mod d1_tests {
    include!("../re/scaffold/unit_tests/graphwar_ad_switch__d1_tests.rs");
}

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::{graphwar_ad_switch_model::AdSwitch, re_meta::graphwar_ad_switch::*};

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_ad_switch__tests.rs"]
mod tests;

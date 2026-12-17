//! Exact struct layout truth tests for the 7 GDExtension drawer/control classes:
//! `GraphwarAdSwitch`, `AxisDrawer`, `GraphwarLongPressAnimation`, `GraphwarButton`,
//! `EffectDrawer`, `EntityDrawer`, and `GraphwarPlane`.
//!
//! Original Linux x86-64 (`.reference/game/libgraphwarrust.so`) and Android arm64
//! (`.reference/steam/android-2.0.60/libgraphwarrust.so`) release `size_of::<T>()`
//! values are obtained directly from each class's `destroy_storage` deallocation
//! size minus the fixed `0x30`-byte `InstanceStorage` header (`add x0, x20, #0x30`
//! / `lea rdi, [r15 + 0x30]`):
//!
//! | Class                      | Orig box (`__rust_dealloc`) | Orig `T` (`box - 0x30`) | Linux / Android anchors     | Ours (release) | Delta vs orig |
//! |----------------------------|-----------------------------|-------------------------|-----------------------------|----------------|---------------|
//! | `GraphwarAdSwitch`         | `0x50` (80 B)               | `0x20` (32 B)           | `0x3a1416` / `0x3997f8`     | `0x20` (32 B)  | `0 B`         |
//! | `AxisDrawer`               | `0x50` (80 B)               | `0x20` (32 B)           | `0x3a1416` / `0x3997f8`     | `0x20` (32 B)  | `0 B`         |
//! | `GraphwarLongPressAnimation`| `0x58` (88 B)              | `0x28` (40 B)           | `0x3a17fb` / `0x398a70`     | `0x28` (40 B)  | `0 B`         |
//! | `GraphwarButton`           | `0xc8` (200 B)              | `0x98` (152 B)          | `0x3a1cee` / `0x39960c`     | `0x98` (152 B) | `0 B`         |
//! | `EffectDrawer`             | `0xa0` (160 B)              | `0x70` (112 B)          | `0x3a124e` / `0x398e5c`     | `0x78` (120 B) | `+8 B` (`backend: Option<Weak<...>>`) |
//! | `EntityDrawer`             | `0x140` (320 B)             | `0x110` (272 B)         | `0x3a1eae` / `0x399234`     | `0x118` (280 B)| `+8 B` (`backend: Option<Weak<...>>`) |
//! | `GraphwarPlane`            | `0x140` (320 B)             | `0x110` (272 B)         | `0x3a206e` / `0x399be4`     | `0x118` (280 B)| `+8 B` (`backend: Option<Weak<...>>`) |
//!
//! No artificial padding is added anywhere; the `+8 B` delta on the three live
//! battlefield drawers is honestly accounted for by their cached weak backend
//! handle (`Option<Weak<RefCell<GraphwarBackend>>>`). Every diagnostic counter,
//! recorder, probe table, and standalone preview field lives in sidecar registries
//! inside `re/scaffold/*_diagnostics.rs` and `re/scaffold/plane_probes.rs`, so
//! default builds and `--features player-build` have identical `size_of::<T>()`.

use std::mem::{align_of, size_of};

#[test]
fn non_gdext_drawer_core_and_data_layouts() {
    use gw2_rebuild::axis_drawer::AxisMode;
    use gw2_rebuild::effect_drawer::particles::{EffectData, Particle};
    use gw2_rebuild::effect_drawer::runtime::EffectRuntime;
    use gw2_rebuild::entity_drawer::EntityDrawerCore;
    use gw2_rebuild::graphwar_ad_switch::{AdSwitch, DEFAULT_OWNED, OWNED_FIELD_OFFSET};
    use gw2_rebuild::graphwar_plane::{PixelRect, FULL_CANVAS_RECT};

    assert_eq!(size_of::<AxisMode>(), 1);
    assert_eq!(size_of::<AdSwitch>(), 1);
    assert!(DEFAULT_OWNED);
    assert_eq!(OWNED_FIELD_OFFSET, 0x18);
    assert_eq!(size_of::<PixelRect>(), 16);
    assert_eq!(
        FULL_CANVAS_RECT,
        PixelRect {
            min_x: 0,
            min_y: 0,
            max_x: 1000,
            max_y: 600,
        }
    );
    assert_eq!(size_of::<Particle>(), 48);
    assert_eq!(size_of::<EffectData>(), 56);
    assert_eq!(size_of::<EffectRuntime>(), 64);
    assert!(EntityDrawerCore::new().dirty);
}

#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
mod gdext_layout {
    use super::*;
    use godot::classes::{Button, ColorRect, Control};
    use godot::prelude::{Base, GString, Gd, PhantomVar};
    use gw2_rebuild::axis_drawer::AxisDrawer;
    use gw2_rebuild::effect_drawer::EffectDrawer;
    use gw2_rebuild::entity_drawer::EntityDrawer;
    use gw2_rebuild::graphwar_ad_switch::GraphwarAdSwitch;
    use gw2_rebuild::graphwar_button::GraphwarButton;
    use gw2_rebuild::graphwar_long_press_animation::GraphwarLongPressAnimation;
    use gw2_rebuild::graphwar_plane::GraphwarPlane;

    /// Original Linux x86-64 and Android arm64 `size_of::<T>()` (both platforms agree identically).
    const ORIG_AD_SWITCH: usize = 0x20;
    const ORIG_AXIS_DRAWER: usize = 0x20;
    const ORIG_LONG_PRESS_ANIMATION: usize = 0x28;
    const ORIG_BUTTON: usize = 0x98;
    const ORIG_EFFECT_DRAWER: usize = 0x70;
    const ORIG_ENTITY_DRAWER: usize = 0x110;
    const ORIG_PLANE: usize = 0x110;

    /// Cached weak `GraphwarBackend` reference retained on the three live battlefield drawers.
    const LIVE_BACKEND_WEAK_BYTES: usize = 8;

    fn gd_debug_extra() -> usize {
        let extra = size_of::<Gd<Control>>() - 16;
        if cfg!(debug_assertions) {
            assert_eq!(extra, 8, "gdext 0.5.5 debug RawGd adds 8 B");
        } else {
            assert_eq!(extra, 0, "gdext 0.5.5 release RawGd matches original 16 B");
        }
        assert_eq!(size_of::<Base<Control>>(), 24 + extra);
        assert_eq!(size_of::<Base<Button>>(), 24 + extra);
        assert_eq!(size_of::<Gd<ColorRect>>(), 16 + extra);
        extra
    }

    #[test]
    fn phantom_var_exports_are_zero_sized() {
        assert_eq!(size_of::<PhantomVar<bool>>(), 0);
        assert_eq!(size_of::<PhantomVar<i64>>(), 0);
        assert_eq!(size_of::<PhantomVar<f64>>(), 0);
        assert_eq!(size_of::<PhantomVar<GString>>(), 0);
        assert_eq!(align_of::<PhantomVar<bool>>(), 1);
        assert_eq!(align_of::<PhantomVar<i64>>(), 1);
        assert_eq!(align_of::<PhantomVar<f64>>(), 1);
        assert_eq!(align_of::<PhantomVar<GString>>(), 1);
    }

    /// Asserts exact `size_of::<T>()` unconditionally across BOTH default (`gdext-bindings`)
    /// and `--features player-build` builds: zero conditional field bloat.
    #[test]
    fn default_and_player_build_sizes_match_without_parasitic_fields() {
        let extra = gd_debug_extra();

        // Exact 0 B delta vs original Linux x86-64 / Android arm64 release binaries:
        assert_eq!(size_of::<GraphwarAdSwitch>(), ORIG_AD_SWITCH + extra);
        assert_eq!(size_of::<AxisDrawer>(), ORIG_AXIS_DRAWER + extra);
        assert_eq!(
            size_of::<GraphwarLongPressAnimation>(),
            ORIG_LONG_PRESS_ANIMATION + extra
        );
        // GraphwarButton owns 3 Gd/Base handles: Option<Gd<ColorRect>>, Option<Gd<LPA>>, Base<Button>.
        assert_eq!(size_of::<GraphwarButton>(), ORIG_BUTTON + 3 * extra);

        // Honest +8 B delta vs original binary (cached weak GraphwarBackend handle only):
        assert_eq!(
            size_of::<EffectDrawer>(),
            ORIG_EFFECT_DRAWER + extra + LIVE_BACKEND_WEAK_BYTES
        );
        assert_eq!(
            size_of::<EntityDrawer>(),
            ORIG_ENTITY_DRAWER + extra + LIVE_BACKEND_WEAK_BYTES
        );
        // GraphwarPlane owns 8 Gd/Base handles:
        //   ObstacleDrawer (3: texture, sprite, image)
        // + Base<Control> (1)
        // + FunctionDrawer (1: parent)
        // + axis_drawer / entity_drawer / effect_drawer (3).
        assert_eq!(
            size_of::<GraphwarPlane>(),
            ORIG_PLANE + 8 * extra + LIVE_BACKEND_WEAK_BYTES
        );

        // Verify natural 8-byte alignment for all 7 classes on 64-bit targets.
        for align in [
            align_of::<GraphwarAdSwitch>(),
            align_of::<AxisDrawer>(),
            align_of::<GraphwarLongPressAnimation>(),
            align_of::<GraphwarButton>(),
            align_of::<EffectDrawer>(),
            align_of::<EntityDrawer>(),
            align_of::<GraphwarPlane>(),
        ] {
            assert_eq!(align, 8);
        }
    }
}

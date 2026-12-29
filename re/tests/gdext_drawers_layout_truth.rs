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
//! | Class                        | Orig box (`__rust_dealloc`) | Orig `T` (`box - 0x30`) | Linux / Android anchors | Ours (release) | Delta vs orig |
//! |------------------------------|-----------------------------|-------------------------|-------------------------|----------------|---------------|
//! | `GraphwarAdSwitch`           | `0x50` (80 B)               | `0x20` (32 B)           | `0x3a13f0` / `0x3997f8` | `0x20` (32 B)  | `0 B`         |
//! | `AxisDrawer`                 | `0x50` (80 B)               | `0x20` (32 B)           | `0x3a13f0` / `0x3997f8` | `0x20` (32 B)  | `0 B`         |
//! | `GraphwarLongPressAnimation` | `0x58` (88 B)               | `0x28` (40 B)           | `0x3a17d5` / `0x398a70` | `0x28` (40 B)  | `0 B`         |
//! | `GraphwarButton`             | `0xc8` (200 B)              | `0x98` (152 B)          | `0x3a1cc8` / `0x39960c` | `0x98` (152 B) | `0 B`         |
//! | `EffectDrawer`               | `0xa0` (160 B)              | `0x70` (112 B)          | `0x3a1b08` / `0x398e5c` | `0x70` (112 B) | `0 B`         |
//! | `EntityDrawer`               | `0x140` (320 B)             | `0x110` (272 B)         | `0x3a1e88` / `0x399234` | `0x110` (272 B)| `0 B`         |
//! | `GraphwarPlane`              | `0x140` (320 B)             | `0x110` (272 B)         | `0x3a2048` / `0x399be4` | `0x110` (272 B)| `0 B`         |
//!
//! No artificial padding is added anywhere, and none of the three live battlefield
//! drawers caches a `Weak<RefCell<GraphwarBackend>>` field: matching both original
//! binaries (`GraphwarNodes::get_node_by_name::<GraphwarRootNode>` at Linux
//! `0x3ab590` / Android `0x3a238c`), `EffectDrawer`, `EntityDrawer`, and
//! `GraphwarPlane` resolve `GraphwarRootNode` dynamically in `ready`/`process`/`draw`
//! and drop the `GdRef` immediately after cloning `Rc<RefCell<GraphwarBackend>>`.
//! Every diagnostic counter, recorder, probe table, and standalone preview field
//! lives in sidecar registries inside `re/scaffold/*_diagnostics.rs` and
//! `re/scaffold/plane_probes.rs`, so default builds and `--features player-build`
//! have identical `size_of::<T>()`.

use std::mem::{offset_of, size_of};

#[test]
fn non_gdext_drawer_core_and_data_layouts() {
    use gw2_rebuild::axis_drawer::AxisMode;
    use gw2_rebuild::effect_drawer::{EffectData, EffectParticle};
    use gw2_rebuild::graphwar_ad_switch::{DEFAULT_OWNED, OWNED_FIELD_OFFSET};
    use gw2_rebuild::graphwar_plane::FULL_CANVAS_RECT;
    use gw2_rebuild::obstacle_drawer::ObstacleUpdateData;

    assert_eq!(size_of::<AxisMode>(), 1);
    assert!(DEFAULT_OWNED);
    assert_eq!(OWNED_FIELD_OFFSET, 0x18);
    assert_eq!(size_of::<ObstacleUpdateData>(), 16);
    assert_eq!(std::mem::align_of::<ObstacleUpdateData>(), 4);
    assert_eq!(
        FULL_CANVAS_RECT,
        ObstacleUpdateData {
            min_x: 0,
            min_y: 0,
            max_x: 1000,
            max_y: 600,
        }
    );
    assert_eq!(size_of::<EffectParticle>(), 48);
    assert_eq!(
        [
            offset_of!(EffectParticle, pos),
            offset_of!(EffectParticle, vel),
            offset_of!(EffectParticle, start_tick),
            offset_of!(EffectParticle, duration_ticks),
            offset_of!(EffectParticle, phase),
        ],
        [0, 16, 32, 36, 40]
    );
    assert_eq!(size_of::<EffectData>(), 56);
    assert_eq!(
        [
            offset_of!(EffectData, particles),
            offset_of!(EffectData, center),
            offset_of!(EffectData, source_start_tick),
            offset_of!(EffectData, raw_group_2c),
            offset_of!(EffectData, raw_group_30),
        ],
        [0, 24, 40, 44, 48]
    );
    #[cfg(not(feature = "player-build"))]
    {
        use gw2_rebuild::effect_drawer::runtime::EffectRuntime;
        use gw2_rebuild::_scaffold::graphwar_ad_switch_model::AdSwitch;
        assert_eq!(size_of::<AdSwitch>(), 1);
        assert_eq!(size_of::<EffectRuntime>(), 64);
        assert_eq!(
            [
                offset_of!(EffectRuntime, groups),
                offset_of!(EffectRuntime, obstacles),
                offset_of!(EffectRuntime, clock),
            ],
            [0, 48, 56]
        );
        assert!(gw2_rebuild::_scaffold::entity_drawer_model::EntityDrawerCore::new().dirty);
    }
}

#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
mod gdext_layout {
    use super::*;
    use godot::classes::{Button, ColorRect, Control, RichTextLabel, Sprite2D};
    use godot::prelude::{Base, GString, Gd, PhantomVar};
    use gw2_rebuild::axis_drawer::AxisDrawer;
    use gw2_rebuild::effect_drawer::{EffectData, EffectDrawer};
    use gw2_rebuild::entity_drawer::EntityDrawer;
    use gw2_rebuild::function_drawer::FunctionDrawer;
    use gw2_rebuild::graphwar_ad_switch::GraphwarAdSwitch;
    use gw2_rebuild::graphwar_backend::GraphwarBackend;
    use gw2_rebuild::graphwar_button::GraphwarButton;
    use gw2_rebuild::graphwar_long_press_animation::GraphwarLongPressAnimation;
    use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;
    use gw2_rebuild::graphwar_plane::GraphwarPlane;
    use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
    use gw2_rebuild::obstacle_drawer::{ObstacleDrawer, ObstacleUpdateData};
    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::mem::align_of;
    use std::rc::Weak;

    /// Original Linux x86-64 and Android arm64 `size_of::<T>()` (both platforms agree identically).
    const ORIG_AD_SWITCH: usize = 0x20;
    const ORIG_AXIS_DRAWER: usize = 0x20;
    const ORIG_LONG_PRESS_ANIMATION: usize = 0x28;
    const ORIG_BUTTON: usize = 0x98;
    const ORIG_EFFECT_DRAWER: usize = 0x70;
    const ORIG_ENTITY_DRAWER: usize = 0x110;
    const ORIG_PLANE: usize = 0x110;

    fn gd_debug_extra() -> usize {
        let extra = size_of::<Gd<Control>>() - 16;
        if cfg!(debug_assertions) {
            assert_eq!(extra, 8, "strict safeguards add 8 B to RawGd");
        } else {
            assert_eq!(extra, 0, "release RawGd matches the original 16 B");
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

    /// Asserts exact `0 B` delta vs original Linux x86-64 / Android arm64 release binaries
    /// unconditionally across BOTH default (`gdext-bindings`) and `--features player-build`
    /// builds: zero conditional field bloat and zero cached weak backend fields.
    #[test]
    fn default_and_player_build_sizes_match_without_parasitic_fields() {
        let extra = gd_debug_extra();

        assert_eq!(size_of::<GraphwarAdSwitch>(), ORIG_AD_SWITCH + extra);
        assert_eq!(size_of::<AxisDrawer>(), ORIG_AXIS_DRAWER + extra);
        assert_eq!(
            size_of::<GraphwarLongPressAnimation>(),
            ORIG_LONG_PRESS_ANIMATION + extra
        );
        // GraphwarButton owns 3 Gd/Base handles: Option<Gd<ColorRect>>, Option<Gd<LPA>>, Base<Button>.
        assert_eq!(size_of::<GraphwarButton>(), ORIG_BUTTON + 3 * extra);

        // Exact 0 B delta on all three live battlefield drawers:
        assert_eq!(size_of::<EffectDrawer>(), ORIG_EFFECT_DRAWER + extra);
        assert_eq!(size_of::<EntityDrawer>(), ORIG_ENTITY_DRAWER + extra);
        // GraphwarPlane owns 8 Gd/Base handles:
        //   ObstacleDrawer (3: texture, sprite, image)
        // + Base<Control> (1)
        // + FunctionDrawer (1: parent)
        // + axis_drawer / entity_drawer / effect_drawer (3).
        assert_eq!(size_of::<GraphwarPlane>(), ORIG_PLANE + 8 * extra);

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

    /// Negative check proving the exact original byte budgets leave zero slack for
    /// a cached 8-byte `Option<Weak<RefCell<GraphwarBackend>>>` field or fake padding.
    #[test]
    fn battlefield_drawer_field_budgets_exclude_cached_backend_and_padding() {
        let extra = gd_debug_extra();
        let weak_backend_size = size_of::<Option<Weak<RefCell<GraphwarBackend>>>>();
        assert_eq!(weak_backend_size, 8);

        let effect_fields = size_of::<Base<Control>>()
            + size_of::<HashMap<u32, EffectData>>()
            + size_of::<Vec<u32>>()
            + size_of::<Option<std::rc::Rc<RefCell<GraphwarObstacleManager>>>>()
            + size_of::<Option<std::rc::Rc<RefCell<GraphwarTickHandler>>>>();
        assert_eq!(effect_fields, size_of::<EffectDrawer>());
        assert_eq!(
            size_of::<EffectDrawer>() + weak_backend_size,
            ORIG_EFFECT_DRAWER + extra + 8
        );

        // EntityDrawer: Base<Control> (24+e) + 5 HashMaps (5*48=240) + bool+7B tail (8) = 272+e.
        let entity_fields = size_of::<Base<Control>>()
            + size_of::<HashMap<u32, f64>>()
            + 3 * size_of::<HashMap<u32, Gd<Sprite2D>>>()
            + size_of::<HashMap<u32, Gd<RichTextLabel>>>()
            + 8;
        assert_eq!(entity_fields, size_of::<EntityDrawer>());
        assert_eq!(
            size_of::<EntityDrawer>() + weak_backend_size,
            ORIG_ENTITY_DRAWER + extra + 8
        );

        // GraphwarPlane: ObstacleDrawer (80+3e) + Vec<ObstacleUpdateData> (24) + Base<Control> (24+e)
        // + FunctionDrawer (72+e) + 3 user Gd handles (3*(24+e)) = 272+8e.
        assert_eq!(size_of::<ObstacleDrawer>(), 0x50 + 3 * extra);
        assert_eq!(size_of::<FunctionDrawer>(), 0x48 + extra);
        assert_eq!(size_of::<Gd<AxisDrawer>>(), 0x18 + extra);
        assert_eq!(size_of::<Gd<EntityDrawer>>(), 0x18 + extra);
        assert_eq!(size_of::<Gd<EffectDrawer>>(), 0x18 + extra);
        let plane_fields = size_of::<ObstacleDrawer>()
            + size_of::<Vec<ObstacleUpdateData>>()
            + size_of::<Base<Control>>()
            + size_of::<FunctionDrawer>()
            + size_of::<Gd<AxisDrawer>>()
            + size_of::<Gd<EntityDrawer>>()
            + size_of::<Gd<EffectDrawer>>();
        assert_eq!(plane_fields, size_of::<GraphwarPlane>());
        assert_eq!(
            size_of::<GraphwarPlane>() + weak_backend_size,
            ORIG_PLANE + 8 * extra + 8
        );
    }
}

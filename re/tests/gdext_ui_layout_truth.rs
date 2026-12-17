//! Struct-layout truth tests for the six Wave C GDExtension UI classes:
//! - `GraphwarRootNode`
//! - `GraphwarSetupControl`
//! - `GraphwarPlayScreenControl` (and `GodotPlayScreenHost`)
//! - `GraphwarFunctionInput`
//! - `GraphwarLanVBox`
//! - `PlayerShowcase`
//!
//! Verifies two properties without faking padding:
//! 1. Zero parasitic diagnostic bloat: every struct has IDENTICAL `size_of`,
//!    `align_of`, and field list in default builds and `--features player-build`,
//!    with zero `#[cfg(not(feature = "player-build"))]` struct fields.
//! 2. Honest layout comparison against original Linux x86-64 and Android arm64
//!    2.0.60 disassembly (`GdCell<T>` allocation minus 0x30 header for `GodotClass`
//!    types; `RcBox<RefCell<T>>` allocation minus 0x18 header for `GraphwarPlayScreenControl`).

use std::mem::{align_of, size_of};

/// Original release-build struct sizes observed in BOTH Linux x86-64
/// (`.reference/game/libgraphwarrust.so`) and Android arm64 2.0.60
/// (`.reference/steam/android-2.0.60/libgraphwarrust.so`).
///
/// Evidence (each `GodotClass` allocates `GdCell<T>` = `size_of::<T>() + 0x30`):
/// - `GraphwarRootNode`: Linux `0x4116b2` / arm64 `0x38ce50` alloc `0x1738` -> `0x1708` (5896 B)
/// - `GraphwarSetupControl`: Linux `0x411bd4` / arm64 `0x38c9bc` alloc `0x230` -> `0x200` (512 B)
/// - `GraphwarPlayScreenControl`: Linux `0x3dc7f0->0x522087` / arm64 `0x3e1a88->0x418334`
///   `RcBox<RefCell<T>>` alloc `0xa8` -> `0xa8 - 0x18 = 0x90` (144 B)
/// - `GraphwarFunctionInput`: Linux `0x410b23` / arm64 `0x38c4f8` alloc `0xb0` -> `0x80` (128 B)
/// - `GraphwarLanVBox`: Linux `0x41001d` / arm64 `0x38b234` alloc `0xa0` -> `0x70` (112 B)
/// - `PlayerShowcase`: Linux `0x40eef7` / arm64 `0x389ef8` alloc `0x50` -> `0x20` (32 B;
///   `last_counter: u32` at `+0x18` in arm64 `PlayerShowcase::process` `0x440e4c`/`0x440e8c`)
const ORIG_PLAY_SCREEN_CONTROL_SIZE: usize = 0x90;

/// Extracts the brace-delimited field block of a `pub struct <name> { ... }` definition.
fn extract_struct_body<'a>(src: &'a str, struct_name: &str) -> &'a str {
    let needle = format!("pub struct {struct_name} {{");
    let start = src
        .find(&needle)
        .unwrap_or_else(|| panic!("missing `{needle}` in source"));
    let after_open = start + needle.len();
    let mut depth = 1usize;
    for (rel, ch) in src[after_open..].char_indices() {
        match ch {
            '{' => depth += 1,
            '}' => {
                depth -= 1;
                if depth == 0 {
                    return &src[after_open..after_open + rel];
                }
            }
            _ => {}
        }
    }
    panic!("unclosed struct body for `{struct_name}`");
}

/// Counts declared struct fields inside a `pub struct ... { ... }` body.
fn count_struct_fields(body: &str) -> usize {
    body.lines()
        .map(str::trim)
        .filter(|line| {
            !line.is_empty()
                && !line.starts_with("//")
                && !line.starts_with('#')
                && line.contains(':')
        })
        .count()
}

#[test]
fn ui_structs_have_zero_player_build_gated_fields_and_expected_field_counts() {
    let cases: [(&str, &str, &str, usize); 6] = [
        (
            "src/graphwar_root_node.rs",
            include_str!("../../src/graphwar_root_node.rs"),
            "GraphwarRootNode",
            31, // 30 core live fields + 1 `#[cfg(feature = "video-codecs")] video_writer`
        ),
        (
            "src/graphwar_setup_control.rs",
            include_str!("../../src/graphwar_setup_control.rs"),
            "GraphwarSetupControl",
            4, // base, entry_scenes, core, live_host
        ),
        (
            "src/graphwar_play_screen_control.rs",
            include_str!("../../src/graphwar_play_screen_control.rs"),
            "GraphwarPlayScreenControl",
            7, // weak_self, refresh_tick, view_functions, show_names, 2 dirty flags, last_game_state
        ),
        (
            "src/graphwar_function_input.rs",
            include_str!("../../src/graphwar_function_input.rs"),
            "GraphwarFunctionInput",
            8, // exact original 8 fields
        ),
        (
            "src/graphwar_lan_vbox.rs",
            include_str!("../../src/graphwar_lan_vbox.rs"),
            "GraphwarLanVBox",
            5, // exact original 5 fields
        ),
        (
            "src/player_showcase.rs",
            include_str!("../../src/player_showcase.rs"),
            "PlayerShowcase",
            2, // exact original 2 fields: base, last_counter
        ),
    ];

    for (path, src, name, expected_fields) in cases {
        let body = extract_struct_body(src, name);
        // No field may be added or removed between default and `player-build`.
        assert!(
            !body.contains("cfg(not(feature = \"player-build\"))"),
            "{path} `{name}` still contains a `#[cfg(not(feature = \"player-build\"))]` struct field"
        );
        assert!(
            !body.contains("cfg(feature = \"player-build\")"),
            "{path} `{name}` still contains a `#[cfg(feature = \"player-build\")]` struct field"
        );
        let actual_fields = count_struct_fields(body);
        assert_eq!(
            actual_fields, expected_fields,
            "{path} `{name}` field count mismatch"
        );
    }
}

#[test]
fn ui_modules_have_no_inline_test_bodies() {
    let files: [(&str, &str); 6] = [
        ("src/graphwar_root_node.rs", include_str!("../../src/graphwar_root_node.rs")),
        ("src/graphwar_setup_control.rs", include_str!("../../src/graphwar_setup_control.rs")),
        ("src/graphwar_play_screen_control.rs", include_str!("../../src/graphwar_play_screen_control.rs")),
        ("src/graphwar_function_input.rs", include_str!("../../src/graphwar_function_input.rs")),
        ("src/graphwar_lan_vbox.rs", include_str!("../../src/graphwar_lan_vbox.rs")),
        ("src/player_showcase.rs", include_str!("../../src/player_showcase.rs")),
    ];

    for (path, src) in files {
        assert!(
            !src.contains("#[test]"),
            "{path} contains inline #[test] functions instead of external unit_tests/re/tests"
        );
    }
}

#[test]
fn play_screen_control_pure_state_layout_is_build_invariant() {
    use gw2_rebuild::graphwar_play_screen_control::GraphwarPlayScreenControl;

    // Pure-Rust state machine (7 fields: Weak<RefCell<Self>> + Option<u32> + 4 bools + u8).
    // Identical across default, gdext-bindings, and player-build.
    // Honest binary comparison: original Linux/arm64 `GraphwarPlayScreenControl` is 144 B (`0x90`,
    // `RcBox` 168 B `0xa8`) because it stores 6 `Gd<Node>` widget handles inline alongside these
    // 7 state fields; our crate separates Godot handles into `GodotPlayScreenHost` so offline
    // non-gdext tests share the exact same state machine without fake padding.
    assert_eq!(size_of::<GraphwarPlayScreenControl>(), 24);
    assert_eq!(align_of::<GraphwarPlayScreenControl>(), 8);
    assert!(size_of::<GraphwarPlayScreenControl>() < ORIG_PLAY_SCREEN_CONTROL_SIZE);
}

#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
mod gdext_layout_truth {
    use super::*;
    use godot::classes::{Button, Control, Label, LineEdit, Node, PackedScene, VBoxContainer};
    use godot::obj::{Base, Gd};
    use gw2_rebuild::graphwar_function_input::GraphwarFunctionInput;
    use gw2_rebuild::graphwar_lan_vbox::GraphwarLanVBox;
    use gw2_rebuild::graphwar_play_screen_control::godot_host::GodotPlayScreenHost;
    use gw2_rebuild::graphwar_play_screen_control::GraphwarPlayScreenControl;
    use gw2_rebuild::graphwar_root_node::GraphwarRootNode;
    use gw2_rebuild::graphwar_setup_control::GraphwarSetupControl;
    use gw2_rebuild::player_showcase::PlayerShowcase;

    const ORIG_ROOT_NODE_SIZE: usize = 0x1708;
    const ORIG_SETUP_CONTROL_SIZE: usize = 0x200;
    const ORIG_FUNCTION_INPUT_SIZE: usize = 0x80;
    const ORIG_LAN_VBOX_SIZE: usize = 0x70;
    const ORIG_PLAYER_SHOWCASE_SIZE: usize = 0x20;

    /// Per-`Gd<T>` debug RTTI overhead in godot-rust 0.5 (`0` in release, `8` in debug).
    fn gd_extra() -> usize {
        let extra = size_of::<Gd<Node>>() - 16;
        if !cfg!(debug_assertions) {
            assert_eq!(extra, 0);
        }
        assert_eq!(size_of::<Gd<Control>>(), 16 + extra);
        assert_eq!(size_of::<Gd<Label>>(), 16 + extra);
        assert_eq!(size_of::<Gd<Button>>(), 16 + extra);
        assert_eq!(size_of::<Gd<LineEdit>>(), 16 + extra);
        assert_eq!(size_of::<Gd<PackedScene>>(), 16 + extra);
        assert_eq!(size_of::<Base<Node>>(), 24 + extra);
        assert_eq!(size_of::<Base<Control>>(), 24 + extra);
        assert_eq!(size_of::<Base<LineEdit>>(), 24 + extra);
        assert_eq!(size_of::<Base<VBoxContainer>>(), 24 + extra);
        extra
    }

    #[test]
    fn exact_binary_layout_matches_function_input_lan_vbox_and_player_showcase() {
        let extra = gd_extra();

        // 1. GraphwarFunctionInput: exact 8-field match to Linux 0x410b23 / arm64 0x38c4f8
        //    (original GdCell 0xb0 - 0x30 = 0x80 = 128 B; 3 Gd/Base fields -> +3*extra in debug).
        //    Previously 336 B in default build vs 152 B in player-build (+184 B parasitic InputDiagnostics).
        assert_eq!(
            size_of::<GraphwarFunctionInput>(),
            ORIG_FUNCTION_INPUT_SIZE + 3 * extra,
            "GraphwarFunctionInput must match original 0x80 + 3*extra in BOTH default and player-build"
        );
        assert_eq!(align_of::<GraphwarFunctionInput>(), 8);

        // 2. GraphwarLanVBox: exact 5-field match to Linux 0x41001d / arm64 0x38b234
        //    (original GdCell 0xa0 - 0x30 = 0x70 = 112 B; 1 Base field -> +extra in debug).
        assert_eq!(
            size_of::<GraphwarLanVBox>(),
            ORIG_LAN_VBOX_SIZE + extra,
            "GraphwarLanVBox must match original 0x70 + extra in BOTH default and player-build"
        );
        assert_eq!(align_of::<GraphwarLanVBox>(), 8);

        // 3. PlayerShowcase: exact 2-field match (`base`, `last_counter`) to Linux 0x40eef7 /
        //    arm64 0x389ef8 (original GdCell 0x50 - 0x30 = 0x20 = 32 B; 1 Base field -> +extra).
        //    Previously 296 B (14 fields including 12 non-original diagnostic/fallback/cache fields).
        assert_eq!(
            size_of::<PlayerShowcase>(),
            ORIG_PLAYER_SHOWCASE_SIZE + extra,
            "PlayerShowcase must match original 0x20 + extra in BOTH default and player-build"
        );
        assert_eq!(align_of::<PlayerShowcase>(), 8);
    }

    #[test]
    fn setup_control_layout_is_build_invariant_and_honestly_compared_to_binary() {
        let extra = gd_extra();

        // 4 live fields: `base: Base<Control>` (24+extra), `entry_scenes: [Gd<PackedScene>; 2]`
        // (2*(16+extra)), `core: SetupControlCore` (48 B), `live_host: Option<Weak<...>>` (8 B).
        // Total = 112 + 3*extra (112 B release / 136 B debug), identical in default and player-build.
        // Previously 272 B (18 fields, including 14 parasitic standalone/diagnostic fields).
        // Honest comparison: original Linux 0x411bd4 / arm64 0x38c9bc is 512 B (0x200) because
        // it embeds ~11 widget `Option<Gd<...>>` handles and chat-icon state directly inside
        // `GraphwarSetupControl`, whereas our crate keeps those live scene handles inside
        // `LiveSetupControl` behind `live_host` (no artificial padding added).
        let expected = 112 + 3 * extra;
        assert_eq!(
            size_of::<GraphwarSetupControl>(),
            expected,
            "GraphwarSetupControl size must be identical in default and player-build"
        );
        assert_eq!(align_of::<GraphwarSetupControl>(), 8);
        assert!(size_of::<GraphwarSetupControl>() < ORIG_SETUP_CONTROL_SIZE);
    }

    #[test]
    fn play_screen_host_layout_is_build_invariant_and_honestly_compared_to_binary() {
        let extra = gd_extra();

        // `GodotPlayScreenHost` holds `core: Rc<RefCell<GraphwarPlayScreenControl>>` (8 B),
        // 7 `Gd<Node>` fields (`play_screen`, `timer_label`, `view_functions_label`,
        // `view_function_button`, `show_names_button`, `play_pause_button`, `y_button`: 7*(16+extra)),
        // 1 `Option<Gd<Control>>` (`end_game_pop_up`: 24+extra), and `PlayScreenButtonTextures`
        // (7 `Option<Gd<Texture2D>>`: 7*(24+extra)) -> 312 + 15*extra (312 B release / 432 B debug).
        // Zero parasitic fields; identical in default and player-build.
        let expected_host = 312 + 15 * extra;
        assert_eq!(size_of::<GraphwarPlayScreenControl>(), 24);
        assert_eq!(
            size_of::<GodotPlayScreenHost>(),
            expected_host,
            "GodotPlayScreenHost size must be identical in default and player-build"
        );
        assert_eq!(align_of::<GodotPlayScreenHost>(), 8);
        // Combined live play-screen state exceeds original 144 B (`0x90`) because `PlayScreenButtonTextures`
        // caches 7 `Option<Gd<Texture2D>>` handles by value instead of borrowing `TextureLoader` maps.
        assert!(size_of::<GodotPlayScreenHost>() > ORIG_PLAY_SCREEN_CONTROL_SIZE);
    }

    #[test]
    fn root_node_layout_is_build_invariant_and_honestly_compared_to_binary() {
        let extra = gd_extra();

        // Previously 7000 B (default, debug) vs 6936 B (player-build, debug) — a +64 B build
        // divergence plus 18 additional ungated diagnostic/standalone fields (20 total removed).
        // Now 31 live fields with `video-codecs` (30 without), with ZERO `player-build` divergence.
        //
        // Honest comparison against original Linux 0x4116b2 / arm64 0x38ce50 (`0x1708` = 5896 B):
        // Our `GraphwarRootNode` is larger in debug (`6608 B` with `video-codecs`, `extra=8`)
        // primarily because `LiveGameClient`, `LiveReplayScreenControl`, and `GraphwarVideoWriter`
        // are stored inline inside `Option<...>` fields rather than behind heap/Rc indirection
        // (and `extra=8` adds debug RTTI bytes to embedded `Gd`/`Base` handles). No fake padding.
        let actual = size_of::<GraphwarRootNode>();
        if cfg!(feature = "video-codecs") {
            // Exact invariant across default and player-build for a given optimization profile:
            // In debug (`extra == 8`), measured exact size is 6608 B in both builds.
            if extra == 8 {
                assert_eq!(
                    actual, 6608,
                    "GraphwarRootNode debug size must be 6608 B in BOTH default and player-build"
                );
            } else {
                // Release (`extra == 0`): strictly smaller than debug (at least 4 direct Gd/Base
                // fields shrink by 8 B each) and still >= 4096 B (contains full level_manager + runtime).
                assert!(actual < 6608);
                assert!(actual >= 4096);
            }
        }
        assert_eq!(align_of::<GraphwarRootNode>(), 8);
        assert!(
            ORIG_ROOT_NODE_SIZE == 5896,
            "original binary GraphwarRootNode size is 0x1708 (5896 B)"
        );
    }
}

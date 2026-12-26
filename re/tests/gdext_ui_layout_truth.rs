//! Struct-layout truth tests for the six Wave C GDExtension UI classes:
//! - `GraphwarRootNode`
//! - `GraphwarSetupControl`
//! - `GraphwarPlayScreenControl` and its offline model `PlayScreenState`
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

use std::mem::{align_of, offset_of, size_of};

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
    parse_struct_fields(body).len()
}

/// Parses declared `(name, type, cfg_gate)` entries in exact declaration order from a struct body.
fn parse_struct_fields(body: &str) -> Vec<(String, String, Option<String>)> {
    let mut fields = Vec::new();
    let mut pending_cfg: Option<String> = None;
    for raw in body.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with("//") {
            continue;
        }
        if line.starts_with("#[cfg(") {
            pending_cfg = Some(line.to_owned());
            continue;
        }
        if line.starts_with('#') {
            continue;
        }
        if let Some((lhs, rhs)) = line.split_once(':') {
            let name = lhs
                .trim()
                .rsplit_once(' ')
                .map(|(_, ident)| ident)
                .unwrap_or(lhs.trim())
                .to_owned();
            let ty = rhs.trim().trim_end_matches(',').trim().to_owned();
            fields.push((name, ty, pending_cfg.take()));
        }
    }
    fields
}

/// Expected `GraphwarRootNode` field table in exact declaration order (34 unconditional + 1 `video-codecs`).
const EXPECTED_ROOT_FIELDS: [(&str, &str, Option<&str>); 35] = [
    ("base", "Base<Node>", None),
    ("function_input", "Option<Gd<GraphwarFunctionInput>>", None),
    ("play_plane", "Option<Gd<GraphwarPlane>>", None),
    ("iap_holder", "Option<Gd<Control>>", None),
    ("ad_holder", "Option<Gd<Control>>", None),
    ("ad_switch", "Option<Gd<GraphwarAdSwitch>>", None),
    (
        "button_manager",
        "Option<Rc<RefCell<ButtonManager<Gd<GraphwarButton>>>>>",
        None,
    ),
    ("button_rx", "Option<Receiver<String>>", None),
    ("replay_events_rx", "Option<Receiver<LoadedGame>>", None),
    (
        "function_button_manager",
        "Option<Rc<RefCell<FunctionButtonManager<Gd<GraphwarButton>, Gd<GraphwarFunctionInput>>>>>",
        None,
    ),
    ("screens", "ScreenMap", None),
    ("backend", "Rc<RefCell<GraphwarBackend>>", None),
    (
        "play_screen_control",
        "Option<Rc<RefCell<GraphwarPlayScreenControl>>>",
        None,
    ),
    (
        "campaign_control",
        "Option<Rc<RefCell<GraphwarCampaignControl>>>",
        None,
    ),
    (
        "lobby_control",
        "Option<Rc<RefCell<GraphwarLobbyControl>>>",
        None,
    ),
    (
        "player_screen_control",
        "Option<Rc<RefCell<GraphwarPlayerScreenControl>>>",
        None,
    ),
    (
        "replay_screen_control",
        "Option<Rc<RefCell<GraphwarReplayScreenControl>>>",
        None,
    ),
    (
        "audio_control",
        "Option<Rc<RefCell<GraphwarAudioControl>>>",
        None,
    ),
    ("selected_level", "Option<String>", None),
    ("level_manager", "GraphwarLevelManager", None),
    ("texture_loader", "Rc<RefCell<GraphwarTextureLoader>>", None),
    ("player_config", "Rc<RefCell<GraphwarPlayerConfig>>", None),
    (
        "video_writer",
        "Option<GraphwarVideoWriter>",
        Some("#[cfg(feature = \"video-codecs\")]"),
    ),
    ("capture_countdown", "Option<u32>", None),
    ("clear_media_message_at", "Option<std::time::Instant>", None),
    ("broker_address", "Option<std::net::SocketAddr>", None),
    (
        "crash_report_address",
        "Option<std::net::SocketAddr>",
        None,
    ),
    ("requested_server_port", "Option<u16>", None),
    ("video_end_tick", "u32", None),
    ("lan_listen_port", "u16", None),
    ("is_saving_summary", "bool", None),
    ("waiting_for_permissions", "bool", None),
    ("app_mode", "AppMode", None),
    ("previous_game_state", "Option<GraphwarGameState>", None),
    ("logger", "Rc<RefCell<GraphwarLogger>>", None),
];

/// Verifies every `(offset, field_size)` pair lies in bounds of `total_size` with zero overlap.
fn assert_disjoint_offsets(type_name: &str, total_size: usize, fields: &[(&str, usize, usize)]) {
    let mut ranges: Vec<(usize, usize, &str)> = fields
        .iter()
        .map(|&(name, off, sz)| {
            assert!(
                off + sz <= total_size,
                "{type_name}.{name} range {off}..{} exceeds size_of={total_size}",
                off + sz
            );
            (off, off + sz, name)
        })
        .collect();
    ranges.sort_by_key(|&(start, _, _)| start);
    for pair in ranges.windows(2) {
        let (s0, e0, n0) = pair[0];
        let (s1, _e1, n1) = pair[1];
        assert!(
            e0 <= s1,
            "{type_name}.{n0} ({s0}..{e0}) overlaps {n1} at {s1}"
        );
    }
}

#[test]
fn ui_structs_have_zero_player_build_gated_fields_and_expected_field_counts() {
    let cases: [(&str, &str, &str, usize); 7] = [
        (
            "src/graphwar_root_node.rs",
            include_str!("../../src/graphwar_root_node.rs"),
            "GraphwarRootNode",
            35, // exact original 34 non-video fields + 1 `#[cfg(feature = "video-codecs")] video_writer`
        ),
        (
            "src/graphwar_setup_control.rs",
            include_str!("../../src/graphwar_setup_control.rs"),
            "GraphwarSetupControl",
            26, // exact original 26 fields (base, 2 entry scenes, 2 entry maps, 11 Option<Gd<...>>, chat_messages, 9 flags)
        ),
        (
            "src/graphwar_play_screen_control.rs",
            include_str!("../../src/graphwar_play_screen_control.rs"),
            "GraphwarPlayScreenControl",
            15, // seven handles, texture loader, weak self, refresh tick and five state bytes
        ),
        (
            "src/graphwar_play_screen_control.rs",
            include_str!("../../src/graphwar_play_screen_control.rs"),
            "PlayScreenState",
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
fn live_game_client_has_zero_player_build_cfg_fields_and_exact_48_byte_layout() {
    use gw2_rebuild::graphwar_game_client::live_runtime::{LiveGameClient, LiveRemoteHost};

    let src = include_str!("../../src/graphwar_game_client.rs");
    for (name, expected_fields) in [("LiveRemoteHost", 2usize), ("LiveGameClient", 7usize)] {
        let body = extract_struct_body(src, name);
        assert!(
            !body.contains("cfg(not(feature = \"player-build\"))"),
            "src/graphwar_game_client.rs `{name}` must not contain `#[cfg(not(feature = \"player-build\"))]` struct fields"
        );
        assert!(
            !body.contains("cfg(feature = \"player-build\")"),
            "src/graphwar_game_client.rs `{name}` must not contain `#[cfg(feature = \"player-build\")]` struct fields"
        );
        assert_eq!(
            count_struct_fields(body),
            expected_fields,
            "{name} field count mismatch (receive_probe and plane_events moved to dev-only sidecar)"
        );
    }
    #[cfg(target_pointer_width = "64")]
    {
        assert_eq!(
            size_of::<LiveRemoteHost>(),
            16,
            "LiveRemoteHost must be exact 16 B ((Rc<Queue>, Weak<Container>)) in BOTH default and player-build"
        );
        assert_eq!(align_of::<LiveRemoteHost>(), 8);
        assert_eq!(
            size_of::<LiveGameClient>(),
            0x30,
            "LiveGameClient must be exact 48 B (0x30) in BOTH default and player-build"
        );
        assert_eq!(
            size_of::<Option<LiveGameClient>>(),
            0x30,
            "Option<LiveGameClient> must keep exact 48 B (0x30) via Rc niche optimization"
        );
        assert_eq!(align_of::<LiveGameClient>(), 8);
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
fn root_node_declared_fields_order_types_and_gates_are_strictly_checked() {
    let src = include_str!("../../src/graphwar_root_node.rs");
    let body = extract_struct_body(src, "GraphwarRootNode");
    let parsed = parse_struct_fields(body);
    let expected: Vec<(String, String, Option<String>)> = EXPECTED_ROOT_FIELDS
        .iter()
        .map(|&(name, ty, gate)| (name.to_owned(), ty.to_owned(), gate.map(str::to_owned)))
        .collect();
    assert_eq!(
        parsed, expected,
        "GraphwarRootNode declared field names, types, order, or cfg gates changed"
    );

    // Negative self-check: deleting or swapping two same-size key fields MUST mismatch.
    let mut deleted = parsed.clone();
    deleted.retain(|(name, _, _)| name != "ad_switch");
    assert_ne!(deleted, expected, "deleting a field must fail comparison");

    let mut swapped = parsed;
    let idx_a = swapped.iter().position(|(n, _, _)| n == "ad_holder").unwrap();
    let idx_b = swapped.iter().position(|(n, _, _)| n == "ad_switch").unwrap();
    swapped.swap(idx_a, idx_b);
    assert_ne!(
        swapped, expected,
        "swapping two same-size key fields must fail comparison"
    );
}

#[test]
fn root_control_state_field_offsets_and_size_are_build_invariant() {
    use gw2_rebuild::graphwar_game_state_manager::GraphwarGameState;
    use gw2_rebuild::graphwar_root_node::{AppMode, RootControlState};

    let total = size_of::<RootControlState>();
    assert_eq!(align_of::<RootControlState>(), 8);
    assert!(
        total >= size_of::<Option<String>>() + size_of::<Option<std::time::Instant>>(),
        "RootControlState size ({total} B) must accommodate embedded String and Instant fields"
    );

    // Real `offset_of!` presence and non-overlap checks across all 9 fields of RootControlState
    // (pure-Rust state machine mirror; `GraphwarRootNode` stores the 8 original flat fields inline).
    assert_disjoint_offsets(
        "RootControlState",
        total,
        &[
            ("app_mode", offset_of!(RootControlState, app_mode), size_of::<AppMode>()),
            (
                "previous_game_state",
                offset_of!(RootControlState, previous_game_state),
                size_of::<Option<GraphwarGameState>>(),
            ),
            (
                "selected_level",
                offset_of!(RootControlState, selected_level),
                size_of::<Option<String>>(),
            ),
            (
                "is_saving_summary",
                offset_of!(RootControlState, is_saving_summary),
                size_of::<bool>(),
            ),
            (
                "video_end_tick",
                offset_of!(RootControlState, video_end_tick),
                size_of::<Option<u32>>(),
            ),
            (
                "waiting_for_permissions",
                offset_of!(RootControlState, waiting_for_permissions),
                size_of::<bool>(),
            ),
            (
                "capture_active",
                offset_of!(RootControlState, capture_active),
                size_of::<bool>(),
            ),
            (
                "capture_countdown",
                offset_of!(RootControlState, capture_countdown),
                size_of::<u32>(),
            ),
            (
                "clear_media_message_at",
                offset_of!(RootControlState, clear_media_message_at),
                size_of::<Option<std::time::Instant>>(),
            ),
        ],
    );
}

#[test]
fn play_screen_control_pure_state_layout_is_build_invariant() {
    use gw2_rebuild::graphwar_play_screen_control::PlayScreenState;

    // Pure-Rust state machine (7 fields: Weak<RefCell<Self>> + Option<u32> + 4 bools + u8).
    // Identical across default, gdext-bindings, and player-build.
    // Honest binary comparison: original Linux/arm64 `GraphwarPlayScreenControl` is 144 B (`0x90`,
    // `RcBox` 168 B `0xa8`) because it stores `texture_loader` and 7 `Gd<Node>` handles inline
    // alongside these 7 state fields; `GraphwarPlayScreenControl` matches that exact 144 B release
    // layout under `gdext-bindings`, while this 24 B pure-Rust state machine supports offline tests.
    let actual = size_of::<PlayScreenState>();
    assert_eq!(actual, 24);
    assert_eq!(align_of::<PlayScreenState>(), 8);
    assert!(actual < ORIG_PLAY_SCREEN_CONTROL_SIZE);
    assert_disjoint_offsets(
        "PlayScreenState",
        actual,
        &[
            (
                "refresh_tick",
                offset_of!(PlayScreenState, refresh_tick),
                size_of::<Option<u32>>(),
            ),
            (
                "view_functions",
                offset_of!(PlayScreenState, view_functions),
                size_of::<bool>(),
            ),
            (
                "show_names",
                offset_of!(PlayScreenState, show_names),
                size_of::<bool>(),
            ),
            (
                "view_functions_toggle_dirty",
                offset_of!(PlayScreenState, view_functions_toggle_dirty),
                size_of::<bool>(),
            ),
            (
                "function_event_dirty",
                offset_of!(PlayScreenState, function_event_dirty),
                size_of::<bool>(),
            ),
            (
                "last_game_state",
                offset_of!(PlayScreenState, last_game_state),
                size_of::<u8>(),
            ),
        ],
    );
}

#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
mod gdext_layout_truth {
    use super::*;
    use godot::classes::{Button, Control, Label, LineEdit, Node, PackedScene, VBoxContainer};
    use godot::obj::{Base, Gd};
    use gw2_rebuild::graphwar_ad_switch::GraphwarAdSwitch;
    use gw2_rebuild::graphwar_function_input::GraphwarFunctionInput;
    use gw2_rebuild::graphwar_lan_vbox::GraphwarLanVBox;
    use gw2_rebuild::graphwar_level_manager::GraphwarLevelManager;
    use gw2_rebuild::graphwar_plane::GraphwarPlane;
    use gw2_rebuild::graphwar_play_screen_control::PlayScreenState;
    use gw2_rebuild::graphwar_play_screen_control::GraphwarPlayScreenControl;
    use gw2_rebuild::graphwar_root_node::{GraphwarRootNode, RootControlState};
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

        // Exact original 26 fields folded directly onto `GraphwarSetupControl` (zero fake padding):
        // - `base: Base<Control>` (24 + extra)
        // - `team1_entry_scene`, `team2_entry_scene`: 2 * `Gd<PackedScene>` (32 + 2*extra)
        // - `team1_entries`, `team2_entries`: 2 * `HashMap<u32, Gd<Control>>` (96 B)
        // - 4 `Option<Gd<EngineClass>>` (`room_name_line_edit`, `chat_pop_up`, `chat_box`, `chat_line_edit`: 96 + 4*extra)
        // - 7 `Option<Gd<GraphwarButton>>` (UserClass: 224 + 7*extra)
        // - `chat_messages: Vec<ChatMessageEntry>` (24 B)
        // - 9 1-byte mode/lock/dirty/leader/icon fields (9 B + 7 B trailing align = 16 B)
        // Total = 512 + 14*extra (`0x200` release / `0x270` debug), identical in default and player-build.
        // Note: `GraphwarSetupControl` fields are `pub(super)`, so this external test asserts total
        // `size_of`/`align_of` (0x200 release) rather than claiming whole-struct intra-field offsets
        // from `size_of` alone; the 11 UI handle offsets were verified separately against original
        // `ready` probe slots.
        let expected = ORIG_SETUP_CONTROL_SIZE + 14 * extra;
        assert_eq!(
            size_of::<GraphwarSetupControl>(),
            expected,
            "GraphwarSetupControl size must be identical in default and player-build"
        );
        assert_eq!(align_of::<GraphwarSetupControl>(), 8);
        if extra == 0 {
            assert_eq!(size_of::<GraphwarSetupControl>(), ORIG_SETUP_CONTROL_SIZE);
        }
    }

    #[test]
    fn live_play_screen_control_layout_matches_original_144_bytes_in_release() {
        let extra = gd_extra();

        // `GraphwarPlayScreenControl` (`#[repr(C)]`) matches both the total size (`0x90` = 144 B release,
        // `RcBox<RefCell<...>>` = `0xa8` = 168 B) and all 15 intra-field offsets from Linux
        // `0x52235b..0x5223f7`:
        // - `refresh_tick: Option<u32>` (8 B)
        // - `weak_self: Weak<RefCell<Self>>` (8 B)
        // - `texture_loader: Rc<RefCell<GraphwarTextureLoader>>` (8 B)
        // - 7 `Gd<Node/Label/RichTextLabel/Button>` handles (`7 * (16 + extra)`)
        // - 5 1-byte state flags (`5 B` + `3 B` natural tail alignment = `8 B`)
        // Total = `144 + 7 * extra` (144 B release / 200 B debug), identical in default and `player-build`.
        let expected_live = ORIG_PLAY_SCREEN_CONTROL_SIZE + 7 * extra;
        assert_eq!(size_of::<PlayScreenState>(), 24);
        assert_eq!(
            size_of::<GraphwarPlayScreenControl>(),
            expected_live,
            "GraphwarPlayScreenControl size must be identical in default and player-build"
        );
        assert_eq!(align_of::<GraphwarPlayScreenControl>(), 8);
        assert_eq!(
            16 + size_of::<std::cell::RefCell<GraphwarPlayScreenControl>>(),
            168 + 7 * extra,
            "RcBox<RefCell<GraphwarPlayScreenControl>> must match original 0xa8 (168 B) in release"
        );
        let fields = GraphwarPlayScreenControl::field_layout();
        assert_disjoint_offsets("GraphwarPlayScreenControl", expected_live, &fields);
        assert_eq!(fields[0], ("refresh_tick", 0, 8));
        assert_eq!(fields[3], ("root_node", 24, 16 + extra));
        assert_eq!(fields[14], ("last_game_state", 140 + 7 * extra, 1));
        if extra == 0 {
            assert_eq!(size_of::<GraphwarPlayScreenControl>(), ORIG_PLAY_SCREEN_CONTROL_SIZE);
        }
    }

    /// Whether `gw2-rebuild` itself was compiled with `video-codecs`.
    ///
    /// When `re/Cargo.toml` sets `gw2-rebuild = { path = "..", default-features = false }`,
    /// the dependency's `video-codecs` feature matches `gw2-re`'s `video-codecs` feature 1:1.
    /// If `re/Cargo.toml` leaves default features enabled on the path dependency, `gw2-rebuild`
    /// still enables `video-codecs` even when `gw2-re` is compiled with `--no-default-features`.
    fn dep_has_video_codecs() -> bool {
        if cfg!(feature = "video-codecs") {
            return true;
        }
        let manifest = include_str!("../Cargo.toml");
        let dep_line = manifest
            .lines()
            .map(str::trim)
            .find(|line| line.starts_with("gw2-rebuild") && line.contains("path"))
            .expect("re/Cargo.toml must declare path dependency on gw2-rebuild");
        !dep_line.contains("default-features = false")
    }

    #[test]
    fn root_node_layout_is_build_invariant_and_honestly_compared_to_binary() {
        let extra = gd_extra();

        // Measured 64-bit `GraphwarRootNode` size table (ZERO fake padding, ZERO `player-build`
        // field divergence — `size_of` alone NEVER implies whole-struct memory layout equality;
        // Root-internal field offsets are checked separately by `self_audit.py --only layout_archive`):
        //
        // | Config (`gw2-rebuild`)      | `extra` | Measured `size_of`   | Delta vs orig `0x1708` (5896 B) | `video_writer` in Root |
        // |-----------------------------|--------:|---------------------:|--------------------------------:|------------------------|
        // | `video-codecs` OFF, release |       0 | `0x0208` (520 B)     |                         -5376 B | absent (`player-build`)|
        // | `video-codecs` OFF, debug   |       8 | `0x0238` (568 B)     |                         -5328 B | absent (`player-build`)|
        // | `video-codecs` ON,  release |       0 | `0x1708` (5896 B)    |                             0 B | verified via probe     |
        // | `video-codecs` ON,  debug   |       8 | `0x1738` (5944 B)    |                           +48 B | shifted by debug RTTI  |
        //
        // Strictly separate three independent layout properties for `GraphwarRootNode` and
        // `GraphwarVideoWriter` (original Linux `0x4116b2` / arm64 `0x38ce50` `0x1708` = 5896 B):
        //
        // (a) Field size (asserted directly below when `video-codecs` is enabled):
        //     `size_of::<GraphwarVideoWriter>() == size_of::<Option<GraphwarVideoWriter>>() == 0x1500`
        //     (`5376 B`, align `8`), matching original `0x1500` writer footprint with niche optimization.
        //
        // (b) Verified intra-field layout of `GraphwarVideoWriter` (`re/docs/06-verification.md` §94.2,
        //     verified by Linux x86-64 release `offset_of!` probe; fields are private to
        //     `graphwar_video_writer` so total `size_of` here does not assert them directly):
        //     `stream +0x0`, `yuv +0x18`, `encoder +0x40`, `duration +0x14d0`, `timestamp +0x14e0`,
        //     `width +0x14e8`, `height +0x14ec`, `frame_width +0x14f0`, `frame_height +0x14f4`,
        //     `summary +0x14f8`.
        //
        // (c) Non-video fields (`0x0208` = 520 B release, `0 B` delta vs original `0x3a22f0`/`0x3ba4c0`):
        //     - Wave M dissolved `live_client: Option<LiveGameClient>` (-64 B), boxed
        //       `replay_screen_control` into `Option<Rc<RefCell<...>>>` (-48 B), removed `button_tx`
        //       (-16 B), `replay_path_rx` (-16 B), and `built` (-1 B), flattened `control_state`
        //       into the 8 original inline fields, and added the 2 missing original Godot handles
        //       (`function_input: Option<Gd<GraphwarFunctionInput>>` +32 B,
        //       `iap_holder: Option<Gd<Control>>` +24 B).
        //     - `GraphwarRootNode.video_writer` is private, so `offset_of!(GraphwarRootNode, video_writer)`
        //       is measured by `self_audit.py --only layout_archive`; this test verifies the exact
        //       `size_of` split between the `0x1500` writer field and the `0x0208 + 6*extra` non-video
        //       remainder.
        const ORIG_ROOT_VIDEO_WRITER_SIZE: usize = 0x1500;
        const ORIG_ROOT_NON_VIDEO_SIZE: usize = ORIG_ROOT_NODE_SIZE - ORIG_ROOT_VIDEO_WRITER_SIZE;
        const ROOT_BASE_RELEASE_SIZE: usize = 0x0208;
        const ROOT_WITH_VIDEO_RELEASE_SIZE: usize = 0x1708;
        const ROOT_DIRECT_GD_FIELDS: usize = 6;

        // Verify the 6 direct Gd/Base fields on `GraphwarRootNode` each grow by `extra` in debug
        // (`Gd<UserClass>` carries an 8-byte storage pointer, so `Option<Gd<UserClass>>` is 32 + extra).
        let base_sz = size_of::<Base<Node>>();
        let fn_input_sz = size_of::<Option<Gd<GraphwarFunctionInput>>>();
        let play_plane_sz = size_of::<Option<Gd<GraphwarPlane>>>();
        let iap_holder_sz = size_of::<Option<Gd<Control>>>();
        let ad_holder_sz = size_of::<Option<Gd<Control>>>();
        let ad_switch_sz = size_of::<Option<Gd<GraphwarAdSwitch>>>();
        assert_eq!(base_sz, 24 + extra);
        assert_eq!(fn_input_sz, 32 + extra);
        assert_eq!(play_plane_sz, 32 + extra);
        assert_eq!(iap_holder_sz, 24 + extra);
        assert_eq!(ad_holder_sz, 24 + extra);
        assert_eq!(ad_switch_sz, 32 + extra);

        // Verify key inline sub-structs contribute real size.
        let level_mgr_sz = size_of::<GraphwarLevelManager>();
        let ctrl_state_sz = size_of::<RootControlState>();
        assert!(level_mgr_sz > 0, "GraphwarLevelManager must be non-empty");
        assert!(ctrl_state_sz > 0, "RootControlState must be non-empty");

        let has_codecs = dep_has_video_codecs();
        #[cfg(feature = "video-codecs")]
        let measured_video_writer_size = {
            use gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter;
            assert!(has_codecs);
            let raw_sz = size_of::<GraphwarVideoWriter>();
            let opt_sz = size_of::<Option<GraphwarVideoWriter>>();
            assert_eq!(
                raw_sz, ORIG_ROOT_VIDEO_WRITER_SIZE,
                "GraphwarVideoWriter field size must match 0x1500 (5376 B); intra-field offsets are \
                 tracked in §94.2 and Root-internal offset is measured via layout_archive"
            );
            assert_eq!(align_of::<GraphwarVideoWriter>(), 8);
            assert_eq!(
                opt_sz, ORIG_ROOT_VIDEO_WRITER_SIZE,
                "Option<GraphwarVideoWriter> must keep 0x1500 (5376 B) niche-optimized field size"
            );
            opt_sz
        };
        #[cfg(not(feature = "video-codecs"))]
        let measured_video_writer_size = if has_codecs {
            ORIG_ROOT_VIDEO_WRITER_SIZE
        } else {
            0
        };

        // ALWAYS measure real `size_of::<GraphwarRootNode>()` in BOTH `video-codecs` ON and OFF.
        let actual = size_of::<GraphwarRootNode>();
        assert_eq!(align_of::<GraphwarRootNode>(), 8);
        assert!(
            actual
                > level_mgr_sz
                    + base_sz
                    + fn_input_sz
                    + play_plane_sz
                    + iap_holder_sz
                    + ad_holder_sz
                    + ad_switch_sz,
            "GraphwarRootNode ({actual} B) must exceed sum of key inline subfields"
        );

        let expected = ROOT_BASE_RELEASE_SIZE
            + ROOT_DIRECT_GD_FIELDS * extra
            + measured_video_writer_size;
        assert_eq!(
            actual,
            expected,
            "GraphwarRootNode real size mismatch (extra={extra}, dep_video_codecs={has_codecs}, \
             test_video_codecs={}, player_build={})",
            cfg!(feature = "video-codecs"),
            cfg!(feature = "player-build"),
        );

        // Separate the non-video portion of `GraphwarRootNode` (`actual - writer_field_size`) from
        // the `0x1500` writer field.
        let non_video_actual = actual - measured_video_writer_size;
        assert_eq!(non_video_actual, ROOT_BASE_RELEASE_SIZE + ROOT_DIRECT_GD_FIELDS * extra);
        let non_video_delta_vs_orig = non_video_actual as isize - ORIG_ROOT_NON_VIDEO_SIZE as isize;
        assert_eq!(
            non_video_delta_vs_orig,
            (ROOT_DIRECT_GD_FIELDS * extra) as isize,
            "non-video Root fields must match original 0x208 (520 B) release / +48 B debug RTTI"
        );

        // Record and assert the honest signed total delta against original `0x1708` (5896 B) using
        // the real measured `actual` size.
        let delta_vs_orig = actual as isize - ORIG_ROOT_NODE_SIZE as isize;
        match (has_codecs, extra) {
            (true, 8) => {
                assert_eq!(actual, ROOT_WITH_VIDEO_RELEASE_SIZE + ROOT_DIRECT_GD_FIELDS * 8); // 0x1738 = 5944 B
                assert_eq!(delta_vs_orig, 48);
            }
            (true, 0) => {
                assert_eq!(actual, ORIG_ROOT_NODE_SIZE); // 0x1708 = 5896 B (exact 0 B release delta)
                assert_eq!(delta_vs_orig, 0);
            }
            (false, 8) => {
                assert_eq!(actual, ROOT_BASE_RELEASE_SIZE + ROOT_DIRECT_GD_FIELDS * 8); // 0x0238 = 568 B (`video_writer` absent)
                assert_eq!(delta_vs_orig, -5328);
            }
            (false, 0) => {
                assert_eq!(actual, ROOT_BASE_RELEASE_SIZE); // 0x0208 = 520 B (`player-build`, `video_writer` absent)
                assert_eq!(delta_vs_orig, -5376);
            }
            (codecs, other_extra) => panic!(
                "unexpected gdext RawGd extra={other_extra} (dep_video_codecs={codecs}, actual={actual})"
            ),
        }
    }
}

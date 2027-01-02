//! Struct-layout truth tests for all 9 remaining non-GDExtension controllers owned by
//! `GraphwarRootNode` (excluding `PlayScreenState` / `GraphwarPlayScreenControl`,
//! which is pinned in `gdext_ui_layout_truth.rs`):
//! 1. `GraphwarCampaignControl`
//! 2. `GraphwarLobbyControl`
//! 3. `GraphwarPlayerScreenControl`
//! 4. `GraphwarReplayScreenControl`
//! 5. `GraphwarAudioControl`
//! 6. `GraphwarTextureLoader`
//! 7. `ButtonManager`
//! 8. `FunctionButtonManager`
//! 9. `GraphwarLogger`
//!
//! Original Linux x86-64 (`.reference/game/libgraphwarrust.so`) and Android arm64 2.0.60
//! (`.reference/steam/android-2.0.60/libgraphwarrust.so`) `RcInner<RefCell<T>>` sizes
//! (`size_of::<T>() = alloc_size - 0x18`, where `0x18 = 16 B Rc strong/weak + 8 B RefCell borrow`):
//!
//! | # | Controller | Linux x86-64 vaddr | Android arm64 vaddr | Orig `RcBox` | Orig `T` |
//! |---|---|---|---|---:|---:|
//! | 1 | `GraphwarCampaignControl` | `0x3a3e51` (`Root::ready`) | `0x39b300` (`Root::ready`) | `0x28` (40 B) | `0x10` (16 B) |
//! | 2 | `GraphwarLobbyControl` | `0x3ef990->0x523c37` | `0x416f9c` (`Weak` drop) | `0x78` (120 B) | `0x60` (96 B) |
//! | 3 | `GraphwarPlayerScreenControl` | `0x4f8799` (`::new`) | `0x39b450` / `0x457ed8` | `0x38` (56 B) | `0x20` (32 B) |
//! | 4 | `GraphwarReplayScreenControl` | `0x4c6b40->0x523427` | `0x419fe0` / `0x417168` | `0xb8` (184 B) | `0xa0` (160 B) |
//! | 5 | `GraphwarAudioControl` | `0x4bf550->0x5238da` | `0x416f4c` / `0x417400` | `0xf0` (240 B) | `0xd8` (216 B) |
//! | 6 | `GraphwarTextureLoader` | `0x3a29ce` (`Root::init`) | `0x39a354` / `0x417514` | `0x2b8` (696 B) | `0x2a0` (672 B) |
//! | 7 | `ButtonManager` | `0x3a374b` (`Root::ready`) | `0x39ad64` / `0x4171e0` | `0x40` (64 B) | `0x28` (40 B) |
//! | 8 | `FunctionButtonManager` | `0x3f02d4` (`::new`) | `0x4246a4` (`::new`) | `0x58` (88 B) | `0x40` (64 B) |
//! | 9 | `GraphwarLogger` | `0x3a281a` (`Root::init`) | `0x39a1f8` / `0x4172bc` | `0xb8` (184 B) | `0xa0` (160 B) |

use std::cell::RefCell;
use std::mem::{align_of, size_of};
use std::path::Path;

const RC_REFCELL_HEADER: usize = 0x18;

#[cfg(feature = "gdext-bindings")]
const ORIG_CAMPAIGN_SIZE: usize = 0x10;
#[cfg(feature = "gdext-bindings")]
const ORIG_LOBBY_SIZE: usize = 0x60;
#[cfg(feature = "gdext-bindings")]
const ORIG_PLAYER_SCREEN_SIZE: usize = 0x20;
#[cfg(feature = "gdext-bindings")]
const ORIG_REPLAY_SCREEN_SIZE: usize = 0xa0;
#[cfg(feature = "gdext-bindings")]
const ORIG_AUDIO_SIZE: usize = 0xd8;
#[cfg(feature = "gdext-bindings")]
const ORIG_TEXTURE_LOADER_SIZE: usize = 0x2a0;
const ORIG_BUTTON_MANAGER_SIZE: usize = 0x28;
const ORIG_FUNCTION_BUTTON_MANAGER_SIZE: usize = 0x40;
const ORIG_LOGGER_SIZE: usize = 0xa0;

fn extract_struct_body<'a>(src: &'a str, struct_name: &str) -> &'a str {
    let patterns = [
        format!("pub struct {struct_name} {{"),
        format!("pub struct {struct_name}<"),
    ];
    let start = patterns
        .iter()
        .find_map(|needle| src.find(needle))
        .unwrap_or_else(|| panic!("missing struct `{struct_name}` in source"));
    let open = src[start..]
        .find('{')
        .unwrap_or_else(|| panic!("missing opening brace for `{struct_name}`"))
        + start;
    let after_open = open + 1;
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
fn all_nine_controllers_have_zero_player_build_gated_struct_fields() {
    let cases: [(&str, &str, &str); 9] = [
        (
            "src/graphwar_campaign_control.rs",
            include_str!("../../src/graphwar_campaign_control.rs"),
            "GraphwarCampaignControl",
        ),
        (
            "src/graphwar_lobby_control.rs",
            include_str!("../../src/graphwar_lobby_control.rs"),
            "GraphwarLobbyControl",
        ),
        (
            "src/graphwar_player_screen_control.rs",
            include_str!("../../src/graphwar_player_screen_control.rs"),
            "GraphwarPlayerScreenControl",
        ),
        (
            "src/graphwar_replay_control.rs",
            include_str!("../../src/graphwar_replay_control.rs"),
            "GraphwarReplayScreenControl",
        ),
        (
            "src/graphwar_audio_control.rs",
            include_str!("../../src/graphwar_audio_control.rs"),
            "GraphwarAudioControl",
        ),
        (
            "src/graphwar_texture_loader.rs",
            include_str!("../../src/graphwar_texture_loader.rs"),
            "GraphwarTextureLoader",
        ),
        (
            "src/button_manager.rs",
            include_str!("../../src/button_manager.rs"),
            "ButtonManager",
        ),
        (
            "src/function_button_manager.rs",
            include_str!("../../src/function_button_manager.rs"),
            "FunctionButtonManager",
        ),
        (
            "src/graphwar_logger.rs",
            include_str!("../../src/graphwar_logger.rs"),
            "GraphwarLogger",
        ),
    ];

    for (path, src, name) in cases {
        let body = extract_struct_body(src, name);
        if name == "GraphwarReplayScreenControl" {
            // Gd<Node> and Gd<Control> have equal stride in the release layout.
            for field in [
                "entries:HashMap<String,Gd<Control>>",
                "root_node:Gd<Node>",
                "replays_container:Gd<VBoxContainer>",
            ] {
                assert!(body.split_whitespace().collect::<String>().contains(field), "{field}");
            }
        }
        assert!(
            !body.contains("cfg(not(feature = \"player-build\"))"),
            "{path} `{name}` contains a `#[cfg(not(feature = \"player-build\"))]` struct field"
        );
        assert!(
            !body.contains("cfg(feature = \"player-build\")"),
            "{path} `{name}` contains a `#[cfg(feature = \"player-build\")]` struct field"
        );
    }

    // Verify dissolved screen scaffolds no longer exist in `re/scaffold/`.
    let manifest_dir = Path::new(env!("CARGO_MANIFEST_DIR"));
    assert!(
        !manifest_dir.join("scaffold/player_screen_host.rs").exists(),
        "re/scaffold/player_screen_host.rs must remain dissolved into src/graphwar_player_screen_control.rs"
    );
    assert!(
        !manifest_dir.join("scaffold/replay_screen.rs").exists(),
        "re/scaffold/replay_screen.rs must remain dissolved into src/graphwar_replay_control.rs"
    );
}

#[test]
#[cfg(target_pointer_width = "64")]
fn logger_and_button_controllers_match_binary_layout() {
    use gw2_rebuild::button_manager::ButtonManager;
    use gw2_rebuild::function_button_manager::FunctionButtonManager;
    use gw2_rebuild::graphwar_logger::GraphwarLogger;

    // 9. GraphwarLogger: exact 160 B (0xa0) on Linux x86-64 / arm64 (`RcBox = 0xb8 = 184 B`).
    let logger_sz = size_of::<GraphwarLogger>();
    assert_eq!(align_of::<GraphwarLogger>(), 8);
    let logger_fields = GraphwarLogger::field_layout();
    assert_disjoint_offsets("GraphwarLogger", logger_sz, &logger_fields);
    assert_eq!(logger_fields[0], ("lines", 0x00, 24));
    assert_eq!(logger_fields[1].0, "server");
    assert_eq!(logger_fields[1].1, 0x18);
    assert_eq!(
        logger_sz, ORIG_LOGGER_SIZE,
        "GraphwarLogger size ({logger_sz} B) != original {ORIG_LOGGER_SIZE} B (tiny_http::Server={} B)",
        logger_fields[1].2
    );
    assert_eq!(
        16 + size_of::<RefCell<GraphwarLogger>>(),
        ORIG_LOGGER_SIZE + RC_REFCELL_HEADER
    );

    assert_eq!(size_of::<ButtonManager>(), ORIG_BUTTON_MANAGER_SIZE);
    assert_eq!(align_of::<ButtonManager>(), 8);
    assert_eq!(
        ButtonManager::field_layout(),
        [("buttons", 0x00, 24), ("send", 0x18, 16)]
    );

    // The input handle is inline. Account for the offline handle here and
    // independently require the original release size in the Godot test.
    #[cfg(feature = "gdext-bindings")]
    let input = size_of::<godot::prelude::Gd<gw2_rebuild::graphwar_function_input::GraphwarFunctionInput>>();
    #[cfg(not(feature = "gdext-bindings"))]
    let input = {
        use gw2_rebuild::_scaffold::button_scene::{Gd, GraphwarFunctionInput};
        size_of::<Gd<GraphwarFunctionInput>>()
    };
    assert_eq!(
        size_of::<FunctionButtonManager>() - input,
        ORIG_FUNCTION_BUTTON_MANAGER_SIZE - 24
    );
    assert_eq!(
        FunctionButtonManager::field_layout(),
        [("buttons", 0x00, 24), ("backend", 0x18, 16), ("input", 0x28, input)]
    );
}

#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
mod gdext_controllers_layout_truth {
    use super::*;
    use godot::classes::Node;
    use godot::obj::Gd;
    use gw2_rebuild::button_manager::ButtonManager;
    use gw2_rebuild::function_button_manager::FunctionButtonManager;
    use gw2_rebuild::graphwar_audio_control::GraphwarAudioControl;
    use gw2_rebuild::graphwar_campaign_control::GraphwarCampaignControl;
    use gw2_rebuild::graphwar_lobby_control::GraphwarLobbyControl;
    use gw2_rebuild::graphwar_logger::GraphwarLogger;
    use gw2_rebuild::graphwar_player_screen_control::GraphwarPlayerScreenControl;
    use gw2_rebuild::graphwar_replay_control::GraphwarReplayScreenControl;
    use gw2_rebuild::graphwar_texture_loader::GraphwarTextureLoader;

    fn gd_extra() -> usize {
        let extra = size_of::<Gd<Node>>() - 16;
        if !cfg!(debug_assertions) {
            assert_eq!(extra, 0);
        }
        extra
    }

    #[test]
    fn all_nine_live_controllers_match_original_size_rcbox_and_offsets() {
        let extra = gd_extra();

        // 1. GraphwarCampaignControl: 16 B release (`RcBox` 40 B = 0x28), 1 direct Gd<Node>.
        let expected_campaign = ORIG_CAMPAIGN_SIZE + extra;
        assert_eq!(size_of::<GraphwarCampaignControl>(), expected_campaign);
        assert_eq!(align_of::<GraphwarCampaignControl>(), 8);
        assert_eq!(
            16 + size_of::<RefCell<GraphwarCampaignControl>>(),
            expected_campaign + RC_REFCELL_HEADER
        );
        let campaign_fields = GraphwarCampaignControl::field_layout();
        assert_disjoint_offsets("GraphwarCampaignControl", expected_campaign, &campaign_fields);
        assert_eq!(campaign_fields, [("root_node", 0x00, 16 + extra)]);

        // 2. GraphwarLobbyControl: 96 B release (`RcBox` 120 B = 0x78), 4 direct Gd handles.
        let expected_lobby = ORIG_LOBBY_SIZE + 4 * extra;
        assert_eq!(size_of::<GraphwarLobbyControl>(), expected_lobby);
        assert_eq!(align_of::<GraphwarLobbyControl>(), 8);
        assert_eq!(
            16 + size_of::<RefCell<GraphwarLobbyControl>>(),
            expected_lobby + RC_REFCELL_HEADER
        );
        let lobby_fields = GraphwarLobbyControl::field_layout();
        assert_disjoint_offsets("GraphwarLobbyControl", expected_lobby, &lobby_fields);
        assert_eq!(
            lobby_fields,
            [
                ("self_weak", 0x00, 8),
                ("scope", 0x08, 16 + extra),
                ("show_local_btn", 0x18 + extra, 24 + extra),
                ("show_global_btn", 0x30 + 2 * extra, 24 + extra),
                ("lan_vbox", 0x48 + 3 * extra, 24 + extra),
            ]
        );

        // 3. GraphwarPlayerScreenControl: 32 B release (`RcBox` 56 B = 0x38), 1 nullable RawGd<Node>.
        let expected_psc = ORIG_PLAYER_SCREEN_SIZE + extra;
        assert_eq!(size_of::<GraphwarPlayerScreenControl>(), expected_psc);
        assert_eq!(align_of::<GraphwarPlayerScreenControl>(), 8);
        assert_eq!(
            16 + size_of::<RefCell<GraphwarPlayerScreenControl>>(),
            expected_psc + RC_REFCELL_HEADER
        );
        let psc_fields = GraphwarPlayerScreenControl::field_layout();
        assert_disjoint_offsets("GraphwarPlayerScreenControl", expected_psc, &psc_fields);
        assert_eq!(
            psc_fields,
            [
                ("config", 0x00, 8),
                ("weak_self", 0x08, 8),
                ("node", 0x10, 16 + extra),
            ]
        );

        // 4. GraphwarReplayScreenControl: 160 B release (`RcBox` 184 B = 0xb8), 2 direct Gd handles.
        let expected_replay = ORIG_REPLAY_SCREEN_SIZE + 2 * extra;
        assert_eq!(size_of::<GraphwarReplayScreenControl>(), expected_replay);
        assert_eq!(align_of::<GraphwarReplayScreenControl>(), 8);
        assert_eq!(
            16 + size_of::<RefCell<GraphwarReplayScreenControl>>(),
            expected_replay + RC_REFCELL_HEADER
        );
        let replay_fields = GraphwarReplayScreenControl::field_layout();
        assert_disjoint_offsets("GraphwarReplayScreenControl", expected_replay, &replay_fields);
        assert_eq!(
            replay_fields,
            [
                ("replay_tx", 0, 16),
                ("replay_reader", 16, 24),
                ("pending_replays", 40, 32),
                ("self_weak", 72, 8),
                ("entries", 80, 48),
                ("root_node", 128, 16 + extra),
                ("replays_container", 144 + extra, 16 + extra),
            ]
        );

        // 5. GraphwarAudioControl: 216 B release (`RcBox` 240 B = 0xf0), 7 direct Gd/RawGd handles.
        let expected_audio = ORIG_AUDIO_SIZE + 7 * extra;
        assert_eq!(size_of::<GraphwarAudioControl>(), expected_audio);
        assert_eq!(align_of::<GraphwarAudioControl>(), 8);
        assert_eq!(
            16 + size_of::<RefCell<GraphwarAudioControl>>(),
            expected_audio + RC_REFCELL_HEADER
        );
        // The player checks private resource offsets at compile time in graphwar_audio_control.
        assert_eq!(std::mem::offset_of!(GraphwarAudioControl, queue), 0);
        assert_eq!(std::mem::offset_of!(GraphwarAudioControl, muted), 0xd0 + 7 * extra);
        assert_eq!(std::mem::offset_of!(GraphwarAudioControl, hidden_muted), 0xd1 + 7 * extra);
        #[cfg(not(feature = "player-build"))]
        {
            let audio_fields = GraphwarAudioControl::field_layout();
            assert_disjoint_offsets("GraphwarAudioControl", expected_audio, &audio_fields);
            assert_eq!(
                audio_fields,
                [
                    ("queue", 0x00, 24),
                    ("weak_self", 0x18, 8),
                    ("loader", 0x20, 8),
                    ("humm_players", 0x28, 48),
                    ("humm_pcm", 0x58, 8),
                    ("parent", 0x60, 16 + extra),
                    ("mute_button", 0x70 + extra, 16 + extra),
                    ("slot_streams", 0x80 + 2 * extra, 5 * (16 + extra)),
                    ("muted", 0xd0 + 7 * extra, 1),
                    ("hidden_muted", 0xd1 + 7 * extra, 1),
                ]
            );
        }

        // 6. GraphwarTextureLoader: 672 B release (`RcBox` 696 B = 0x2b8), 12 maps + 6 Gd<Texture2D>.
        let expected_tex = ORIG_TEXTURE_LOADER_SIZE + 6 * extra;
        assert_eq!(size_of::<GraphwarTextureLoader>(), expected_tex);
        assert_eq!(align_of::<GraphwarTextureLoader>(), 8);
        assert_eq!(
            16 + size_of::<RefCell<GraphwarTextureLoader>>(),
            expected_tex + RC_REFCELL_HEADER
        );
        fn width<T>(_: fn(&GraphwarTextureLoader) -> &T) -> usize {
            std::mem::size_of::<T>()
        }
        macro_rules! texture_fields {
            ($($field:ident),+ $(,)?) => {
                [$((
                    stringify!($field),
                    std::mem::offset_of!(GraphwarTextureLoader, $field),
                    width(|loader| &loader.$field),
                )),+]
            };
        }
        let tex_fields = texture_fields![
            axis, function, turns, time, view, names, mute, skin, face, hat, ranks, chat,
            play, pause, lock, unlock, empty, empty_set,
        ];
        assert_disjoint_offsets("GraphwarTextureLoader", expected_tex, &tex_fields);
        assert_eq!(tex_fields[0], ("axis", 0x000, 48));
        assert_eq!(tex_fields[7], ("skin", 0x150, 48));
        assert_eq!(tex_fields[11], ("chat", 0x210, 48));
        assert_eq!(tex_fields[12], ("play", 0x240, 16 + extra));
        assert_eq!(tex_fields[17], ("empty_set", 0x290 + 5 * extra, 16 + extra));

        // 7. ButtonManager: 40 B release & debug (`RcBox` 64 B = 0x40), 0 inline Gd.
        type LiveButtonManager = ButtonManager;
        assert_eq!(size_of::<LiveButtonManager>(), ORIG_BUTTON_MANAGER_SIZE);
        assert_eq!(align_of::<LiveButtonManager>(), 8);
        assert_eq!(
            16 + size_of::<RefCell<LiveButtonManager>>(),
            ORIG_BUTTON_MANAGER_SIZE + RC_REFCELL_HEADER
        );
        let bm_fields = LiveButtonManager::field_layout();
        assert_disjoint_offsets("ButtonManager", ORIG_BUTTON_MANAGER_SIZE, &bm_fields);
        assert_eq!(bm_fields, [("buttons", 0x00, 24), ("send", 0x18, 16)]);

        // 8. FunctionButtonManager:
        //    64 B release (`RcBox` 88 B = 0x58), 1 inline Gd<GraphwarFunctionInput>.
        type LiveFunctionButtonManager = FunctionButtonManager;
        let expected_fbm = ORIG_FUNCTION_BUTTON_MANAGER_SIZE + extra;
        assert_eq!(size_of::<LiveFunctionButtonManager>(), expected_fbm);
        assert_eq!(align_of::<LiveFunctionButtonManager>(), 8);
        assert_eq!(
            16 + size_of::<RefCell<LiveFunctionButtonManager>>(),
            expected_fbm + RC_REFCELL_HEADER
        );
        let fbm_fields = LiveFunctionButtonManager::field_layout();
        assert_disjoint_offsets("FunctionButtonManager", expected_fbm, &fbm_fields);
        assert_eq!(
            fbm_fields,
            [
                ("buttons", 0x00, 24),
                ("backend", 0x18, 16),
                ("input", 0x28, 24 + extra),
            ]
        );

        // 9. GraphwarLogger: 160 B release & debug (`RcBox` 184 B = 0xb8).
        assert_eq!(size_of::<GraphwarLogger>(), ORIG_LOGGER_SIZE);
        assert_eq!(
            16 + size_of::<RefCell<GraphwarLogger>>(),
            ORIG_LOGGER_SIZE + RC_REFCELL_HEADER
        );
    }

    #[cfg(not(feature = "player-build"))]
    #[test]
    fn player_screen_default_does_not_require_a_godot_runtime() {
        let psc = GraphwarPlayerScreenControl::default();
        assert_eq!(psc.config.borrow().saved_skin, "yellow");
        drop(psc);
    }

    #[cfg(feature = "player-build")]
    #[test]
    fn player_screen_default_config_does_not_require_a_godot_runtime() {
        use gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig;
        let cfg = GraphwarPlayerConfig::default();
        assert_eq!(cfg.saved_skin, "yellow");
        assert_eq!(
            size_of::<GraphwarPlayerScreenControl>(),
            ORIG_PLAYER_SCREEN_SIZE + gd_extra()
        );
    }

    #[cfg(not(feature = "player-build"))]
    #[test]
    fn only_the_offline_texture_catalog_accepts_missing_direct_handles() {
        use gw2_rebuild::graphwar_texture_loader::TextureCatalog;
        let loader = TextureCatalog::<String>::default();
        assert_eq!(loader.loaded_count(), 0);
        assert!(loader.get_play_option_texture().is_none());
        assert!(loader.get_pause_option_texture().is_none());
        assert!(loader.get_lock_option_texture(true).is_none());
        assert!(loader.get_lock_option_texture(false).is_none());
        assert!(loader.get_empty_texture().is_none());
        assert!(loader.get_empty_set_texture().is_none());
        drop(loader);
    }
}

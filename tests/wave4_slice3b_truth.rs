//! Wave 4 Slice 3B — Final Client Shell Cutover (C-15 closure) regression tests.
//!
//! Verifies:
//! 1. `client/scenes/main.tscn` is byte-identical to `recovered-src/main.tscn`;
//! 2. `client/project.godot` has no `[autoload]` / `App` entry while preserving original window & rendering settings;
//! 3. All 14 retired imitation GDScript files + `.uid` stubs are deleted and `client/src/` contains ZERO `.gd` files outside `client/src/views/`;
//! 4. All 15 screen `.tscn.remap` files (including capitalized `GameSetup.tscn.remap`) and all 6 platform holder script links exist and point to valid targets.

use std::fs;
use std::path::{Path, PathBuf};

fn collect_gd_files(dir: &Path, out: &mut Vec<PathBuf>) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let p = entry.path();
        if p.is_dir() {
            collect_gd_files(&p, out);
        } else if p.extension().and_then(|s| s.to_str()) == Some("gd") {
            out.push(p);
        }
    }
}

#[test]
fn main_tscn_is_byte_identical_to_recovered_src() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let recovered = fs::read(root.join("recovered-src/main.tscn")).expect("read recovered-src/main.tscn");
    let client = fs::read(root.join("client/scenes/main.tscn")).expect("read client/scenes/main.tscn");
    assert_eq!(
        client, recovered,
        "client/scenes/main.tscn must be byte-identical to recovered-src/main.tscn"
    );
}

#[test]
fn project_godot_has_no_app_autoload_and_keeps_original_settings() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let godot_cfg = fs::read_to_string(root.join("client/project.godot")).expect("read project.godot");
    assert!(
        !godot_cfg.contains("[autoload]"),
        "project.godot must not define [autoload]"
    );
    assert!(
        !godot_cfg.contains("src/app/app.gd"),
        "project.godot must not reference retired src/app/app.gd"
    );
    for required in [
        "run/main_scene=\"res://scenes/main.tscn\"",
        "config/version=\"2.0.60\"",
        "boot_splash/show_image=false",
        "window/size/viewport_width=1600",
        "window/size/viewport_height=900",
        "window/size/mode=2",
        "textures/canvas_textures/default_texture_filter=2",
        "anti_aliasing/quality/msaa_2d=2",
    ] {
        assert!(
            godot_cfg.contains(required),
            "project.godot missing observed original setting: {required}"
        );
    }
}

#[test]
fn all_fourteen_imitation_shell_gdscripts_deleted_and_client_src_contains_only_views() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let retired = [
        "client/src/main.gd",
        "client/src/app/app.gd",
        "client/src/app/commands.gd",
        "client/src/app/game_state.gd",
        "client/src/app/modes.gd",
        "client/src/app/store.gd",
        "client/src/core/core_bridge.gd",
        "client/src/core/expr.gd",
        "client/src/ui/assets.gd",
        "client/src/ui/gw_button.gd",
        "client/src/ui/gw_views.gd",
        "client/src/ui/icons.gd",
        "client/src/ui/theme_factory.gd",
        "client/src/ui/ui.gd",
    ];
    for rel in retired {
        assert!(!root.join(rel).exists(), "retired imitation script still exists: {rel}");
        let uid = format!("{rel}.uid");
        assert!(!root.join(&uid).exists(), "retired .uid stub still exists: {uid}");
    }

    let views_dir = root.join("client/src/views");
    let mut all_gd = Vec::new();
    collect_gd_files(&root.join("client/src"), &mut all_gd);
    assert!(
        !all_gd.is_empty(),
        "client/src/views/ must contain recovered view scripts"
    );
    let non_view: Vec<PathBuf> = all_gd
        .into_iter()
        .filter(|p| !p.starts_with(&views_dir))
        .collect();
    assert!(
        non_view.is_empty(),
        "client/src/ must contain ZERO .gd files outside client/src/views/, found: {non_view:?}"
    );
}

#[test]
fn all_fifteen_main_screen_remaps_and_six_holder_links_resolve() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let screen_remaps = [
        ("main_menu.tscn", "main_menu.tscn"),
        ("play_screen.tscn", "play_screen.tscn"),
        ("campaign.tscn", "campaign.tscn"),
        ("lan_lobby.tscn", "lan_lobby.tscn"),
        ("GameSetup.tscn", "game_setup.tscn"),
        ("chat_pop_up.tscn", "chat_pop_up.tscn"),
        ("join_ip_pop_up.tscn", "join_ip_pop_up.tscn"),
        ("connecting_pop_up.tscn", "connecting_pop_up.tscn"),
        ("disconnected_pop_up.tscn", "disconnected_pop_up.tscn"),
        ("join_level_pop_up.tscn", "join_level_pop_up.tscn"),
        ("player_screen.tscn", "player_screen.tscn"),
        ("replay_lobby.tscn", "replay_lobby.tscn"),
        ("add_bot_pop_up.tscn", "add_bot_pop_up.tscn"),
        ("endgame_pop_up.tscn", "endgame_pop_up.tscn"),
        ("confirm_exit_pop_up.tscn", "confirm_exit_pop_up.tscn"),
    ];
    for (res_name, target_name) in screen_remaps {
        let remap_path = root.join("client").join(format!("{res_name}.remap"));
        let content = fs::read_to_string(&remap_path)
            .unwrap_or_else(|e| panic!("missing remap {}: {e}", remap_path.display()));
        let expected_line = format!("path=\"res://scenes/screens/{target_name}\"");
        assert!(
            content.contains(&expected_line),
            "{} must contain {expected_line}",
            remap_path.display()
        );
        assert!(
            root.join("client/scenes/screens").join(target_name).exists(),
            "remap target missing: client/scenes/screens/{target_name}"
        );
    }

    for holder in [
        "IAP_holder.gd",
        "android_iap.gd",
        "IAP_IOS.gd",
        "Ad_holder.gd",
        "IOS_album_holder.gd",
        "Android_mediastore_holder.gd",
    ] {
        let p = root.join("client").join(holder);
        assert!(p.exists(), "missing main.tscn holder script link: client/{holder}");
    }
}

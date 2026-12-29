//! 由 tools/resource_oracle.py 生成的 Linux / Android 2.0.60 构造和查询真值。
//! Godot 实际引用计数另由 tools/resource_scene.py 检查。

use gw2_rebuild::_scaffold::re_meta::graphwar_texture_loader::{
    FACE_MAP_OFFSET, GETTER_SIZE, HAT_MAP_OFFSET, NEW_SIZE, SKIN_MAP_OFFSET,
};
use gw2_rebuild::graphwar_texture_loader::*;

// Compare the bytes fed to SipHash independently of the table's random seed.
#[test]
fn texture_key_hash_bytes_match_the_constructor() {
    use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use gw2_rebuild::graphwar_play_screen_control::ViewFunctionMode;
    use gw2_rebuild::graphwar_turn_manager::TurnMode;
    use std::hash::{Hash, Hasher};

    #[derive(Default)]
    struct Bytes(Vec<u8>);

    impl Hasher for Bytes {
        fn write(&mut self, bytes: &[u8]) {
            self.0.extend_from_slice(bytes);
        }
        fn finish(&self) -> u64 {
            unreachable!()
        }
    }

    fn input(key: impl Hash) -> Vec<u8> {
        let mut bytes = Bytes::default();
        key.hash(&mut bytes);
        bytes.0
    }

    fn modes<T: Hash>(keys: &[T]) {
        assert_eq!(std::mem::size_of::<T>(), 1);
        for (i, key) in keys.iter().enumerate() {
            assert_eq!(input(key), i.to_ne_bytes());
        }
    }

    modes(&AxisMode::ALL);
    modes(&FunctionMode::ALL);
    modes(&TurnMode::ALL);
    modes(&TimeMode::ALL);
    modes(&[ViewFunctionMode::Recent, ViewFunctionMode::All]);
    modes(&ChatTextures::ALL);
    for key in [true, false] {
        assert_eq!(input(key), [key as u8]);
    }
    for rank in 0..RANKS.len() as u32 {
        assert_eq!(input(rank), rank.to_ne_bytes());
    }
}

#[test]
fn three_maps_are_thirty_bytes_apart() {
    assert_eq!(SKIN_MAP_OFFSET, 0x150);
    assert_eq!(FACE_MAP_OFFSET, 0x180);
    assert_eq!(HAT_MAP_OFFSET, 0x1b0);
    assert_eq!(FACE_MAP_OFFSET - SKIN_MAP_OFFSET, 0x30);
    assert_eq!(HAT_MAP_OFFSET - FACE_MAP_OFFSET, 0x30);
}

#[test]
fn android_constructor_and_getter_sizes() {
    assert_eq!(GETTER_SIZE, 296);
    assert_eq!(NEW_SIZE, 21212);
    // 三个 getter 长度完全相同（296 = 296 = 296）。
    let src = include_str!("../../src/graphwar_texture_loader.rs");
    for name in ["get_skin_texture", "get_face_texture", "get_hat_texture"] {
        assert!(src.contains(&format!("pub fn {}", name)));
    }
}

#[test]
fn three_tables_have_the_rodata_counts() {
    assert_eq!(SKINS.len(), 23);
    assert_eq!(FACES.len(), 17);
    assert_eq!(HATS.len(), 28);
    assert_eq!(RANKS.len(), 22);

    // 三个 getter 各自查自己的表。
    let t = TextureCatalog::paths();
    // The standalone empty slot repeats no_hat and is not a UI icon.
    assert_eq!(t.loaded_count() - t.len() - t.ranks.len() - 1, 28);
    assert_eq!(t.skin.len(), SKINS.len());
    assert_eq!(t.face.len(), FACES.len());
    assert_eq!(t.hat.len(), HATS.len());
    assert_eq!(t.len(), 23 + 17 + 28);

    // 同一个名字在三张表里是不同的资源（`bot_0` 同时在 skin 与 face 里）。
    assert_eq!(t.get_skin_texture("bot_0").unwrap(), "res://skins/bot_0.svg");
    assert_eq!(t.get_face_texture("bot_0").unwrap(), "res://faces/bot_0.svg");
}

#[test]
fn name_maps_to_path() {
    assert_eq!(path_of(TextureKind::Skin, "target"), "res://skins/target.svg");
    assert_eq!(path_of(TextureKind::Face, "no_face"), "res://faces/no_face.svg");
    assert_eq!(path_of(TextureKind::Hat, "crown"), "res://hats/crown.svg");

    let t = TextureCatalog::paths();
    // 靶子的皮肤就叫 target（`docs/123` §2.1 的 SkinGraphics="target"）。
    assert_eq!(t.get_skin_texture("target").unwrap(), "res://skins/target.svg");
    assert_eq!(t.get_hat_texture("no_hat").unwrap(), "res://hats/no_hat.svg");
    assert_eq!(
        t.get_face_texture("regular_eyes").unwrap(),
        "res://faces/regular_eyes.svg"
    );
}

#[test]
fn no_hat_has_two_paths_in_the_binary() {
    // 原版 `.rodata` 里同时有 `res://hats/no_hat.svg` 与 `res://hats//no_hat.svg`（双斜杠）。
    // 我们不修 —— 修了就与真值不同。
    assert_eq!(NO_HAT_TYPO_PATH, "res://hats//no_hat.svg");
    assert!(NO_HAT_TYPO_PATH.contains("//"));
    assert_ne!(NO_HAT_TYPO_PATH, path_of(TextureKind::Hat, "no_hat"));
}

#[test]
fn miss_returns_none_no_fallback() {
    let t = TextureCatalog::paths();
    // 未命中直接 None（`0x40c068` 写 0），兜底在调用方（entity_drawer）。
    assert!(t.get_skin_texture("no_such_skin").is_none());
    assert!(t.get_face_texture("no_face").is_none() == false);
    assert!(t.get_face_texture("no_such_face").is_none());
    assert!(t.get_hat_texture("no_such_hat").is_none());
    // 名字区分大小写（键是 `String`，`memcmp` 比较）。
    assert!(t.get_skin_texture("Target").is_none());
}

#[test]
fn every_load_reaches_the_original_field_and_key() {
    use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use gw2_rebuild::graphwar_play_screen_control::ViewFunctionMode;
    use gw2_rebuild::graphwar_setup_control::{TEAM1_ENTRY_SCENE_PATH, TEAM2_ENTRY_SCENE_PATH};
    use gw2_rebuild::graphwar_turn_manager::TurnMode;
    use serde_json::{json, Value};

    let mut rows = include_str!("../fixtures/resource_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str::<Value>(line).unwrap());
    assert_eq!(rows.next().unwrap()["scenes"], json!([TEAM1_ENTRY_SCENE_PATH, TEAM2_ENTRY_SCENE_PATH]));
    let textures: Vec<_> = rows.collect();
    let mut loads = 0;
    let t = TextureCatalog::load_with(|path| {
        let tag = loads;
        assert_eq!(textures[tag]["path"], path);
        loads += 1;
        Some(tag)
    });
    assert_eq!(loads, 119);
    assert_eq!(t.loaded_count(), textures.len());
    for (i, row) in textures.iter().enumerate() {
        let number = || row["key"].as_u64().unwrap() as usize;
        let name = || row["key"].as_str().unwrap();
        let tag = match row["offset"].as_u64().unwrap() {
            0x000 => t.get_axis_mode_texture(&AxisMode::ALL[number()]).unwrap(),
            0x030 => t.get_function_mode_texture(&FunctionMode::ALL[number()]).unwrap(),
            0x060 => t.get_turn_mode_texture(&TurnMode::ALL[number()]).unwrap(),
            0x090 => t.get_time_mode_texture(&TimeMode::ALL[number()]).unwrap(),
            0x0c0 => t.get_view_function_texture(&[ViewFunctionMode::Recent, ViewFunctionMode::All][number()]).unwrap(),
            0x0f0 => t.get_names_button_texture(&(number() == 1)).unwrap(),
            0x120 => t.get_mute_button_texture(&(number() == 1)).unwrap(),
            0x150 => t.get_skin_texture(name()).unwrap(),
            0x180 => t.get_face_texture(name()).unwrap(),
            0x1b0 => t.get_hat_texture(name()).unwrap(),
            0x1e0 => t.get_rank_texture(number() as u32).unwrap(),
            0x210 => t.get_chat_texture(ChatTextures::ALL[number()]),
            0x240 => t.get_play_option_texture().unwrap(),
            0x250 => t.get_pause_option_texture().unwrap(),
            0x260 => t.get_lock_option_texture(true).unwrap(),
            0x270 => t.get_lock_option_texture(false).unwrap(),
            0x280 => t.get_empty_texture().unwrap(),
            0x290 => t.get_empty_set_texture().unwrap(),
            _ => panic!("{row}"),
        };
        assert_eq!(tag, i, "{row}");
    }
    let mut icons = std::collections::BTreeSet::new();
    for (index, row) in textures.iter().enumerate() {
        let path = row["path"].as_str().unwrap();
        let stem = path.strip_prefix("res://").unwrap().strip_suffix(".svg").unwrap();
        if !stem.contains('/') {
            assert!(icons.insert(stem));
            assert_eq!(ui_icon_path(stem), path);
            assert_eq!(t.ui_by_name(stem), Some(index));
        }
    }
    assert_eq!(icons.len(), 28);
    assert!(t.ui_by_name("no_hat").is_none());
    for rank in [22, 23, u32::MAX] {
        assert_eq!(t.get_rank_texture(rank), None);
    }
}

#[test]
fn partial_asset_tree_keeps_the_independent_rank_fallback() {
    let loader = TextureCatalog::load_with(|path| (path == NO_HAT_TYPO_PATH).then_some(42));
    assert_eq!(loader.loaded_count(), 1);
    assert_eq!(loader.empty, Some(42));
    assert_eq!(loader.empty_set, None);
    assert!(loader.hat.is_empty());
    assert!(loader.ranks.is_empty());
}

#[test]
#[should_panic]
fn windows_chat_lookup_unwraps_a_missing_key() {
    let empty = TextureCatalog::<String>::default();
    empty.get_chat_texture(ChatTextures::ClosedNoUnread);
}

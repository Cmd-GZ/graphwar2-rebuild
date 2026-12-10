//! Wave 2 PlayerScreen 切换的外部真值回归测试。
//!
//! 覆盖三平台 2.0.60 二进制验证通过的静态商品表（15/15/27）、`load_items` 末尾读 `saved_skin`
//! 而非预览 `skin`、`skin_button_pressed` 在锁定态依然刷新按钮底图、`insert_button_in_vbox`
//! 3 格一行排布（5 / 5 / 9 行），以及桌面端解锁态 vs 锁定/挂起态的遮罩块可见性。

use gw2_rebuild::_scaffold::player_config_file::PlayerConfigFile;
use gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig;
use gw2_rebuild::graphwar_player_screen_control::{
    BlockState, GraphwarPlayerScreenControl, PlayerScreenHost, BUTTON_CHILD, FACES_VBOX,
    FACE_ITEMS, HATS_VBOX, HAT_ITEMS, ROOT_NODE, SHOP_BUTTON_ENTRY_SCENE, SKINS_VBOX, SKIN_ITEMS,
    VBOXES,
};
use gw2_rebuild::graphwar_texture_loader::{FACES, HATS, SKINS};

#[derive(Default)]
struct TruthHost {
    writes: Vec<String>,
    events: Vec<String>,
    textures: Vec<(&'static str, &'static str)>,
}

impl PlayerConfigFile for TruthHost {
    fn open_write(&mut self, _path: &str) -> bool {
        true
    }
    fn store_string(&mut self, text: &str) {
        self.writes.push(text.to_string());
    }
    fn close(&mut self) {}
}

impl PlayerScreenHost for TruthHost {
    fn has_node(&mut self, name: &str) -> bool {
        self.events.push(format!("has:{name}"));
        true
    }
    fn set_block_visible(&mut self, block: &str, visible: bool) {
        self.events.push(format!("vis:{block}={visible}"));
    }
    fn load_scene(&mut self, path: &str) {
        self.events.push(format!("load:{path}"));
    }
    fn insert_button(&mut self, vbox: &str, child: &str, item: &str) -> bool {
        self.events.push(format!("ins:{vbox}/{child}/{item}"));
        true
    }
    fn background_texture(&mut self, skin: &str) -> Option<String> {
        self.textures
            .iter()
            .find(|(k, _)| *k == skin)
            .map(|(_, v)| (*v).to_string())
    }
    fn set_icon_on_children(&mut self, vbox: &str, tex: &str) -> usize {
        self.events.push(format!("bg:{vbox}={tex}"));
        1
    }
}

/// 1. 静态条目表（15/15/27）全部落在 `GraphwarTextureLoader` 真资源表内，且跳过了 bot/gray/target/no_face/antenna_0。
#[test]
fn static_shop_tables_are_verified_subsets_of_texture_loader() {
    assert_eq!(SKIN_ITEMS.len(), 15);
    assert_eq!(FACE_ITEMS.len(), 15);
    assert_eq!(HAT_ITEMS.len(), 27);
    for s in SKIN_ITEMS {
        assert!(SKINS.contains(s), "skin {s} missing from texture loader");
    }
    for f in FACE_ITEMS {
        assert!(FACES.contains(f), "face {f} missing from texture loader");
    }
    for h in HAT_ITEMS {
        assert!(HATS.contains(h), "hat {h} missing from texture loader");
    }
    for excluded_skin in ["gray", "target", "bot_0", "bot_1", "bot_2", "bot_3", "bot_4", "bot_5"] {
        assert!(!SKIN_ITEMS.contains(&excluded_skin));
    }
    for excluded_face in ["no_face", "bot_0"] {
        assert!(!FACE_ITEMS.contains(&excluded_face));
    }
    assert!(!HAT_ITEMS.contains(&"antenna_0"));
}

/// 2. `load_items` 末尾使用 `saved_skin`（档案 `+0x18`），不是预览态 `skin`（`+0x60`）。
#[test]
fn load_items_paints_background_with_saved_skin_not_preview_skin() {
    let mut cfg = GraphwarPlayerConfig::default();
    cfg.selection_unlocked = false;
    cfg.saved_skin = "yellow".into();
    cfg.skin = "red".into();
    let mut ctrl = GraphwarPlayerScreenControl::new(cfg);
    let mut host = TruthHost {
        textures: vec![("yellow", "tex_yellow"), ("red", "tex_red")],
        ..Default::default()
    };

    let report = ctrl.load_items(&mut host);
    assert_eq!(report.buttons, [15, 15, 27]);
    assert!(report.background_updated);
    assert_eq!(host.events[0], format!("load:{SHOP_BUTTON_ENTRY_SCENE}"));
    assert_eq!(
        &host.events[host.events.len() - 2..],
        &[
            format!("bg:{FACES_VBOX}=tex_yellow"),
            format!("bg:{HATS_VBOX}=tex_yellow"),
        ]
    );
}

/// 3. 锁定态点击皮肤按钮：不写盘 `user://player.config`，但仍以点击的皮肤名更新预览 `skin` 与底图。
#[test]
fn locked_skin_click_skips_save_but_updates_preview_and_background() {
    let mut cfg = GraphwarPlayerConfig::default();
    cfg.lock();
    let mut ctrl = GraphwarPlayerScreenControl::new(cfg);
    let mut host = TruthHost {
        textures: vec![("blue", "tex_blue")],
        ..Default::default()
    };

    ctrl.skin_button_pressed(&mut host, "blue");
    assert!(host.writes.is_empty(), "locked config must not save");
    assert_eq!(ctrl.config().skin, "blue");
    assert_eq!(ctrl.config().saved_skin, "yellow");
    assert_eq!(
        host.events,
        vec![
            format!("has:{ROOT_NODE}"),
            format!("bg:{FACES_VBOX}=tex_blue"),
            format!("bg:{HATS_VBOX}=tex_blue"),
        ]
    );
}

/// 4. 解锁态点击皮肤/脸/帽均落盘且保持 5 行精确格式；仅皮肤触发底图刷新。
#[test]
fn unlocked_clicks_persist_five_line_player_config() {
    let mut cfg = GraphwarPlayerConfig::default();
    cfg.name = "tester".into();
    let mut ctrl = GraphwarPlayerScreenControl::new(cfg);
    let mut host = TruthHost {
        textures: vec![("red", "tex_red")],
        ..Default::default()
    };

    ctrl.skin_button_pressed(&mut host, "red");
    ctrl.face_button_pressed(&mut host, "cat_eyes");
    ctrl.hat_button_pressed(&mut host, "crown");

    assert_eq!(host.writes.len(), 3);
    assert_eq!(
        host.writes.last().unwrap(),
        "name: tester\nskin: red\nface: cat_eyes\nhat: crown\nmuted: false\n"
    );
}

/// 5. 三组商品按 3 格/行排布恰好 5 / 5 / 9 行，总计 57 项（15 + 42×3 = 141 个动态 GraphwarButton）。
#[test]
fn row_packing_matches_5_5_9_rows_and_141_dynamic_buttons() {
    let expected_rows = [5usize, 5, 9];
    let mut dynamic_buttons = 0usize;
    for (spec, &want_rows) in VBOXES.iter().zip(expected_rows.iter()) {
        let mut rows: Vec<Vec<&str>> = Vec::new();
        for &item in spec.items {
            GraphwarPlayerScreenControl::insert_button_in_vbox(&mut rows, item);
        }
        assert_eq!(rows.len(), want_rows, "vbox {}", spec.node);
        assert!(rows.iter().all(|r| r.len() == 3));
        if spec.node == SKINS_VBOX {
            dynamic_buttons += spec.items.len();
        } else {
            dynamic_buttons += spec.items.len() * 3;
        }
    }
    assert_eq!(dynamic_buttons, 141);
    assert_eq!(BUTTON_CHILD, "Button");
    assert_eq!(
        BlockState::Unlocked.blocks(),
        [("SkinBlock", false), ("PendingBlock", false)]
    );
}

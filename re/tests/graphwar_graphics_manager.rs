//! 三张实体外观表、重播和按名称取贴图的回归保护。
//!
//! | 测试 | 钉住的东西 | 证据等级 |
//! |---|---|---|
//! | `two_subscriptions` | `new_connection_event`/`entity_removed_event` → 两个方法 | **逐位**（两个闭包的 `adr` 目标） |
//! | `tags_match_the_event_table` | 51/53/55/5/14 与 `events.rs` 一致 | **逐位**（两侧独立） |
//! | `three_maps_are_thirty_bytes_apart` | `+0x18/+0x48/+0x78`，步长 0x30 | **逐位**（三个 setter 与 remove 的偏移） |
//! | `send_all_replays_skin_face_hat` | 三个循环、判别值 `0x33|k` | **逐位**（`tag | 4`） |
//! | `entity_removed_clears_all_three` | 三张表各删一次 | **观测**（`hash(self+0x38/0x68/0x98)` + `remove`） |
//! | `entity_names_resolve_in_the_right_texture_table` | 外观名与资源表衔接 | `resource_truth.jsonl` 的路径 |
#![allow(dead_code)]

use gw2_rebuild::_scaffold::events;

use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::_scaffold::re_meta::graphwar_graphics_manager::{
    GraphicsKind, MAP_HASHER_OFFSET, MAP_ITEMS_OFFSET, MAP_STRIDE, NAME_OFFSET, SUBSCRIPTIONS,
};
use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;

/// 两条订阅，处理方法分别是"全量重播"与"删实体"。
#[test]
fn two_subscriptions() {
    assert_eq!(SUBSCRIPTIONS.len(), 2);
    assert_eq!(SUBSCRIPTIONS[0].name, "new_connection_event");
    assert_eq!(SUBSCRIPTIONS[0].handler, "send_all_info_events");
    assert_eq!(SUBSCRIPTIONS[1].name, "entity_removed_event");
    assert_eq!(SUBSCRIPTIONS[1].handler, "handle_entity_removed_event");
    // 两个订阅名都是 20 字节（`mov w2, #0x14`）。
    assert_eq!(SUBSCRIPTIONS[0].name.len(), 0x14);
    assert_eq!(SUBSCRIPTIONS[1].name.len(), 0x14);
}

/// 三个 info 判别值与项目事件表、以及两条订阅的判别值。
#[test]
fn tags_match_the_event_table() {
    assert_eq!(GraphicsKind::Skin.tag(), events::Event::SkinGraphicsInfo as u16);
    assert_eq!(GraphicsKind::Face.tag(), events::Event::FaceGraphicsInfo as u16);
    assert_eq!(GraphicsKind::Hat.tag(), events::Event::HatGraphicsInfo as u16);
    assert_eq!(SUBSCRIPTIONS[0].tag, events::Event::NewConnection as u16);
    assert_eq!(SUBSCRIPTIONS[1].tag, events::Event::EntityRemoved as u16);

    assert_eq!(
        GraphicsKind::ALL.map(|k| k.tag()),
        [51, 53, 55],
        "0x33 / 0x35 / 0x37"
    );
    assert_eq!(
        GraphicsKind::ALL.map(|k| k.event_name()),
        [
            "skin_graphics_info_event",
            "face_graphics_info_event",
            "hat_graphics_info_event"
        ]
    );
}

/// `send_all_info_events` 用 `0x8000…0033 + k`（k = 0/2/4）造三个判别值。
#[test]
fn tag_words_are_base_or_bits() {
    assert_eq!(GraphicsKind::Skin.tag_bits(), 0x8000_0000_0000_0033);
    assert_eq!(GraphicsKind::Face.tag_bits(), 0x8000_0000_0000_0035);
    assert_eq!(GraphicsKind::Hat.tag_bits(), 0x8000_0000_0000_0037);
}

/// 三张表 `+0x18 / +0x48 / +0x78`，步长 0x30，`items`/hasher 在表基 +0x18/+0x20。
#[test]
fn three_maps_are_thirty_bytes_apart() {
    assert_eq!(
        GraphicsKind::ALL.map(|k| k.map_offset()),
        [0x18, 0x48, 0x78]
    );
    assert_eq!(MAP_STRIDE, 0x30);
    assert_eq!(MAP_ITEMS_OFFSET, 0x18);
    assert_eq!(MAP_HASHER_OFFSET, 0x20);
    // remove 支用的 hasher 地址 = 表基 + 0x20 ⇒ 0x38 / 0x68 / 0x98。
    assert_eq!(
        GraphicsKind::ALL.map(|k| k.map_offset() + MAP_HASHER_OFFSET),
        [0x38, 0x68, 0x98]
    );
    assert_eq!(GraphicsKind::ID_OFFSET, 0x20);
    assert_eq!(NAME_OFFSET, 0x08);
}

/// 三个 setter 各写自己的表、各发自己的事件。
#[test]
fn setters_write_their_own_table() {
    let mut g = GraphwarGraphicsManager::default();

    g.set_skin_graphics(7, "skin_3".to_owned());
    g.set_face_graphics(7, "face_5".to_owned());
    g.set_hat_graphics(7, "hat_1".to_owned());
    use events::Event::*;
    assert_eq!(g.take_outbox(), [SkinGraphicsInfo, FaceGraphicsInfo, HatGraphicsInfo]);

    assert_eq!(g.skins.get(&7).map(String::as_str), Some("skin_3"));
    assert_eq!(g.faces.get(&7).map(String::as_str), Some("face_5"));
    assert_eq!(g.hats.get(&7).map(String::as_str), Some("hat_1"));

    assert_eq!(g.get_skin_graphics(7).map(String::as_str), Some("skin_3"));
    assert_eq!(g.get_face_graphics(7).map(String::as_str), Some("face_5"));
    assert_eq!(g.get_hat_graphics(7).map(String::as_str), Some("hat_1"));
    assert_eq!(g.get_skin_graphics(8), None);
    assert_eq!(g.get_face_graphics(8), None);
    assert_eq!(g.get_hat_graphics(8), None);
}

/// 同名玩家被覆盖（`map.insert` 语义，不是 append）。
#[test]
fn set_overwrites() {
    let mut g = GraphwarGraphicsManager::default();
    g.set_skin_graphics(1, "a".to_owned());
    g.set_skin_graphics(1, "b".to_owned());
    assert_eq!(g.skins.len(), 1);
    assert_eq!(g.skins.get(&1).map(String::as_str), Some("b"));
}

/// `send_all_info_events`：皮肤 → 脸 → 帽子，每条一个事件，`flag` 无关。
#[test]
fn send_all_replays_skin_face_hat() {
    let mut g = GraphwarGraphicsManager::default();
    g.set_skin_graphics(1, "s1".to_owned());
    g.set_skin_graphics(2, "s2".to_owned());
    g.set_face_graphics(1, "f1".to_owned());
    g.set_hat_graphics(1, "h1".to_owned());
    g.set_hat_graphics(3, "h3".to_owned());

    g.take_outbox();
    g.send_all_info_events();
    let tags: Vec<u16> = g.take_outbox().iter().map(|i| i.wire_tag()).collect();
    assert_eq!(tags, vec![51, 51, 53, 55, 55]);
}

/// `handle_entity_removed_event`：三张表各删一次。
#[test]
fn entity_removed_clears_all_three() {
    let mut g = GraphwarGraphicsManager::default();
    g.set_skin_graphics(9, "s".to_owned());
    g.set_face_graphics(9, "f".to_owned());
    g.set_hat_graphics(9, "h".to_owned());
    g.set_skin_graphics(10, "s10".to_owned());

    g.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9 }));
    assert_eq!(g.get_skin_graphics(9), None);
    assert_eq!(g.get_face_graphics(9), None);
    assert_eq!(g.get_hat_graphics(9), None);
    assert_eq!(g.skins.len(), 1);
    g.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9 }));
    assert_eq!(g.skins.len(), 1);
    g.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 10 }));
    assert!(g.skins.is_empty());
}

/// 两张表共享键 `bot_0`，必须按类别查找。实体存在不代表资源名可解析。
#[test]
fn entity_names_resolve_in_the_right_texture_table() {
    use gw2_rebuild::graphwar_texture_loader::TextureCatalog;
    let loader = TextureCatalog::paths();
    let mut g = GraphwarGraphicsManager::default();
    g.set_skin_graphics(519, "bot_0".into());
    g.set_face_graphics(519, "bot_0".into());
    g.set_hat_graphics(519, "no_hat".into());
    let skin = |g: &GraphwarGraphicsManager| {
        g.get_skin_graphics(519).and_then(|key| loader.get_skin_texture(key))
    };
    let face = |g: &GraphwarGraphicsManager| {
        g.get_face_graphics(519).and_then(|key| loader.get_face_texture(key))
    };
    let hat = |g: &GraphwarGraphicsManager| {
        g.get_hat_graphics(519).and_then(|key| loader.get_hat_texture(key))
    };
    assert_eq!(skin(&g).as_deref(), Some("res://skins/bot_0.svg"));
    assert_eq!(face(&g).as_deref(), Some("res://faces/bot_0.svg"));
    assert_eq!(hat(&g).as_deref(), Some("res://hats/no_hat.svg"));
    g.set_hat_graphics(519, "bot_0".into());
    assert_eq!(hat(&g), None);
    assert_eq!(g.get_hat_graphics(519).unwrap(), "bot_0");
    g.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
        entity_id: 519,
    }));
    assert_eq!((skin(&g), face(&g), hat(&g)), (None, None, None));
}

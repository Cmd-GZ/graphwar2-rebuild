//! 原版两端的名字表、队列与字符串所有权。重生成见 tools/manager_constructor_oracle.py。

use gw2_rebuild::events;
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_name_manager::*;
use serde_json::{Value, json};
use std::cell::RefCell;
use std::rc::Rc;

/// 两条订阅，处理方法分别是"全量重播"与"删实体"。
#[test]
fn two_subscriptions() {
    assert_eq!(SUBSCRIPTIONS.len(), 2);
    assert_eq!(SUBSCRIPTIONS[0].name, "new_connection_event");
    assert_eq!(SUBSCRIPTIONS[0].handler, "send_all_info_events");
    assert_eq!(SUBSCRIPTIONS[1].name, "entity_removed_event");
    assert_eq!(SUBSCRIPTIONS[1].handler, "handle_entity_removed_event");
    // 两个名字都是 20 字节（`mov w2, #0x14`，arm64 0x40b03c / 0x40b088）。
    assert_eq!(SUBSCRIPTIONS[0].name.len(), 0x14);
    assert_eq!(SUBSCRIPTIONS[1].name.len(), 0x14);
}

/// 判别值与项目事件表逐条一致。
#[test]
fn tags_match_the_event_table() {
    assert_eq!(EVENT_NAME_INFO, events::Event::NameInfo as u16);
    assert_eq!(EVENT_NAME_REQUEST, events::Event::NameRequest as u16);
    assert_eq!(SUBSCRIPTIONS[0].tag, events::Event::NewConnection as u16);
    assert_eq!(SUBSCRIPTIONS[1].tag, events::Event::EntityRemoved as u16);
    assert_eq!(NameInfo::TAG, 60);
    assert_eq!(NameInfo::tag_word(), 0x8000_0000_0000_003c);
}

/// `NameInfo` 的载荷是 `String` + `player_id`：`+0x00` 起 24 字节字符串，`+0x18` 是 u32。
///
/// arm64 `set_name`：`ldr q0,[x19]` / `stur q0,[sp,#0x20]`（= cap, ptr）、
/// `ldr x8,[x19,#0x10]` / `str x8,[sp,#0x30]`（= len）、`str w20,[sp,#0x38]`（= id）。
#[test]
fn name_info_is_string_then_player() {
    assert_eq!(
        (NAME_INFO_STRING_OFFSET, NAME_INFO_PLAYER_OFFSET),
        (0x00, 0x18)
    );
    assert_eq!(NameInfo::STRING_SIZE, 24);
    assert_eq!(NameInfo::PAYLOAD_SIZE, 0x20);
    // 表基 + hasher：`+0x18` / `hash(self+0x38)` ⇒ hasher 相对表基 +0x20。
    assert_eq!(
        (NAME_MAP_OFFSET, NAME_MAP_HASHER_OFFSET),
        (0x18, 0x20)
    );
    let e = NameInfo { name: "abc".to_string(), player_id: 9 };
    assert_eq!((e.name.as_str(), e.player_id), ("abc", 9));
}

/// 原版 0x519350 / 0x40b190。传入一个额外预留 17 字节的字符串才能区分移动和复制。
/// 新连接与移除通过实际订阅进入，逐步核对表、每条载荷、所有权和容量。
#[test]
fn name_changes_and_callbacks_match_both_clients() {
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let manager = GraphwarNameManager::new(&mut handler, queue.clone(), Default::default());
    let mut steps = std::collections::BTreeMap::new();
    for (i, line) in include_str!("../fixtures/name_manager_truth.jsonl")
        .lines()
        .enumerate()
    {
        let row: Value = serde_json::from_str(line).unwrap();
        let id = || u32::try_from(row["player"].as_u64().unwrap()).unwrap();
        let mut moved = None;
        let op = row["op"].as_str().unwrap();
        match op {
            "set" => {
                let data = row["name"].as_str().unwrap();
                let mut value = String::with_capacity(data.len() + 17);
                value.push_str(data);
                moved = Some(value.as_ptr());
                manager.borrow_mut().set_name(id(), value);
            }
            op => {
                let event = match op {
                    "remove" => GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: id() }),
                    "replay" => GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 88 }),
                    _ => panic!("unknown operation {op}"),
                };
                queue.borrow_mut().add_event(event);
                assert!(matches!(handler.process_next_event(), Some((_, true))));
            }
        }

        let m = manager.borrow();
        let mut stored: Vec<_> = m
            .names
            .iter()
            .map(|(&id, s)| (id, s, s.capacity()))
            .collect();
        let mut queued = Vec::new();
        for event in queue.borrow_mut().drain_entries() {
            let GraphwarEvent::NameInfo(ge::NameInfoEvent { entity_id, name }) = event else {
                panic!("step {i} emitted an unexpected event");
            };
            if let Some(original) = moved {
                assert_eq!(name.as_ptr(), original, "step {i} must transfer the input");
            }
            if name.capacity() > 0 {
                assert_ne!(name.as_ptr(), m.names[&entity_id].as_ptr(), "step {i}");
            }
            let cap = name.capacity();
            queued.push((entity_id, name, cap));
        }
        if row["op"] == "replay" {
            assert!(stored.iter().map(|r| r.0).eq(queued.iter().map(|r| r.0)));
        }
        stored.sort_by_key(|row| row.0);
        queued.sort_by_key(|row| row.0);
        assert_eq!(row["moved"], moved.is_some());
        assert_eq!(json!(stored), row["table"], "step {i}");
        assert_eq!(json!(queued), row["queued"], "step {i}");
        *steps.entry(op.to_owned()).or_insert(0) += 1;
    }
    assert_eq!(json!(steps), json!({"set": 5, "remove": 5, "replay": 5}));
}

#[test]
#[should_panic(expected = "explicit panic")]
fn remove_checks_the_variant() {
    GraphwarNameManager::default().handle_entity_removed_event(&GraphwarEvent::NewConnection(
        ge::NewConnectionEvent { connection_id: 0 },
    ));
}

/// **名字的权威源是本模块，不是 `graphics_manager` 那三张表。**
///
/// `graphics_manager` 的 `+0x18/+0x48/+0x78` 三张表发的是
/// 51 / 53 / 55（皮肤/脸/帽子），值与 (60) 无关；名字只走 59→60 这一对。
#[test]
fn name_authority_is_not_graphics() {
    // graphics_manager 的三条判别值（`docs/02` §15.2 与 `graphwar_graphics_manager` 模块文档）。
    const SKIN_INFO: u16 = 51;
    const FACE_INFO: u16 = 53;
    const HAT_INFO: u16 = 55;
    for g in [SKIN_INFO, FACE_INFO, HAT_INFO] {
        assert_ne!(g, NameInfo::TAG);
        assert_ne!(g, EVENT_NAME_REQUEST);
    }
    // 三条 graphics 与 name 分属两个模块的四个不同判别值。
    let mut all = vec![NameInfo::TAG, EVENT_NAME_REQUEST, SKIN_INFO, FACE_INFO, HAT_INFO];
    all.sort_unstable();
    all.dedup();
    assert_eq!(all.len(), 5);
}

//! 姓名表、队列和字符串所有权。原版夹具由 manager_constructor_oracle.py 提取。

use gw2_rebuild::graphwar_event::{self as ge, Event, GraphwarEvent};
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_name_manager::GraphwarNameManager;
use serde_json::{json, Value};

use std::cell::RefCell;
use std::rc::Rc;

type Queue = Rc<RefCell<GraphwarEventQueue>>;

fn bound() -> (
    Rc<RefCell<GraphwarNameManager>>,
    GraphwarEventHandler,
    Queue,
) {
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let manager = GraphwarNameManager::new(&mut handler, queue.clone(), Default::default());
    (manager, handler, queue)
}

#[test]
fn two_subscriptions() {
    let (manager, mut handler, queue) = bound();
    assert_eq!(Rc::weak_count(&manager), 3);
    #[cfg(not(feature = "player-build"))]
    assert_eq!(
        handler.subscribers(),
        [("entity_removed_event", 1), ("new_connection_event", 1)]
    );
    manager.borrow_mut().set_name(7, "Ann".into());
    let info = queue.borrow_mut().get_event().unwrap();
    assert_eq!(info.event(), Event::NameInfo);
    let delivered = Rc::new(RefCell::new(Vec::new()));
    let seen = delivered.clone();
    handler.subscribe_to_event(
        "name_info_event",
        Box::new(move |event| {
            seen.borrow_mut().push(event.clone());
        }),
    );
    for (event, expected) in [
        (
            GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 88 }),
            Some(info),
        ),
        (
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 7 }),
            None,
        ),
        (
            GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 89 }),
            None,
        ),
    ] {
        queue.borrow_mut().add_event(event);
        handler.process_events();
        assert_eq!(&*delivered.take(), expected.as_slice());
        assert!(queue.borrow().is_empty());
    }
    assert_eq!(manager.borrow().get_name(7), None);
}

#[test]
fn tags_match_the_event_table() {
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let observed = Rc::new(RefCell::new(Vec::new()));
    for (name, event, tag, payload) in [
        (
            "new_connection_event",
            Event::NewConnection,
            5,
            GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 1 }),
        ),
        (
            "entity_removed_event",
            Event::EntityRemoved,
            14,
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 1 }),
        ),
        (
            "name_request_event",
            Event::NameRequest,
            59,
            GraphwarEvent::NameRequest(ge::NameRequestEvent {
                entity_id: 1,
                name: String::new(),
            }),
        ),
        (
            "name_info_event",
            Event::NameInfo,
            60,
            GraphwarEvent::NameInfo(ge::NameInfoEvent {
                entity_id: 1,
                name: String::new(),
            }),
        ),
    ] {
        #[cfg(not(feature = "player-build"))]
        assert_eq!(Event::from_dispatch_name(name), Some(event));
        assert_eq!(event as u16, tag);
        assert_eq!(payload.event(), event);
        let seen = observed.clone();
        handler.subscribe_to_event(
            name,
            Box::new(move |ev| seen.borrow_mut().push((name, ev.event()))),
        );
        queue.borrow_mut().add_event(payload);
        handler.process_events();
        assert_eq!(observed.take(), [(name, event)]);
    }
}

#[test]
fn name_info_is_string_then_player() {
    let (manager, _, queue) = bound();
    manager.borrow_mut().set_name(9, "abc".to_owned());
    let event = queue.borrow_mut().get_event().unwrap();
    let GraphwarEvent::NameInfo(payload) = &event else {
        panic!("{event:?}")
    };
    assert_eq!((payload.name.as_str(), payload.entity_id), ("abc", 9));
    assert_eq!(size_of::<String>(), 24);
    assert_eq!(size_of::<ge::NameInfoEvent>(), 0x20);
    assert_eq!(std::mem::offset_of!(ge::NameInfoEvent, name), 0);
    assert_eq!(std::mem::offset_of!(ge::NameInfoEvent, entity_id), 0x18);
    assert_eq!(
        std::ptr::from_ref(payload).addr() - std::ptr::from_ref(&event).addr(),
        8
    );
    let manager = manager.borrow();
    let map = std::ptr::from_ref(&manager.names).addr();
    assert_eq!(map - std::ptr::from_ref(&*manager).addr(), 0x18);
    assert_eq!(
        std::ptr::from_ref(manager.names.hasher()).addr() - map,
        0x20
    );
}

/// 原版 0x519350 / 0x40b190。传入一个额外预留 17 字节的字符串才能区分移动和复制。
/// 新连接与移除通过实际订阅进入，逐步核对表、每条载荷、所有权和容量。
#[test]
fn name_changes_and_callbacks_match_both_clients() {
    // 单独驱动输入队列，以便核对输出队列中的全部原始载荷和字符串分配。
    let input = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(input.clone());
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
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
                    "remove" => {
                        GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: id() })
                    }
                    "replay" => {
                        GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 88 })
                    }
                    _ => panic!("unknown operation {op}"),
                };
                input.borrow_mut().add_event(event);
                handler.process_events();
                assert!(input.borrow().is_empty());
            }
        }

        let m = manager.borrow();
        let mut stored: Vec<_> = m
            .names
            .iter()
            .map(|(&id, s)| (id, s, s.capacity()))
            .collect();
        let mut queued = Vec::new();
        while let Some(event) = queue.borrow_mut().get_event() {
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
    bound()
        .0
        .borrow_mut()
        .handle_entity_removed_event(&GraphwarEvent::NewConnection(ge::NewConnectionEvent {
            connection_id: 0,
        }));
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
        assert_ne!(g, Event::NameInfo as u16);
        assert_ne!(g, Event::NameRequest as u16);
    }
    // 三条 graphics 与 name 分属两个模块的四个不同判别值。
    let mut all = vec![
        Event::NameInfo as u16,
        Event::NameRequest as u16,
        SKIN_INFO,
        FACE_INFO,
        HAT_INFO,
    ];
    all.sort_unstable();
    all.dedup();
    assert_eq!(all.len(), 5);
}

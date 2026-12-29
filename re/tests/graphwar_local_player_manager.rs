//! `graphwar_local_player_manager` 的验收：**谁是我 / 5 条请求 / `RankRequest`(66) 的发起侧**。
//!
//! 队列载荷与调用顺序来自 `tools/local_player_oracle.py`，见验证文档 §88。
//!
//! | 测试 | 钉住的东西 | 证据等级 |
//! |---|---|---|
//! | `three_subscriptions` | 7/13/14 → 三个处理方法 | **逐位**（三个闭包的 `adr` 目标） |
//! | `connected_records_connection_and_clears` | `+0x18:=1`、`+0x1c:=id`、`+0x10:=0`、发 (8) | **逐位**（`stp w9,w8,[x0,#0x18]` + `str xzr,[x19,#0x10]`） |
//! | `player_info_is_filtered_by_connection` | 只收 `payload+0xc == self+0x1c` 的那些 | **逐位**（两处 `b.ne` 提前返回） |
//! | `five_requests_on_first_entry_only` | 首次入列发 59/50/52/54/66 各一条 | **逐位**（`add x8, x25, #imm`，13+imm） |
//! | `rank_request_has_three_dwords` | (66) 载荷 `{1, level, player_id}`，level 来自关卡 | **逐位**（`stp w9(1),w8` + `csel` 于 `get_current_level`） |
//! | `entity_removed_retains` | `Vec::retain` 掉**全部**相等项 | **逐位**（x86 与 arm64 两边同形；纠 `docs/112` §9.3） |
//! | `module_does_not_emit_function_info` | 35 不在本模块的 5 条里 | **观测**（tag 35 全扫只有 function_manager 两处） |
#![allow(dead_code)]

use gw2_rebuild::_scaffold::events;
use gw2_rebuild::graphwar_computer_player_manager::{ComputerPlayers, NewBot};
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig;
use serde_json::{json, Value};
use std::cell::{Cell, RefCell};
use std::rc::Rc;

use gw2_rebuild::_scaffold::re_meta::graphwar_local_player_manager::{
    CONFIG_FACE_OFFSET, CONFIG_HAT_OFFSET, CONFIG_NAME_OFFSET, CONFIG_SKIN_OFFSET,
    CONNECTED_OFFSET, CONNECTION_ID_OFFSET, EVENT_CHANNEL_OFFSET, EVENT_NAME_REQUEST,
    EVENT_RANK_REQUEST, MODULE_CONTAINER_OFFSET, PLAYER_CONFIG_OFFSET, PLAYER_IDS_OFFSET,
    PLAYER_INFO_CONNECTION_OFFSET, PLAYER_INFO_PLAYER_OFFSET, RANK_REQUEST_FLAG,
    RANK_REQUEST_FLAG_OFFSET, RANK_REQUEST_LEVEL_OFFSET, RANK_REQUEST_PLAYER_OFFSET,
    STRING_REQUEST_PAYLOAD_SIZE, STRING_REQUEST_PLAYER_OFFSET, STRING_REQUEST_STRING_OFFSET,
    SUBSCRIPTIONS,
};
use gw2_rebuild::graphwar_local_player_manager::{GraphwarLocalPlayerManager, LocalPlayerProfile};

fn mgr() -> GraphwarLocalPlayerManager {
    GraphwarLocalPlayerManager::standalone(LocalPlayerProfile {
        name: "Ann".into(),
        skin: "skin_1".into(),
        face: "face_2".into(),
        hat: "hat_3".into(),
    })
}

fn connected(m: &mut GraphwarLocalPlayerManager, connection_id: u32) {
    m.handle_connected_to_server(&GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id }));
    assert!(
        matches!(m.take_requests().as_slice(), [GraphwarEvent::NewPlayerRequest(ge::NewPlayerRequestEvent { connection_id: id })] if *id == connection_id)
    );
}

fn info(
    m: &mut GraphwarLocalPlayerManager,
    player_id: u32,
    connection_id: u32,
    level: Option<u32>,
) -> Vec<GraphwarEvent> {
    m.standalone_player_info(
        &GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id,
            connection_id,
        }),
        || level,
    );
    m.take_requests()
}

fn payload(e: &GraphwarEvent) -> Value {
    let tag = e.wire_tag();
    match e {
        GraphwarEvent::NewPlayerRequest(ge::NewPlayerRequestEvent { connection_id }) => json!([tag, connection_id]),
        GraphwarEvent::NameRequest(ge::NameRequestEvent { entity_id, name }) => json!([tag, entity_id, name]),
        GraphwarEvent::SkinGraphicsRequest(ge::SkinGraphicsRequestEvent {
            entity_id,
            graphics_str,
        })
        | GraphwarEvent::FaceGraphicsRequest(ge::FaceGraphicsRequestEvent {
            entity_id,
            graphics_str,
        })
        | GraphwarEvent::HatGraphicsRequest(ge::HatGraphicsRequestEvent {
            entity_id,
            graphics_str,
        }) => json!([tag, entity_id, graphics_str]),
        GraphwarEvent::RankRequest(ge::RankRequestEvent { entity_id, rank }) => json!([tag, entity_id, rank]),
        _ => panic!("unexpected request {e:?}"),
    }
}

/// 三条订阅，判别值 7 / 13 / 14。
#[test]
fn three_subscriptions() {
    assert_eq!(SUBSCRIPTIONS.len(), 3);
    assert_eq!(SUBSCRIPTIONS[0].name, "connected_to_server_event");
    assert_eq!(SUBSCRIPTIONS[0].handler, "handle_connected_to_server");
    assert_eq!(SUBSCRIPTIONS[1].name, "player_info_event");
    assert_eq!(SUBSCRIPTIONS[1].handler, "handle_player_info");
    assert_eq!(SUBSCRIPTIONS[2].name, "entity_removed_event");
    assert_eq!(SUBSCRIPTIONS[2].handler, "handle_entity_removed_event");
    // 三个闭包都是 48 字节的同一形状（`adr x1, <handler>` + `b WeakCaller::call`）。
    assert_eq!(SUBSCRIPTIONS[0].tag, 7);
    assert_eq!(SUBSCRIPTIONS[1].tag, 13);
    assert_eq!(SUBSCRIPTIONS[2].tag, 14);
}

/// 收到 `connected_to_server`：记下连接号、请求建玩家（8）、把 id 列表清空。
#[test]
fn connected_records_connection_and_clears() {
    let mut m = mgr();
    m.player_ids.push(99); // 上一次会话残留
    connected(&mut m, 4242);
    assert_eq!(m.connection_id, Some(4242));
    assert!(m.player_ids.is_empty(), "+0x10 必须清零");
    assert!(m.is_connected());
}

/// `player_info_event` 只在"已连上 + 连接号相同"时才入列。
#[test]
fn player_info_is_filtered_by_connection() {
    let mut m = mgr();
    // 没连上：忽略。
    assert!(info(&mut m, 1, 7, None).is_empty());
    assert!(m.player_ids.is_empty());
    connected(&mut m, 7);
    // 连接号不符：忽略。
    assert!(info(&mut m, 1, 8, None).is_empty());
    assert!(m.player_ids.is_empty());
    // 符了：入列。
    assert_eq!(info(&mut m, 1, 7, None).len(), 5);
    assert_eq!(m.my_player_id(), Some(1));
}

/// 5 条请求在**第一次**入列时一次发全，顺序固定；第二条 `player_info` 不再发。
#[test]
fn five_requests_on_first_entry_only() {
    let mut m = mgr();
    connected(&mut m, 7);
    let reqs = info(&mut m, 11, 7, Some(3));
    assert_eq!(
        json!(reqs.iter().map(payload).collect::<Vec<_>>()),
        json!([
            [59, 11, "Ann"],
            [50, 11, "skin_1"],
            [52, 11, "face_2"],
            [54, 11, "hat_3"],
            [66, 11, 3]
        ])
    );
    assert_eq!(STRING_REQUEST_PAYLOAD_SIZE, 0x20);
    assert_eq!(
        RANK_REQUEST_PLAYER_OFFSET + 4 - RANK_REQUEST_FLAG_OFFSET,
        12
    );

    // 第二次入列：不再发。
    assert!(info(&mut m, 12, 7, Some(3)).is_empty());
    assert_eq!(m.player_ids, vec![11, 12]);
}

/// (66) 的载荷是三个 dword：`+0x08` 恒 `1`、`+0x0c` = 当前关卡（没有就 0）、`+0x10` = id。
#[test]
fn rank_request_has_three_dwords() {
    assert_eq!(
        (
            RANK_REQUEST_FLAG_OFFSET,
            RANK_REQUEST_LEVEL_OFFSET,
            RANK_REQUEST_PLAYER_OFFSET
        ),
        (0x08, 0x0c, 0x10)
    );
    assert_eq!(RANK_REQUEST_FLAG, 1);

    let mut m = mgr();
    connected(&mut m, 7);
    assert_eq!(
        payload(&info(&mut m, 42, 7, Some(9))[4]),
        json!([66, 42, 9])
    );
    let mut m2 = mgr();
    connected(&mut m2, 7);
    assert_eq!(payload(&info(&mut m2, 42, 7, None)[4]), json!([66, 42, 0]));
}

#[test]
fn entity_removed_retains() {
    let mut m = mgr();
    connected(&mut m, 7);
    m.player_ids.extend_from_slice(&[5, 6, 5]);
    for _ in 0..2 {
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 5 }));
        assert_eq!(m.player_ids, vec![6]);
        assert!(m.take_requests().is_empty());
    }
}

/// 本模块的 5 条请求里**没有** `function_info_event`(35)：上行不归它管。
#[test]
fn module_does_not_emit_function_info() {
    let mut m = mgr();
    connected(&mut m, 7);
    let reqs = info(&mut m, 1, 7, None);
    assert!(
        reqs.iter().all(|r| r.wire_tag() != 35),
        "35 必须不在本模块的输出里"
    );
    // 与事件表交叉核对：35 与 66 / 59 是三个不同的变体。
    assert_eq!(events::Event::FunctionInfo as u16, 35);
    assert_ne!(EVENT_RANK_REQUEST, 35);
    assert_ne!(EVENT_NAME_REQUEST, 35);
    // 结构偏移逐条对上。
    assert_eq!(
        (
            PLAYER_IDS_OFFSET,
            CONNECTED_OFFSET,
            CONNECTION_ID_OFFSET,
            EVENT_CHANNEL_OFFSET,
            MODULE_CONTAINER_OFFSET,
            PLAYER_CONFIG_OFFSET
        ),
        (0x00, 0x18, 0x1c, 0x28, 0x30, 0x38)
    );
    assert_eq!(
        (
            CONFIG_NAME_OFFSET,
            CONFIG_SKIN_OFFSET,
            CONFIG_FACE_OFFSET,
            CONFIG_HAT_OFFSET
        ),
        (0x18, 0x30, 0x48, 0x60)
    );
    // `player_info` 的两个 u32 位置（与 `player_manager` 的 (13) 载荷一致）。
    assert_eq!(
        (PLAYER_INFO_PLAYER_OFFSET, PLAYER_INFO_CONNECTION_OFFSET),
        (0x08, 0x0c)
    );
    assert_eq!(
        (STRING_REQUEST_STRING_OFFSET, STRING_REQUEST_PLAYER_OFFSET),
        (0x00, 0x18)
    );
}

#[test]
fn all_callbacks_match_wrapped_queues_and_first_player_gates() {
    let mut totals = [0; 4];
    for text in include_str!("../fixtures/local_player_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(text).unwrap();
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        // Separate the bot table from the handler. Each original probe invokes
        // a single callback, so removing a local id must leave this table alone.
        let bots = Rc::new(RefCell::new(ComputerPlayers::default()));
        for id in [71, u32::MAX] {
            bots.borrow_mut()
                .add_with_name_word(NewBot::from_level(id, 4), 0);
        }
        modules.borrow_mut().add_module(bots.clone());
        let cfg = row["profile"].as_array().map(|fields| {
            let [name, skin, face, hat]: [String; 4] =
                serde_json::from_value(json!(fields)).unwrap();
            let mut player = GraphwarPlayerConfig::from(LocalPlayerProfile {
                name,
                skin,
                face,
                hat,
            });
            player.skin = "unsaved skin".into();
            player.face = "unsaved face".into();
            player.hat = "unsaved hat".into();
            Rc::new(RefCell::new(player))
        });

        let level = Rc::new(Cell::new(None));
        let reads = Rc::new(Cell::new(0));
        let reader = {
            let queue = queue.clone();
            let cfg = cfg.clone();
            let level = level.clone();
            let reads = reads.clone();
            let bot_ref = Rc::downgrade(&bots);
            move || {
                assert_eq!(bot_ref.strong_count(), 3);
                assert!(bot_ref.upgrade().unwrap().try_borrow_mut().is_ok());
                assert!(cfg.as_ref().unwrap().try_borrow_mut().is_ok());
                assert_eq!(queue.borrow_mut().len(), 4);
                reads.set(reads.get() + 1);
                level.get()
            }
        };
        let m = GraphwarLocalPlayerManager::new(
            &mut handler,
            queue.clone(),
            Rc::downgrade(&modules),
            cfg.clone(),
            Some(Box::new(reader)),
        );
        for step in row["steps"].as_array().unwrap() {
            let action: Vec<Option<u32>> = serde_json::from_value(step["action"].clone()).unwrap();
            let key = action[1].unwrap();
            let event = match action[0].unwrap() {
                7 => GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: key }),
                13 => GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
                    player_id: key,
                    connection_id: action[2].unwrap(),
                }),
                14 => GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: key }),
                _ => unreachable!(),
            };
            let trace = step["trace"].as_array().unwrap();
            let lookup = trace.iter().any(|s| s == "lookup");
            let read = trace.iter().any(|s| s == "read");
            // An unnecessary table or profile read on a skipped branch is an error.
            let _skip_bots = (!lookup).then(|| bots.borrow_mut());
            let _skip_cfg = cfg.as_ref().filter(|_| !read).map(|c| c.borrow_mut());
            level.set(action.get(3).copied().flatten());
            reads.set(0);
            queue.borrow_mut().add_event(event);
            assert!(handler.process_next_event().unwrap().1);
            let out = queue.borrow_mut().drain_entries();
            assert_eq!(
                json!(out.iter().map(payload).collect::<Vec<_>>()),
                step["out"],
                "{step}"
            );
            assert_eq!(reads.get(), usize::from(read));
            assert_eq!(Rc::strong_count(&bots), 2);
            let local = m.borrow();
            assert_eq!(step["connection"], json!(local.connection_id));
            assert_eq!(step["ids"], json!(local.player_ids));
            totals[0] += 1;
            totals[1] += out.len();
            totals[2] += usize::from(lookup);
            totals[3] += usize::from(read);
        }
    }
    assert_eq!(totals, [66, 37, 12, 6]);
}

#[test]
fn normal_callbacks_keep_their_original_borrow_order() {
    use std::panic::{catch_unwind, AssertUnwindSafe};
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    let bots = Rc::new(RefCell::new(ComputerPlayers::default()));
    modules.borrow_mut().add_module(bots.clone());
    let m =
        GraphwarLocalPlayerManager::new(&mut handler, queue.clone(), Rc::downgrade(&modules), None, None);
    m.borrow_mut().player_ids.push(3);
    let hold = queue.borrow_mut();
    assert!(catch_unwind(AssertUnwindSafe(|| {
        m.borrow_mut()
            .handle_connected_to_server(&GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 17 }));
    }))
    .is_err());
    assert_eq!(m.borrow().connection_id, Some(17));
    assert_eq!(m.borrow().player_ids, vec![3]);
    drop(hold);
    queue
        .borrow_mut()
        .add_event(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 17 }));
    assert!(handler.process_next_event().unwrap().1);
    assert!(m.borrow().player_ids.is_empty());
    queue.borrow_mut().drain_entries();

    let _blocked = bots.borrow_mut();
    queue.borrow_mut().add_event(GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
        player_id: 8,
        connection_id: 17,
    }));
    assert!(catch_unwind(AssertUnwindSafe(|| handler.process_next_event())).is_err());
    assert_eq!(m.borrow().player_ids, vec![8]);
    assert_eq!(queue.borrow().len(), 0);
    queue.borrow_mut().add_event(GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
        player_id: 9,
        connection_id: 17,
    }));
    assert!(handler.process_next_event().unwrap().1);
    assert_eq!(m.borrow().player_ids, vec![8, 9]);
    queue
        .borrow_mut()
        .add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 8 }));
    assert!(handler.process_next_event().unwrap().1);
    assert_eq!(m.borrow().player_ids, vec![9]);
}

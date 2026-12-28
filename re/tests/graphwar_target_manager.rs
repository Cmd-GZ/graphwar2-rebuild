//! `graphwar_target_manager` 的验收：**靶子表里没有「复原」这件事**，
//! 复原的判定点在 `queue_end_turn_trigger` 的闭包里。
//!
//! 取源方式：**真 crate 引用**（`use gw2_rebuild::…`）。T66 把本文件原来的 `#[path]` 包含换成真
//! crate 引用（`src/lib.rs` 的 `pub mod` 早已落地；**断言行一条没动**，只改取源方式）。
//!
//! 每条断言指向的证据见 `src/graphwar_target_manager.rs` 的模块文档
//! （地址一律 vaddr，Ghidra 地址 = vaddr + `0x100000`）：
//!
//! | 测试 | 钉住的东西 | 证据等级 |
//! |---|---|---|
//! | `two_subscriptions_are_the_20_byte_names` | 两条订阅名与长度（20/20） | **逐位**（`0x3dae34` 的两个 `mov w2,#0x14`） |
//! | `tags_match_the_event_table` | 14 = `EntityRemoved`、23 = `TargetInfo` | **逐位**（`movk #0x8000,lsl#48` 立即数 + `events.rs`） |
//! | `register_then_rebroadcast` | 重播 = 每个 id 一条 `TargetInfo` | **逐位**（`0x3da9bc` 的循环体） |
//! | `removal_needs_tag_14` | 判别值不符直接 `Err`（原版 `panic!()`） | **逐位**（`0x3dad08` 的 `subs/ b.ne`） |
//! | `removed_target_is_not_rebroadcast` | 删号后重播里没有它 | **逐位**（`RawTable::remove_entry`） |
//! | `no_alive_state_means_reset_must_live_elsewhere` | 本模块**没有** alive 字段 | **逐位**（桶距 4 + 值尾随 0 字节） |
//! | `reset_condition_truth_table` | 复原的三个条件（`0x4abc80`–`0x4abc94`） | **观测** |
#![allow(dead_code)]

use gw2_rebuild::graphwar_event as events;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use std::cell::RefCell;
use std::rc::Rc;

use gw2_rebuild::graphwar_event_handler;
use gw2_rebuild::graphwar_target_manager;

use events::Event;
use graphwar_target_manager::*;

#[test]
fn two_subscriptions_are_the_20_byte_names() {
    assert_eq!(SUBSCRIPTIONS.len(), 2);
    assert_eq!(SUBSCRIPTIONS[0], "new_connection_event");
    assert_eq!(SUBSCRIPTIONS[1], "entity_removed_event");
    // 两条都是 20 字节：`new` 里两次 `mov w2, #0x14`。
    for s in SUBSCRIPTIONS {
        assert_eq!(s.len(), 20, "{} 的长度不是 20", s);
    }

    let mut handler = gw2_rebuild::graphwar_event_handler::GraphwarEventHandler::default();
    let bound = GraphwarTargetManager::new(&mut handler, Default::default(), Default::default());
    assert_eq!(std::rc::Rc::weak_count(&bound), 3);
    assert_eq!(handler.subscriber_count("new_connection_event"), 1);
    assert_eq!(handler.subscriber_count("entity_removed_event"), 1);
    assert_eq!(handler.subscribers().len(), 2);
}

#[test]
fn tags_match_the_event_table() {
    assert_eq!(ENTITY_REMOVED_TAG, 14);
    assert_eq!(TARGET_INFO_TAG, 23);
    assert_eq!(Event::EntityRemoved.wire_tag(), ENTITY_REMOVED_TAG);
    assert_eq!(Event::TargetInfo.wire_tag(), TARGET_INFO_TAG);
    // 分派名字也要对得上（`0x3d38f0` 的表）。
    assert_eq!(
        Event::from_dispatch_name("target_info_event"),
        Some(Event::TargetInfo)
    );
}

#[test]
fn register_then_rebroadcast() {
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = graphwar_event_handler::GraphwarEventHandler::new(queue.clone());
    let owner = GraphwarTargetManager::new(&mut handler, queue.clone(), Default::default());
    let mut mgr = owner.borrow_mut();
    for id in [1099u32, 1100, 1101] {
        mgr.add_target(id);
    }
    assert_eq!(mgr.len(), 3);
    for id in [1099, 1100, 1101] {
        assert_eq!(
            queue.borrow_mut().get_event(),
            Some(GraphwarEvent::TargetInfo(ge::TargetInfoEvent {
                target_id: id
            }))
        );
    }
    assert!(queue.borrow().is_empty());

    mgr.send_all_info_events();
    assert_eq!(queue.borrow().len(), 3);
    #[cfg(not(feature = "player-build"))]
    {
        assert_eq!(mgr.outbox_len(), 3);
        assert!(
            std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| mgr.take_outbox())).is_err()
        );
        assert_eq!(mgr.outbox_len(), 3);
    }
    let mut got: Vec<_> = std::iter::from_fn(|| queue.borrow_mut().get_event())
        .map(|entry| {
            let GraphwarEvent::TargetInfo(ge::TargetInfoEvent { target_id }) = entry else {
                panic!()
            };
            target_id
        })
        .collect();
    assert_eq!(got, mgr.get_all_targets().copied().collect::<Vec<_>>());
    got.sort_unstable();
    assert_eq!(got, vec![1099, 1100, 1101]);
}

// The relative order of the two subscribers can vary. Each snapshot must
// use the same subscriber order and each table's actual iteration order.
#[test]
fn snapshots_straddle_a_cascade_and_reused_ids() {
    use gw2_rebuild::graphwar_soldier_manager::GraphwarSoldierManager;
    use GraphwarEvent::{EntityRemoved, NewConnection, SoldierInfo, TargetInfo};

    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = graphwar_event_handler::GraphwarEventHandler::new(queue.clone());
    let soldiers = GraphwarSoldierManager::new(&mut handler, queue.clone(), Default::default());
    let targets = GraphwarTargetManager::new(&mut handler, queue.clone(), Default::default());
    let seen = Rc::new(RefCell::new(Vec::new()));
    for name in [
        "new_connection_event",
        "entity_removed_event",
        "soldier_info_event",
        "target_info_event",
    ] {
        let seen = seen.clone();
        handler.subscribe_to_event(name, Box::new(move |e| seen.borrow_mut().push(e.clone())));
    }

    let soldier = |soldier_id, player_id| {
        SoldierInfo(ge::SoldierInfoEvent {
            soldier_id,
            player_id,
        })
    };
    let target = |target_id| TargetInfo(ge::TargetInfoEvent { target_id });
    let remove = |entity_id| EntityRemoved(ge::EntityRemovedEvent { entity_id });
    let sync = |connection_id| NewConnection(ge::NewConnectionEvent { connection_id });
    let snapshot = |soldiers_first: bool| {
        let soldiers = soldiers.borrow();
        let targets = targets.borrow();
        let s = soldiers
            .get_all_soldiers()
            .map(|&id| soldier(id, soldiers.get_soldier_owner(id).unwrap()));
        let t = targets.get_all_targets().copied().map(target);
        if soldiers_first {
            s.chain(t).collect::<Vec<_>>()
        } else {
            t.chain(s).collect()
        }
    };

    for (id, owner) in [(210, 20), (211, 20), (212, 21)] {
        soldiers.borrow_mut().add_soldier(id, owner);
    }
    for id in [17, 1, 0, 17, 42] {
        targets.borrow_mut().add_target(id);
    }
    handler.process_events();
    assert_eq!(
        seen.take(),
        [
            soldier(210, 20),
            soldier(211, 20),
            soldier(212, 21),
            target(17),
            target(1),
            target(0),
            target(17),
            target(42),
        ]
    );
    assert_eq!(targets.borrow().len(), 4);

    let before = [snapshot(false), snapshot(true)];
    let children = soldiers.borrow().get_soldiers_from_owner(20);
    let input = [
        sync(11),
        remove(20),
        remove(20),
        remove(17),
        remove(17),
        sync(12),
    ];
    for e in &input {
        queue.borrow_mut().add_event(e.clone());
    }
    handler.process_events();
    let got = seen.take();
    let soldiers_first = matches!(got.get(input.len()), Some(SoldierInfo(_)));
    assert_eq!(soldiers.borrow().len(), 1);
    assert_eq!(soldiers.borrow().get_soldier_owner(212), Some(21));
    assert!(!targets.borrow().contains(17));
    assert_eq!(targets.borrow().len(), 3);
    let after = snapshot(soldiers_first);
    let mut expected = input.to_vec();
    expected.extend_from_slice(&before[usize::from(soldiers_first)]);
    expected.extend(children.into_iter().map(remove));
    expected.extend_from_slice(&after);
    assert_eq!(got, expected);

    // The pending removals are processed after the inserts have already
    // updated both tables. Their queued notifications still get delivered.
    for pending in [true, false] {
        queue.borrow_mut().add_event(remove(210));
        queue.borrow_mut().add_event(remove(17));
        if !pending {
            handler.process_events();
        }
        soldiers.borrow_mut().add_soldier(210, 21);
        targets.borrow_mut().add_target(17);
        assert_eq!(soldiers.borrow().get_soldier_owner(210), Some(21));
        assert!(targets.borrow().contains(17));
        queue.borrow_mut().add_event(sync(13));
        handler.process_events();
        assert_eq!(
            soldiers.borrow().get_soldier_owner(210),
            (!pending).then_some(21)
        );
        assert_eq!(targets.borrow().contains(17), !pending);
        let mut expected = vec![
            remove(210),
            remove(17),
            soldier(210, 21),
            target(17),
            sync(13),
        ];
        expected.extend(snapshot(soldiers_first));
        assert_eq!(seen.take(), expected);
        assert!(queue.borrow().is_empty());
    }
}

#[test]
fn removal_needs_tag_14() {
    let mut mgr = GraphwarTargetManager::default();
    mgr.add_target(7);

    // 判别值不是 14 ⇒ 原版走 `panic!()`（串 `0x19be09` = `explicit panic`，长度 14）。
    assert!(std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        mgr.handle_entity_removed_event(&GraphwarEvent::TargetInfo(ge::TargetInfoEvent {
            target_id: 7,
        }));
    }))
    .is_err());
    assert!(mgr.contains(7), "判别值不符时不该动表");

    mgr.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
        entity_id: 7,
    }));
    assert!(!mgr.contains(7));
    // 删不存在的号不报错（`remove_entry` 找不到就不动）。
    mgr.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
        entity_id: 7,
    }));
}

#[test]
fn removed_target_is_not_rebroadcast() {
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = graphwar_event_handler::GraphwarEventHandler::new(queue.clone());
    let owner = GraphwarTargetManager::new(&mut handler, queue.clone(), Default::default());
    let mut mgr = owner.borrow_mut();
    let removed = GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 1 });
    let info = |target_id| GraphwarEvent::TargetInfo(ge::TargetInfoEvent { target_id });
    mgr.add_target(1);
    mgr.add_target(2);
    assert_eq!(queue.borrow_mut().get_event(), Some(info(1)));
    assert_eq!(queue.borrow_mut().get_event(), Some(info(2)));
    assert!(queue.borrow().is_empty());
    mgr.handle_entity_removed_event(&removed);
    mgr.send_all_info_events();
    assert_eq!(mgr.get_all_targets().copied().collect::<Vec<_>>(), vec![2]);
    assert_eq!(queue.borrow_mut().get_event(), Some(info(2)));
    assert!(queue.borrow().is_empty());
    #[cfg(not(feature = "player-build"))]
    {
        let mut detached = GraphwarTargetManager::default();
        detached.add_target(1);
        detached.add_target(2);
        assert_eq!(detached.take_outbox(), [Event::TargetInfo; 2]);
        detached.handle_entity_removed_event(&removed);
        detached.send_all_info_events();
        assert_eq!(detached.get_all_targets().copied().collect::<Vec<_>>(), [2]);
        assert_eq!(detached.take_outbox(), vec![Event::TargetInfo]);
    }
}

/// 本模块**没有** alive 概念：`add_target` 只写 id，`send_all_info_events` 只读 id。
///
/// 所以「部分命中 ⇒ 全部复原」**不可能**由本模块实现 —— 它连谁死了都不知道。
/// 全库构造 `LifeInfo`(27) 的位置只有 `life_manager::send_all_info_events`
/// 与 `life_manager::set_alive` 两处。
#[test]
fn no_alive_state_means_reset_must_live_elsewhere() {
    let mut mgr = GraphwarTargetManager::default();
    mgr.add_target(5);
    // 唯一的「状态」就是 id 在不在集合里。
    assert!(mgr.contains(5));
    assert_eq!(mgr.len(), 1);
    // 没有任何 API 能表达「这个靶子现在死了但保留」：表里只有 id。
    // （`should_reset_targets` 是**另一个**模块里那段内联判断的投影，不是本表的状态。）
    assert!(!src_decld_alive(), "表结构里不该出现 alive 字段");
}

/// 编译期论证：本模块的公开 API 里没有任何以 alive 命名的方法。
fn src_decld_alive() -> bool {
    let src = include_str!("../../src/graphwar_target_manager.rs");
    // 只看函数签名行（`pub fn ...`），避免把文档里的说明算进来。
    src.lines()
        .filter(|l| l.trim_start().starts_with("pub fn "))
        .any(|l| l.contains("alive"))
}

/// 复原判定 = 三个条件的合取（arm64 `0x4abc80`–`0x4abc94`）。
#[test]
fn reset_condition_truth_table() {
    // 偶数 + 两队都活着 + 标志位 1 ⇒ 复原
    assert!(should_reset_targets(0, true, true, 1));
    assert!(should_reset_targets(2, true, true, 1));
    // 任一条不满足 ⇒ 不复原
    assert!(!should_reset_targets(1, true, true, 1), "w23 奇数");
    assert!(!should_reset_targets(0, false, true, 1), "Team1 全灭");
    assert!(!should_reset_targets(0, true, false, 1), "Team2 全灭");
    assert!(!should_reset_targets(0, true, true, 0), "标志位不是 1");
    assert!(!should_reset_targets(0, true, true, 2), "标志位不是 1");
}

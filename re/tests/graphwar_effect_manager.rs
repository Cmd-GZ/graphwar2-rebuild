//! `graphwar_effect_manager` 的验收：**特效登记、寿命 3600 tick、四类型判别值**。
//!
//! 回收用例走实际容器的时钟。跨端插入与到期样本见 tests/value_tables_truth.rs。
//!
//! | 测试 | 钉住的东西 | 证据等级 |
//! |---|---|---|
//! | `effect_type_codes_are_declaration_order` | 0..3 = Explosion/Death/Spark/Ash | **逐位**（`.rodata 0x19caf8` 首尾相接的名字） |
//! | `subscription_is_tick_event` | 只订 `tick_event`（长度 10） | **逐位**（`0x40bc0c` 的 `mov w2,#0xa`） |
//! | `add_effect_registers_and_broadcasts` | 登记 + 一条 `EffectInfo`(44) | **逐位**（`0x40bb20`） |
//! | `lifetime_is_3600_ticks` | 边界：`start+3599` 留、`start+3600` 删 | **逐位**（`add w0,w0,#0xe10`） |
//! | `tick_emits_nothing` | 回收不发事件 | **逐位**（`tick` 里没有 `add_event`） |
//! | `payload_layout_matches_the_event_offsets` | +0x18 id / +0x1c tick / +0x20 type | **逐位**（与 `audio_control` 的 `+0x20` 分支互校） |
#![allow(dead_code)]

use gw2_rebuild::graphwar_event::{self as events, GraphwarEvent};
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use std::cell::RefCell;
use std::rc::Rc;

use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_effect_manager;

use events::Event;
use graphwar_effect_manager::*;

#[test]
fn effect_type_codes_are_declaration_order() {
    assert_eq!(EFFECT_TYPE_VARIANTS.len(), 4);
    assert_eq!(EffectType::Explosion.code(), 0);
    assert_eq!(EffectType::Death.code(), 1);
    assert_eq!(EffectType::Spark.code(), 2);
    assert_eq!(EffectType::Ash.code(), 3);

    assert_eq!(EffectType::Explosion.name(), "ExplosionEffect");
    assert_eq!(EffectType::Death.name(), "DeathEffect");
    assert_eq!(EffectType::Spark.name(), "SparkEffect");
    assert_eq!(EffectType::Ash.name(), "AshEffect");

    for (i, n) in EFFECT_TYPE_VARIANTS.iter().enumerate() {
        assert_eq!(EffectType::from_code(i as u8).unwrap().name(), *n);
        assert_eq!(EffectType::from_code(i as u8).unwrap().code(), i as u8);
    }
    // 4 是越界：原版 deserialize 到这一步就报 unknown variant。
    assert_eq!(EffectType::from_code(4), None);
}

#[test]
fn subscription_is_tick_event() {
    let mut handler = gw2_rebuild::graphwar_event_handler::GraphwarEventHandler::default();
    let bound = GraphwarEffectManager::new(&mut handler, Default::default(), Default::default());
    assert_eq!(std::rc::Rc::weak_count(&bound), 2);
    assert_eq!(handler.subscriber_count("tick_event"), 1);
    assert_eq!(handler.subscribers().len(), 1);
    assert_eq!(GraphwarEffectManager::SUBSCRIPTION.len(), 10);
}

type Queue = Rc<RefCell<GraphwarEventQueue>>;

fn bound() -> (Rc<RefCell<GraphwarEffectManager>>, GraphwarEventHandler, Queue) {
    let queue = Queue::default();
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let owner = GraphwarEffectManager::new(&mut handler, queue.clone(), Default::default());
    (owner, handler, queue)
}

#[test]
fn add_effect_registers_and_broadcasts() {
    let (owner, _handler, queue) = bound();
    let mut m = owner.borrow_mut();
    assert!(m.is_empty());

    m.add_effect(237, (-10.452779035793856, -2.651563472451839), EffectType::Death, 514);

    assert_eq!(m.len(), 1);
    assert_eq!(
        queue.borrow_mut().get_event(),
        Some(GraphwarEvent::EffectInfo(events::EffectInfoEvent {
            effect_id: 237,
            pos_x: -10.452779035793856,
            pos_y: -2.651563472451839,
            effect_type: EffectType::Death,
            start_tick: 514,
        }))
    );
    assert!(queue.borrow().is_empty());
    #[cfg(not(feature = "player-build"))]
    {
        let mut detached = GraphwarEffectManager::default();
        detached.add_effect(237, (-10.452779035793856, -2.651563472451839), EffectType::Death, 514);
        assert_eq!(detached.take_outbox(), vec![Event::EffectInfo]);
    }
    assert_eq!(EffectInfo::TAG, 44);
    assert_eq!(Event::EffectInfo.wire_tag(), 44);

    let got = m.last_effect_info(237).unwrap();
    assert_eq!(got.effect_id, 237);
    assert_eq!(got.start_tick, 514);
    assert_eq!(got.effect_type, EffectType::Death);
    assert_eq!(got.pos_x, -10.452779035793856);
    assert_eq!(got.pos_y, -2.651563472451839);
}

#[test]
fn lifetime_is_3600_ticks() {
    assert_eq!(EFFECT_LIFETIME_TICKS, 3600);

    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let clock = client.get_module::<GraphwarTickHandler>();
    let manager = client.get_module::<GraphwarEffectManager>();
    let mut m = manager.borrow_mut();
    m.add_effect(1, (0.0, 0.0), EffectType::Spark, 1000);

    // 差一 tick 还在
    clock.borrow_mut().current_tick = 1000 + 3599;
    m.tick();
    assert_eq!(m.len(), 1);

    // 正好 3600 就回收（判据是 `start + 3600 <= now`，`b.hi` 跳过）
    clock.borrow_mut().current_tick = 1000 + 3600;
    m.tick();
    assert!(m.is_empty());
}

#[test]
fn tick_emits_nothing() {
    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let clock = client.get_module::<GraphwarTickHandler>();
    let manager = client.get_module::<GraphwarEffectManager>();
    let mut m = manager.borrow_mut();
    let initial = client.event_queue.borrow().len();
    #[cfg(not(feature = "player-build"))]
    assert_eq!(m.outbox_len(), initial);
    m.add_effect(1, (0.0, 0.0), EffectType::Explosion, 0);
    let before = client.event_queue.borrow().len();
    #[cfg(not(feature = "player-build"))]
    assert_eq!(m.outbox_len(), before);
    assert_eq!(before, initial + 1);
    clock.borrow_mut().current_tick = 99999;
    m.tick();
    assert_eq!(client.event_queue.borrow().len(), before, "回收不该广播事件");
    #[cfg(not(feature = "player-build"))]
    assert_eq!(m.outbox_len(), before);
    assert!(m.get_effect(1).is_none());
}

#[test]
fn tick_removes_every_expired_entry() {
    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let clock = client.get_module::<GraphwarTickHandler>();
    let manager = client.get_module::<GraphwarEffectManager>();
    let mut m = manager.borrow_mut();
    m.add_effect(1, (0.0, 0.0), EffectType::Explosion, 0);
    m.add_effect(2, (1.0, 1.0), EffectType::Death, 5000);
    m.add_effect(3, (2.0, 2.0), EffectType::Ash, 5001);

    clock.borrow_mut().current_tick = 5000;
    m.tick();
    assert!(m.get_effect(1).is_none() && m.get_effect(2).is_some() && m.get_effect(3).is_some());
    assert_eq!(m.len(), 2);

    clock.borrow_mut().current_tick = 5001 + 3600;
    m.tick();
    assert!(m.is_empty());
}

#[test]
fn payload_layout_matches_the_event_offsets() {
    // 事件里：+0x18 effect_id、+0x1c start_tick、+0x20 effect_type（u8）。
    // 客户端 `audio_control::effect_info_event` 就是按 `+0x20` 的 u8 选音效。
    let (owner, _handler, queue) = bound();
    let mut m = owner.borrow_mut();
    for (i, t) in [EffectType::Explosion, EffectType::Death, EffectType::Spark, EffectType::Ash]
        .into_iter()
        .enumerate()
    {
        m.add_effect(100 + i as u32, (0.0, 0.0), t, 7);
    }
    assert_eq!(queue.borrow().len(), 4);
    #[cfg(not(feature = "player-build"))]
    assert_eq!(m.outbox_len(), 4);
    for i in 0..4u32 {
        let Some(GraphwarEvent::EffectInfo(info)) = queue.borrow_mut().get_event() else {
            panic!("expected an EffectInfo at {i}");
        };
        assert_eq!((info.effect_id, info.start_tick, info.effect_type.code()), (100 + i, 7, i as u8));
        assert_eq!(m.get_effect(100 + i).unwrap().effect_type.code(), i as u8);
        assert_eq!(m.get_effect(100 + i).unwrap().start_tick, 7);
    }
    assert!(queue.borrow().is_empty());
}

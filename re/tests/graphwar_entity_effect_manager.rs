//! `graphwar_entity_effect_manager` 的验收：**死亡特效照抄实体登记**（这是
//! `docs/141` 那 19 例「死亡块整块是 AshEffect」的解释）。
//!
//! 两种配置都实调共享队列和游戏状态管理器。研究配置还核对离线投影。
//! 下表列原版依据。死亡用例检查按实体读表，未驱动完整的死亡结算。
//!
//! | 测试 | 钉住的东西 | 证据等级 |
//! |---|---|---|
//! | `two_subscriptions_and_their_tags` | 两条订阅名；14 / 56 | **逐位**（`0x3e9f40`、`0x3e9c58` 的 `#0x38`） |
//! | `ash_in_death_out` | 登记 `Ash` ⇒ 死亡 `Ash` | **逐位**（`0x4a8c50` 的 `ldurb w21,[x13,#-4]`） |
//! | `unregistered_entity_emits_nothing` | 查不到 ⇒ **不发**（不是默认 Death） | **逐位**（`0x4a8c38` 跳过 `add_event`） |
//! | `removal_clears_the_registration` | 14 号事件删号后死亡也没特效 | **逐位** |
//! | `rebroadcast_one_per_entity` | 重播 = 每个实体一条 `EntityEffectInfo` | **逐位**（`0x3e9cd0`–`0x3e9da0`） |
//! | `table_entry_is_eight_bytes` | 键 u32 + 值 u8（桶距 8） | **逐位**（`sub x22,x22,#0x40` + `and #0x78`） |
//! | `soldier_birth_registers_by_skin_prefix` | 士兵出生：空/人类皮肤 ⇒ `Death`，`bot_*` ⇒ `Ash` | **逐位**（`0x4ab09c`/`0x4ab120`/`0x4ab270` 的 `mov w2,#1/#3`） |
//! | `target_birth_registers_spark` | 靶子出生 ⇒ `Spark` | **逐位**（`0x4a58d0` 的 `mov w2,#0x2`） |
//! | `late_skin_only_rewrites_on_the_bot_prefix` | 迟到的皮肤只有 `bot_*` 改写 | **逐位**（`0x4aa358` 的 `b.ne`） |
#[cfg(not(feature = "player-build"))]
use gw2_rebuild::_scaffold::re_meta::graphwar_entity_effect_manager::{
    EntityEffectInfo, ENTITY_EFFECT_INFO_TAG, ENTITY_REMOVED_TAG, SUBSCRIPTIONS, TARGET_SKIN,
};
use gw2_rebuild::graphwar_effect_manager::EffectType;
use gw2_rebuild::graphwar_entity_effect_manager::*;
use gw2_rebuild::graphwar_event::{self as ge, Event, GraphwarEvent};
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_team_manager::GraphwarTeam;
use std::cell::RefCell;
use std::rc::Rc;

type Queue = Rc<RefCell<GraphwarEventQueue>>;
type Owner = Rc<RefCell<GraphwarEntityEffectManager>>;

fn bound() -> (Owner, GraphwarEventHandler, Queue) {
    let queue = Queue::default();
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let owner = GraphwarEntityEffectManager::new(&mut handler, queue.clone(), Default::default());
    (owner, handler, queue)
}

fn room() -> GraphwarGameClient {
    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    while let Some(event) = client.event_queue.borrow_mut().get_event() {
        assert!(!matches!(event, GraphwarEvent::EntityEffectInfo(_)));
    }
    client
}

fn info(entity_id: u32, effect_type: EffectType) -> GraphwarEvent {
    GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent {
        entity_id,
        effect_type,
    })
}

fn skin(entity_id: u32, value: &str) -> GraphwarEvent {
    GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
        entity_id,
        graphics_str: value.to_owned(),
    })
}

fn check(m: &GraphwarEntityEffectManager, id: u32, expected: Option<EffectType>) {
    assert_eq!(m.get_entity_effect(id), expected);
    #[cfg(not(feature = "player-build"))]
    assert_eq!(m.death_effect_of(id), expected);
}

#[test]
fn two_subscriptions_and_their_tags() {
    #[cfg(not(feature = "player-build"))]
    {
        assert_eq!(SUBSCRIPTIONS.len(), 2);
        assert_eq!(SUBSCRIPTIONS[0], "new_connection_event");
        assert_eq!(SUBSCRIPTIONS[1], "entity_removed_event");
        for s in SUBSCRIPTIONS {
            assert_eq!(s.len(), 20);
        }

        assert_eq!(ENTITY_REMOVED_TAG, 14);
        assert_eq!(ENTITY_EFFECT_INFO_TAG, 56);
    }
    assert_eq!(Event::EntityRemoved.wire_tag(), 14);
    assert_eq!(Event::EntityEffectInfo.wire_tag(), 56);

    let (owner, mut handler, queue) = bound();
    assert_eq!(Rc::weak_count(&owner), 3);
    #[cfg(not(feature = "player-build"))]
    {
        assert_eq!(
            handler.subscribers(),
            [("entity_removed_event", 1), ("new_connection_event", 1)]
        );
        assert_eq!(handler.subscriber_count("new_connection_event"), 1);
        assert_eq!(handler.subscriber_count("entity_removed_event"), 1);
        assert_eq!(handler.subscribers().len(), 2);
    }
    #[cfg(feature = "player-build")]
    {
        owner.borrow_mut().set_entity_effect(77, EffectType::Spark);
        let _ = queue.borrow_mut().get_event();
        let seen = Rc::new(RefCell::new(Vec::new()));
        let seen_clone = seen.clone();
        handler.subscribe_to_event(
            "entity_effect_info_event",
            Box::new(move |ev| seen_clone.borrow_mut().push(ev.clone())),
        );
        queue
            .borrow_mut()
            .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent {
                connection_id: 1,
            }));
        handler.process_events();
        assert_eq!(seen.take(), [info(77, EffectType::Spark)]);
        queue
            .borrow_mut()
            .add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
                entity_id: 77,
            }));
        handler.process_events();
        assert_eq!(owner.borrow().get_entity_effect(77), None);
    }
    let _ = (&mut handler, &queue);
    let weak = Rc::downgrade(&owner);
    drop(owner);
    assert!(weak.upgrade().is_none());
}

/// **核心结论**：`AshEffect` 与 `DeathEffect` 的分界在**登记时**，不在死亡那一刻。
#[test]
fn ash_in_death_out() {
    let (owner, _handler, queue) = bound();
    let mut m = owner.borrow_mut();
    for (id, ty) in [
        (1099, EffectType::Ash),
        (1100, EffectType::Death),
        (1101, EffectType::Spark),
        (1099, EffectType::Death),
    ] {
        m.set_entity_effect(id, ty);
        check(&m, id, Some(ty));
        assert_eq!(queue.borrow_mut().get_event(), Some(info(id, ty)));
    }
    assert_eq!(m.len(), 3);
    assert!(queue.borrow().is_empty());
}

/// 查不到时原版**一条特效都不发**（`0x4a8c38` 直接跳过 `add_event`）。
/// 任何 `unwrap_or(DeathEffect)` 都是错的。
#[test]
fn unregistered_entity_emits_nothing() {
    let (owner, _handler, queue) = bound();
    let mut m = owner.borrow_mut();
    m.set_entity_effect(1, EffectType::Death);
    check(&m, 2, None);
    let before = queue.borrow().len();
    assert_eq!(before, 1);
    #[cfg(not(feature = "player-build"))]
    assert_eq!(m.outbox_len(), before);
    // 死亡结算只查表、不写表 ⇒ 不会产生任何事件。
    check(&m, 2, None);
    assert_eq!(queue.borrow().len(), before);
    #[cfg(not(feature = "player-build"))]
    assert_eq!(m.outbox_len(), before);
}

#[test]
fn removal_clears_the_registration() {
    let (owner, mut handler, queue) = bound();
    let mut m = owner.borrow_mut();
    m.set_entity_effect(7, EffectType::Ash);
    check(&m, 7, Some(EffectType::Ash));
    let initial = queue.borrow_mut().get_event().unwrap();
    assert_eq!(initial, info(7, EffectType::Ash));

    assert!(std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        m.handle_entity_removed_event(&initial);
    }))
    .is_err());
    check(&m, 7, Some(EffectType::Ash));
    drop(m);

    queue
        .borrow_mut()
        .add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 7,
        }));
    // Stage any unexpected broadcasts so the pump cannot consume them silently.
    queue.borrow_mut().set_buffering(true);
    handler.process_events();
    queue.borrow_mut().send_buffer();
    check(&owner.borrow(), 7, None);
    assert_eq!(owner.borrow().len(), 0);
    assert!(queue.borrow_mut().get_event().is_none());
}

#[test]
fn rebroadcast_one_per_entity() {
    let (owner, mut handler, queue) = bound();
    owner.borrow_mut().set_entity_effect(11, EffectType::Spark);
    owner.borrow_mut().set_entity_effect(12, EffectType::Ash);
    let expected = [info(11, EffectType::Spark), info(12, EffectType::Ash)];
    let take = || std::iter::from_fn(|| queue.borrow_mut().get_event()).collect::<Vec<_>>();
    let initial = take();
    assert_eq!(initial, expected);
    assert_eq!(
        initial.iter().map(GraphwarEvent::event).collect::<Vec<_>>(),
        [Event::EntityEffectInfo; 2]
    );

    owner.borrow_mut().send_all_info_events();
    let sent = take();
    assert_eq!(sent.len(), 2);
    assert!(expected.iter().all(|entry| sent.contains(entry)));
    #[cfg(not(feature = "player-build"))]
    {
        let mut rows = sent
            .iter()
            .map(|entry| {
                let GraphwarEvent::EntityEffectInfo(payload) = entry else {
                    panic!()
                };
                EntityEffectInfo {
                    entity_id: payload.entity_id,
                    effect_type: payload.effect_type,
                }
            })
            .collect::<Vec<_>>();
        rows.sort_by_key(|row| row.entity_id);
        assert_eq!([rows[0].entity_id, rows[1].entity_id], [11, 12]);
        assert_eq!(rows[1].effect_type, EffectType::Ash);
        assert_eq!(EntityEffectInfo::TAG, 56);
    }

    // 通过真实订阅补发。未改动映射时，两次遍历顺序相同。
    let replay = Rc::new(RefCell::new(Vec::new()));
    let seen = replay.clone();
    handler.subscribe_to_event(
        "entity_effect_info_event",
        Box::new(move |entry| {
            seen.borrow_mut().push(entry.clone());
        }),
    );
    queue
        .borrow_mut()
        .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent {
            connection_id: 1,
        }));
    handler.process_events();
    assert_eq!(*replay.borrow(), sent);
    assert!(queue.borrow().is_empty());
}

/// 表项 8 字节：键 `u32` 在 +0、值 `u8` 在 +4。
/// 这与 `target_manager`（桶距 4、值类型 `()`）不是同一张表 ——
/// 两个 `remove_entry` 的 monomorphization 都不同。
#[test]
fn table_entry_is_eight_bytes() {
    assert_eq!(std::mem::size_of::<(u32, EffectType)>(), 8);
    for code in 0u8..4 {
        assert!(EffectType::from_code(code).is_some());
    }
    assert!(EffectType::from_code(4).is_none());

    // 同一实体重复登记不涨长度（键唯一）。
    let (owner, _handler, _queue) = bound();
    let mut m = owner.borrow_mut();
    m.set_entity_effect(1, EffectType::Death);
    m.set_entity_effect(1, EffectType::Ash);
    assert_eq!(m.len(), 1);
}

// ---------------------------------------------------------------------------
// 5. **登记点**：谁在什么时候写进这张表（`docs/16` §37，2026-11-07 新解）
// ---------------------------------------------------------------------------

/// 士兵出生：`add_soldier_to_player`（arm64 `0x4aaab4`）里三次内联登记。
///
/// 空皮肤 ⇒ `DeathEffect`（`0x4ab09c`）；`bot_` 前缀 ⇒ `AshEffect`（`0x4ab270`）；
/// 其余 ⇒ `DeathEffect`（`0x4ab120`）。三条都是"事件载荷字节 + `HashMap::insert`
/// 的值"两处立即数互校，见模块文档 §6.1。
#[test]
fn soldier_birth_registers_by_skin_prefix() {
    assert_eq!(BOT_SKIN_PREFIX, "bot_");
    assert_eq!(BOT_SKIN_PREFIX.as_bytes(), &[0x62, 0x6f, 0x74, 0x5f]);

    let client = room();
    let state = client.get_module::<GraphwarGameStateManager>();
    let effects = client.get_module::<GraphwarEntityEffectManager>();
    let graphics = client.get_module::<GraphwarGraphicsManager>();
    let next = || client.event_queue.borrow_mut().get_event();
    #[cfg(not(feature = "player-build"))]
    let mut detached = GraphwarEntityEffectManager::default();
    for (i, (name, ty)) in [
        (None, EffectType::Death),
        (Some(""), EffectType::Death),
        (Some("yellow"), EffectType::Death),
        (Some("bot_"), EffectType::Ash),
        (Some("bot_0"), EffectType::Ash),
        (Some("bot_5"), EffectType::Ash),
    ]
    .into_iter()
    .enumerate()
    {
        let player = u32::MAX - i as u32;
        if let Some(name) = name {
            graphics
                .borrow_mut()
                .set_skin_graphics(player, name.to_owned());
            assert_eq!(next(), Some(skin(player, name)));
        }
        state.borrow_mut().add_soldier_to_player(player);
        let Some(GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
            soldier_id,
            player_id,
        })) = next()
        else {
            panic!("missing SoldierInfo")
        };
        assert_eq!(player_id, player);
        if let Some(name) = name {
            assert_eq!(next(), Some(skin(soldier_id, name)));
        }
        assert_eq!(next(), Some(info(soldier_id, ty)));
        assert_eq!(next(), None);
        check(&effects.borrow(), soldier_id, Some(ty));
        #[cfg(not(feature = "player-build"))]
        {
            let id = i as u32 + 1;
            detached.register_soldier(id, name);
            assert_eq!(detached.death_effect_of(id), Some(ty));
        }
    }
    assert_eq!(effects.borrow().len(), 6);
    #[cfg(not(feature = "player-build"))]
    assert_eq!(detached.len(), 6);
}

/// 靶子出生：`add_target`（`0x4a5704`）恒登记 `SparkEffect`（`0x4a58d0` 的 `mov w2, #0x2`）。
#[test]
fn target_birth_registers_spark() {
    let client = room();
    let team = GraphwarTeam::Team1;
    client
        .get_module::<GraphwarGameStateManager>()
        .borrow_mut()
        .add_target(team);
    let next = || client.event_queue.borrow_mut().get_event();
    let Some(GraphwarEvent::TargetInfo(ge::TargetInfoEvent { target_id })) = next() else {
        panic!("missing TargetInfo")
    };
    assert_eq!(
        next(),
        Some(GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
            entity_id: target_id,
            team
        }))
    );
    assert_eq!(next(), Some(skin(target_id, "target")));
    assert_eq!(next(), Some(info(target_id, EffectType::Spark)));
    assert_eq!(next(), None);
    let effects = client.get_module::<GraphwarEntityEffectManager>();
    check(&effects.borrow(), target_id, Some(EffectType::Spark));

    #[cfg(not(feature = "player-build"))]
    {
        assert_eq!(TARGET_SKIN, "target");
        let mut m = GraphwarEntityEffectManager::default();
        m.register_target(350);
        assert_eq!(m.death_effect_of(350), Some(EffectType::Spark));
    }
}

/// 迟到的皮肤：`handle_graphics_info`（`0x4aa304`）**只有 `bot_` 前缀**会改写，
/// 其余名字原版直接 `b.ne` 跳出去、什么都不做。
#[test]
fn late_skin_only_rewrites_on_the_bot_prefix() {
    let client = room();
    let state = client.get_module::<GraphwarGameStateManager>();
    let effects = client.get_module::<GraphwarEntityEffectManager>();
    let soldiers = client.get_module::<SoldierTable>();
    let next = || client.event_queue.borrow_mut().get_event();
    for (soldier_id, player_id) in [(880, 42), (881, 42), (882, 43)] {
        soldiers.borrow_mut().add_soldier(soldier_id, player_id);
        assert_eq!(
            next(),
            Some(GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
                soldier_id,
                player_id
            }))
        );
    }
    effects
        .borrow_mut()
        .set_entity_effect(880, EffectType::Death);
    assert_eq!(next(), Some(info(880, EffectType::Death)));
    for name in ["yellow", "target", "bot"] {
        state.borrow_mut().handle_graphics_info(&skin(42, name));
        assert_eq!(next(), None);
        check(&effects.borrow(), 880, Some(EffectType::Death));
        check(&effects.borrow(), 881, None);
    }
    state.borrow_mut().handle_graphics_info(&skin(42, "bot_0"));
    let emitted = [next(), next()];
    for id in [880, 881] {
        assert!(emitted.contains(&Some(info(id, EffectType::Ash))));
        check(&effects.borrow(), id, Some(EffectType::Ash));
    }
    assert_eq!(next(), None);
    check(&effects.borrow(), 882, None);

    #[cfg(not(feature = "player-build"))]
    {
        let mut m = GraphwarEntityEffectManager::default();
        m.register_soldier(880, None);
        assert_eq!(m.death_effect_of(880), Some(EffectType::Death));

        assert!(!m.apply_skin_graphics(880, "yellow"), "人类皮肤不该改写");
        assert!(!m.apply_skin_graphics(880, "target"), "靶子皮肤不该改写");
        assert!(
            !m.apply_skin_graphics(880, "bot"),
            "短于 4 字节不该改写（`cmp x8,#0x3`）"
        );
        assert_eq!(m.death_effect_of(880), Some(EffectType::Death));

        assert!(m.apply_skin_graphics(880, "bot_0"), "bot_0 必须改写");
        assert_eq!(m.death_effect_of(880), Some(EffectType::Ash));
        // 未登记的实体也会被这条路径写进去（`handle_graphics_info` 不看表里有没有）
        assert!(m.apply_skin_graphics(881, "bot_2"));
        assert_eq!(m.death_effect_of(881), Some(EffectType::Ash));
    }
}

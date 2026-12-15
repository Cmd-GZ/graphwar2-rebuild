//! `graphwar_soldier_manager` 的验收：**士兵与队伍/轮转是什么关系**。
//!
//! 表的真实操作见 `fixtures/soldier_manager_truth.jsonl`。删除判定同时检查键和值，
//! 在 owner 命中时发出以 soldier_id 为载荷的 14 号事件。
use gw2_rebuild::graphwar_soldier_manager::*;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};


fn remove(table: &mut SoldierTable, entity_id: u32) -> Vec<SoldierEvent> {
    assert_eq!(table.outbox_len(), 0);
    table.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }));
    table.take_outbox()
}

/// 一条士兵一行（键=士兵、值=主人），一个主人可以有多条。
#[test]
fn one_row_per_soldier_two_columns() {
    let mut table = SoldierTable::default();
    for soldier in 10..14u32 {
        table.set_silent(soldier, 1);
    }
    table.set_silent(20, 2);
    assert_eq!(table.get_soldiers_from_owner(1).len(), 4);
    assert_eq!(table.get_soldiers_from_owner(2), vec![20]);
    assert_eq!(table.get_soldier_owner(12), Some(1));
    assert_eq!(table.get_soldier_owner(99), None);
    assert_eq!(table.len(), 5);
    assert!(!table.is_empty());
}

/// 玩家 1 被删 ⇒ 他名下 2 个士兵各发一条 `entity_removed`，玩家自己不出现。
#[test]
fn owner_removed_cascades_entity_removed() {
    let mut table = SoldierTable::default();
    table.set_silent(10, 1);
    table.set_silent(11, 1);
    table.set_silent(20, 2);
    let mut events = remove(&mut table, 1);
    events.sort_by_key(|e| match e {
        SoldierEvent::EntityRemoved { entity_id } => *entity_id,
        _ => 0,
    });
    assert_eq!(events.len(), 2);
    assert!(events.iter().all(|e| e.tag() == TAG_ENTITY_REMOVED));
    assert_eq!(
        events,
        vec![
            SoldierEvent::EntityRemoved { entity_id: 10 },
            SoldierEvent::EntityRemoved { entity_id: 11 },
        ]
    );
    assert!(
        !events
            .iter()
            .any(|e| matches!(e, SoldierEvent::EntityRemoved { entity_id } if *entity_id == 1)),
        "级联不会把玩家自己再播一遍"
    );
}

/// 级联事件回来时值不匹配（值仍是玩家号），所以不会自激。
#[test]
fn cascade_cannot_self_ignite() {
    let mut table = {
        let mut t = SoldierTable::default();
        t.set_silent(10, 1);
        t
    };
    // 拿士兵号当输入：没有谁的主人是 10 ⇒ 什么都不发
    assert!(remove(&mut table, 10).is_empty());
    assert!(table.is_empty());
    table.set_silent(10, 1);
    // 取主人号会再次发出士兵号，重入时原行已删除。
    let first = remove(&mut table, 1);
    assert_eq!(first.len(), 1);
    match first[0] {
        SoldierEvent::EntityRemoved { entity_id } => {
            assert!(remove(&mut table, entity_id).is_empty());
        }
        _ => panic!("级联只能发 entity_removed"),
    }
}

/// 0x445040..0x44504c 删除桶并更新长度。
#[test]
fn cascade_erases_rows() {
    let mut table = SoldierTable::default();
    table.set_silent(10, 1);
    let _ = remove(&mut table, 1);
    assert!(table.is_empty());
    assert_eq!(table.get_soldier_owner(10), None);
}

/// 新连接进来时的整表重发：一桶一条，载荷就是那一对 `(键, 值)`。
#[test]
fn soldier_info_is_the_raw_bucket() {
    let mut table = SoldierTable::default();
    table.set_silent(5, 1);
    table.set_silent(6, 2);
    table.send_all_info_events();
    let events = table.take_outbox();
    assert_eq!(events.len(), 2);
    for event in &events {
        assert_eq!(event.tag(), TAG_SOLDIER_INFO);
        assert_eq!(event.payload_len(), 8);
        match event {
            SoldierEvent::SoldierInfo { first, second } => {
                assert_eq!(table.get_soldier_owner(*first), Some(*second), "载荷就是 (键, 值)")
            }
            _ => panic!("重发只能发 soldier_info"),
        }
    }
}

/// 订阅名字自洽（长度 = `strlen`，反编译里两次 `0x14`）。
#[test]
fn subscription_names_are_self_consistent() {
    assert_eq!(SUBSCRIBED_EVENTS.len(), 2);
    for (name, len) in SUBSCRIBED_EVENTS {
        assert_eq!(name.len(), len, "{name}");
    }
    assert_eq!(EVENT_SOLDIER_INFO, 15, "soldier_info_event");
    assert_eq!(EVENT_ENTITY_REMOVED, 14, "entity_removed_event");
}

#[derive(serde::Deserialize)]
struct Case {
    add: Vec<(u32, u32)>,
    linux: Run,
    android: Run,
}

#[derive(serde::Deserialize)]
struct Run {
    initial: Snapshot,
    steps: Vec<Removal>,
}

#[derive(serde::Deserialize)]
struct Removal {
    entity: u32,
    events: Vec<(u32, u32)>,
    after: Snapshot,
}

#[derive(serde::Deserialize)]
struct Snapshot {
    rows: Vec<(u32, u32)>,
    query: Vec<(u32, Vec<u32>)>,
}

fn verify_snapshot(table: &mut SoldierTable, state: &Snapshot) {
    table.send_all_info_events();
    let mut rows: Vec<_> = table
        .take_outbox()
        .into_iter()
        .map(|event| match event {
            SoldierEvent::SoldierInfo { first, second } => (first, second),
            _ => panic!("unexpected event"),
        })
        .collect();
    for (owner, ids) in &state.query {
        let mut actual = table.get_soldiers_from_owner(*owner);
        assert_eq!(
            actual,
            rows.iter()
                .filter_map(|&(s, p)| (p == *owner).then_some(s))
                .collect::<Vec<_>>()
        );
        // The hasher keys need not agree across processes.
        let mut expected = ids.clone();
        expected.sort_unstable();
        actual.sort_unstable();
        assert_eq!(actual, expected);
    }
    let mut expected = state.rows.clone();
    expected.sort_unstable();
    rows.sort_unstable();
    assert_eq!(rows, expected);
}

/// 原版 x86_64 与 arm64 的各次表快照、Vec 查询和级联删除，见 tools/soldier_manager_oracle.py。
#[test]
fn soldier_table_matches_both_original_libraries() {
    for line in include_str!("../fixtures/soldier_manager_truth.jsonl").lines() {
        let case: Case = serde_json::from_str(line).unwrap();
        for run in [case.linux, case.android] {
            let mut table = SoldierTable::default();
            for &(sid, pid) in &case.add {
                table.add_soldier(sid, pid);
                assert_eq!(
                    table.take_outbox(),
                    [SoldierEvent::SoldierInfo {
                        first: sid,
                        second: pid
                    }]
                );
            }
            verify_snapshot(&mut table, &run.initial);
            for mut step in run.steps {
                let order = table.get_soldiers_from_owner(step.entity);
                let mut actual: Vec<_> = remove(&mut table, step.entity)
                    .into_iter()
                    .map(|e| match e {
                        SoldierEvent::EntityRemoved { entity_id } => (14, entity_id),
                        _ => panic!("unexpected event"),
                    })
                    .collect();
                assert_eq!(actual.iter().map(|&(_, id)| id).collect::<Vec<_>>(), order);
                actual.sort_unstable();
                step.events.sort_unstable();
                assert_eq!(actual, step.events);
                verify_snapshot(&mut table, &step.after);
            }
        }
    }
}

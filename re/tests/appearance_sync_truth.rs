//! Replay tools/appearance_sync.py and tools/appearance_queries.py.
//! The setter trace also runs in the PE. Getter results there include pointer identity.
use gw2_rebuild::{
    graphwar_color_manager::{GraphwarColor, GraphwarColorManager},
    graphwar_event::{self as ge, GraphwarEvent},
    graphwar_event_handler::GraphwarEventHandler,
    graphwar_event_queue::GraphwarEventQueue,
    graphwar_graphics_manager::GraphwarGraphicsManager,
    graphwar_local_player_manager::GraphwarLocalPlayerManager,
    graphwar_name_manager::GraphwarNameManager,
    graphwar_rank_manager::GraphwarRankManager,
    graphwar_team_manager::GraphwarTeam,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
};

#[derive(Deserialize)]
struct Case {
    owner: String,
    initial: Vec<[u32; 4]>,
    steps: Vec<Step>,
}

#[derive(Deserialize)]
struct Step {
    op: String,
    key: u32,
    value: Value,
    emitted: Vec<Value>,
    sizes: Vec<usize>,
}

fn payload(ev: GraphwarEvent, graphics: &GraphwarGraphicsManager) -> Value {
    use GraphwarEvent::*;
    let tag = ev.event().wire_tag();
    match ev {
        SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
            entity_id,
            graphics_str,
        })
        | FaceGraphicsInfo(ge::FaceGraphicsInfoEvent {
            entity_id,
            graphics_str,
        })
        | HatGraphicsInfo(ge::HatGraphicsInfoEvent {
            entity_id,
            graphics_str,
        }) => {
            let stored = match tag {
                51 => graphics.get_skin_graphics(entity_id),
                53 => graphics.get_face_graphics(entity_id),
                55 => graphics.get_hat_graphics(entity_id),
                _ => panic!("unexpected graphics tag {tag}"),
            }
            .expect("published graphics must be stored");
            assert_eq!(stored, &graphics_str);
            assert_eq!(graphics_str.capacity(), graphics_str.len());
            if !graphics_str.is_empty() {
                assert_ne!(graphics_str.as_ptr(), stored.as_ptr());
            }
            json!([tag, entity_id, graphics_str])
        }
        RankInfo(ge::RankInfoEvent { entity_id, rank }) => json!([tag, entity_id, rank]),
        ColorInfo(ge::ColorInfoEvent {
            entity_id,
            color: ge::GraphwarColor { r, g, b },
        }) => json!([tag, entity_id, r, g, b]),
        _ => panic!("unexpected event {ev:?}"),
    }
}

#[test]
fn setters_and_two_weak_subscriptions_per_manager() {
    for row in include_str!("../fixtures/appearance_sync_truth.jsonl").lines() {
        let case: Case = serde_json::from_str(row).unwrap();
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        // Drain the input handler while leaving the managers' shared publications pending.
        let input = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(input.clone());
        let graphics =
            GraphwarGraphicsManager::new(&mut handler, queue.clone(), Default::default());
        let rank = GraphwarRankManager::new(&mut handler, queue.clone(), Default::default());
        let color = GraphwarColorManager::new(&mut handler, queue.clone(), Default::default());
        let seen = Rc::new(RefCell::new(Vec::new()));
        let weak_counts = || {
            [
                Rc::weak_count(&graphics),
                Rc::weak_count(&rank),
                Rc::weak_count(&color),
            ]
        };
        assert_eq!(weak_counts(), [3; 3]); // Self plus two subscriptions.
        for name in ["entity_removed_event", "new_connection_event"] {
            #[cfg(not(feature = "player-build"))]
            assert_eq!(handler.subscriber_count(name), 3);
            let log = seen.clone();
            handler.subscribe_to_event(name, Box::new(move |ev| log.borrow_mut().push(ev.clone())));
        }
        for [id, r, g, b] in case.initial {
            color.borrow_mut().set_color(
                id,
                GraphwarColor::new(
                    r.try_into().unwrap(),
                    g.try_into().unwrap(),
                    b.try_into().unwrap(),
                ),
            );
        }
        while queue.borrow_mut().get_event().is_some() {}
        for (idx, step) in case.steps.into_iter().enumerate() {
            let Step {
                op,
                key,
                value,
                mut emitted,
                sizes,
            } = step;
            let label = format!("{} {idx} {op}", case.owner);
            match op.as_str() {
                "skin" | "face" | "hat" => {
                    let text = value.as_str().unwrap();
                    let mut input = String::with_capacity(text.len() + 19);
                    input.push_str(text);
                    let (ptr, cap) = (input.as_ptr(), input.capacity());
                    let mut mgr = graphics.borrow_mut();
                    let stored = match op.as_str() {
                        "skin" => {
                            mgr.set_skin_graphics(key, input);
                            mgr.get_skin_graphics(key)
                        }
                        "face" => {
                            mgr.set_face_graphics(key, input);
                            mgr.get_face_graphics(key)
                        }
                        _ => {
                            mgr.set_hat_graphics(key, input);
                            mgr.get_hat_graphics(key)
                        }
                    }
                    .expect("setter did not retain input");
                    assert_eq!((stored.as_ptr(), stored.capacity()), (ptr, cap), "{label}");
                }
                "rank" => rank
                    .borrow_mut()
                    .set_rank(key, serde_json::from_value(value).unwrap()),
                "send" | "remove" => {
                    let event = if op == "send" {
                        GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: key })
                    } else {
                        GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: key })
                    };
                    input.borrow_mut().add_event(event.clone());
                    handler.process_events();
                    assert_eq!(seen.take(), [event], "{label}");
                    assert!(input.borrow().is_empty(), "{label}");
                }
                _ => panic!("{label}"),
            }
            let gfx = graphics.borrow();
            let actual_sizes = match case.owner.as_str() {
                "GraphwarGraphicsManager" => vec![gfx.skins.len(), gfx.faces.len(), gfx.hats.len()],
                "GraphwarRankManager" => vec![rank.borrow().ranks.len()],
                "GraphwarColorManager" => vec![color.borrow().used.len()],
                _ => panic!("{label}"),
            };
            assert_eq!(actual_sizes, sizes, "{label}");
            for id in [0, 3, 9, 17, 19, u32::MAX] {
                let pointers = |v: Option<&String>| v.map(std::ptr::from_ref);
                for (actual, table) in [
                    (gfx.get_skin_graphics(id), &gfx.skins),
                    (gfx.get_face_graphics(id), &gfx.faces),
                    (gfx.get_hat_graphics(id), &gfx.hats),
                ] {
                    assert_eq!(pointers(actual), pointers(table.get(&id)), "{label} {id}");
                }
                let c = color.borrow();
                assert_eq!(
                    c.get_color(id).map(std::ptr::from_ref),
                    c.used.get(&id).map(std::ptr::from_ref),
                    "{label} {id}"
                );
                let r = rank.borrow();
                assert_eq!(r.get_rank(id), r.ranks.get(&id).copied(), "{label} {id}");
            }
            let mut actual: Vec<_> = std::iter::from_fn(|| queue.borrow_mut().get_event())
                .map(|ev| payload(ev, &gfx))
                .collect();
            // RandomState decides the order of keys within a table. Preserve the order of tables.
            assert!(
                actual
                    .iter()
                    .map(|r| &r[0])
                    .eq(emitted.iter().map(|r| &r[0])),
                "{label} {actual:?} != {emitted:?}"
            );
            for payloads in [&mut actual, &mut emitted] {
                payloads.sort_by_key(|v| (v[0].as_u64().unwrap(), v[1].as_u64().unwrap()));
            }
            assert_eq!(actual, emitted, "{label}");
        }
        drop(handler);
        assert_eq!(weak_counts(), [1; 3]);
    }
}

#[test]
fn names_are_independent_copies_and_local_membership_checks_every_id() {
    // IDs 35/63 share the starting bucket and control byte in the PE probe.
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let names = GraphwarNameManager::new(&mut handler, queue.clone(), Default::default());
    let mut names = names.borrow_mut();
    names.set_name(0, String::new());
    names.set_name(35, "Ada".into());
    names.set_name(63, "测试\0🙂".into());
    names.set_name(u32::MAX, "É".into());
    assert_eq!(names.get_name(0).as_deref(), Some(""));
    assert_eq!(names.get_name(17), None);
    let old = names.get_name(35).unwrap();
    assert_ne!(old.as_ptr(), names.names[&35].as_ptr());
    names.set_name(35, "New".into());
    assert_eq!(old, "Ada");
    assert_eq!(names.get_name(63).as_deref(), Some("测试\0🙂"));
    let remove = |entity_id| GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id });
    names.handle_entity_removed_event(&remove(63));
    assert_eq!(names.get_name(63), None);
    assert_eq!(names.get_name(35).as_deref(), Some("New"));
    assert_eq!(names.get_name(u32::MAX).as_deref(), Some("É"));

    let local = GraphwarLocalPlayerManager::new(
        &mut handler,
        queue,
        Default::default(),
        None,
        #[cfg(not(feature = "player-build"))]
        None,
    );
    let mut local = local.borrow_mut();
    local.player_ids = vec![17, 0, 17, u32::MAX, 17];
    assert!(local.is_local_player(u32::MAX));
    assert!(!local.is_local_player(19));
    local.handle_entity_removed_event(&remove(19));
    assert!(local.is_local_player(17));
    local.handle_entity_removed_event(&remove(17));
    assert_eq!(local.player_ids, [0, u32::MAX]);
    assert!(!local.is_local_player(17));
    assert!(local.is_local_player(0));
    local.handle_entity_removed_event(&remove(u32::MAX));
    local.handle_entity_removed_event(&remove(0));
    assert!(!local.is_local_player(0));
}

#[test]
fn removal_is_a_checked_event_at_the_method_boundary() {
    const WRONG: GraphwarEvent =
        GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 0 });
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let graphics = GraphwarGraphicsManager::new(&mut handler, queue.clone(), Default::default());
    let rank = GraphwarRankManager::new(&mut handler, queue.clone(), Default::default());
    let color = GraphwarColorManager::new(&mut handler, queue.clone(), Default::default());
    fn rejects(invoke: impl FnOnce()) {
        assert!(std::panic::catch_unwind(std::panic::AssertUnwindSafe(invoke)).is_err());
    }
    rejects(|| graphics.borrow_mut().handle_entity_removed_event(&WRONG));
    rejects(|| rank.borrow_mut().handle_entity_removed_event(&WRONG));
    rejects(|| color.borrow_mut().handle_entity_removed_event(&WRONG));
    assert!(queue.borrow().is_empty());
}

#[derive(Deserialize)]
struct Palette {
    team: u8,
    palette: [[u8; 3]; 6],
    words: [[u32; 5]; 6],
    grid: Vec<[[u8; 4]; 6]>,
    missing: [u8; 4],
}

// Share the captured 32-bit stream between the two draw sizes.
fn assign_from_words(
    mgr: &mut GraphwarColorManager,
    team: GraphwarTeam,
    words: [u32; 5],
    pos: &Cell<usize>,
) {
    let next = || {
        let word = words[pos.get()];
        pos.set(pos.get() + 1);
        word
    };
    mgr.add_team_color_with_rng(
        0,
        team,
        || {
            assert_eq!(pos.get(), 0);
            (u64::from(next()) | (u64::from(next()) << 32)) as usize
        },
        || next() as u8,
    );
}

#[test]
fn team_color_grid_and_random_stream_position() {
    for row in include_str!("../fixtures/color_selection_truth.jsonl").lines() {
        let palette: Palette = serde_json::from_str(row).unwrap();
        let team = GraphwarTeam::from_byte(palette.team).unwrap();
        let expected = palette.palette.map(|[r, g, b]| GraphwarColor::new(r, g, b));
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let manager = GraphwarColorManager::new(&mut handler, queue.clone(), Default::default());
        let mut mgr = manager.borrow_mut();
        assert_eq!(mgr.pools[&team], expected);
        assert_eq!(mgr.pools[&team].capacity(), 8);
        assert_eq!(palette.grid.len(), 64);
        let mut choose = |mask: Option<usize>, data, [r, g, b, words]: [u8; 4]| {
            mgr.used.clear();
            for (i, color) in expected.iter().enumerate() {
                if mask.unwrap_or(0) & (1 << i) != 0 {
                    mgr.used.insert(i as u32, *color);
                }
            }
            let mut table = mgr.used.clone();
            table.insert(0, GraphwarColor::new(r, g, b));
            let pos = Cell::new(0);
            if mask.is_none() {
                mgr.pools.remove(&team);
            }
            assign_from_words(&mut mgr, team, data, &pos);
            assert_eq!(pos.get(), usize::from(words));
            assert_eq!(mgr.used, table);
            assert_eq!(
                queue.borrow_mut().get_event(),
                Some(GraphwarEvent::ColorInfo(ge::ColorInfoEvent {
                    entity_id: 0,
                    color: ge::GraphwarColor { r, g, b },
                }))
            );
            assert!(queue.borrow().is_empty());
        };
        for (mask, results) in palette.grid.iter().enumerate() {
            for (data, &result) in palette.words.into_iter().zip(results) {
                choose(Some(mask), data, result);
            }
        }
        choose(None, palette.words[3], palette.missing);
    }
}

#[test]
fn present_but_empty_pool_reaches_remainder_by_zero_after_start_draw() {
    use gw2_rebuild::graphwar_color_manager::TEAM1_KEY;
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let owner = GraphwarColorManager::new(&mut handler, queue.clone(), Default::default());
    let mut mgr = owner.borrow_mut();
    mgr.pools.get_mut(&TEAM1_KEY).unwrap().clear();
    let pos = Cell::new(0);
    let outcome = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        assign_from_words(&mut mgr, TEAM1_KEY, [1; 5], &pos);
    }));
    assert!(outcome.is_err());
    assert_eq!(pos.get(), 2);
    assert!(mgr.used.is_empty());
    assert!(queue.borrow().is_empty());
    #[cfg(not(feature = "player-build"))]
    assert_eq!(mgr.outbox_len(), 0);
}

#[test]
fn busy_queue_distinguishes_which_table_already_changed() {
    use std::panic::{catch_unwind, AssertUnwindSafe};
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let graphics = GraphwarGraphicsManager::new(&mut handler, queue.clone(), Default::default());
    let rank = GraphwarRankManager::new(&mut handler, queue.clone(), Default::default());
    let busy = queue.borrow();
    assert!(catch_unwind(AssertUnwindSafe(|| {
        graphics
            .borrow_mut()
            .set_skin_graphics(u32::MAX, "occupied".to_owned());
    }))
    .is_err());
    assert!(graphics.borrow().skins.is_empty());
    assert!(catch_unwind(AssertUnwindSafe(|| {
        rank.borrow_mut().set_rank(u32::MAX, Some(0));
    }))
    .is_err());
    assert_eq!(rank.borrow().get_rank(u32::MAX), Some(0));
    assert_eq!(busy.len(), 0);
}

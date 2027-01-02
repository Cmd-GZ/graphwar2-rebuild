//! 段位写入、撤销和重播。直接检查运行时队列，原版载荷对照见 appearance_sync_truth。

use gw2_rebuild::graphwar_event::{self as ge, Event, GraphwarEvent};
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_rank_manager::GraphwarRankManager;

use std::cell::RefCell;
use std::rc::Rc;

type Queue = Rc<RefCell<GraphwarEventQueue>>;

fn bound() -> (
    Rc<RefCell<GraphwarRankManager>>,
    GraphwarEventHandler,
    Queue,
) {
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let manager = GraphwarRankManager::new(&mut handler, queue.clone(), Default::default());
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
    manager.borrow_mut().set_rank(7, Some(0));
    let info = queue.borrow_mut().get_event().unwrap();
    assert_eq!(info.event(), Event::RankInfo);
    let delivered = Rc::new(RefCell::new(Vec::new()));
    let seen = delivered.clone();
    handler.subscribe_to_event(
        "rank_info_event",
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
    assert_eq!(manager.borrow().get_rank(7), None);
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
            "rank_request_event",
            Event::RankRequest,
            66,
            GraphwarEvent::RankRequest(ge::RankRequestEvent {
                entity_id: 1,
                rank: Some(0),
            }),
        ),
        (
            "rank_info_event",
            Event::RankInfo,
            67,
            GraphwarEvent::RankInfo(ge::RankInfoEvent {
                entity_id: 1,
                rank: Some(0),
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
fn rank_info_is_flag_value_player() {
    let (manager, _, queue) = bound();
    manager.borrow_mut().set_rank(42, Some(17));
    let event = queue.borrow_mut().get_event().unwrap();
    let GraphwarEvent::RankInfo(payload) = &event else {
        panic!("{event:?}")
    };
    let Some(value) = &payload.rank else {
        panic!("missing rank")
    };
    assert_eq!((*value, payload.entity_id), (17, 42));
    assert_eq!(size_of::<ge::RankInfoEvent>(), 12);
    let base = std::ptr::from_ref(&event).addr();
    assert_eq!(std::ptr::from_ref(&payload.rank).addr() - base, 8);
    assert_eq!(std::ptr::from_ref(value).addr() - base, 12);
    assert_eq!(std::ptr::from_ref(&payload.entity_id).addr() - base, 16);
}

fn ranks(queue: &Queue) -> Vec<(u32, Option<u32>)> {
    let mut events = vec![];
    while let Some(event) = queue.borrow_mut().get_event() {
        assert_eq!(event.event(), Event::RankInfo);
        let GraphwarEvent::RankInfo(payload) = event else {
            unreachable!()
        };
        events.push((payload.entity_id, payload.rank));
    }
    events
}

#[test]
fn set_rank_writes_or_removes() {
    let (manager, _, queue) = bound();
    let mut m = manager.borrow_mut();
    m.set_rank(42, Some(17));
    assert_eq!(m.get_rank(42), Some(17));
    m.set_rank(42, Some(18));
    assert_eq!(m.get_rank(42), Some(18));
    assert_eq!(m.ranks.len(), 1);
    m.set_rank(42, None);
    assert_eq!(m.get_rank(42), None);
    m.set_rank(99, None);
    assert!(m.ranks.is_empty());
    assert_eq!(
        ranks(&queue),
        [(42, Some(17)), (42, Some(18)), (42, None), (99, None)]
    );
}

#[test]
fn send_all_sets_flag_to_one() {
    let (manager, _, queue) = bound();
    let mut m = manager.borrow_mut();
    m.send_all_info_events();
    assert!(queue.borrow().is_empty());
    m.set_rank(1, Some(5));
    m.set_rank(2, Some(9));
    assert_eq!(ranks(&queue), [(1, Some(5)), (2, Some(9))]);
    m.send_all_info_events();
    let mut replayed = ranks(&queue);
    replayed.sort_unstable();
    assert_eq!(replayed, [(1, Some(5)), (2, Some(9))]);
}

#[test]
fn one_map_not_two() {
    let (manager, _, _) = bound();
    let manager = manager.borrow();
    let base = std::ptr::from_ref(&*manager).addr();
    let map = std::ptr::from_ref(&manager.ranks).addr();
    let hasher = std::ptr::from_ref(manager.ranks.hasher()).addr();
    assert_eq!(map - base, 0x18);
    assert_eq!(hasher - map, 0x20);
    assert_eq!(hasher - base, 0x38);
}

#[test]
fn entity_removed_drops_one() {
    let (manager, _, queue) = bound();
    let mut m = manager.borrow_mut();
    m.set_rank(7, Some(3));
    for _ in 0..2 {
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 7,
        }));
        assert_eq!(queue.borrow().len(), 1);
    }
    assert!(m.ranks.is_empty());
    assert_eq!(ranks(&queue), [(7, Some(3))]);
}

#[test]
fn module_emits_67_not_66() {
    let (manager, _, queue) = bound();
    let mut m = manager.borrow_mut();
    for (id, rank) in [(1, 0), (2, 21), (3, 1000)] {
        m.set_rank(id, Some(rank));
        assert_eq!(m.get_rank(id), Some(rank));
    }
    assert_eq!(
        ranks(&queue),
        [(1, Some(0)), (2, Some(21)), (3, Some(1000))]
    );
}

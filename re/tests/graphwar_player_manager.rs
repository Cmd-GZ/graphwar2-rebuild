//! 玩家归属、两条订阅与最后一人的移除。原件对照见 owner_sync.py。
//! ARM64 0x49ce1c 有独立的 add_player，Linux 的分派还要检查内联调用。

use gw2_rebuild::graphwar_event::{self as ge, Event, GraphwarEvent};
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use std::cell::RefCell;
use std::rc::Rc;

type Queue = Rc<RefCell<GraphwarEventQueue>>;

fn bound() -> (
    Rc<RefCell<GraphwarPlayerManager>>,
    GraphwarEventHandler,
    Queue,
) {
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let manager = GraphwarPlayerManager::new(&mut handler, queue.clone(), Default::default());
    (manager, handler, queue)
}

fn take(queue: &Queue) -> Vec<GraphwarEvent> {
    let mut queue = queue.borrow_mut();
    std::iter::from_fn(|| queue.get_event()).collect()
}

fn tags(events: &[GraphwarEvent]) -> Vec<Event> {
    events.iter().map(GraphwarEvent::event).collect()
}

#[test]
fn four_methods_not_three() {
    let (manager, _handler, queue) = bound();
    let mut m = manager.borrow_mut();
    m.add_player(1, 2);
    m.send_all_info_events();
    let info = GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
        player_id: 1,
        connection_id: 2,
    });
    let events = take(&queue);
    assert_eq!(tags(&events), [Event::PlayerInfo; 2]);
    assert_eq!(events, [info.clone(), info]);
    m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
        entity_id: 1,
    }));
    m.send_all_info_events();
    let events = take(&queue);
    assert_eq!(tags(&events), [Event::ConnectionRemoved]);
    assert_eq!(
        events,
        [GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id: 2,
            reason: None,
        })]
    );
}

#[test]
fn two_subscriptions() {
    let (manager, mut handler, queue) = bound();
    assert_eq!(Rc::weak_count(&manager), 3);
    #[cfg(not(feature = "player-build"))]
    {
        let subscriptions = handler.subscribers();
        assert_eq!(
            subscriptions,
            [("entity_removed_event", 1), ("new_connection_event", 1)]
        );
        for (name, _) in subscriptions {
            assert_eq!(name.len(), 0x14);
        }
    }
    #[cfg(not(feature = "player-build"))]
    {
        use gw2_rebuild::_scaffold::re_meta::graphwar_player_manager::SUBSCRIPTIONS;
        assert_eq!(SUBSCRIPTIONS.len(), 2);
        assert_eq!(SUBSCRIPTIONS[0].name, "new_connection_event");
        assert_eq!(SUBSCRIPTIONS[0].handler, "send_all_info_events");
        assert_eq!(SUBSCRIPTIONS[1].name, "entity_removed_event");
        assert_eq!(SUBSCRIPTIONS[1].handler, "handle_entity_removed_event");
        assert_eq!(SUBSCRIPTIONS[0].name.len(), 0x14);
        assert_eq!(SUBSCRIPTIONS[1].name.len(), 0x14);
    }

    let delivered = Rc::new(RefCell::new(Vec::new()));
    for name in ["player_info_event", "connection_removed_event"] {
        let seen = delivered.clone();
        handler.subscribe_to_event(name, Box::new(move |event| {
            seen.borrow_mut().push(event.clone());
        }));
    }
    manager.borrow_mut().add_player(7, 100);
    #[cfg(not(feature = "player-build"))]
    {
        use std::panic::{catch_unwind, AssertUnwindSafe};
        assert!(catch_unwind(AssertUnwindSafe(|| manager.borrow_mut().take_outbox())).is_err());
        assert_eq!(manager.borrow().outbox_len(), 1);
    }
    let info = queue.borrow_mut().get_event().unwrap();
    assert_eq!(info.event(), Event::PlayerInfo);
    for (event, expected) in [
        (
            GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 3 }),
            Some(info),
        ),
        (
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 7 }),
            Some(GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
                connection_id: 100,
                reason: None,
            })),
        ),
        (
            GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 4 }),
            None,
        ),
    ] {
        queue.borrow_mut().add_event(event);
        handler.process_events();
        assert_eq!(&*delivered.take(), expected.as_slice());
        assert!(queue.borrow().is_empty());
    }
    assert_eq!(manager.borrow().get_player_connection_id(7), None);
    let weak = Rc::downgrade(&manager);
    drop(manager);
    assert!(weak.upgrade().is_none());
    queue.borrow_mut().add_event(GraphwarEvent::NewConnection(
        ge::NewConnectionEvent { connection_id: 5 },
    ));
    handler.process_events();
    assert!(delivered.borrow().is_empty());
}

#[test]
fn player_info_is_two_u32() {
    let (manager, _handler, queue) = bound();
    manager.borrow_mut().add_player(7, 100);
    let event = queue.borrow_mut().get_event().unwrap();
    let GraphwarEvent::PlayerInfo(payload) = &event else {
        panic!("{event:?}")
    };
    assert_eq!((payload.player_id, payload.connection_id), (7, 100));
    assert_eq!(size_of::<ge::PlayerInfoEvent>(), 8);
    let start = std::ptr::from_ref(&event).addr();
    assert_eq!(std::ptr::from_ref(&payload.player_id).addr() - start, 0x08);
    assert_eq!(std::ptr::from_ref(&payload.connection_id).addr() - start, 0x0c);
    let manager = manager.borrow();
    let map = std::ptr::from_ref(&manager.players).addr();
    assert_eq!(map - std::ptr::from_ref(&*manager).addr(), 0x18);
    assert_eq!(std::ptr::from_ref(manager.players.hasher()).addr() - map, 0x20);
    #[cfg(not(feature = "player-build"))]
    {
        use gw2_rebuild::_scaffold::re_meta::graphwar_player_manager::{
            PlayerInfo, PLAYER_INFO_CONNECTION_OFFSET, PLAYER_INFO_PLAYER_OFFSET,
            PLAYER_MAP_HASHER_OFFSET, PLAYER_MAP_OFFSET,
        };
        assert_eq!(PlayerInfo::PAYLOAD_SIZE, 8);
        assert_eq!(
            (PLAYER_INFO_PLAYER_OFFSET, PLAYER_INFO_CONNECTION_OFFSET),
            (0x08, 0x0c)
        );
        assert_eq!(PlayerInfo::tag_word(), 0x8000_0000_0000_000d);
        assert_eq!((PLAYER_MAP_OFFSET, PLAYER_MAP_HASHER_OFFSET), (0x18, 0x20));
    }
}

#[test]
fn add_player_writes_the_table() {
    let (manager, _handler, queue) = bound();
    let mut m = manager.borrow_mut();
    for connection_id in [100, 100, 200] {
        m.add_player(7, connection_id);
        assert_eq!(m.get_player_connection_id(7), Some(connection_id));
        m.send_all_info_events();
        let info = GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: 7,
            connection_id,
        });
        let events = take(&queue);
        assert_eq!(tags(&events), [Event::PlayerInfo; 2]);
        assert_eq!(events, [info.clone(), info]);
        assert_eq!(m.get_num_players(), 1);
    }
    assert!(m.get_players_from_connection(100).is_empty());
}

#[test]
fn only_the_last_player_needs_the_queue_after_erase() {
    use std::panic::{catch_unwind, AssertUnwindSafe};

    let (manager, _handler, queue) = bound();
    let mut players = manager.borrow_mut();
    let removed = |entity_id| GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id });
    let last = 0x8000_0009;
    let busy = queue.borrow();
    players.send_all_info_events();
    players.handle_entity_removed_event(&removed(0));
    players.players.extend([(last, u32::MAX), (0, u32::MAX)]);
    players.handle_entity_removed_event(&removed(0));
    assert_eq!(players.get_players_from_connection(u32::MAX), [last]);
    let failed = catch_unwind(AssertUnwindSafe(|| players.send_all_info_events()));
    assert!(failed.is_err());
    assert_eq!(players.get_player_connection_id(last), Some(u32::MAX));

    let failed = catch_unwind(AssertUnwindSafe(|| {
        players.handle_entity_removed_event(&removed(last));
    }));
    assert!(failed.is_err());
    assert!(players.is_empty());
    drop(busy);
    players.handle_entity_removed_event(&removed(last));
    assert!(take(&queue).is_empty());
}

#[test]
fn cascade_only_when_connection_is_empty() {
    let (manager, _handler, queue) = bound();
    let mut m = manager.borrow_mut();
    m.add_player(1, 100);
    m.add_player(2, 100);
    m.add_player(3, 200);
    let mut owned = m.get_players_from_connection(100);
    owned.sort_unstable();
    assert_eq!(owned, [1, 2]);
    assert_eq!(take(&queue).len(), 3);
    for (entity_id, expected) in [(1, None), (2, Some(100)), (3, Some(200)), (3, None)] {
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id,
        }));
        let events = take(&queue);
        let count = usize::from(expected.is_some());
        assert_eq!(
            tags(&events),
            vec![Event::ConnectionRemoved; count]
        );
        if let Some(id) = expected {
            let GraphwarEvent::ConnectionRemoved(payload) = &events[0] else {
                panic!("{events:?}")
            };
            assert_eq!(payload.connection_id, id);
            assert_eq!(payload.reason, None);
            assert_eq!(
                std::ptr::from_ref(&payload.connection_id).addr()
                    - std::ptr::from_ref(&events[0]).addr(),
                0x20
            );
        }
    }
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
            "player_info_event",
            Event::PlayerInfo,
            13,
            GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
                player_id: 1,
                connection_id: 1,
            }),
        ),
        (
            "connection_removed_event",
            Event::ConnectionRemoved,
            6,
            GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
                connection_id: 1,
                reason: None,
            }),
        ),
    ] {
        #[cfg(not(feature = "player-build"))]
        assert_eq!(Event::from_dispatch_name(name), Some(event));
        assert_eq!(event.wire_tag(), tag);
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
    #[cfg(not(feature = "player-build"))]
    {
        use gw2_rebuild::_scaffold::re_meta::graphwar_player_manager::{
            ConnectionRemoved, CONNECTION_REMOVED_ID_OFFSET, EVENT_CONNECTION_REMOVED,
            EVENT_PLAYER_INFO, SUBSCRIPTIONS,
        };
        assert_eq!(EVENT_PLAYER_INFO, Event::PlayerInfo as u16);
        assert_eq!(EVENT_CONNECTION_REMOVED, Event::ConnectionRemoved as u16);
        assert_eq!(SUBSCRIPTIONS[0].tag, Event::NewConnection as u16);
        assert_eq!(SUBSCRIPTIONS[1].tag, Event::EntityRemoved as u16);
        assert_eq!(ConnectionRemoved::tag_word(), 0x8000_0000_0000_0006);
        assert_eq!(CONNECTION_REMOVED_ID_OFFSET, 0x20);
        assert_eq!(ConnectionRemoved::NONE_MARKER, 0x8000_0000_0000_0000);
    }
}

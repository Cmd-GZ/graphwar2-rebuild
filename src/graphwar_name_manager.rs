//! Player display-name registry (`player_id -> String`) and `NameInfo` event broadcaster.

use crate::events::Event;

/// Event discriminant for `name_info_event`.
pub const EVENT_NAME_INFO: u16 = 60;
/// Event discriminant for `name_request_event`.
pub const EVENT_NAME_REQUEST: u16 = 59;
/// Event discriminant for `new_connection_event`.
pub const EVENT_NEW_CONNECTION: u16 = 5;
/// Event discriminant for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u16 = 14;

/// Byte offset of the `names` hash map within [`GraphwarNameManager`].
pub const NAME_MAP_OFFSET: usize = 0x18;
/// Byte offset of the hash map's `RandomState` relative to [`NAME_MAP_OFFSET`].
pub const NAME_MAP_HASHER_OFFSET: usize = 0x20;
/// Byte stride of each `(u32, String)` bucket entry in the name map.
pub const NAME_MAP_ENTRY_SIZE: usize = 0x20;
/// Total allocation size in bytes of `Rc<RefCell<GraphwarNameManager>>`.
pub const RC_BOX_SIZE: usize = 0x60;
/// Byte offset of `self_weak` within [`GraphwarNameManager`].
pub const SELF_WEAK_OFFSET: usize = 0x00;
/// Byte size of `RandomState` (two `u64` keys).
pub const HASHER_SIZE: usize = 0x10;

/// Byte offset of the `String` field within the `NameInfo` payload.
pub const NAME_INFO_STRING_OFFSET: usize = 0x00;
/// Byte offset of `player_id` within the `NameInfo` payload.
pub const NAME_INFO_PLAYER_OFFSET: usize = 0x18;

/// Event subscription descriptor.
#[derive(Debug, Clone, Copy)]
pub struct Subscription {
    /// Subscribed event dispatch name.
    pub name: &'static str,
    /// Wire/internal event discriminant.
    pub tag: u16,
    /// Handler method name on [`GraphwarNameManager`].
    pub handler: &'static str,
}

/// Subscriptions registered by [`GraphwarNameManager::new`].
pub const SUBSCRIPTIONS: [Subscription; 2] = [
    Subscription {
        name: "new_connection_event",
        tag: EVENT_NEW_CONNECTION,
        handler: "send_all_info_events",
    },
    Subscription {
        name: "entity_removed_event",
        tag: EVENT_ENTITY_REMOVED,
        handler: "handle_entity_removed_event",
    },
];

/// Payload layout of `name_info_event`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NameInfo {
    /// Player display name.
    pub name: String,
    /// Player entity ID.
    pub player_id: u32,
}

impl NameInfo {
    /// Event discriminant.
    pub const TAG: u16 = EVENT_NAME_INFO;
    /// Padded payload size in bytes (`String` + `u32` + alignment).
    pub const PAYLOAD_SIZE: usize = 0x20;
    /// Byte size of the `String` field.
    pub const STRING_SIZE: usize = 24;
    /// Full 64-bit tagged discriminant word.
    pub const fn tag_word() -> u64 {
        0x8000_0000_0000_0000 | EVENT_NAME_INFO as u64
    }
}

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

/// Stores player display names keyed by entity ID and broadcasts `NameInfo` updates.
#[repr(C)]
#[derive(Debug, Clone, Default)]
pub struct GraphwarNameManager {
    self_weak: Weak<RefCell<Self>>,
    pub(crate) event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    pub names: std::collections::HashMap<u32, String>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarNameManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarNameManager, names) == 0x18);
};

impl GraphwarNameManager {
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                container,
                names: Default::default(),
            })
        });
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let replay = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[0].name, Box::new(move |_| {
            WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
        }));
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[1].name, Box::new(move |event| {
            WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
        }));
    }

    /// Clones `name` into the name table and moves the original `String` into a `NameInfo` event.
    pub fn set_name(&mut self, player_id: u32, name: String) {
        self.names.insert(player_id, name.clone());
        self.event_queue.borrow_mut().add_event(GraphwarEvent::NameInfo(ge::NameInfoEvent {
            entity_id: player_id,
            name,
        }));
    }

    /// Broadcasts `NameInfo` for every currently registered player in hash-table iteration order.
    pub fn send_all_info_events(&mut self) {
        for (&entity_id, name) in &self.names {
            self.event_queue.borrow_mut().add_event(GraphwarEvent::NameInfo(ge::NameInfoEvent {
                entity_id,
                name: name.clone(),
            }));
        }
    }

    /// Removes a player's name entry upon receiving `EntityRemoved` without emitting any event.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!("expected EntityRemoved");
        };
        self.names.remove(entity_id);
    }

    /// Drains queued event tags from a standalone test instance.
    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.local_outbox().drain_tags()
    }

    pub(crate) fn local_outbox(&self) -> std::cell::RefMut<'_, GraphwarEventQueue> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut()
    }

    /// Returns the number of events currently queued in the associated event queue.
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }

    /// Returns a cloned copy of `player_id`'s name if present.
    pub fn get_name(&self, player_id: u32) -> Option<String> {
        self.names.get(&player_id).cloned()
    }

    /// Returns the number of registered player names.
    pub fn len(&self) -> usize {
        self.names.len()
    }

    /// Returns `true` if no player names are registered.
    pub fn is_empty(&self) -> bool {
        self.names.is_empty()
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_name_manager__inline_tests.rs"]
mod inline_tests;

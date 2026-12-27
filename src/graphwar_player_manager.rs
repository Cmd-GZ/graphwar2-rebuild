//! Player-to-connection ownership manager (`GraphwarPlayerManager`).
//! Tracks `player_id -> connection_id`, broadcasts `PlayerInfo`, and emits `ConnectionRemoved` when a connection loses its last player.

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::events::Event;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_player_manager::*;

/// Event discriminant for `player_info_event`.
pub const EVENT_PLAYER_INFO: u16 = 13;
/// Event discriminant for `connection_removed_event`.
pub const EVENT_CONNECTION_REMOVED: u16 = 6;
/// Event discriminant for `new_connection_event`.
pub const EVENT_NEW_CONNECTION: u16 = 5;
/// Event discriminant for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u16 = 14;

/// Event subscription descriptor registered during [`GraphwarPlayerManager::new`].
#[derive(Debug, Clone, Copy)]
pub struct Subscription {
    pub name: &'static str,
    pub tag: u16,
    pub handler: &'static str,
}

/// Event subscriptions installed by [`GraphwarPlayerManager::new`] in registration order.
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

/// Payload descriptor for `player_info_event`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PlayerInfo {
    pub player_id: u32,
    pub connection_id: u32,
}

impl PlayerInfo {
    /// Wire event discriminant.
    pub const TAG: u16 = EVENT_PLAYER_INFO;
    /// Payload size in bytes (two `u32` fields).
    pub const PAYLOAD_SIZE: usize = 8;
    /// Niche-encoded 64-bit discriminant word.
    pub const fn tag_word() -> u64 {
        0x8000_0000_0000_0000 | EVENT_PLAYER_INFO as u64
    }
}

/// Payload descriptor for a cascaded `connection_removed_event`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ConnectionRemoved {
    pub connection_id: u32,
}

impl ConnectionRemoved {
    /// Wire event discriminant.
    pub const TAG: u16 = EVENT_CONNECTION_REMOVED;
    /// Niche-encoded `None` sentinel for the optional `reason` field.
    pub const NONE_MARKER: u64 = 0x8000_0000_0000_0000;
    /// Niche-encoded 64-bit discriminant word.
    pub const fn tag_word() -> u64 {
        0x8000_0000_0000_0000 | EVENT_CONNECTION_REMOVED as u64
    }
}

/// Maintains the `player_id -> connection_id` map and synchronizes player and connection lifecycle events.
#[repr(C)]
#[derive(Debug, Clone, Default)]
pub struct GraphwarPlayerManager {
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    pub players: std::collections::HashMap<u32, u32>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarPlayerManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarPlayerManager, players) == 0x18);
};

impl GraphwarPlayerManager {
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
                players: Default::default(),
            })
        });
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let replay = self.self_weak.clone();
        handler.subscribe_to_event(
            SUBSCRIPTIONS[0].name,
            Box::new(move |_| {
                WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
            }),
        );
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(
            SUBSCRIPTIONS[1].name,
            Box::new(move |event| {
                WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
            }),
        );
    }

    /// Allocates a fresh unique player ID, registers it under `connection_id`, and queues `PlayerInfo`.
    pub fn add_new_player(&mut self, connection_id: u32) -> u32 {
        let player_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        self.add_player(player_id, connection_id);
        player_id
    }

    /// Registers `player_id` under `connection_id` and queues a `PlayerInfo` event.
    pub fn add_player(&mut self, player_id: u32, connection_id: u32) {
        self.players.insert(player_id, connection_id);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
                player_id,
                connection_id,
            }));
    }

    /// Replays `PlayerInfo` for every registered player in map iteration order.
    pub fn send_all_info_events(&mut self) {
        for (player_id, connection_id) in &self.players {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
                    player_id: *player_id,
                    connection_id: *connection_id,
                }));
        }
    }

    /// Removes `entity_id` from `players`; if its connection has no remaining players, emits `ConnectionRemoved`.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        let Some(connection_id) = self.players.remove(&entity_id) else {
            return;
        };
        let players = self.get_players_from_connection(connection_id);
        if players.is_empty() {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::ConnectionRemoved(
                    ge::ConnectionRemovedEvent {
                        connection_id,
                        reason: None,
                    },
                ));
        }
    }

    /// Drains queued event tags from a standalone test instance's private event queue.
    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.local_outbox().drain_tags()
    }

    pub(crate) fn local_outbox(&self) -> std::cell::RefMut<'_, GraphwarEventQueue> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut()
    }

    /// Returns the number of events currently queued in the shared event queue.
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }

    /// Returns an iterator over all registered player IDs.
    pub fn get_all_players(&self) -> std::collections::hash_map::Keys<'_, u32, u32> {
        self.players.keys()
    }

    /// Returns the number of registered players as `u32`, panicking on `u32` overflow.
    pub fn get_num_players(&self) -> u32 {
        self.players.len().try_into().unwrap()
    }

    /// Returns `true` if `entity_id` is a registered player.
    pub fn is_player(&self, entity_id: u32) -> bool {
        self.players.contains_key(&entity_id)
    }

    /// Returns the smallest `connection_id` among registered players (room leader).
    pub fn get_leader_connection_id(&self) -> Option<u32> {
        self.players.values().copied().min()
    }

    /// Returns the `connection_id` owning `player_id`.
    pub fn get_player_connection_id(&self, player_id: u32) -> Option<u32> {
        self.players.get(&player_id).copied()
    }

    /// Collects all player IDs belonging to `connection_id`.
    pub fn get_players_from_connection(&self, connection_id: u32) -> Vec<u32> {
        self.players
            .iter()
            .filter(|(_, c)| **c == connection_id)
            .map(|(p, _)| *p)
            .collect()
    }

    /// Returns the number of registered players.
    pub fn len(&self) -> usize {
        self.players.len()
    }

    /// Returns `true` if no players are registered.
    pub fn is_empty(&self) -> bool {
        self.players.is_empty()
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_player_manager__inline_tests.rs"]
mod inline_tests;

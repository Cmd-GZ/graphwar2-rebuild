//! Player-to-connection ownership manager (`GraphwarPlayerManager`).
//! Tracks `player_id -> connection_id`, broadcasts `PlayerInfo`, and emits `ConnectionRemoved` when a connection loses its last player.

use std::cell::RefCell;
use std::rc::{Rc, Weak};

#[cfg(all(test, not(feature = "player-build")))]
use crate::graphwar_event::Event;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_player_manager::*;

/// Maintains the `player_id -> connection_id` map and synchronizes player and connection lifecycle events.
#[repr(C)]
#[derive(Debug)]
#[cfg_attr(not(feature = "player-build"), derive(Clone, Default))]
pub struct GraphwarPlayerManager {
    pub(crate) self_weak: Weak<RefCell<Self>>,
    pub(crate) event_queue: Rc<RefCell<GraphwarEventQueue>>,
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
            "new_connection_event",
            Box::new(move |_| {
                WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
            }),
        );
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(
            "entity_removed_event",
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

//! Player ownership, initial synchronization and connection cleanup.

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

#[repr(C)]
#[derive(Debug)]
#[cfg_attr(not(feature = "player-build"), derive(Clone, Default))]
pub struct GraphwarPlayerManager {
    pub(crate) self_weak: Weak<RefCell<Self>>,
    pub(crate) event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    pub players: std::collections::HashMap<u32, u32>,
}

impl GraphwarPlayerManager {
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        let player_manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                container,
                players: Default::default(),
            })
        });
        player_manager.borrow_mut().subscribe_to_events_event_handler(handler);
        player_manager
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

    /// Assign a fresh ID to a player on this connection.
    pub fn add_new_player(&mut self, connection_id: u32) -> u32 {
        let player_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        self.add_player(player_id, connection_id);
        player_id
    }

    pub fn add_player(&mut self, player_id: u32, connection_id: u32) {
        self.players.insert(player_id, connection_id);
        self.event_queue.borrow_mut().add_event(GraphwarEvent::PlayerInfo(
            ge::PlayerInfoEvent { player_id, connection_id },
        ));
    }

    /// Count each player separately, even on a shared connection.
    /// The count must fit in the room info field.
    pub fn get_num_players(&self) -> u32 {
        self.players.len().try_into().unwrap()
    }

    pub fn get_all_players(&self) -> std::collections::hash_map::Keys<'_, u32, u32> {
        self.players.keys()
    }

    pub fn is_player(&self, entity_id: u32) -> bool {
        self.players.contains_key(&entity_id)
    }

    pub fn get_player_connection_id(&self, player_id: u32) -> Option<u32> {
        self.players.get(&player_id).copied()
    }

    pub fn send_all_info_events(&mut self) {
        for (player_id, connection_id) in &self.players {
            self.event_queue.borrow_mut().add_event(GraphwarEvent::PlayerInfo(
                ge::PlayerInfoEvent { player_id: *player_id, connection_id: *connection_id },
            ));
        }
    }

    /// The room leader owns the lowest connection ID in the table.
    pub fn get_leader_connection_id(&self) -> Option<u32> {
        self.players.values().copied().min()
    }

    /// Collects all player IDs belonging to `connection_id`.
    pub fn get_players_from_connection(&self, connection_id: u32) -> Vec<u32> {
        self.players
            .iter()
            .filter(|(_, c)| **c == connection_id)
            .map(|(p, _)| *p)
            .collect()
    }

    /// Only the last removal on a connection queues its disconnect.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        match *event {
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) => {
                if let Some(connection_id) = self.players.remove(&entity_id) {
                    let players = self.get_players_from_connection(connection_id);
                    if players.is_empty() {
                        let removed =
                            ge::ConnectionRemovedEvent { connection_id, reason: None };
                        self.event_queue.borrow_mut().add_event(GraphwarEvent::ConnectionRemoved(removed));
                    }
                }
            }
            _ => panic!(),
        }
    }

    /// Room advertisements narrow this count without checking for overflow.
    pub fn len(&self) -> usize {
        self.players.len()
    }

    /// Returns `true` if no players are registered.
    pub fn is_empty(&self) -> bool {
        self.players.is_empty()
    }
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarPlayerManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarPlayerManager, players) == 0x18);
};

#[cfg(all(test, not(feature = "player-build")))]
use crate::graphwar_event::Event;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_player_manager__inline_tests.rs"]
mod inline_tests;

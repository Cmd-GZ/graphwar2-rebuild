//! Tracks soldier-to-player ownership, replays ownership info to new connections,
//! and cascades player removal into `EntityRemoved` events for owned soldiers.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};

use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

/// Event names and byte lengths subscribed to by [`GraphwarSoldierManager::new`].
pub const SUBSCRIBED_EVENTS: [(&str, usize); 2] =
    [("new_connection_event", 20), ("entity_removed_event", 20)];

/// Standalone snapshot of an event emitted by [`GraphwarSoldierManager`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SoldierEvent {
    /// Ownership record `(soldier_id, player_id)`.
    SoldierInfo { first: u32, second: u32 },
    /// Cascaded soldier entity removal.
    EntityRemoved { entity_id: u32 },
}

impl SoldierEvent {
    /// Returns the internal event discriminant tag.
    pub const fn tag(&self) -> u64 {
        match self {
            SoldierEvent::SoldierInfo { .. } => 0x8000_0000_0000_000f,
            SoldierEvent::EntityRemoved { .. } => 0x8000_0000_0000_000e,
        }
    }

    /// Returns the payload size in bytes (excluding discriminant).
    pub const fn payload_len(&self) -> usize {
        4 * match self {
            SoldierEvent::SoldierInfo { .. } => 2,
            SoldierEvent::EntityRemoved { .. } => 1,
        }
    }
}

/// Manages `soldier_id -> player_id` ownership mappings and cascaded removals.
#[repr(C)]
#[derive(Debug, Clone, Default)]
pub struct GraphwarSoldierManager {
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    owners: HashMap<u32, u32>,
}

pub type SoldierTable = GraphwarSoldierManager;

const _: () = {
    assert!(std::mem::size_of::<GraphwarSoldierManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarSoldierManager, owners) == 0x18);
};

impl GraphwarSoldierManager {
    /// Creates a soldier manager and subscribes to `new_connection_event` and `entity_removed_event`.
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
                owners: Default::default(),
            })
        });
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let replay = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIBED_EVENTS[0].0, Box::new(move |_| {
            WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
        }));
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIBED_EVENTS[1].0, Box::new(move |event| {
            WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
        }));
    }

    /// Allocates a fresh unique entity ID, registers it under `player_id`, and returns the new ID.
    pub fn add_new_soldier(&mut self, player_id: u32) -> u32 {
        let soldier_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        self.add_soldier(soldier_id, player_id);
        soldier_id
    }

    /// Registers `soldier_id` as owned by `player_id` and enqueues a `SoldierInfo` event.
    pub fn add_soldier(&mut self, soldier_id: u32, player_id: u32) {
        self.owners.insert(soldier_id, player_id);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
                soldier_id,
                player_id,
            }));
    }

    /// Inserts or updates an ownership entry without emitting an event.
    pub fn set_silent(&mut self, soldier_id: u32, owner_id: u32) {
        self.owners.insert(soldier_id, owner_id);
    }

    /// Collects all soldier IDs belonging to `owner_id` in hash-table iteration order.
    pub fn get_soldiers_from_owner(&self, owner_id: u32) -> Vec<u32> {
        self.owners
            .iter()
            .filter(|(_, owner)| **owner == owner_id)
            .map(|(soldier, _)| *soldier)
            .collect()
    }

    /// Returns an iterator over all registered soldier IDs in hash-table iteration order.
    pub fn get_all_soldiers(&self) -> std::collections::hash_map::Keys<'_, u32, u32> {
        self.owners.keys()
    }

    /// Returns the player ID owning `soldier_id`, if registered.
    pub fn get_soldier_owner(&self, soldier_id: u32) -> Option<u32> {
        self.owners.get(&soldier_id).copied()
    }

    /// Iterates over `(soldier_id, owner_id)` pairs without enqueueing events.
    pub(crate) fn pairs(&self) -> impl Iterator<Item = (u32, u32)> + '_ {
        self.owners.iter().map(|(&id, &owner)| (id, owner))
    }

    /// Enqueues a `SoldierInfo` event for every registered soldier.
    pub fn send_all_info_events(&mut self) {
        for (soldier_id, player_id) in &self.owners {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
                    soldier_id: *soldier_id,
                    player_id: *player_id,
                }));
        }
    }

    /// Removes matching soldier or owner rows; emits `EntityRemoved` for each soldier whose owner was removed.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.owners.retain(|&soldier, owner| {
            if *owner == entity_id {
                self.event_queue
                    .borrow_mut()
                    .add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
                        entity_id: soldier,
                    }));
            }
            *owner != entity_id && soldier != entity_id
        });
    }

    /// Drains pending events from an isolated event queue for standalone testing.
    pub fn take_outbox(&mut self) -> Vec<SoldierEvent> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue
            .borrow_mut()
            .drain_entries()
            .into_iter()
            .map(|event| match event {
                GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
                    soldier_id,
                    player_id,
                }) => SoldierEvent::SoldierInfo {
                    first: soldier_id,
                    second: player_id,
                },
                GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) => {
                    SoldierEvent::EntityRemoved { entity_id }
                }
                _ => unreachable!(),
            })
            .collect()
    }

    /// Returns the number of queued events in the attached event queue.
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }

    /// Returns the number of registered soldiers.
    pub fn len(&self) -> usize {
        self.owners.len()
    }

    /// Returns whether no soldiers are registered.
    pub fn is_empty(&self) -> bool {
        self.owners.is_empty()
    }
}

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_soldier_manager::*;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_soldier_manager.rs"]
mod tests;

//! Entity liveness state, recorded death timestamps, and tick-indexed queued death buckets.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use crate::events::Event;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::weak_caller::WeakCaller;

/// Event names subscribed to by [`GraphwarLifeManager::new`] in registration order.
pub const SUBSCRIPTIONS: [&str; 3] = ["new_connection_event", "entity_removed_event", "tick_event"];

pub const NEW_CONNECTION_EVENT_TAG: u16 = Event::NewConnection.wire_tag();
pub const ENTITY_REMOVED_EVENT_TAG: u16 = Event::EntityRemoved.wire_tag();
pub const TICK_EVENT_TAG: u16 = Event::TickEvent.wire_tag();
pub const LIFE_INFO_TAG: u16 = Event::LifeInfo.wire_tag();
pub const LIFE_QUEUED_DEATH_TAG: u16 = Event::LifeQueuedDeath.wire_tag();

/// Thread-shared liveness and committed death-tick tables cloned by AI worker threads.
#[repr(C)]
#[derive(Debug, Default, Clone)]
pub struct GraphwarLifeData {
    /// Current alive flag per entity; unaffected by queued death notifications until committed.
    pub alive: HashMap<u32, bool>,
    /// Tick at which an entity actually died; cleared when `alive` is set without a death tick.
    pub actual_death_tick: HashMap<u32, u32>,
}

/// Manages entity liveness and commits queued deaths on matching tick events.
#[repr(C)]
#[derive(Debug, Default)]
pub struct GraphwarLifeManager {
    pub self_weak: Weak<RefCell<Self>>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub data: Arc<Mutex<GraphwarLifeData>>,
    pub pending_deaths: HashMap<u32, Vec<u32>>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarLifeManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarLifeManager, data) == 0x10);
    assert!(std::mem::offset_of!(GraphwarLifeManager, pending_deaths) == 0x18);
    assert!(std::mem::size_of::<GraphwarLifeData>() == 96);
    assert!(std::mem::offset_of!(GraphwarLifeData, actual_death_tick) == 0x30);
};

pub type LifeState = GraphwarLifeManager;

impl GraphwarLifeData {
    pub fn new() -> Self {
        Self {
            alive: HashMap::new(),
            actual_death_tick: HashMap::new(),
        }
    }

    /// Updates `alive` and either records `actual_tick` or clears any previous death timestamp.
    pub fn set(&mut self, soldier_id: u32, alive: bool, actual_tick: Option<u32>) {
        self.alive.insert(soldier_id, alive);
        if let Some(tick) = actual_tick {
            self.actual_death_tick.insert(soldier_id, tick);
        } else {
            self.actual_death_tick.remove(&soldier_id);
        }
    }

    pub fn get_alive(&self, soldier_id: u32) -> Option<bool> {
        self.alive.get(&soldier_id).copied()
    }

    pub fn get_death_tick(&self, soldier_id: u32) -> Option<u32> {
        self.actual_death_tick.get(&soldier_id).copied()
    }

    pub fn get_all_entities(&self) -> std::collections::hash_map::Keys<'_, u32, bool> {
        self.alive.keys()
    }
}

impl GraphwarLifeManager {
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                data: Arc::new(Mutex::new(GraphwarLifeData::new())),
                pending_deaths: HashMap::new(),
            })
        });
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let replay = self.self_weak.clone();
        handler.subscribe_to_event(
            SUBSCRIPTIONS[0],
            Box::new(move |_| {
                WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
            }),
        );
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(
            SUBSCRIPTIONS[1],
            Box::new(move |event| {
                WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
            }),
        );
        let tick = self.self_weak.clone();
        handler.subscribe_to_event(
            SUBSCRIPTIONS[2],
            Box::new(move |event| {
                WeakCaller::call(tick.clone(), Self::handle_tick_event, event);
            }),
        );
    }

    pub fn set(&mut self, soldier_id: u32, alive: bool, actual_tick: Option<u32>) {
        self.data
            .lock()
            .unwrap()
            .set(soldier_id, alive, actual_tick);
    }

    /// Removes and returns the committed death tick for `soldier_id` without touching `pending_deaths`.
    pub fn take_death_record(&mut self, soldier_id: u32) -> Option<u32> {
        self.data
            .lock()
            .unwrap()
            .actual_death_tick
            .remove(&soldier_id)
    }

    /// Compatibility alias for [`Self::take_death_record`].
    pub fn take_queued_death(&mut self, soldier_id: u32) -> Option<u32> {
        self.take_death_record(soldier_id)
    }

    /// Returns `(alive.len(), actual_death_tick.len())` from the shared [`GraphwarLifeData`].
    pub fn lens(&self) -> (usize, usize) {
        let data = self.data.lock().unwrap();
        (data.alive.len(), data.actual_death_tick.len())
    }

    /// Total number of queued death entries across all tick buckets, including duplicates.
    pub fn pending_count(&self) -> usize {
        self.pending_deaths.values().map(Vec::len).sum()
    }

    /// Checks whether `entity_id` is queued in any pending death bucket.
    pub fn has_pending_entity(&self, entity_id: u32) -> bool {
        self.pending_deaths
            .values()
            .any(|ids| ids.contains(&entity_id))
    }

    pub fn get_data(&self) -> Arc<Mutex<GraphwarLifeData>> {
        Arc::clone(&self.data)
    }

    pub fn is_death_queued(&self, entity_id: u32) -> bool {
        self.has_pending_entity(entity_id)
    }

    /// Updates liveness and emits a `LifeInfo` event after releasing the data mutex.
    pub fn set_alive(&mut self, entity_id: u32, alive: bool, death_tick: Option<u32>) {
        self.set(entity_id, alive, death_tick);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id, alive }));
    }

    /// Queues `soldier_id` to die at `death_tick` and emits `LifeQueuedDeath` without modifying `alive`.
    pub fn set_queued_death(&mut self, soldier_id: u32, death_tick: u32) {
        self.pending_deaths
            .entry(death_tick)
            .or_default()
            .push(soldier_id);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::LifeQueuedDeath(ge::LifeQueuedDeathEvent {
                entity_id: soldier_id,
                tick: death_tick,
            }));
    }

    /// Commits only the exact bucket for `tick`, preserving insertion order and duplicates.
    pub fn handle_tick(&mut self, tick: u32) -> Vec<u32> {
        let due = self.pending_deaths.remove(&tick).unwrap_or_default();
        for &id in &due {
            self.set_alive(id, false, Some(tick));
        }
        due
    }

    pub fn get_alive(&self, soldier_id: u32) -> Option<bool> {
        self.data.lock().unwrap().get_alive(soldier_id)
    }

    pub fn get_death_tick(&self, soldier_id: u32) -> Option<u32> {
        self.data.lock().unwrap().get_death_tick(soldier_id)
    }

    pub fn get_all_entities(&self) -> Vec<u32> {
        self.data.lock().unwrap().get_all_entities().copied().collect()
    }

    /// Removes `entity_id` from both shared data tables and all pending death buckets.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        {
            let mut data = self.data.lock().unwrap();
            data.alive.remove(entity_id);
            data.actual_death_tick.remove(entity_id);
        }
        for ids in self.pending_deaths.values_mut() {
            ids.retain(|id| id != entity_id);
        }
    }

    pub fn handle_tick_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::Tick(ge::TickEvent { current_tick }) = event else {
            panic!()
        };
        self.handle_tick(*current_tick);
    }

    /// Broadcasts `LifeInfo` for all currently tracked entities without replaying queued deaths.
    pub fn send_all_info_events(&mut self) {
        let data = self.data.lock().unwrap();
        for (&entity_id, &alive) in &data.alive {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::LifeInfo(ge::LifeInfoEvent {
                    entity_id,
                    alive,
                }));
        }
    }

    /// Drains local outbox event tags when used standalone without a live event pump.
    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.local_outbox().drain_tags()
    }

    pub(crate) fn local_outbox(&self) -> std::cell::RefMut<'_, GraphwarEventQueue> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut()
    }
}

/// Discriminant byte representing `Option<bool>::None` when an entity is absent from `alive`.
pub const MISSING_STATE: u8 = 2;

/// Turn-rotation liveness check: only `Some(true)` (odd low bit) counts as alive and able to fire.
pub const fn is_alive_byte(state: u8) -> bool {
    state & 1 != 0
}

/// Entity-ring draw gate: excludes only `Some(false)` (`0`), allowing `None` ([`MISSING_STATE`]).
pub const fn is_drawable_alive_byte(state: u8) -> bool {
    state != 0
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_life_manager__tests.rs"]
mod tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_life_manager__wiring_tests.rs"]
mod wiring_tests;

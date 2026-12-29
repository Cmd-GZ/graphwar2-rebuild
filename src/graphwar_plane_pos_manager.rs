//! Manages entity positions and radii (`PosDef`) on the game plane, broadcasts
//! `PosInfo` updates, and removes entries on `EntityRemoved` events.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use crate::graphwar_event::{self as ge, Event, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;

/// Wire tag emitted by `set_position` and `send_all_info_events` (`pos_info_event`).
pub const POS_INFO_EVENT_TAG: u16 = Event::PosInfo.wire_tag();

/// Event names subscribed to by [`GraphwarPlanePosManager::new`].
pub const SUBSCRIBED: [&str; 2] = ["new_connection_event", "entity_removed_event"];

/// World-space position and collision radius of a placed entity.
#[derive(Debug, Clone, Copy, Default, PartialEq)]
#[repr(C)]
pub struct PosDef {
    pub pos_x: f64,
    pub pos_y: f64,
    pub radius: f64,
}

const _: () = {
    assert!(std::mem::size_of::<PosDef>() == 24);
    assert!(std::mem::offset_of!(PosDef, pos_y) == 8);
    assert!(std::mem::offset_of!(PosDef, radius) == 16);
};

impl From<[f64; 3]> for PosDef {
    fn from([pos_x, pos_y, radius]: [f64; 3]) -> Self {
        Self { pos_x, pos_y, radius }
    }
}

impl From<PosDef> for [f64; 3] {
    fn from(p: PosDef) -> Self {
        [p.pos_x, p.pos_y, p.radius]
    }
}

/// Thread-safe inner position table shared with background shot and AI workers.
#[derive(Debug, Default, Clone)]
pub struct GraphwarPlanePosData {
    /// Mapping from entity ID to `(pos_x, pos_y, radius)`.
    pub positions: HashMap<u32, PosDef>,
}

impl GraphwarPlanePosData {
    /// Creates an empty position table.
    pub fn new() -> Self {
        Self { positions: HashMap::new() }
    }

    /// Looks up the position and radius of `id`.
    pub fn get_position(&self, id: u32) -> Option<PosDef> {
        self.positions.get(&id).copied()
    }

    /// Iterates over all `(entity_id, PosDef)` entries in hash-table order.
    pub fn get_all_positions(&self) -> std::collections::hash_map::Iter<'_, u32, PosDef> {
        self.positions.iter()
    }
}

/// Position manager coordinating shared entity coordinates and `PosInfo` event broadcasts.
#[repr(C)] #[derive(Debug)]
pub struct GraphwarPlanePosManager {
    /// Weak self-reference captured by event handler callbacks.
    pub self_weak: Weak<RefCell<GraphwarPlanePosManager>>,
    /// Shared outgoing event queue.
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    /// Mutex-guarded entity position map shared across threads.
    pub data: Arc<Mutex<GraphwarPlanePosData>>,
}

const _: () = assert!(std::mem::size_of::<GraphwarPlanePosManager>() == 24);
const _: () = assert!(std::mem::size_of::<GraphwarPlanePosData>() == 48);
const _: () = assert!(std::mem::size_of::<HashMap<u32, PosDef>>() == 48);
const _: () = assert!(std::mem::offset_of!(GraphwarPlanePosManager, self_weak) == 0x00);
const _: () = assert!(std::mem::offset_of!(GraphwarPlanePosManager, event_queue) == 0x08);
const _: () = assert!(std::mem::offset_of!(GraphwarPlanePosManager, data) == 0x10);

impl GraphwarPlanePosManager {
    /// Clones a handle to the shared thread-safe position table.
    pub fn get_data(&self) -> Arc<Mutex<GraphwarPlanePosData>> {
        Arc::clone(&self.data)
    }

    /// Creates a position manager and subscribes to `new_connection_event` and `entity_removed_event`.
    pub fn new(
        handler: &mut crate::graphwar_event_handler::GraphwarEventHandler,
        queue: Rc<RefCell<GraphwarEventQueue>>,
    ) -> Rc<RefCell<Self>> {
        let manager = Self::with_queue(queue);
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(
        &mut self,
        handler: &mut crate::graphwar_event_handler::GraphwarEventHandler,
    ) {
        let replay = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIBED[0], Box::new(move |_| {
            crate::weak_caller::WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
        }));
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIBED[1], Box::new(move |event| {
            crate::weak_caller::WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
        }));
    }

    /// Creates a standalone position manager without registering event subscriptions.
    pub fn with_queue(event_queue: Rc<RefCell<GraphwarEventQueue>>) -> Rc<RefCell<Self>> {
        Rc::new_cyclic(|weak: &Weak<RefCell<Self>>| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                data: Arc::new(Mutex::new(GraphwarPlanePosData::new())),
            })
        })
    }

    pub(crate) fn clear_positions(&mut self) {
        self.data.lock().unwrap().positions.clear();
    }

    /// Updates `id` to `pos`, releases the table lock, and enqueues a `PosInfo` event.
    pub fn set_position(&self, id: u32, pos: PosDef) {
        let info = ge::PosInfoEvent {
            entity_id: id,
            pos_x: pos.pos_x,
            pos_y: pos.pos_y,
            radius: pos.radius,
        };
        self.data.lock().unwrap().positions.insert(id, pos);
        self.event_queue.borrow_mut().add_event(GraphwarEvent::PosInfo(info));
    }

    /// Returns the position of `id`, if present.
    pub fn get_position(&self, id: u32) -> Option<PosDef> {
        #[cfg(all(test, not(feature = "player-build")))]
        crate::graphwar_level_manager::tests::position_read(self, id);
        self.data.lock().unwrap().get_position(id)
    }

    /// Collects all positioned entity IDs in hash-table iteration order.
    pub fn get_all_positions(&self) -> Vec<u32> {
        self.data.lock().unwrap().get_all_positions().map(|(&id, _)| id).collect()
    }

    /// Returns all positioned entity IDs sorted in ascending order for deterministic snapshots.
    pub fn get_all_positions_sorted(&self) -> Vec<u32> {
        let mut ids = self.get_all_positions();
        ids.sort_unstable();
        ids
    }

    /// Returns `(entity_id, [pos_x, pos_y, radius])` tuples sorted by ascending entity ID.
    pub fn positions_sorted(&self) -> Vec<(u32, [f64; 3])> {
        self.get_all_positions_sorted()
            .into_iter()
            .filter_map(|id| self.get_position(id).map(|pos| (id, pos.into())))
            .collect()
    }

    /// Snapshots all entity IDs, re-queries each entry, and enqueues a `PosInfo` event if still present.
    pub fn send_all_info_events(&mut self) {
        for id in self.get_all_positions() {
            if let Some(pos) = self.get_position(id) {
                self.event_queue.borrow_mut().add_event(GraphwarEvent::PosInfo(ge::PosInfoEvent {
                    entity_id: id,
                    pos_x: pos.pos_x,
                    pos_y: pos.pos_y,
                    radius: pos.radius,
                }));
            }
        }
    }

    /// Removes the position entry for an `EntityRemoved` event without emitting new events.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        let mut data = self.data.lock().unwrap();
        let key = entity_id;
        data.positions.remove(&key);
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_plane_pos_manager.rs"]
mod tests;

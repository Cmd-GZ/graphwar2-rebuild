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
    pub positions: HashMap<u32, PosDef>,
}

/// Position manager coordinating shared entity coordinates and `PosInfo` event broadcasts.
#[repr(C)]
#[derive(Debug)]
pub struct GraphwarPlanePosManager {
    pub self_weak: Weak<RefCell<GraphwarPlanePosManager>>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub data: Arc<Mutex<GraphwarPlanePosData>>,
}

const _: () = {
    assert!(std::mem::size_of::<PosDef>() == 24);
    assert!(std::mem::offset_of!(PosDef, pos_y) == 8);
    assert!(std::mem::offset_of!(PosDef, radius) == 16);
};

const _: () = assert!(std::mem::size_of::<GraphwarPlanePosManager>() == 24);
const _: () = assert!(std::mem::size_of::<GraphwarPlanePosData>() == 48);
const _: () = assert!(std::mem::size_of::<HashMap<u32, PosDef>>() == 48);

const _: () = assert!(std::mem::offset_of!(GraphwarPlanePosManager, self_weak) == 0x00);
const _: () = assert!(std::mem::offset_of!(GraphwarPlanePosManager, event_queue) == 0x08);
const _: () = assert!(std::mem::offset_of!(GraphwarPlanePosManager, data) == 0x10);

impl GraphwarPlanePosManager {
    /// Wire the callbacks only after the cyclic allocation is initialized.
    pub fn new(
        handler: &mut crate::graphwar_event_handler::GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
    ) -> Rc<RefCell<Self>> {
        let plane_pos_manager = Rc::new_cyclic(|weak: &Weak<RefCell<Self>>| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                data: Arc::new(Mutex::new(GraphwarPlanePosData::new())),
            })
        });
        plane_pos_manager.borrow_mut().subscribe_to_events_event_handler(handler);
        plane_pos_manager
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

    pub fn get_data(&self) -> Arc<Mutex<GraphwarPlanePosData>> {
        Arc::clone(&self.data)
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
    pub fn get_position(&self, id: u32) -> Option<PosDef> {
        #[cfg(all(test, not(feature = "player-build")))] crate::graphwar_level_manager::tests::position_read(self, id);
        self.data.lock().unwrap().get_position(id)
    }

    pub fn get_all_positions(&self) -> Vec<u32> {
        self.data.lock().unwrap().get_all_positions().map(|(&id, _)| id).collect()
    }

    pub(crate) fn clear_all_positions(&mut self) {
        self.data.lock().unwrap().positions.clear();
    }

    /// Snapshot IDs, then fetch each row again under its own lock.
    pub fn send_all_info_events(&mut self) {
        for id in self.get_all_positions() {
            // Entries can disappear after the snapshot.
            if let Some(PosDef { pos_x, pos_y, radius }) = self.get_position(id) {
                let info = ge::PosInfoEvent { entity_id: id, pos_x, pos_y, radius };
                self.event_queue.borrow_mut().add_event(GraphwarEvent::PosInfo(info));
            }
        }
    }

    /// Read the ID first, then copy the removal key while holding the lock.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        match *event {
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) => {
                self.data.lock().unwrap().positions.remove(&{ entity_id });
            }
            _ => panic!(),
        }
    }
}

impl GraphwarPlanePosData {
    pub fn new() -> Self {
        Self { positions: HashMap::new() }
    }

    pub fn get_position(&self, id: u32) -> Option<PosDef> {
        self.positions.get(&id).copied()
    }

    pub fn get_all_positions(&self) -> std::collections::hash_map::Iter<'_, u32, PosDef> {
        self.positions.iter()
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_plane_pos_manager.rs"]
mod tests;

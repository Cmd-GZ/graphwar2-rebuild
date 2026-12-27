//! Entity cosmetic appearance manager (`GraphwarGraphicsManager`).
//! Maps entity IDs to skin, face, and hat asset names, broadcasts graphics info events, and removes entries on entity deletion.

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_graphics_manager::*;

/// Stores per-entity skin, face, and hat names and synchronizes them via the shared event queue.
#[repr(C)]
#[derive(Debug, Clone, Default)]
pub struct GraphwarGraphicsManager {
    pub(crate) self_weak: Weak<RefCell<Self>>,
    pub(crate) event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    pub skins: std::collections::HashMap<u32, String>,
    pub faces: std::collections::HashMap<u32, String>,
    pub hats: std::collections::HashMap<u32, String>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarGraphicsManager>() == 168);
    assert!(std::mem::offset_of!(GraphwarGraphicsManager, skins) == 0x18);
};

impl GraphwarGraphicsManager {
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
                skins: Default::default(),
                faces: Default::default(),
                hats: Default::default(),
            })
        });
        manager
            .borrow_mut()
            .subscribe_to_events_event_handler(handler);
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

    pub fn set_skin_graphics(&mut self, entity_id: u32, name: String) {
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
                entity_id,
                graphics_str: name.clone(),
            }));
        self.skins.insert(entity_id, name);
    }

    pub fn set_face_graphics(&mut self, entity_id: u32, name: String) {
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent {
                entity_id,
                graphics_str: name.clone(),
            }));
        self.faces.insert(entity_id, name);
    }

    pub fn set_hat_graphics(&mut self, entity_id: u32, name: String) {
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent {
                entity_id,
                graphics_str: name.clone(),
            }));
        self.hats.insert(entity_id, name);
    }

    /// Replays all skin, face, and hat entries to the event queue in category order.
    pub fn send_all_info_events(&mut self) {
        for (entity_id, name) in &self.skins {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
                    entity_id: *entity_id,
                    graphics_str: name.as_str().to_owned(),
                }));
        }
        for (entity_id, name) in &self.faces {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent {
                    entity_id: *entity_id,
                    graphics_str: name.as_str().to_owned(),
                }));
        }
        for (entity_id, name) in &self.hats {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent {
                    entity_id: *entity_id,
                    graphics_str: name.as_str().to_owned(),
                }));
        }
    }

    /// Removes `entity_id` from all three tables on `EntityRemoved`, panicking on unexpected event variants.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.skins.remove(&entity_id);
        self.faces.remove(&entity_id);
        self.hats.remove(&entity_id);
    }

    /// Looks up the skin asset name for `entity_id`.
    pub fn get_skin_graphics(&self, entity_id: u32) -> Option<&String> {
        self.skins.get(&entity_id)
    }

    /// Looks up the face asset name for `entity_id`.
    pub fn get_face_graphics(&self, entity_id: u32) -> Option<&String> {
        self.faces.get(&entity_id)
    }

    /// Looks up the hat asset name for `entity_id` (an empty string is a valid entry).
    pub fn get_hat_graphics(&self, entity_id: u32) -> Option<&String> {
        self.hats.get(&entity_id)
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_graphics_manager__inline_tests.rs"]
mod inline_tests;

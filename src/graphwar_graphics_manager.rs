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

/// Event discriminant for `skin_graphics_info_event`.
pub const EVENT_SKIN_GRAPHICS_INFO: u16 = 51;
/// Event discriminant for `face_graphics_info_event`.
pub const EVENT_FACE_GRAPHICS_INFO: u16 = 53;
/// Event discriminant for `hat_graphics_info_event`.
pub const EVENT_HAT_GRAPHICS_INFO: u16 = 55;
/// Event discriminant for `new_connection_event`.
pub const EVENT_NEW_CONNECTION: u16 = 5;
/// Event discriminant for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u16 = 14;

/// Cosmetic layer category managed by [`GraphwarGraphicsManager`].
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum GraphicsKind {
    /// Entity skin sprite (`SkinGraphicsInfo`).
    Skin,
    /// Entity face sprite (`FaceGraphicsInfo`).
    Face,
    /// Entity hat sprite (`HatGraphicsInfo`).
    Hat,
}

impl GraphicsKind {
    /// Returns the wire event tag for this cosmetic category.
    pub const fn tag(self) -> u16 {
        match self {
            GraphicsKind::Skin => EVENT_SKIN_GRAPHICS_INFO,
            GraphicsKind::Face => EVENT_FACE_GRAPHICS_INFO,
            GraphicsKind::Hat => EVENT_HAT_GRAPHICS_INFO,
        }
    }

    /// Returns the snake_case event subscription name.
    pub const fn event_name(self) -> &'static str {
        match self {
            GraphicsKind::Skin => "skin_graphics_info_event",
            GraphicsKind::Face => "face_graphics_info_event",
            GraphicsKind::Hat => "hat_graphics_info_event",
        }
    }

    /// Returns the corresponding [`crate::events::Event`] variant.
    pub const fn event(self) -> crate::events::Event {
        match self {
            GraphicsKind::Skin => crate::events::Event::SkinGraphicsInfo,
            GraphicsKind::Face => crate::events::Event::FaceGraphicsInfo,
            GraphicsKind::Hat => crate::events::Event::HatGraphicsInfo,
        }
    }

    /// Returns the byte offset of this category's `HashMap` inside [`GraphwarGraphicsManager`].
    pub const fn map_offset(self) -> usize {
        match self {
            GraphicsKind::Skin => 0x18,
            GraphicsKind::Face => 0x48,
            GraphicsKind::Hat => 0x78,
        }
    }

    /// Byte offset of `entity_id` inside the in-memory event representation.
    pub const ID_OFFSET: usize = 0x20;

    /// All three cosmetic categories in `send_all_info_events` replay order (`Skin`, `Face`, `Hat`).
    pub const ALL: [GraphicsKind; 3] = [GraphicsKind::Skin, GraphicsKind::Face, GraphicsKind::Hat];

    /// Returns the niche-encoded 64-bit discriminant word for this event variant.
    pub const fn tag_bits(self) -> u64 {
        0x8000_0000_0000_0033u64
            + match self {
                GraphicsKind::Skin => 0,
                GraphicsKind::Face => 2,
                GraphicsKind::Hat => 4,
            }
    }
}

/// Event subscription descriptor registered during [`GraphwarGraphicsManager::new`].
#[derive(Debug, Clone, Copy)]
pub struct Subscription {
    pub name: &'static str,
    pub tag: u16,
    pub handler: &'static str,
}

/// Event subscriptions installed by [`GraphwarGraphicsManager::new`] in registration order.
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

/// Stores per-entity skin, face, and hat names and synchronizes them via the shared event queue.
#[repr(C)]
#[derive(Debug, Clone, Default)]
pub struct GraphwarGraphicsManager {
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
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

    /// Drains queued event tags from a standalone test instance's private event queue.
    pub fn take_outbox(&mut self) -> Vec<crate::events::Event> {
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

    fn emit(&self, kind: GraphicsKind, entity_id: u32, name: &str) {
        let mut queue = self.event_queue.borrow_mut();
        let graphics_str = name.to_owned();
        let event = match kind {
            GraphicsKind::Skin => GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
                entity_id,
                graphics_str,
            }),
            GraphicsKind::Face => GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent {
                entity_id,
                graphics_str,
            }),
            GraphicsKind::Hat => GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent {
                entity_id,
                graphics_str,
            }),
        };
        queue.add_event(event);
    }

    fn table_mut(&mut self, kind: GraphicsKind) -> &mut std::collections::HashMap<u32, String> {
        match kind {
            GraphicsKind::Skin => &mut self.skins,
            GraphicsKind::Face => &mut self.faces,
            GraphicsKind::Hat => &mut self.hats,
        }
    }

    /// Returns a shared reference to the table for `kind`.
    pub fn table(&self, kind: GraphicsKind) -> &std::collections::HashMap<u32, String> {
        match kind {
            GraphicsKind::Skin => &self.skins,
            GraphicsKind::Face => &self.faces,
            GraphicsKind::Hat => &self.hats,
        }
    }

    /// Queues a cloned graphics info event first, then moves `name` into the corresponding table.
    #[inline]
    pub(crate) fn set_graphics(&mut self, kind: GraphicsKind, entity_id: u32, name: String) {
        self.emit(kind, entity_id, &name);
        self.table_mut(kind).insert(entity_id, name);
    }

    pub fn set_skin_graphics(&mut self, entity_id: u32, name: String) {
        self.set_graphics(GraphicsKind::Skin, entity_id, name);
    }

    pub fn set_face_graphics(&mut self, entity_id: u32, name: String) {
        self.set_graphics(GraphicsKind::Face, entity_id, name);
    }

    pub fn set_hat_graphics(&mut self, entity_id: u32, name: String) {
        self.set_graphics(GraphicsKind::Hat, entity_id, name);
    }

    /// Replays all skin, face, and hat entries to the event queue in category order.
    pub fn send_all_info_events(&mut self) {
        for kind in GraphicsKind::ALL {
            for (&id, name) in self.table(kind) {
                self.emit(kind, id, name);
            }
        }
    }

    /// Removes `entity_id` from all three tables on `EntityRemoved`, panicking on unexpected event variants.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        for kind in GraphicsKind::ALL {
            self.table_mut(kind).remove(entity_id);
        }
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

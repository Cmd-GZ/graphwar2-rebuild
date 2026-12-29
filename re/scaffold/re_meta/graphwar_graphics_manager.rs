//! Reverse-engineering audit metadata for `graphwar_graphics_manager`.

use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_graphics_manager::GraphwarGraphicsManager;

pub const SELF_WEAK_OFFSET: usize = 0x00;
pub const EVENT_QUEUE_OFFSET: usize = 0x08;
pub const CONTAINER_WEAK_OFFSET: usize = 0x10;
pub const HEADER_SIZE: usize = 0x18;
pub const MAP_STRIDE: usize = 0x30;
pub const MAP_ITEMS_OFFSET: usize = 0x18;
pub const MAP_HASHER_OFFSET: usize = 0x20;
pub const NAME_OFFSET: usize = 0x08;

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

    /// Returns the corresponding [`crate::_scaffold::events::Event`] variant.
    pub const fn event(self) -> crate::_scaffold::events::Event {
        match self {
            GraphicsKind::Skin => crate::_scaffold::events::Event::SkinGraphicsInfo,
            GraphicsKind::Face => crate::_scaffold::events::Event::FaceGraphicsInfo,
            GraphicsKind::Hat => crate::_scaffold::events::Event::HatGraphicsInfo,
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

impl GraphwarGraphicsManager {
    /// Drains queued event tags from a standalone test instance's private event queue.
    pub fn take_outbox(&mut self) -> Vec<crate::_scaffold::events::Event> {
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

    /// Returns a shared reference to the table for `kind`.
    pub fn table(&self, kind: GraphicsKind) -> &std::collections::HashMap<u32, String> {
        match kind {
            GraphicsKind::Skin => &self.skins,
            GraphicsKind::Face => &self.faces,
            GraphicsKind::Hat => &self.hats,
        }
    }
}

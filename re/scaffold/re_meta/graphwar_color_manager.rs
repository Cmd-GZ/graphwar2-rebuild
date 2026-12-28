//! Color layout, subscription descriptors and test projections.

pub use crate::_scaffold::rng::SeqRng;
use crate::graphwar_color_manager::{GraphwarColor, GraphwarColorManager};
use crate::graphwar_event::{ColorInfoEvent, Event};
use crate::graphwar_event_queue::GraphwarEventQueue;

/// Event discriminant for `color_info_event`.
pub const EVENT_COLOR_INFO: u16 = 61;
/// Event discriminant for `new_connection_event`.
pub const EVENT_NEW_CONNECTION: u16 = 5;
/// Event discriminant for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u16 = 14;

/// Byte offset of `self_weak` within [`GraphwarColorManager`].
pub const SELF_WEAK_OFFSET: usize = 0x00;
/// Byte offset of `event_queue` within [`GraphwarColorManager`].
pub const EVENT_QUEUE_OFFSET: usize = 0x08;
/// Byte offset of `container` within [`GraphwarColorManager`].
pub const CONTAINER_WEAK_OFFSET: usize = 0x10;
/// Byte size of the three-pointer manager header preceding the hash maps.
pub const HEADER_SIZE: usize = 0x18;
/// Byte offset of the `used` color map within [`GraphwarColorManager`].
pub const USED_MAP_OFFSET: usize = std::mem::offset_of!(GraphwarColorManager, used);
/// Byte offset of `used`'s `RandomState` relative to [`USED_MAP_OFFSET`].
pub const USED_MAP_HASHER_OFFSET: usize = 0x20;
/// Byte offset of the `pools` color map within [`GraphwarColorManager`].
pub const POOL_MAP_OFFSET: usize = std::mem::offset_of!(GraphwarColorManager, pools);
/// Byte offset of `pools`'s `RandomState` relative to [`POOL_MAP_OFFSET`].
pub const POOL_MAP_HASHER_OFFSET: usize = 0x20;

/// Byte offset of `entity_id` within the `ColorInfo` payload.
pub const COLOR_INFO_ENTITY_OFFSET: usize = std::mem::offset_of!(ColorInfoEvent, entity_id);
/// Byte offset of the red channel within the `ColorInfo` payload.
pub const COLOR_INFO_R_OFFSET: usize = std::mem::offset_of!(ColorInfoEvent, color.r);
/// Byte offset of the green channel within the `ColorInfo` payload.
pub const COLOR_INFO_G_OFFSET: usize = std::mem::offset_of!(ColorInfoEvent, color.g);
/// Byte offset of the blue channel within the `ColorInfo` payload.
pub const COLOR_INFO_B_OFFSET: usize = std::mem::offset_of!(ColorInfoEvent, color.b);

/// Event subscription descriptor.
#[derive(Debug, Clone, Copy)]
pub struct Subscription {
    /// Subscribed event dispatch name.
    pub name: &'static str,
    /// Wire/internal event discriminant.
    pub tag: u16,
    /// Handler method name on [`GraphwarColorManager`].
    pub handler: &'static str,
}

/// Subscriptions registered by [`GraphwarColorManager::new`].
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

/// Payload layout of `color_info_event`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ColorInfo {
    /// Entity (player) ID.
    pub entity_id: u32,
    /// Assigned RGB color.
    pub color: GraphwarColor,
}

impl ColorInfo {
    /// Event discriminant.
    pub const TAG: u16 = EVENT_COLOR_INFO;
    /// Padded payload size in bytes (`u32` + 3-byte color + 1-byte alignment).
    pub const PAYLOAD_SIZE: usize = std::mem::size_of::<ColorInfoEvent>();
    /// Full 64-bit tagged discriminant word.
    pub const fn tag_word() -> u64 {
        0x8000_0000_0000_0000 | EVENT_COLOR_INFO as u64
    }
}

impl GraphwarColor {
    /// Struct size in bytes.
    pub const SIZE: usize = std::mem::size_of::<Self>();
    /// Serialized field names in declaration order.
    pub const FIELD_NAMES: [&'static str; 3] = ["r", "g", "b"];

    /// Unpacks an RGB color from `r | (g << 8) | (b << 16)`.
    pub const fn from_u32(v: u32) -> Self {
        Self {
            r: (v & 0xff) as u8,
            g: ((v >> 8) & 0xff) as u8,
            b: ((v >> 16) & 0xff) as u8,
        }
    }

    /// Returns `(r, g, b)` as a tuple.
    pub const fn triple(self) -> (u8, u8, u8) {
        (self.r, self.g, self.b)
    }
}

impl GraphwarColorManager {
    /// Drains queued event tags from a standalone test instance.
    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.local_outbox().drain_tags()
    }

    pub(crate) fn local_outbox(&self) -> std::cell::RefMut<'_, GraphwarEventQueue> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut()
    }

    /// Returns the number of events currently queued in the associated event queue.
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }
}

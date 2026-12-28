//! Reference layout, subscription descriptors and standalone test helpers.

use crate::graphwar_event::{self as ge, Event};
use crate::graphwar_name_manager::GraphwarNameManager;

/// Event discriminant for `name_info_event`.
pub const EVENT_NAME_INFO: u16 = 60;
/// Event discriminant for `name_request_event`.
pub const EVENT_NAME_REQUEST: u16 = 59;
/// Event discriminant for `new_connection_event`.
pub const EVENT_NEW_CONNECTION: u16 = 5;
/// Event discriminant for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u16 = 14;

/// Byte offset of the `names` hash map within [`GraphwarNameManager`].
pub const NAME_MAP_OFFSET: usize = std::mem::offset_of!(GraphwarNameManager, names);
/// Byte offset of the hash map's `RandomState` relative to [`NAME_MAP_OFFSET`].
pub const NAME_MAP_HASHER_OFFSET: usize = 0x20;
/// Byte stride of each `(u32, String)` bucket entry in the name map.
pub const NAME_MAP_ENTRY_SIZE: usize = std::mem::size_of::<(u32, String)>();
/// Total allocation size in bytes of `Rc<RefCell<GraphwarNameManager>>`.
pub const RC_BOX_SIZE: usize = 0x60;
/// Byte offset of `self_weak` within [`GraphwarNameManager`].
pub const SELF_WEAK_OFFSET: usize = std::mem::offset_of!(GraphwarNameManager, self_weak);
/// Byte size of `RandomState` (two `u64` keys).
pub const HASHER_SIZE: usize = std::mem::size_of::<std::hash::RandomState>();

/// Byte offset of the `String` field within the `NameInfo` payload.
pub const NAME_INFO_STRING_OFFSET: usize = std::mem::offset_of!(ge::NameInfoEvent, name);
/// Byte offset of `player_id` within the `NameInfo` payload.
pub const NAME_INFO_PLAYER_OFFSET: usize = std::mem::offset_of!(ge::NameInfoEvent, entity_id);

/// Event subscription descriptor.
#[derive(Debug, Clone, Copy)]
pub struct Subscription {
    /// Subscribed event dispatch name.
    pub name: &'static str,
    /// Wire/internal event discriminant.
    pub tag: u16,
    /// Handler method name on [`GraphwarNameManager`].
    pub handler: &'static str,
}

/// Subscriptions registered by [`GraphwarNameManager::new`].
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

/// Offline projection of `name_info_event`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NameInfo {
    /// Player display name.
    pub name: String,
    /// Player entity ID.
    pub player_id: u32,
}

impl NameInfo {
    /// Event discriminant.
    pub const TAG: u16 = EVENT_NAME_INFO;
    /// Padded payload size in bytes (`String` + `u32` + alignment).
    pub const PAYLOAD_SIZE: usize = std::mem::size_of::<ge::NameInfoEvent>();
    /// Byte size of the `String` field.
    pub const STRING_SIZE: usize = std::mem::size_of::<String>();
    /// Full 64-bit tagged discriminant word.
    pub const fn tag_word() -> u64 {
        0x8000_0000_0000_0000 | EVENT_NAME_INFO as u64
    }
}

impl GraphwarNameManager {
    /// Drains queued event tags from a standalone test instance.
    pub fn take_outbox(&mut self) -> Vec<Event> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut().drain_tags()
    }

    /// Returns the number of events currently queued in the associated event queue.
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }

    /// Returns the number of registered player names.
    pub fn len(&self) -> usize {
        self.names.len()
    }

    /// Returns `true` if no player names are registered.
    pub fn is_empty(&self) -> bool {
        self.names.is_empty()
    }
}

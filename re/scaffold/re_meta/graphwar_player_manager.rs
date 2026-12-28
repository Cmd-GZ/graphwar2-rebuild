//! Reference layout, subscription descriptors and standalone test helpers.

use crate::graphwar_event::{self as ge, Event};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_player_manager::GraphwarPlayerManager;

pub const PLAYER_MAP_OFFSET: usize = std::mem::offset_of!(GraphwarPlayerManager, players);
pub const PLAYER_MAP_HASHER_OFFSET: usize = 0x20;
pub const PLAYER_INFO_PLAYER_OFFSET: usize =
    size_of::<u64>() + std::mem::offset_of!(ge::PlayerInfoEvent, player_id);
pub const PLAYER_INFO_CONNECTION_OFFSET: usize =
    size_of::<u64>() + std::mem::offset_of!(ge::PlayerInfoEvent, connection_id);
pub const CONNECTION_REMOVED_ID_OFFSET: usize =
    size_of::<u64>() + std::mem::offset_of!(ge::ConnectionRemovedEvent, connection_id);
pub const CONNECTION_REMOVED_NONE_MARKER: u64 = 0x8000_0000_0000_0000;

/// Event discriminant for `player_info_event`.
pub const EVENT_PLAYER_INFO: u16 = 13;
/// Event discriminant for `connection_removed_event`.
pub const EVENT_CONNECTION_REMOVED: u16 = 6;
/// Event discriminant for `new_connection_event`.
pub const EVENT_NEW_CONNECTION: u16 = 5;
/// Event discriminant for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u16 = 14;

/// Event subscription descriptor registered during [`GraphwarPlayerManager::new`].
#[derive(Debug, Clone, Copy)]
pub struct Subscription {
    pub name: &'static str,
    pub tag: u16,
    pub handler: &'static str,
}

/// Event subscriptions installed by [`GraphwarPlayerManager::new`] in registration order.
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

/// Payload descriptor for `player_info_event`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PlayerInfo {
    pub player_id: u32,
    pub connection_id: u32,
}

impl PlayerInfo {
    /// Wire event discriminant.
    pub const TAG: u16 = EVENT_PLAYER_INFO;
    /// Payload size in bytes (two `u32` fields).
    pub const PAYLOAD_SIZE: usize = size_of::<ge::PlayerInfoEvent>();
    /// Niche-encoded 64-bit discriminant word.
    pub const fn tag_word() -> u64 {
        0x8000_0000_0000_0000 | EVENT_PLAYER_INFO as u64
    }
}

/// Payload descriptor for a cascaded `connection_removed_event`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ConnectionRemoved {
    pub connection_id: u32,
}

impl ConnectionRemoved {
    /// Wire event discriminant.
    pub const TAG: u16 = EVENT_CONNECTION_REMOVED;
    /// Niche-encoded `None` sentinel for the optional `reason` field.
    pub const NONE_MARKER: u64 = CONNECTION_REMOVED_NONE_MARKER;
    /// Niche-encoded 64-bit discriminant word.
    pub const fn tag_word() -> u64 {
        0x8000_0000_0000_0000 | EVENT_CONNECTION_REMOVED as u64
    }
}

impl GraphwarPlayerManager {
    /// Drains queued event tags from a standalone test instance's private event queue.
    pub fn take_outbox(&mut self) -> Vec<Event> {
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
}

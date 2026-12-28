//! Reference layout, subscription descriptors and standalone test helpers.

use crate::graphwar_event::{self as ge, Event};
use crate::graphwar_rank_manager::GraphwarRankManager;

/// Discriminant tag for `rank_info_event`.
pub const EVENT_RANK_INFO: u16 = 67;
/// Discriminant tag for `rank_request_event` (originated by `GraphwarLocalPlayerManager`).
pub const EVENT_RANK_REQUEST: u16 = 66;
/// Discriminant tag for `new_connection_event`.
pub const EVENT_NEW_CONNECTION: u16 = 5;
/// Discriminant tag for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u16 = 14;

/// Byte offset of the `ranks` map within `GraphwarRankManager`.
pub const RANK_MAP_OFFSET: usize = std::mem::offset_of!(GraphwarRankManager, ranks);
/// Byte offset of the map's `RandomState` hasher relative to the map base.
pub const RANK_MAP_HASHER_OFFSET: usize = 0x20;

/// Payload byte offset of the `Option<u32>` presence flag in `RankInfo`.
pub const RANK_INFO_FLAG_OFFSET: usize = 0x08;
/// Payload byte offset of the rank value in `RankInfo`.
pub const RANK_INFO_VALUE_OFFSET: usize = 0x0c;
/// Payload byte offset of `player_id` in `RankInfo`.
pub const RANK_INFO_PLAYER_OFFSET: usize = 0x10;
/// Presence flag value written when broadcasting an active rank entry.
pub const RANK_INFO_FLAG_SET: u32 = 1;

/// Event subscription descriptor registered during `GraphwarRankManager::new`.
#[derive(Debug, Clone, Copy)]
pub struct Subscription {
    /// Event channel name.
    pub name: &'static str,
    /// Wire event discriminant.
    pub tag: u16,
    /// Handler method name.
    pub handler: &'static str,
}

/// Subscriptions registered by `GraphwarRankManager::new`.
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

/// In-memory layout projection of a `rank_info_event` payload (`flag == 0` leaves `rank` undefined).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RankInfo {
    /// `1` when a rank is present, `0` when cleared.
    pub flag: u32,
    /// Numeric rank value.
    pub rank: u32,
    /// Target player entity ID.
    pub player_id: u32,
}

impl RankInfo {
    /// Event discriminant tag.
    pub const TAG: u16 = EVENT_RANK_INFO;
    /// Payload size in bytes (three `u32` words).
    pub const PAYLOAD_SIZE: usize = std::mem::size_of::<ge::RankInfoEvent>();

    /// Returns the tagged header word for `RankInfo`.
    pub const fn tag_word() -> u64 {
        0x8000_0000_0000_0000 | EVENT_RANK_INFO as u64
    }

    /// Returns the raw `(flag, rank, player_id)` word triple in payload order.
    pub const fn triple(&self) -> (u32, u32, u32) {
        (self.flag, self.rank, self.player_id)
    }
}

/// Legacy diagnostic discriminant representing `Some(_)` (runtime APIs take `Option<u32>`).
pub const SET_RANK_INSERT: u32 = 1;

impl GraphwarRankManager {
    /// Drains queued event tags in standalone unit tests.
    pub fn take_outbox(&mut self) -> Vec<Event> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut().drain_tags()
    }

    /// Returns the number of events currently waiting in the shared outbox.
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }

    /// Returns the number of players with stored ranks.
    pub fn len(&self) -> usize {
        self.ranks.len()
    }

    /// Returns `true` if no ranks are currently stored.
    pub fn is_empty(&self) -> bool {
        self.ranks.is_empty()
    }
}

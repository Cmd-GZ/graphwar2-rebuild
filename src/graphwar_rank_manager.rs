//! Player rank registry (`GraphwarRankManager`) mapping player entity IDs to rank tiers
//! and broadcasting `RankInfo` events on updates and new connections.

use crate::events::Event;

/// Discriminant tag for `rank_info_event`.
pub const EVENT_RANK_INFO: u16 = 67;
/// Discriminant tag for `rank_request_event` (originated by `GraphwarLocalPlayerManager`).
pub const EVENT_RANK_REQUEST: u16 = 66;
/// Discriminant tag for `new_connection_event`.
pub const EVENT_NEW_CONNECTION: u16 = 5;
/// Discriminant tag for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u16 = 14;

/// Byte offset of the `ranks` map within `GraphwarRankManager`.
pub const RANK_MAP_OFFSET: usize = 0x18;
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
    pub const PAYLOAD_SIZE: usize = 12;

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

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

/// Tracks active player ranks and emits `RankInfo` synchronization events.
#[repr(C)]
#[derive(Debug, Clone, Default)]
pub struct GraphwarRankManager {
    self_weak: Weak<RefCell<Self>>,
    pub(crate) event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    pub ranks: std::collections::HashMap<u32, u32>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarRankManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarRankManager, ranks) == 0x18);
};

impl GraphwarRankManager {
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
                ranks: Default::default(),
            })
        });
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let replay = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[0].name, Box::new(move |_| {
            WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
        }));
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[1].name, Box::new(move |event| {
            WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
        }));
    }

    /// Inserts or removes a player's rank and unconditionally queues a `RankInfo` event.
    pub fn set_rank(&mut self, player_id: u32, rank: Option<u32>) {
        if let Some(value) = rank {
            self.ranks.insert(player_id, value);
        } else {
            self.ranks.remove(&player_id);
        }
        self.event_queue.borrow_mut().add_event(GraphwarEvent::RankInfo(ge::RankInfoEvent {
            entity_id: player_id,
            rank,
        }));
    }

    /// Replays `RankInfo` events for all currently stored entries in map iteration order.
    pub fn send_all_info_events(&mut self) {
        for (entity_id, rank) in &self.ranks {
            self.event_queue.borrow_mut().add_event(GraphwarEvent::RankInfo(ge::RankInfoEvent {
                entity_id: *entity_id,
                rank: Some(*rank),
            }));
        }
    }

    /// Removes the rank entry for a despawned entity without emitting a `RankInfo` event.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.ranks.remove(&entity_id);
    }

    /// Drains queued event tags in standalone unit tests.
    pub fn take_outbox(&mut self) -> Vec<Event> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut().drain_tags()
    }

    /// Returns the number of events currently waiting in the shared outbox.
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }

    /// Looks up the stored rank for `player_id`, including rank `0`.
    pub fn get_rank(&self, player_id: u32) -> Option<u32> {
        self.ranks.get(&player_id).copied()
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

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_rank_manager__inline_tests.rs"]
mod inline_tests;

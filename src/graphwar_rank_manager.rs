//! Player rank registry (`GraphwarRankManager`) mapping player entity IDs to rank tiers

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_rank_manager::*;

/// Tracks active player ranks and emits `RankInfo` synchronization events.
#[repr(C)]
#[derive(Debug)]
#[cfg_attr(not(feature = "player-build"), derive(Clone, Default))]
pub struct GraphwarRankManager {
    pub(crate) self_weak: Weak<RefCell<Self>>,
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
        handler.subscribe_to_event("new_connection_event", Box::new(move |_| {
            WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
        }));
        let removed = self.self_weak.clone();
        handler.subscribe_to_event("entity_removed_event", Box::new(move |event| {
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

    /// Looks up the stored rank for `player_id`, including rank `0`.
    pub fn get_rank(&self, player_id: u32) -> Option<u32> {
        self.ranks.get(&player_id).copied()
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_rank_manager__inline_tests.rs"]
mod inline_tests;

//! Player display-name registry (`player_id -> String`) and `NameInfo` event broadcaster.

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_name_manager::*;

/// Stores player display names keyed by entity ID and broadcasts `NameInfo` updates.
#[repr(C)]
#[derive(Debug)]
#[cfg_attr(not(feature = "player-build"), derive(Clone, Default))]
pub struct GraphwarNameManager {
    pub(crate) self_weak: Weak<RefCell<Self>>,
    pub(crate) event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    pub names: std::collections::HashMap<u32, String>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarNameManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarNameManager, names) == 0x18);
};

impl GraphwarNameManager {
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
                names: Default::default(),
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

    /// Clones `name` into the name table and moves the original `String` into a `NameInfo` event.
    pub fn set_name(&mut self, player_id: u32, name: String) {
        self.names.insert(player_id, name.clone());
        self.event_queue.borrow_mut().add_event(GraphwarEvent::NameInfo(ge::NameInfoEvent {
            entity_id: player_id,
            name,
        }));
    }

    /// Broadcasts `NameInfo` for every currently registered player in hash-table iteration order.
    pub fn send_all_info_events(&mut self) {
        for (entity_id, name) in &self.names {
            self.event_queue.borrow_mut().add_event(GraphwarEvent::NameInfo(ge::NameInfoEvent {
                entity_id: *entity_id,
                name: name.clone(),
            }));
        }
    }

    /// Removes a player's name entry upon receiving `EntityRemoved` without emitting any event.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!();
        };
        self.names.remove(&entity_id);
    }

    /// Returns a cloned copy of `player_id`'s name if present.
    pub fn get_name(&self, player_id: u32) -> Option<String> {
        self.names.get(&player_id).cloned()
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_name_manager__inline_tests.rs"]
mod inline_tests;

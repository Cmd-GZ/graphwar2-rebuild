//! Entity death-effect registry (`GraphwarEntityEffectManager`) mapping spawned entity IDs
//! to their `EffectType` (`Death`, `Spark`, or `Ash`) and broadcasting `EntityEffectInfo` events.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};

use crate::graphwar_effect_manager::EffectType;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_entity_effect_manager::*;

/// Skin prefix identifying bot players whose soldiers emit `EffectType::Ash` on death.
pub const BOT_SKIN_PREFIX: &str = "bot_";

/// Stores per-entity death effect types and synchronizes them across connections.
#[repr(C)]
#[derive(Debug)]
#[cfg_attr(not(feature = "player-build"), derive(Default))]
pub struct GraphwarEntityEffectManager {
    pub(crate) self_weak: Weak<RefCell<Self>>,
    pub(crate) event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    effects: HashMap<u32, EffectType>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarEntityEffectManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarEntityEffectManager, effects) == 0x18);
};

impl GraphwarEntityEffectManager {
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
                effects: Default::default(),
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

    /// Queues an `EntityEffectInfo` event and records `effect_type` for `entity_id`.
    pub fn set_entity_effect(&mut self, entity_id: u32, effect_type: EffectType) {
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent {
                entity_id,
                effect_type,
            }));
        self.effects.insert(entity_id, effect_type);
    }

    /// Looks up the registered effect type for `entity_id`.
    pub fn get_entity_effect(&self, entity_id: u32) -> Option<EffectType> {
        self.effects.get(&entity_id).copied()
    }

    pub fn len(&self) -> usize {
        self.effects.len()
    }

    pub fn is_empty(&self) -> bool {
        self.effects.is_empty()
    }

    /// Removes the effect registration when an `EntityRemoved` event arrives.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.effects.remove(&entity_id);
    }

    /// Replays `EntityEffectInfo` events for all currently registered entities in map iteration order.
    pub fn send_all_info_events(&mut self) {
        for (entity_id, effect_type) in &self.effects {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent {
                    entity_id: *entity_id,
                    effect_type: *effect_type,
                }));
        }
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_entity_effect_manager__event_flow_tests.rs"]
mod event_flow_tests;

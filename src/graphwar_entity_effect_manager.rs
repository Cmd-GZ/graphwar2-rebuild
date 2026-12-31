//! Death effects by entity ID.

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::graphwar_effect_manager::EffectType;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

#[repr(C)]
#[derive(Debug)]
#[cfg_attr(not(feature = "player-build"), derive(Default))]
pub struct GraphwarEntityEffectManager {
    pub(crate) self_weak: Weak<RefCell<Self>>,
    pub(crate) event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    effects: std::collections::HashMap<u32, EffectType>,
}

impl GraphwarEntityEffectManager {
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        let entity_effect_manager = Rc::new_cyclic(|weak| RefCell::new(Self {
            self_weak: weak.clone(),
            event_queue,
            container,
            effects: Default::default(),
        }));
        entity_effect_manager.borrow_mut().subscribe_to_events_event_handler(handler);
        entity_effect_manager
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

    pub fn set_entity_effect(&mut self, entity_id: u32, effect_type: EffectType) {
        self.event_queue.borrow_mut().add_event(GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent {
            entity_id,
            effect_type,
        }));
        self.effects.insert(entity_id, effect_type);
    }

    /// Send the active effects to a new connection in map iteration order.
    pub fn send_all_info_events(&mut self) {
        for (entity_id, effect_type) in &self.effects {
            self.event_queue.borrow_mut().add_event(GraphwarEvent::EntityEffectInfo(
                ge::EntityEffectInfoEvent { entity_id: *entity_id, effect_type: *effect_type },
            ));
        }
    }

    /// Copy the ID before the table lookup.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let entity_id = match *event {
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) => entity_id,
            _ => panic!(),
        };
        self.effects.remove(&entity_id);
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
}

/// Skin prefix identifying bot players whose soldiers emit `EffectType::Ash` on death.
pub const BOT_SKIN_PREFIX: &str = "bot_";

const _: () = {
    assert!(std::mem::size_of::<GraphwarEntityEffectManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarEntityEffectManager, effects) == 0x18);
};

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_entity_effect_manager__event_flow_tests.rs"]
mod event_flow_tests;

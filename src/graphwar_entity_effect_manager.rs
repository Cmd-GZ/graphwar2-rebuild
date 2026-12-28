//! Entity death-effect registry (`GraphwarEntityEffectManager`) mapping spawned entity IDs
//! to their `EffectType` (`Death`, `Spark`, or `Ash`) and broadcasting `EntityEffectInfo` events.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};

use crate::graphwar_effect_manager::EffectType;
use crate::graphwar_event::{self as ge, Event, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

/// Event channel names subscribed by `GraphwarEntityEffectManager::new`.
pub const SUBSCRIPTIONS: [&str; 2] = ["new_connection_event", "entity_removed_event"];

/// Wire discriminant tag for `entity_removed_event`.
pub const ENTITY_REMOVED_TAG: u16 = Event::EntityRemoved.wire_tag();

/// Wire discriminant tag for `EntityEffectInfo`.
pub const ENTITY_EFFECT_INFO_TAG: u16 = Event::EntityEffectInfo.wire_tag();

/// Skin prefix identifying bot players whose soldiers emit `EffectType::Ash` on death.
pub const BOT_SKIN_PREFIX: &str = "bot_";

/// Skin identifier assigned to campaign target entities.
pub const TARGET_SKIN: &str = "target";

/// Payload projection of an `EntityEffectInfo` event.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EntityEffectInfo {
    pub entity_id: u32,
    pub effect_type: EffectType,
}

impl EntityEffectInfo {
    /// Wire discriminant tag for `EntityEffectInfo`.
    pub const TAG: u16 = ENTITY_EFFECT_INFO_TAG;
}

/// Stores per-entity death effect types and synchronizes them across connections.
#[repr(C)]
#[derive(Debug, Default)]
pub struct GraphwarEntityEffectManager {
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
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
        handler.subscribe_to_event(SUBSCRIPTIONS[0], Box::new(move |_| {
            WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
        }));
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[1], Box::new(move |event| {
            WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
        }));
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
        self.get(entity_id)
    }

    /// Looks up the registered effect type for `entity_id`.
    pub fn get(&self, entity_id: u32) -> Option<EffectType> {
        self.effects.get(&entity_id).copied()
    }

    /// Registers a newly spawned soldier: `bot_` skins use `EffectType::Ash`, all others `EffectType::Death`.
    pub fn register_soldier(&mut self, entity_id: u32, skin: Option<&str>) {
        let ty = match skin {
            Some(s) if s.starts_with(BOT_SKIN_PREFIX) => EffectType::Ash,
            _ => EffectType::Death,
        };
        self.set_entity_effect(entity_id, ty);
    }

    /// Registers a newly spawned target entity with `EffectType::Spark`.
    pub fn register_target(&mut self, entity_id: u32) {
        self.set_entity_effect(entity_id, EffectType::Spark);
    }

    /// Upgrades an existing entity's effect to `EffectType::Ash` when a `bot_` skin arrives after spawn.
    pub fn apply_skin_graphics(&mut self, entity_id: u32, graphics_str: &str) -> bool {
        if !graphics_str.starts_with(BOT_SKIN_PREFIX) {
            return false;
        }
        self.set_entity_effect(entity_id, EffectType::Ash);
        true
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

    /// Resolves the effect emitted when `entity_id` dies (`None` emits no death effect).
    pub fn death_effect_of(&self, entity_id: u32) -> Option<EffectType> {
        self.get(entity_id)
    }

    /// Drains queued event tags in standalone unit tests.
    #[cfg(not(feature = "player-build"))]
    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.local_outbox().drain_tags()
    }

    #[cfg(not(feature = "player-build"))]
    pub(crate) fn local_outbox(&self) -> std::cell::RefMut<'_, GraphwarEventQueue> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut()
    }

    /// Returns the number of events currently waiting in the shared outbox.
    #[cfg(not(feature = "player-build"))]
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_entity_effect_manager__event_flow_tests.rs"]
mod event_flow_tests;

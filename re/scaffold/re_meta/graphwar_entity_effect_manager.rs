//! Offline entity-effect projections and replay helpers.

use crate::graphwar_effect_manager::EffectType;
use crate::graphwar_entity_effect_manager::{GraphwarEntityEffectManager, BOT_SKIN_PREFIX};
use crate::graphwar_event::Event;
use crate::graphwar_event_queue::GraphwarEventQueue;

/// Event channel names subscribed by `GraphwarEntityEffectManager::new`.
pub const SUBSCRIPTIONS: [&str; 2] = ["new_connection_event", "entity_removed_event"];

/// Wire discriminant tag for `entity_removed_event`.
pub const ENTITY_REMOVED_TAG: u16 = Event::EntityRemoved.wire_tag();

/// Wire discriminant tag for `EntityEffectInfo`.
pub const ENTITY_EFFECT_INFO_TAG: u16 = Event::EntityEffectInfo.wire_tag();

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

impl GraphwarEntityEffectManager {
    /// Read an entry for a standalone analysis.
    pub fn get(&self, entity_id: u32) -> Option<EffectType> {
        self.get_entity_effect(entity_id)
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

    /// Resolves the effect emitted when `entity_id` dies (`None` emits no death effect).
    pub fn death_effect_of(&self, entity_id: u32) -> Option<EffectType> {
        self.get(entity_id)
    }

    /// Drains queued event tags in standalone unit tests.
    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.local_outbox().drain_tags()
    }

    pub(crate) fn local_outbox(&self) -> std::cell::RefMut<'_, GraphwarEventQueue> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut()
    }

    /// Returns the number of events currently waiting in the shared outbox.
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }
}

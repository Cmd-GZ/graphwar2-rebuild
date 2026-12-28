//! Wire names and effect snapshots for research callers.

use crate::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
use crate::graphwar_event::Event;
use crate::graphwar_event_queue::GraphwarEventQueue;

/// Wire variant names for [`EffectType`] in discriminant order (`0..=3`).
pub const EFFECT_TYPE_VARIANTS: [&str; 4] =
    ["ExplosionEffect", "DeathEffect", "SparkEffect", "AshEffect"];

impl EffectType {
    /// Wire variant string (`"ExplosionEffect"`, etc.).
    pub const fn name(self) -> &'static str {
        EFFECT_TYPE_VARIANTS[self as usize]
    }
}

/// Snapshot of an `EffectInfo` payload.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct EffectInfo {
    pub pos_x: f64,
    pub pos_y: f64,
    pub effect_id: u32,
    pub start_tick: u32,
    pub effect_type: EffectType,
}

impl EffectInfo {
    /// Wire discriminant for `EffectInfo`.
    pub const TAG: u16 = Event::EffectInfo.wire_tag();
}

impl GraphwarEffectManager {
    pub const SUBSCRIPTION: &'static str = "tick_event";

    /// Reconstruct an [`EffectInfo`] snapshot for `effect_id` if still active.
    pub fn last_effect_info(&self, effect_id: u32) -> Option<EffectInfo> {
        let d = self.get_effect(effect_id)?;
        Some(EffectInfo {
            pos_x: d.pos_x,
            pos_y: d.pos_y,
            effect_id,
            start_tick: d.start_tick,
            effect_type: d.effect_type,
        })
    }

    /// Drain queued event tags when detached for standalone tests.
    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.local_outbox().drain_tags()
    }

    pub(crate) fn local_outbox(&self) -> std::cell::RefMut<'_, GraphwarEventQueue> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut()
    }

    /// Number of pending events in the attached queue.
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }
}

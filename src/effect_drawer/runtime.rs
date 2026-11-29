//! Typed bridge for the recovered drawer's pending-ID Vec and group HashMap.
//! Original operations: process 0xc0040, pending predicate 0x126610,
//! tick receiver 0xbfd00; see fixtures/windows_effect_construction.json.
//! This is a semantic state model, not the original Rc/RefCell or HashMap ABI.

use std::collections::HashMap;
use super::{particles::EffectGroup, Vec2D, TICK_DELTA_SECONDS};
use crate::graphwar_effect_manager::{EffectType, GraphwarEffectManager};

pub struct GroupEntry {
    pub kind: EffectType,
    pub data: EffectGroup,
}

#[derive(Default)]
pub struct EffectRuntime {
    pub groups: HashMap<u32, GroupEntry>,
    pub pending: Vec<u32>,
    /// Controls the live tick bridge; explicit diagnostic stepping is separate.
    pub shared_clock: bool,
    /// Adapter notification for the independent original audio deadline gate
    /// (AudioControl 0xd077a), never conditional on visual-group retention.
    audio_pending: Vec<(u32, u32)>,
    pub actual_tick_steps: u64,
}

impl EffectRuntime {
    pub fn enqueue(&mut self, id: u32, source_tick: u32) {
        self.pending.push(id);
        self.audio_pending.push((id, source_tick));
    }

    pub fn process<F, R>(&mut self, now: u32, paused: bool,
        manager: &GraphwarEffectManager, mut obstacle: F, mut uniform: R)
    where F: FnMut(Vec2D) -> bool, R: FnMut() -> f64 {
        let groups = &mut self.groups;
        self.pending.retain(|id| {
            let Some(info) = manager.get(*id) else { return true };
            if now < info.start_tick { return true; }
            let mut data = EffectGroup::new(Vec2D::new(info.pos_x, info.pos_y),
                info.effect_type, info.start_tick, &mut uniform);
            data.step_effect(now, f64::from(now - info.start_tick) / 60.0, &mut obstacle);
            groups.insert(*id, GroupEntry { kind: info.effect_type, data });
            false
        });
        if !paused { self.groups.retain(|_, group| group.data.is_retained_at(now)); }
    }

    /// One call for one actual TickEvent, including forced replay ticks. No
    /// synthetic counter-range catch-up: TickReply can legitimately move back.
    pub fn on_tick<F>(&mut self, now: u32, mut obstacle: F)
    where F: FnMut(Vec2D) -> bool {
        if !self.shared_clock { return; }
        self.actual_tick_steps += 1;
        for group in self.groups.values_mut() {
            group.data.step_effect(now, TICK_DELTA_SECONDS, &mut obstacle);
        }
    }

    pub fn take_started(&mut self, now: u32) -> Vec<u32> {
        let mut ready = Vec::new();
        self.audio_pending.retain(|&(id, source_tick)| {
            if now < source_tick { true } else { ready.push(id); false }
        });
        ready
    }

    pub fn insert_local<R>(&mut self, id: u32, center: Vec2D,
        kind: EffectType, tick: u32, uniform: R)
    where R: FnMut() -> f64 {
        self.groups.insert(id, GroupEntry {
            kind, data: EffectGroup::new(center, kind, tick, uniform),
        });
    }

    pub fn clear(&mut self) {
        self.groups.clear();
        self.pending.clear();
        self.audio_pending.clear();
    }
}

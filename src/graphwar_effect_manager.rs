//! Transient visual effect registry, `EffectInfo` broadcast, and 3600-tick expiration.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};

use crate::graphwar_event::{self as ge, Event, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

/// Wire variant names for [`EffectType`] in discriminant order (`0..=3`).
pub const EFFECT_TYPE_VARIANTS: [&str; 4] = [
    "ExplosionEffect",
    "DeathEffect",
    "SparkEffect",
    "AshEffect",
];

/// Transient visual effect kind serialized as a string enum on the wire.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[repr(u8)]
pub enum EffectType {
    /// Shot impact explosion.
    #[serde(rename = "ExplosionEffect")]
    Explosion = 0,
    /// Standard soldier death effect.
    #[serde(rename = "DeathEffect")]
    Death = 1,
    /// Spark effect used for targets.
    #[serde(rename = "SparkEffect")]
    Spark = 2,
    /// Ash disintegration effect.
    #[serde(rename = "AshEffect")]
    Ash = 3,
}

impl EffectType {
    /// Return the `u8` discriminant matching declaration order.
    pub const fn code(self) -> u8 {
        self as u8
    }

    /// Look up [`EffectType`] from its `u8` discriminant (`0..=3`).
    pub const fn from_code(code: u8) -> Option<EffectType> {
        match code {
            0 => Some(EffectType::Explosion),
            1 => Some(EffectType::Death),
            2 => Some(EffectType::Spark),
            3 => Some(EffectType::Ash),
            _ => None,
        }
    }

    /// Wire variant string (`"ExplosionEffect"`, etc.).
    pub const fn name(self) -> &'static str {
        EFFECT_TYPE_VARIANTS[self as usize]
    }
}

/// Lifetime of a registered effect entry in ticks (60 seconds at 60 Hz).
pub const EFFECT_LIFETIME_TICKS: u32 = 3600;

/// Stored state for a single active effect entry.
#[derive(Debug, Clone, Copy, PartialEq)]
#[repr(C)]
pub struct EffectState {
    pub pos_x: f64,
    pub pos_y: f64,
    pub start_tick: u32,
    pub effect_type: EffectType,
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

/// Stores active transient effects and purges expired entries on each tick.
#[repr(C)]
#[derive(Debug, Default)]
pub struct GraphwarEffectManager {
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    effects: HashMap<u32, EffectState>,
}

const _: () = {
    assert!(std::mem::size_of::<EffectState>() == 24);
    assert!(std::mem::offset_of!(EffectState, pos_y) == 8);
    assert!(std::mem::offset_of!(EffectState, start_tick) == 16);
    assert!(std::mem::offset_of!(EffectState, effect_type) == 20);
    assert!(std::mem::size_of::<GraphwarEffectManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarEffectManager, effects) == 0x18);
};

impl GraphwarEffectManager {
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
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let tick = self.self_weak.clone();
        handler.subscribe_to_event(Self::SUBSCRIPTION, Box::new(move |_| {
            WeakCaller::call_0(tick.clone(), Self::tick);
        }));
    }

    pub const SUBSCRIPTION: &'static str = "tick_event";

    /// Remove effects whose `start_tick + EFFECT_LIFETIME_TICKS` has reached the current tick.
    pub fn tick(&mut self) {
        let clock = GraphwarModuleContainer::get_module_wk::<
            crate::graphwar_tick_handler::GraphwarTickHandler,
        >(&self.container)
        .unwrap();
        let now = clock.borrow().current_tick();
        self.effects
            .retain(|_, state| state.start_tick.wrapping_add(EFFECT_LIFETIME_TICKS) > now);
    }

    /// Allocate a fresh effect ID, register the effect, and broadcast `EffectInfo`.
    pub fn add_new_effect(
        &mut self,
        pos: (f64, f64),
        effect_type: EffectType,
        start_tick: u32,
    ) -> u32 {
        let effect_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        self.add_effect(effect_id, pos, effect_type, start_tick);
        effect_id
    }

    /// Register an effect under `effect_id` and queue an `EffectInfo` event.
    pub fn add_effect(
        &mut self,
        effect_id: u32,
        pos: (f64, f64),
        effect_type: EffectType,
        start_tick: u32,
    ) {
        self.effects.insert(
            effect_id,
            EffectState {
                pos_x: pos.0,
                pos_y: pos.1,
                start_tick,
                effect_type,
            },
        );
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
                effect_id,
                pos_x: pos.0,
                pos_y: pos.1,
                effect_type,
                start_tick,
            }));
    }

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

    /// Look up the stored [`EffectState`] for `effect_id`.
    pub fn get_effect(&self, effect_id: u32) -> Option<&EffectState> {
        self.effects.get(&effect_id)
    }

    /// Number of currently registered effects.
    pub fn len(&self) -> usize {
        self.effects.len()
    }

    pub fn is_empty(&self) -> bool {
        self.effects.is_empty()
    }

    /// Drain queued event tags when detached for standalone tests.
    #[cfg(not(feature = "player-build"))]
    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.local_outbox().drain_tags()
    }

    #[cfg(not(feature = "player-build"))]
    pub(crate) fn local_outbox(&self) -> std::cell::RefMut<'_, GraphwarEventQueue> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut()
    }

    /// Number of pending events in the attached queue.
    #[cfg(not(feature = "player-build"))]
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_effect_manager__event_flow_tests.rs"]
mod event_flow_tests;

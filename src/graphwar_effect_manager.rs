//! Transient visual effect registry, `EffectInfo` broadcast, and 3600-tick expiration.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};

use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::weak_caller::WeakCaller;

/// Transient visual effect kind serialized as a string enum on the wire.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[repr(u8)]
pub enum EffectType {
    #[serde(rename = "ExplosionEffect")]
    Explosion = 0,
    #[serde(rename = "DeathEffect")]
    Death = 1,
    #[serde(rename = "SparkEffect")]
    Spark = 2,
    #[serde(rename = "AshEffect")]
    Ash = 3,
}

/// Lifetime of a registered effect entry in ticks (60 seconds at 60 Hz).
pub const EFFECT_LIFETIME_TICKS: u32 = 3600;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct EffectState {
    pub pos_x: f64,
    pub pos_y: f64,
    pub effect_type: EffectType,
    pub start_tick: u32,
}

/// Stores active transient effects and purges expired entries on each tick.
#[repr(C)]
#[derive(Debug)]
#[cfg_attr(not(feature = "player-build"), derive(Default))]
pub struct GraphwarEffectManager {
    pub(crate) self_weak: Weak<RefCell<Self>>,
    pub(crate) event_queue: Rc<RefCell<GraphwarEventQueue>>,
    modules: Weak<RefCell<GraphwarModuleContainer>>,
    effects: HashMap<u32, EffectState>,
}

impl GraphwarEffectManager {
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        modules: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        let effect_manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                modules,
                effects: Default::default(),
            })
        });
        effect_manager.borrow_mut().subscribe_to_events_event_handler(handler);
        effect_manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let tick = self.self_weak.clone();
        handler.subscribe_to_event("tick_event", Box::new(move |_| WeakCaller::call_0(tick.clone(), Self::tick)));
    }

    pub fn add_new_effect(&mut self, pos: [f64; 2], effect_type: EffectType, start_tick: u32) -> u32 {
        let effect_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        self.add_effect(effect_id, pos, effect_type, start_tick);
        effect_id
    }

    pub fn add_effect(
        &mut self,
        effect_id: u32,
        [pos_x, pos_y]: [f64; 2],
        effect_type: EffectType,
        start_tick: u32,
    ) {
        self.effects.insert(effect_id, EffectState { pos_x, pos_y, effect_type, start_tick });
        self.event_queue.borrow_mut().add_event(GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
            effect_id,
            pos_x,
            pos_y,
            effect_type,
            start_tick,
        }));
    }

    /// Look up the last registration for this ID.
    pub fn get_effect(&self, effect_id: u32) -> Option<&EffectState> {
        self.effects.get(&effect_id)
    }

    /// Read the clock once, even when the table is empty.
    pub fn tick(&mut self) {
        let tick_handler = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.modules).unwrap();
        let current_tick = tick_handler.borrow().current_tick();
        self.effects
            .retain(|_, state| state.start_tick.wrapping_add(EFFECT_LIFETIME_TICKS) > current_tick);
    }

    /// Number of currently registered effects.
    pub fn len(&self) -> usize {
        self.effects.len()
    }

    pub fn is_empty(&self) -> bool {
        self.effects.is_empty()
    }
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
}

const _: () = {
    assert!(std::mem::size_of::<EffectState>() == 24);
    assert!(std::mem::offset_of!(EffectState, pos_x) == 0);
    assert!(std::mem::offset_of!(EffectState, pos_y) == 8);
    assert!(std::mem::offset_of!(EffectState, start_tick) == 16);
    assert!(std::mem::offset_of!(EffectState, effect_type) == 20);
    assert!(std::mem::size_of::<GraphwarEffectManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarEffectManager, effects) == 0x18);
};

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_effect_manager__event_flow_tests.rs"]
mod event_flow_tests;

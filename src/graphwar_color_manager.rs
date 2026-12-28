//! RGB team color representation, per-team palette allocation, and `ColorInfo` event broadcasting.

/// Fixed number of preset colors per team palette.
pub const TEAM_POOL_LEN: usize = 6;
/// Upper-bound modulus (`b % 180`) used when generating fallback random RGB channels.
pub const RANDOM_COLOR_MODULO: u8 = 180;

/// Three-byte RGB color value assigned to a player entity.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Default, serde::Serialize, serde::Deserialize)]
pub struct GraphwarColor {
    /// Red channel.
    pub r: u8,
    /// Green channel.
    pub g: u8,
    /// Blue channel.
    pub b: u8,
}

impl GraphwarColor {
    /// Creates an RGB color from individual channel bytes.
    pub const fn new(r: u8, g: u8, b: u8) -> Self {
        Self { r, g, b }
    }

    /// Packs the three channels into `r | (g << 8) | (b << 16)`.
    pub const fn to_u32(self) -> u32 {
        (self.r as u32) | ((self.g as u32) << 8) | ((self.b as u32) << 16)
    }
}

/// Six-color preset palette for [`GraphwarTeam::Team1`].
pub const TEAM1_COLORS: [GraphwarColor; TEAM_POOL_LEN] = [
    GraphwarColor::new(186, 42, 32),
    GraphwarColor::new(238, 114, 0),
    GraphwarColor::new(125, 104, 0),
    GraphwarColor::new(122, 160, 0),
    GraphwarColor::new(149, 5, 62),
    GraphwarColor::new(234, 0, 219),
];

/// Six-color preset palette for [`GraphwarTeam::Team2`].
pub const TEAM2_COLORS: [GraphwarColor; TEAM_POOL_LEN] = [
    GraphwarColor::new(107, 0, 234),
    GraphwarColor::new(17, 0, 108),
    GraphwarColor::new(21, 83, 221),
    GraphwarColor::new(0, 203, 163),
    GraphwarColor::new(0, 116, 26),
    GraphwarColor::new(2, 85, 63),
];

/// Map key for Team 1's color pool.
pub const TEAM1_KEY: GraphwarTeam = GraphwarTeam::Team1;
/// Map key for Team 2's color pool.
pub const TEAM2_KEY: GraphwarTeam = GraphwarTeam::Team2;

/// Random-number source used when selecting a starting palette index or fallback RGB color.
pub trait ColorRng {
    /// Draws a `usize` used to pick the initial probe index in a team's palette.
    fn next_usize(&mut self) -> usize;
    /// Draws a `u8` used for fallback random RGB channel generation.
    fn next_u8(&mut self) -> u8;
}

struct ThreadColors;

impl ColorRng for ThreadColors {
    fn next_usize(&mut self) -> usize {
        rand::random::<u64>() as usize
    }

    fn next_u8(&mut self) -> u8 {
        rand::random::<u32>() as u8
    }
}

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_color_manager::*;

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_team_manager::GraphwarTeam;
use crate::weak_caller::WeakCaller;

/// Allocates team colors from two six-color pools with linear probing and tracks active assignments.
#[repr(C)]
#[derive(Debug)]
#[cfg_attr(not(feature = "player-build"), derive(Clone))]
pub struct GraphwarColorManager {
    pub(crate) self_weak: Weak<RefCell<Self>>,
    pub(crate) event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    pub used: std::collections::HashMap<u32, GraphwarColor>,
    pub pools: std::collections::HashMap<GraphwarTeam, Vec<GraphwarColor>>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarColorManager>() == 120);
    assert!(std::mem::offset_of!(GraphwarColorManager, used) == 0x18);
    assert!(std::mem::offset_of!(GraphwarColorManager, pools) == 0x48);
};

#[cfg(not(feature = "player-build"))]
impl Default for GraphwarColorManager {
    fn default() -> Self {
        Self {
            self_weak: Weak::new(),
            event_queue: Rc::default(),
            container: Weak::new(),
            used: Default::default(),
            pools: Self::init_team_colors(),
        }
    }
}

impl GraphwarColorManager {
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| RefCell::new(Self {
            self_weak: weak.clone(),
            event_queue,
            container,
            used: Default::default(),
            pools: Self::init_team_colors(),
        }));
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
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

    /// Initializes the Team 1 and Team 2 preset color pools.
    pub fn init_team_colors() -> std::collections::HashMap<GraphwarTeam, Vec<GraphwarColor>> {
        let mut first = Vec::new();
        let mut second = Vec::new();
        for color in TEAM1_COLORS {
            first.push(color);
        }
        for color in TEAM2_COLORS {
            second.push(color);
        }
        let mut pools = std::collections::HashMap::new();
        pools.insert(TEAM1_KEY, first);
        pools.insert(TEAM2_KEY, second);
        pools
    }

    /// Returns the preset color slice for `team`, if configured.
    pub fn pool(&self, team: GraphwarTeam) -> Option<&[GraphwarColor]> {
        self.pools.get(&team).map(|v| v.as_slice())
    }

    /// Assigns an unused color from `team`'s pool (or a random fallback RGB color if exhausted).
    ///
    /// Any previous color held by `entity_id` remains in `used` during selection so team changes
    /// will not re-pick an already occupied slot before overwriting.
    pub fn add_team_color(&mut self, entity_id: u32, team: GraphwarTeam) {
        #[cfg(not(feature = "player-build"))]
        if let Some(rng) = crate::_scaffold::server_scope::generator(&self.event_queue) {
            return self.add_team_color_with_rng(entity_id, team, &mut *rng.borrow_mut());
        }
        self.add_team_color_with_rng(entity_id, team, &mut ThreadColors);
    }

    /// Assigns a team color using an explicit [`ColorRng`] source.
    pub fn add_team_color_with_rng<R: ColorRng>(
        &mut self,
        entity_id: u32,
        team: GraphwarTeam,
        rng: &mut R,
    ) {
        let color = 'pick: {
            if let Some(pool) = self.pools.get(&team) {
                let start = rng.next_usize() % pool.len();
                for k in 0..pool.len() {
                    let color = pool[(start + k) % pool.len()];
                    if !self.used.values().any(|&used| used == color) {
                        break 'pick color;
                    }
                }
            }
            Self::random_color(rng)
        };
        self.event_queue.borrow_mut().add_event(GraphwarEvent::ColorInfo(ge::ColorInfoEvent {
            entity_id,
            color,
        }));
        self.used.insert(entity_id, color);
    }

    /// Generates a fallback color with three independent `next_u8() % 180` channel draws.
    pub fn random_color<R: ColorRng>(rng: &mut R) -> GraphwarColor {
        GraphwarColor::new(
            rng.next_u8() % RANDOM_COLOR_MODULO,
            rng.next_u8() % RANDOM_COLOR_MODULO,
            rng.next_u8() % RANDOM_COLOR_MODULO,
        )
    }

    /// Emits `ColorInfo` and records `color` for `entity_id` without checking pool membership.
    pub fn set_color(&mut self, entity_id: u32, color: GraphwarColor) {
        self.event_queue.borrow_mut().add_event(GraphwarEvent::ColorInfo(ge::ColorInfoEvent {
            entity_id,
            color,
        }));
        self.used.insert(entity_id, color);
    }

    /// Broadcasts `ColorInfo` for every currently assigned entity color.
    pub fn send_all_info_events(&mut self) {
        for (entity_id, color) in &self.used {
            self.event_queue.borrow_mut().add_event(GraphwarEvent::ColorInfo(ge::ColorInfoEvent {
                entity_id: *entity_id,
                color: *color,
            }));
        }
    }

    /// Releases `entity_id`'s assigned color back to the pool upon receiving `EntityRemoved`.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.used.remove(&entity_id);
    }

    /// Looks up the active color assigned to `entity_id`.
    pub fn get_color(&self, entity_id: u32) -> Option<&GraphwarColor> {
        self.used.get(&entity_id)
    }

    /// Returns the number of active color assignments.
    pub fn len(&self) -> usize {
        self.used.len()
    }

    /// Returns `true` if no entities currently hold an assigned color.
    pub fn is_empty(&self) -> bool {
        self.used.is_empty()
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_color_manager__inline_tests.rs"]
mod inline_tests;

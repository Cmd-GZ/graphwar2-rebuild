//! RGB team color representation, per-team palette allocation, and `ColorInfo` event broadcasting.

/// Event discriminant for `color_info_event`.
pub const EVENT_COLOR_INFO: u16 = 61;
/// Event discriminant for `new_connection_event`.
pub const EVENT_NEW_CONNECTION: u16 = 5;
/// Event discriminant for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u16 = 14;

/// Byte offset of `self_weak` within [`GraphwarColorManager`].
pub const SELF_WEAK_OFFSET: usize = 0x00;
/// Byte offset of `event_queue` within [`GraphwarColorManager`].
pub const EVENT_QUEUE_OFFSET: usize = 0x08;
/// Byte offset of `container` within [`GraphwarColorManager`].
pub const CONTAINER_WEAK_OFFSET: usize = 0x10;
/// Byte size of the three-pointer manager header preceding the hash maps.
pub const HEADER_SIZE: usize = 0x18;
/// Byte offset of the `used` color map within [`GraphwarColorManager`].
pub const USED_MAP_OFFSET: usize = 0x18;
/// Byte offset of `used`'s `RandomState` relative to [`USED_MAP_OFFSET`].
pub const USED_MAP_HASHER_OFFSET: usize = 0x20;
/// Byte offset of the `pools` color map within [`GraphwarColorManager`].
pub const POOL_MAP_OFFSET: usize = 0x48;
/// Byte offset of `pools`'s `RandomState` relative to [`POOL_MAP_OFFSET`].
pub const POOL_MAP_HASHER_OFFSET: usize = 0x20;
/// Fixed number of preset colors per team palette.
pub const TEAM_POOL_LEN: usize = 6;
/// Upper-bound modulus (`b % 180`) used when generating fallback random RGB channels.
pub const RANDOM_COLOR_MODULO: u8 = 180;

/// Byte offset of `entity_id` within the `ColorInfo` payload.
pub const COLOR_INFO_ENTITY_OFFSET: usize = 0x00;
/// Byte offset of the red channel within the `ColorInfo` payload.
pub const COLOR_INFO_R_OFFSET: usize = 0x04;
/// Byte offset of the green channel within the `ColorInfo` payload.
pub const COLOR_INFO_G_OFFSET: usize = 0x05;
/// Byte offset of the blue channel within the `ColorInfo` payload.
pub const COLOR_INFO_B_OFFSET: usize = 0x06;

/// Event subscription descriptor.
#[derive(Debug, Clone, Copy)]
pub struct Subscription {
    /// Subscribed event dispatch name.
    pub name: &'static str,
    /// Wire/internal event discriminant.
    pub tag: u16,
    /// Handler method name on [`GraphwarColorManager`].
    pub handler: &'static str,
}

/// Subscriptions registered by [`GraphwarColorManager::new`].
pub const SUBSCRIPTIONS: [Subscription; 2] = [
    Subscription {
        name: "new_connection_event",
        tag: EVENT_NEW_CONNECTION,
        handler: "send_all_info_events",
    },
    Subscription {
        name: "entity_removed_event",
        tag: EVENT_ENTITY_REMOVED,
        handler: "handle_entity_removed_event",
    },
];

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

    /// Struct size in bytes.
    pub const SIZE: usize = 3;
    /// Serialized field names in declaration order.
    pub const FIELD_NAMES: [&'static str; 3] = ["r", "g", "b"];

    /// Packs the three channels into `r | (g << 8) | (b << 16)`.
    pub const fn to_u32(self) -> u32 {
        (self.r as u32) | ((self.g as u32) << 8) | ((self.b as u32) << 16)
    }

    /// Unpacks an RGB color from `r | (g << 8) | (b << 16)`.
    pub const fn from_u32(v: u32) -> Self {
        Self {
            r: (v & 0xff) as u8,
            g: ((v >> 8) & 0xff) as u8,
            b: ((v >> 16) & 0xff) as u8,
        }
    }

    /// Returns `(r, g, b)` as a tuple.
    pub const fn triple(self) -> (u8, u8, u8) {
        (self.r, self.g, self.b)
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

/// Payload layout of `color_info_event`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ColorInfo {
    /// Entity (player) ID.
    pub entity_id: u32,
    /// Assigned RGB color.
    pub color: GraphwarColor,
}

impl ColorInfo {
    /// Event discriminant.
    pub const TAG: u16 = EVENT_COLOR_INFO;
    /// Padded payload size in bytes (`u32` + 3-byte color + 1-byte alignment).
    pub const PAYLOAD_SIZE: usize = 8;
    /// Full 64-bit tagged discriminant word.
    pub const fn tag_word() -> u64 {
        0x8000_0000_0000_0000 | EVENT_COLOR_INFO as u64
    }
}

/// Random-number source used when selecting a starting palette index or fallback RGB color.
pub trait ColorRng {
    /// Draws a `usize` used to pick the initial probe index in a team's palette.
    fn next_usize(&mut self) -> usize;
    /// Draws a `u8` used for fallback random RGB channel generation.
    fn next_u8(&mut self) -> u8;
}

/// Draws a 64-bit word for the starting index and one 32-bit word per fallback `u8` channel.
impl ColorRng for crate::_scaffold::rng::ChaCha12 {
    fn next_usize(&mut self) -> usize {
        crate::_scaffold::rng::ChaCha12::next_u64(self) as usize
    }

    fn next_u8(&mut self) -> u8 {
        self.next_u32() as u8
    }
}

/// Deterministic RNG stub returning preset `u64` and `u8` sequences for unit tests.
#[derive(Debug, Clone, Default)]
pub struct SeqRng {
    /// Preset `u64` values (returns `0` once exhausted).
    pub u64s: Vec<u64>,
    /// Preset `u8` values (returns `0` once exhausted).
    pub u8s: Vec<u8>,
    /// Cursor into `u64s`.
    pub u64_pos: usize,
    /// Cursor into `u8s`.
    pub u8_pos: usize,
}

impl SeqRng {
    /// Creates a deterministic RNG stub from preset `u64` and `u8` sequences.
    pub fn new(u64s: Vec<u64>, u8s: Vec<u8>) -> Self {
        Self { u64s, u8s, u64_pos: 0, u8_pos: 0 }
    }
}

impl ColorRng for SeqRng {
    fn next_usize(&mut self) -> usize {
        let v = self.u64s.get(self.u64_pos).copied().unwrap_or(0);
        self.u64_pos += 1;
        v as usize
    }

    fn next_u8(&mut self) -> u8 {
        let v = self.u8s.get(self.u8_pos).copied().unwrap_or(0);
        self.u8_pos += 1;
        v
    }
}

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
#[derive(Debug, Clone)]
pub struct GraphwarColorManager {
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    pub used: std::collections::HashMap<u32, GraphwarColor>,
    pub pools: std::collections::HashMap<GraphwarTeam, Vec<GraphwarColor>>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarColorManager>() == 120);
    assert!(std::mem::offset_of!(GraphwarColorManager, used) == 0x18);
    assert!(std::mem::offset_of!(GraphwarColorManager, pools) == 0x48);
};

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
        handler.subscribe_to_event(SUBSCRIPTIONS[0].name, Box::new(move |_| {
            WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
        }));
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[1].name, Box::new(move |event| {
            WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
        }));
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
        let rng = crate::_scaffold::server_scope::generator(&self.event_queue);
        self.add_team_color_with_rng(entity_id, team, &mut *rng.borrow_mut());
    }

    /// Assigns a team color using an explicit [`ColorRng`] source.
    pub fn add_team_color_with_rng<R: ColorRng>(
        &mut self,
        entity_id: u32,
        team: GraphwarTeam,
        rng: &mut R,
    ) {
        if let Some(pool) = self.pools.get(&team) {
            let start = rng.next_usize() % pool.len();
            for k in 0..pool.len() {
                let color = pool[(start + k) % pool.len()];
                if !self.used.values().any(|&used| used == color) {
                    self.set_color(entity_id, color);
                    return;
                }
            }
        }
        self.set_color(entity_id, Self::random_color(rng));
    }

    /// Generates a fallback color with three independent `next_u8() % 180` channel draws.
    pub fn random_color<R: ColorRng>(rng: &mut R) -> GraphwarColor {
        GraphwarColor::new(
            rng.next_u8() % RANDOM_COLOR_MODULO,
            rng.next_u8() % RANDOM_COLOR_MODULO,
            rng.next_u8() % RANDOM_COLOR_MODULO,
        )
    }

    fn emit(&self, entity_id: u32, color: GraphwarColor) {
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::ColorInfo(ge::ColorInfoEvent {
                entity_id,
                color,
            }));
    }

    /// Emits `ColorInfo` and records `color` for `entity_id` without checking pool membership.
    pub fn set_color(&mut self, entity_id: u32, color: GraphwarColor) {
        self.emit(entity_id, color);
        self.used.insert(entity_id, color);
    }

    /// Broadcasts `ColorInfo` for every currently assigned entity color.
    pub fn send_all_info_events(&mut self) {
        for (&entity_id, &color) in &self.used {
            self.emit(entity_id, color);
        }
    }

    /// Releases `entity_id`'s assigned color back to the pool upon receiving `EntityRemoved`.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.used.remove(entity_id);
    }

    /// Drains queued event tags from a standalone test instance.
    pub fn take_outbox(&mut self) -> Vec<crate::events::Event> {
        self.local_outbox().drain_tags()
    }

    pub(crate) fn local_outbox(&self) -> std::cell::RefMut<'_, GraphwarEventQueue> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut()
    }

    /// Returns the number of events currently queued in the associated event queue.
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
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

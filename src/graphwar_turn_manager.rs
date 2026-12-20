//! Turn mode state, player and soldier rotation queues, and per-turn timer deadlines.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_life_manager::LifeState;
use crate::graphwar_mode_manager::{GraphwarModeManager, TimeMode};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_team_manager::{GraphwarTeam, TeamTable};
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::weak_caller::WeakCaller;

#[cfg(not(feature = "player-build"))]
pub use crate::_scaffold::turn_probe::{
    life_state_of, EmptyRoster, PlayerEntry, PlayerTurns, RoundCollection, SkipReason,
    SubmitResult, Team, TurnDecision, SOLDIER_ID_NONE,
};

/// Turn scheduling mode (`SequentialTurns` vs. `SimultaneousTurns`).
#[derive(
    Debug,
    Clone,
    Copy,
    PartialEq,
    Eq,
    Default,
    PartialOrd,
    Ord,
    Hash,
    serde::Serialize,
    serde::Deserialize,
)]
pub enum TurnMode {
    /// One active player and one active soldier take each turn sequentially.
    #[default]
    SequentialTurns = 0,
    /// All active players submit functions concurrently for one active soldier each.
    SimultaneousTurns = 1,
}

impl TurnMode {
    /// Encode as a single byte (`0` for sequential, `1` for simultaneous).
    pub const fn byte(self) -> u8 {
        self as u8
    }

    /// Decode a raw byte where zero is sequential and any nonzero value is simultaneous.
    pub const fn from_byte(b: u8) -> Self {
        if b == 0 {
            TurnMode::SequentialTurns
        } else {
            TurnMode::SimultaneousTurns
        }
    }

    /// Strict decoder accepting only discriminants `0` and `1`.
    pub const fn from_known_byte(b: u8) -> Option<Self> {
        match b {
            0 => Some(TurnMode::SequentialTurns),
            1 => Some(TurnMode::SimultaneousTurns),
            _ => None,
        }
    }

    /// Whether turns advance one player at a time.
    pub const fn is_sequential(self) -> bool {
        matches!(self, TurnMode::SequentialTurns)
    }

    /// Wire variant string for [`TurnMode`].
    pub fn as_str(self) -> &'static str {
        match self {
            TurnMode::SequentialTurns => "SequentialTurns",
            TurnMode::SimultaneousTurns => "SimultaneousTurns",
        }
    }

    /// Parse [`TurnMode`] from its wire variant string.
    pub fn from_str(s: &str) -> Option<Self> {
        Some(match s {
            "SequentialTurns" => TurnMode::SequentialTurns,
            "SimultaneousTurns" => TurnMode::SimultaneousTurns,
            _ => return None,
        })
    }
}

/// Per-player soldier roster and active soldier cursor.
#[repr(C)]
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct TurnHolder {
    pub soldiers: Vec<u32>,
    pub current: usize,
}

impl TurnHolder {
    fn select(&mut self, alive: &mut impl FnMut(u32) -> bool) -> Option<u32> {
        // Advance the cursor before testing liveness; wraps back to the starting index if none are alive.
        for _ in 0..self.soldiers.len() {
            self.current = self.current.wrapping_add(1) % self.soldiers.len();
            let id = self.soldiers[self.current];
            if alive(id) {
                return Some(id);
            }
        }
        None
    }
}

/// Shared mutable turn rotation state protected by a mutex inside [`GraphwarTurnManager`].
#[repr(C)]
#[derive(Debug, Default, Clone)]
pub struct GraphwarTurnData {
    pub order: Vec<u32>,
    pub current: usize,
    pub timer_on: u32,
    pub end_of_turn_tick: u32,
    pub players: HashMap<u32, TurnHolder>,
    pub mode: TurnMode,
}

impl GraphwarTurnData {
    /// Return the player IDs currently on turn.
    pub fn get_current_turn_players(&self) -> Vec<u32> {
        let mut players = Vec::new();
        match self.mode {
            TurnMode::SequentialTurns => {
                if !self.order.is_empty() {
                    players.push(self.order[self.current]);
                }
            }
            TurnMode::SimultaneousTurns => {
                players = self.players.keys().map(|&id| id).collect();
            }
        }
        players
    }

    /// A player can be on turn without having a soldier to select.
    pub fn get_current_turn_soldiers(&self) -> Vec<u32> {
        let mut soldiers = Vec::new();
        match self.mode {
            TurnMode::SequentialTurns => {
                if self.order.is_empty() {
                    return soldiers;
                }
                let Some(player) = self.players.get(&self.order[self.current]) else {
                    return soldiers;
                };
                if !player.soldiers.is_empty() {
                    soldiers.push(player.soldiers[player.current]);
                }
            }
            TurnMode::SimultaneousTurns => {
                for player in self.players.values() {
                    if !player.soldiers.is_empty() {
                        soldiers.push(player.soldiers[player.current]);
                    }
                }
            }
        }
        soldiers
    }

    fn announce(&mut self, player_id: u32, soldier_id: u32) {
        self.current = find_or_append(&mut self.order, player_id);
        if soldier_id == 0 {
            self.players.remove(&player_id);
        } else {
            let player = self.players.entry(player_id).or_default();
            player.current = find_or_append(&mut player.soldiers, soldier_id);
        }
    }

    /// Advance turn cursors to the next alive soldier(s) and invoke `announce` for each broadcast.
    pub fn rotate(
        &mut self,
        mut alive: impl FnMut(u32) -> bool,
        mut announce: impl FnMut(u32, u32),
    ) {
        match self.mode {
            TurnMode::SequentialTurns => {
                // Skip removed players and players with no living soldiers, scanning at most one full cycle.
                for _ in 0..self.order.len() {
                    self.current = self.current.wrapping_add(1) % self.order.len();
                    let id = self.order[self.current];
                    if let Some(sid) = self.players.get_mut(&id).and_then(|p| p.select(&mut alive))
                    {
                        announce(id, sid);
                        break;
                    }
                }
            }
            TurnMode::SimultaneousTurns => {
                // Announce soldier 0 for eliminated players during iteration, then remove them afterwards.
                let mut removed = Vec::new();
                for (&id, p) in &mut self.players {
                    match p.select(&mut alive) {
                        Some(sid) => announce(id, sid),
                        None => {
                            removed.push(id);
                            announce(id, 0);
                        }
                    }
                }
                for id in removed {
                    self.players.remove(&id);
                }
            }
        }
    }
}

fn find_or_append(values: &mut Vec<u32>, value: u32) -> usize {
    match values.iter().position(|v| *v == value) {
        Some(index) => index,
        None => {
            values.push(value);
            values.len() - 1
        }
    }
}

#[repr(C)]
#[derive(Default)]
pub struct GraphwarTurnManager {
    pub self_weak: Weak<RefCell<Self>>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub container: Weak<RefCell<GraphwarModuleContainer>>,
    pub data: Arc<Mutex<GraphwarTurnData>>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarTurnManager>() == 32);
    assert!(std::mem::size_of::<GraphwarTurnData>() == 96);
    assert!(std::mem::size_of::<TurnHolder>() == 32);
    assert!(std::mem::offset_of!(TurnHolder, current) == 0x18);
    assert!(std::mem::offset_of!(GraphwarTurnManager, data) == 0x18);
    assert!(std::mem::offset_of!(GraphwarTurnData, current) == 0x18);
    assert!(std::mem::offset_of!(GraphwarTurnData, timer_on) == 0x20);
    assert!(std::mem::offset_of!(GraphwarTurnData, end_of_turn_tick) == 0x24);

    assert!(std::mem::offset_of!(GraphwarTurnData, players) == 0x28);
    assert!(std::mem::offset_of!(GraphwarTurnData, mode) == 0x58);
};

pub const SUBSCRIBED_EVENTS: [&str; 2] = ["new_connection_event", "entity_removed_event"];
pub type TurnManager = GraphwarTurnManager;

impl GraphwarTurnManager {
    pub fn get_data(&self) -> Arc<Mutex<GraphwarTurnData>> {
        Arc::clone(&self.data)
    }

    pub fn initialize_turns(&mut self) {
        self.initialize_players_turns();
        self.initialize_soldiers_turns();
    }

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
                data: Arc::default(),
            })
        });
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let replay = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIBED_EVENTS[0], Box::new(move |_| {
            WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
        }));
        let caller = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIBED_EVENTS[1], Box::new(move |event| {
            WeakCaller::call(caller.clone(), Self::handle_entity_removed_event, event);
        }));
    }

    /// Update the turn mode and emit `TurnModeInfo` unconditionally.
    pub fn set_turn_mode(&mut self, mode: TurnMode) {
        let mut data = self.data.lock().unwrap();
        data.mode = mode;
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent {
                turn_mode: data.mode,
            }));
    }

    pub fn get_turn_mode(&self) -> TurnMode {
        self.data.lock().unwrap().mode
    }

    /// Advance to the next turn, emit `TurnInfo` announcements, and schedule `EndOfTurnInfo`.
    pub fn next_turn(&self) {
        let life = GraphwarModuleContainer::get_module_wk::<LifeState>(&self.container).unwrap();
        self.data.lock().unwrap().rotate(
            |sid| life.borrow().get_alive(sid) == Some(true),
            |player_id, soldier_id| {
                self.event_queue
                    .borrow_mut()
                    .add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                        player_id,
                        soldier_id,
                    }));
            },
        );
        drop(life);
        let tick =
            GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.container).unwrap();
        let now = tick.borrow().current_tick;
        let modes =
            GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(&self.container).unwrap();
        let mode = modes.borrow().time_mode;
        let mut data = self.data.lock().unwrap();
        let deadline = data.start_timer(now, mode);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::EndOfTurnInfo(ge::EndOfTurnInfoEvent {
                end_of_turn_tick: deadline.unwrap_or(0),
                time_mode: mode,
            }));
    }

    pub fn get_current_turn_players(&self) -> Vec<u32> {
        self.data.lock().unwrap().get_current_turn_players()
    }

    pub fn get_current_turn_soldiers(&self) -> Vec<u32> {
        self.data.lock().unwrap().get_current_turn_soldiers()
    }

    /// Store the end-of-turn timer flag and deadline tick, then broadcast `EndOfTurnInfo`.
    pub fn set_end_of_turn_tick(&mut self, timer_on: u32, tick: u32) {
        let mut data = self.data.lock().unwrap();
        data.timer_on = timer_on;
        data.end_of_turn_tick = tick;
        let time = if timer_on & 1 == 1 {
            TimeMode::Timer1m
        } else {
            TimeMode::TimerInf
        };
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::EndOfTurnInfo(ge::EndOfTurnInfoEvent {
                end_of_turn_tick: if timer_on as u8 == 0 { 0 } else { tick },
                time_mode: time,
            }));
    }

    /// Update player and soldier cursors from an incoming `TurnInfo` announcement and re-emit it.
    pub fn set_turn(&mut self, player_id: u32, soldier_id: u32) {
        let mut data = self.data.lock().unwrap();
        data.announce(player_id, soldier_id);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                player_id,
                soldier_id,
            }));
    }

    /// Check whether `entity_id` is an active soldier or active player on the current turn.
    pub fn is_on_turn(&self, entity_id: u32) -> bool {
        self.get_current_turn_soldiers().contains(&entity_id)
            || self.get_current_turn_players().contains(&entity_id)
    }

    /// Return `Some(end_of_turn_tick)` when the low bit of `timer_on` is set.
    pub fn get_end_of_turn_tick(&self) -> Option<u32> {
        let data = self.data.lock().unwrap();
        (data.timer_on & 1 != 0).then_some(data.end_of_turn_tick)
    }

    /// Rebroadcast `TurnModeInfo` on a new connection.
    pub fn send_all_info_events(&mut self) {
        let data = self.data.lock().unwrap();
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent {
                turn_mode: data.mode,
            }));
    }

    pub(crate) fn server_deadline(&self) -> Option<u32> {
        let data = self.data.lock().unwrap();
        (data.timer_on == 1).then_some(data.end_of_turn_tick)
    }

    pub fn end_of_turn_payload(&self) -> (u32, u8) {
        let data = self.data.lock().unwrap();
        let tick = if data.timer_on as u8 == 0 {
            0
        } else {
            data.end_of_turn_tick
        };
        (tick, if data.timer_on & 1 == 0 { 5 } else { 1 })
    }

    /// Shuffle registered players, interleave teams, and rotate the starting offset.
    pub fn initialize_players_turns(&mut self) {
        #[cfg(not(feature = "player-build"))]
        if let Some(rng) = crate::_scaffold::server_scope::generator(&self.event_queue) {
            return self.initialize_players_turns_with_rng(&mut || rng.borrow_mut().next_u32());
        }
        self.initialize_players_turns_with_rng(&mut rand::random);
    }

    /// Shuffle and interleave player turn order using an explicit `u32` RNG stream.
    pub fn initialize_players_turns_with_rng(&mut self, next_u32: &mut impl FnMut() -> u32) {
        let manager =
            GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.container).unwrap();
        let mut players: Vec<_> = manager.borrow().get_all_players().copied().collect();

        // Unbiased Lemire-style Fisher-Yates shuffle.
        for n in (2..=players.len()).rev() {
            let bound = n as u32;
            let zone = (bound << bound.leading_zeros()).wrapping_sub(1);
            loop {
                let product = u64::from(next_u32()) * u64::from(bound);
                if product as u32 <= zone {
                    players.swap(n - 1, (product >> 32) as usize);
                    break;
                }
            }
        }

        // Rebuild turn order by alternating Team1 and Team2 while preserving `data.current`.
        let mut data = self.data.lock().unwrap();
        data.order.clear();
        while !players.is_empty() {
            let prev = players.len();
            for side in [GraphwarTeam::Team1, GraphwarTeam::Team2] {
                if let Some(i) = players.iter().position(|&pid| {
                    let teams = GraphwarModuleContainer::get_module_wk::<TeamTable>(&self.container)
                        .unwrap();
                    let team = teams.borrow().get_team(pid);
                    team == Some(side)
                }) {
                    data.order.push(players.remove(i));
                }
            }
            if players.len() == prev {
                break;
            }
        }

        // Draw two 32-bit words to form a uniform [0, 1) f64 rotation offset.
        let random_bits = u64::from(next_u32()) | (u64::from(next_u32()) << 32);
        let angle = (random_bits >> 11) as f64 * (1.0 / (1u64 << 53) as f64);
        let shift = (angle * data.order.len() as f64) as usize;
        data.order.rotate_left(shift);
    }

    /// Populate each registered player's [`TurnHolder`] with their owned soldiers.
    pub fn initialize_soldiers_turns(&mut self) {
        let manager =
            GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.container).unwrap();
        let players: Vec<_> = manager.borrow().get_all_players().copied().collect();
        for pid in players {
            let owners =
                GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container).unwrap();
            let soldiers = owners.borrow().get_soldiers_from_owner(pid);
            let mut data = self.data.lock().unwrap();
            data.players.insert(pid, TurnHolder { soldiers, current: 0 });
        }
    }

    /// Remove an entity from the active player table while leaving `order` and other rosters untouched.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.data.lock().unwrap().players.remove(entity_id);
    }
}

impl GraphwarTurnData {
    /// Compute the turn deadline tick for `mode` at 60 Hz, leaving `end_of_turn_tick` unchanged for `TimerInf`.
    fn start_timer(&mut self, now: u32, mode: TimeMode) -> Option<u32> {
        let deadline = mode.seconds().map(|seconds| now.wrapping_add(seconds * 60));
        self.timer_on = u32::from(deadline.is_some());
        if let Some(tick) = deadline {
            self.end_of_turn_tick = tick;
        }
        deadline
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_turn_manager__event_flow_tests.rs"]
mod event_flow_tests;

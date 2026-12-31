//! Turn mode state, player and soldier rotation queues, and per-turn timer deadlines.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_life_manager::GraphwarLifeManager;
use crate::graphwar_mode_manager::{GraphwarModeManager, TimeMode};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_soldier_manager::GraphwarSoldierManager;
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::weak_caller::WeakCaller;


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

/// A rotation over players or over one player's soldiers.
#[repr(C)]
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct TurnHolder {
    pub ids: Vec<u32>,
    pub current: usize,
}

#[cfg(feature = "player-build")]
type Deadline = Option<u32>;
#[cfg(not(feature = "player-build"))]
use crate::_scaffold::turnstate::RawDeadline as Deadline;

/// Shared mutable turn rotation state protected by a mutex inside [`GraphwarTurnManager`].
#[cfg_attr(not(feature = "player-build"), repr(C))]
#[derive(Debug, Default, Clone)]
pub struct GraphwarTurnData {
    pub rotation: TurnHolder,
    #[cfg(not(feature = "player-build"))]
    pub end_of_turn_tick: Deadline,
    pub players: HashMap<u32, TurnHolder>,
    pub mode: TurnMode,
    #[cfg(feature = "player-build")]
    pub end_of_turn_tick: Deadline,
}

impl GraphwarTurnData {
    pub fn new() -> Self {
        Self {
            mode: TurnMode::SequentialTurns,
            rotation: TurnHolder::default(),
            players: HashMap::new(),
            end_of_turn_tick: Deadline::default(),
        }
    }

    /// Return the player IDs currently on turn.
    pub fn get_current_turn_players(&self) -> Vec<u32> {
        let mut players = Vec::new();
        match self.mode {
            TurnMode::SequentialTurns => {
                if !self.rotation.ids.is_empty() {
                    players.push(self.rotation.ids[self.rotation.current]);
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
                if self.rotation.ids.is_empty() {
                    return soldiers;
                }
                let Some(player) = self.players.get(&self.rotation.ids[self.rotation.current]) else {
                    return soldiers;
                };
                if !player.ids.is_empty() {
                    soldiers.push(player.ids[player.current]);
                }
            }
            TurnMode::SimultaneousTurns => {
                for player in self.players.values() {
                    if !player.ids.is_empty() {
                        soldiers.push(player.ids[player.current]);
                    }
                }
            }
        }
        soldiers
    }
}

#[repr(C)]
#[derive(Default)]
pub struct GraphwarTurnManager {
    pub self_weak: Weak<RefCell<Self>>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub modules: Weak<RefCell<GraphwarModuleContainer>>,
    pub data: Arc<Mutex<GraphwarTurnData>>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarTurnManager>() == 32);
    assert!(std::mem::size_of::<GraphwarTurnData>() == 96);
    assert!(std::mem::size_of::<TurnHolder>() == 32);
    assert!(std::mem::offset_of!(TurnHolder, current) == 0x18);
    assert!(std::mem::offset_of!(GraphwarTurnManager, data) == 0x18);
    assert!(std::mem::offset_of!(GraphwarTurnData, rotation.ids) == 0);
    assert!(std::mem::offset_of!(GraphwarTurnData, rotation.current) == 0x18);
    assert!(std::mem::offset_of!(GraphwarTurnData, end_of_turn_tick) == 0x20);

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
        self.next_turn();
    }

    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        modules: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                modules,
                data: Arc::new(Mutex::new(GraphwarTurnData::new())),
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
        self.event_queue.borrow_mut().add_event(GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent { turn_mode: data.mode }));
    }

    pub(crate) const fn get_next_turn_mode(mode: TurnMode) -> TurnMode {
        match mode {
            TurnMode::SequentialTurns => TurnMode::SimultaneousTurns,
            TurnMode::SimultaneousTurns => TurnMode::SequentialTurns,
        }
    }

    pub fn get_turn_mode(&self) -> TurnMode {
        self.data.lock().unwrap().mode
    }

    /// Advance to the next turn, emit `TurnInfo` announcements, and schedule `EndOfTurnInfo`.
    pub fn next_turn(&mut self) {
        {
            let life_manager = GraphwarModuleContainer::get_module_wk::<GraphwarLifeManager>(&self.modules).unwrap();
            let mut data = self.data.lock().unwrap();
            match data.mode {
                TurnMode::SequentialTurns => {
                    for _ in 0..data.rotation.ids.len() {
                        if let Some((player_id, soldier_id)) =
                            Self::next_soldier(&mut data, &life_manager.borrow())
                        {
                            self.event_queue
                                .borrow_mut()
                                .add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                                    player_id,
                                    soldier_id,
                                }));
                            break;
                        }
                    }
                }
                TurnMode::SimultaneousTurns => {
                    let mut removed = Vec::new();
                    for (id, player) in &mut data.players {
                        let mut found = false;
                        let count = player.ids.len();
                        for _ in 0..count {
                            player.current = player.current.wrapping_add(1) % count;
                            let sid = player.ids[player.current];
                            if let Some(true) = life_manager.borrow().get_alive(sid) {
                                found = true;
                                self.event_queue
                                    .borrow_mut()
                                    .add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                                        player_id: *id,
                                        soldier_id: sid,
                                    }));
                                break;
                            }
                        }
                        if !found {
                            removed.push(*id);
                            self.event_queue
                                .borrow_mut()
                                .add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                                    player_id: *id,
                                    soldier_id: 0,
                                }));
                        }
                    }
                    for id in removed {
                        data.players.remove(&id);
                    }
                }
            }
        }
        self.start_turn_timer();
    }

    /// Try one player. The caller decides how many players to visit.
    fn next_soldier(data: &mut GraphwarTurnData, life: &GraphwarLifeManager) -> Option<(u32, u32)> {
        let players = data.rotation.ids.len();
        if players == 0 {
            return None;
        }
        data.rotation.current = data.rotation.current.wrapping_add(1) % players;
        let id = data.rotation.ids[data.rotation.current];
        let player = data.players.get_mut(&id)?;
        let count = player.ids.len();
        for _ in 0..count {
            player.current = player.current.wrapping_add(1) % count;
            let sid = player.ids[player.current];
            if life.get_alive(sid) == Some(true) {
                return Some((id, sid));
            }
        }
        None
    }

    pub fn get_current_turn_players(&self) -> Vec<u32> {
        self.data.lock().unwrap().get_current_turn_players()
    }

    pub fn get_current_turn_soldiers(&self) -> Vec<u32> {
        self.data.lock().unwrap().get_current_turn_soldiers()
    }

    fn start_turn_timer(&mut self) {
        let tick =
            GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.modules).unwrap();
        let now = tick.borrow().current_tick;
        let modes =
            GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(&self.modules).unwrap();
        let mode = modes.borrow().time_mode;
        let mut data = self.data.lock().unwrap();
        data.start_timer(now, mode);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::EndOfTurnInfo(ge::EndOfTurnInfoEvent {
                end_of_turn_tick: data.end_of_turn_tick.unwrap_or(0),
                time_mode: mode,
            }));
    }

    /// Store the optional deadline, then broadcast `EndOfTurnInfo`.
    pub fn set_end_of_turn_tick(&mut self, tick: Deadline) {
        let mut data = self.data.lock().unwrap();
        data.end_of_turn_tick = tick;
        let time = match tick.as_ref() {
            Some(_) => TimeMode::Timer1m,
            None => TimeMode::TimerInf,
        };
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::EndOfTurnInfo(ge::EndOfTurnInfoEvent {
                end_of_turn_tick: data.end_of_turn_tick.unwrap_or(0),
                time_mode: time,
            }));
    }

    /// Update player and soldier cursors from an incoming `TurnInfo` announcement and re-emit it.
    pub fn set_turn(&mut self, player_id: u32, soldier_id: u32) {
        let mut data = self.data.lock().unwrap();
        if let Some(index) = data.rotation.ids.iter().position(|&id| id == player_id) {
            data.rotation.current = index;
        } else {
            data.rotation.ids.push(player_id);
            data.rotation.current = data.rotation.ids.len() - 1;
        }

        if soldier_id == 0 {
            data.players.remove(&player_id);
        } else {
            let player = data.players.entry(player_id).or_default();
            if let Some(index) = player.ids.iter().position(|&id| id == soldier_id) {
                player.current = index;
            } else {
                player.ids.push(soldier_id);
                player.current = player.ids.len() - 1;
            }
        }
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                player_id,
                soldier_id,
            }));
    }

    /// Check whether `entity_id` is an active soldier or active player on the current turn.
    pub fn is_on_turn(&self, entity_id: u32) -> bool {
        for soldier in self.get_current_turn_soldiers() {
            if soldier == entity_id {
                return true;
            }
        }
        for player in self.get_current_turn_players() {
            if player == entity_id {
                return true;
            }
        }
        false
    }

    /// Return the optional deadline from one locked snapshot.
    pub fn get_end_of_turn_tick(&self) -> Deadline {
        self.data.lock().unwrap().end_of_turn_tick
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

    /// Shuffle registered players, interleave teams, and rotate the starting offset.
    pub fn initialize_players_turns(&mut self) {
        #[cfg(feature = "player-build")]
        use rand::thread_rng;
        use rand::seq::SliceRandom;
        #[cfg(not(feature = "player-build"))]
        let thread_rng = crate::_scaffold::server_scope::turn_stream(&self.event_queue);

        let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.modules).unwrap();
        let mut remaining_players: Vec<_> = player_manager.borrow().get_all_players().map(|&id| id).collect();
        remaining_players.shuffle(&mut thread_rng());

        let mut data = self.data.lock().unwrap();
        data.rotation.ids.clear();
        // An unassigned player stays in the list and is retried under this lock.
        // Each pass takes the first remaining member of team one and then team two.
        while !remaining_players.is_empty() {
            if let Some(i) = remaining_players.iter().position(|&id| self.player_on_team(id, GraphwarTeam::Team1)) {
                data.rotation.ids.push(remaining_players[i]);
                remaining_players.remove(i);
            }

            if let Some(i) = remaining_players.iter().position(|&id| self.player_on_team(id, GraphwarTeam::Team2)) {
                data.rotation.ids.push(remaining_players[i]);
                remaining_players.remove(i);
            }
        }

        #[cfg(feature = "player-build")]
        let draw = rand::random::<f64>();
        #[cfg(not(feature = "player-build"))]
        let draw = rand::Rng::gen::<f64>(&mut thread_rng());
        for _ in 0..(draw * data.rotation.ids.len() as f64) as usize {
            let first_player = data.rotation.ids.remove(0);
            data.rotation.ids.push(first_player);
        }
    }

    fn player_on_team(&self, player_id: u32, team: GraphwarTeam) -> bool {
        let team_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(&self.modules).unwrap();

        if let Some(player_team) = team_manager.borrow().get_team(player_id) {
            return player_team == team;
        }
        false
    }

    /// Refresh every registered player's list. Entity removal owns stale entries.
    pub fn initialize_soldiers_turns(&mut self) {
        let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.modules).unwrap();
        let current_players: Vec<u32> = player_manager.borrow().get_all_players().map(|&id| id).collect();

        for player_id in current_players {
            self.initialize_player_soldiers(player_id);
        }
    }

    fn initialize_player_soldiers(&self, player_id: u32) {
        let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(&self.modules).unwrap();
        let player_soldiers = soldier_manager.borrow().get_soldiers_from_owner(player_id);

        let holder = TurnHolder { ids: player_soldiers, current: 0 };

        let mut data = self.data.lock().unwrap();
        data.players.insert(player_id, holder);
    }

    /// Remove an entity from the active player table without changing the rotation order or other rosters.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.data.lock().unwrap().players.remove(&entity_id);
    }
}

impl GraphwarTurnData {
    /// Compute the turn deadline at 60 Hz.
    fn start_timer(&mut self, now: u32, mode: TimeMode) {
        match mode {
            TimeMode::Timer30s => self.end_of_turn_tick.replace(now.wrapping_add(30 * 60)),
            TimeMode::Timer1m => self.end_of_turn_tick.replace(now.wrapping_add(60 * 60)),
            TimeMode::Timer2m => self.end_of_turn_tick.replace(now.wrapping_add(120 * 60)),
            TimeMode::Timer3m => self.end_of_turn_tick.replace(now.wrapping_add(180 * 60)),
            TimeMode::Timer5m => self.end_of_turn_tick.replace(now.wrapping_add(300 * 60)),
            TimeMode::TimerInf => self.end_of_turn_tick.take(),
        };
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_turn_manager__event_flow_tests.rs"]
mod event_flow_tests;

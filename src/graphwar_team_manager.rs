//! Entity team assignment and team balance manager.
//! Maintains the shared entity-to-team table, broadcasts team updates, and selects teams for new players.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_team_manager::*;

/// The two opposing teams in a match.
#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, serde::Serialize, serde::Deserialize,
)]
#[repr(u8)]
pub enum GraphwarTeam {
    Team1 = 0,
    Team2 = 1,
}

impl GraphwarTeam {
    pub const fn wire_name(self) -> &'static str {
        match self {
            GraphwarTeam::Team1 => "Team1",
            GraphwarTeam::Team2 => "Team2",
        }
    }

    /// Converts a raw team discriminant (`0` or `1`) into a `GraphwarTeam`.
    pub const fn from_byte(byte: u8) -> Option<Self> {
        match byte {
            0 => Some(GraphwarTeam::Team1),
            1 => Some(GraphwarTeam::Team2),
            _ => None,
        }
    }

    /// Returns the raw byte representation (`0` or `1`).
    pub const fn as_byte(self) -> u8 {
        self as u8
    }

    /// Returns the opposing team.
    pub const fn other(self) -> Self {
        match self {
            GraphwarTeam::Team1 => GraphwarTeam::Team2,
            GraphwarTeam::Team2 => GraphwarTeam::Team1,
        }
    }
}

/// Event subscriptions registered by `GraphwarTeamManager::new` as `(name, byte_len)`.
pub const SUBSCRIBED_EVENTS: [(&str, usize); 2] = [
    ("new_connection_event", 20),
    ("entity_removed_event", 20),
];

/// Thread-safe entity-to-team mapping shared with shot and AI worker threads.
#[derive(Debug, Default, Clone)]
pub struct GraphwarTeamData {
    pub teams: HashMap<u32, GraphwarTeam>,
}

impl GraphwarTeamData {
    pub fn new() -> Self {
        Self {
            teams: HashMap::new(),
        }
    }

    pub fn get_team(&self, entity_id: u32) -> Option<GraphwarTeam> {
        self.teams.get(&entity_id).copied()
    }
}

/// Manages team assignments and synchronizes `TeamInfo` and `RemoveTeam` events.
#[repr(C)]
#[derive(Debug, Default)]
pub struct GraphwarTeamManager {
    pub self_weak: Weak<RefCell<Self>>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub container: Weak<RefCell<GraphwarModuleContainer>>,
    pub data: Arc<Mutex<GraphwarTeamData>>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarTeamData>() == 48);
    assert!(std::mem::size_of::<GraphwarTeamManager>() == 32);
    assert!(std::mem::offset_of!(GraphwarTeamManager, container) == 0x10);
    assert!(std::mem::offset_of!(GraphwarTeamManager, data) == 0x18);
};

pub type TeamTable = GraphwarTeamManager;

impl GraphwarTeamManager {
    pub fn get_data(&self) -> Arc<Mutex<GraphwarTeamData>> {
        Arc::clone(&self.data)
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
                data: Arc::new(Mutex::new(GraphwarTeamData::new())),
            })
        });
        manager
            .borrow_mut()
            .subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let replay = self.self_weak.clone();
        handler.subscribe_to_event(
            SUBSCRIBED_EVENTS[0].0,
            Box::new(move |event| {
                WeakCaller::call(replay.clone(), Self::send_all_info_events, event);
            }),
        );
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(
            SUBSCRIBED_EVENTS[1].0,
            Box::new(move |event| {
                WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
            }),
        );
    }

    /// Drains outbound wire tags from a standalone test instance not attached to a shared event pump.
    pub fn take_outbox(&mut self) -> Vec<u16> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue
            .borrow_mut()
            .drain_tags()
            .into_iter()
            .map(|e| e.wire_tag())
            .collect()
    }

    /// Assigns `entity_id` to `team` (overwriting any previous assignment) and emits `TeamInfo`.
    pub fn add_to_team(&mut self, entity_id: u32, team: GraphwarTeam) {
        let mut data = self.data.lock().unwrap();
        data.teams.insert(entity_id, team);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
                entity_id,
                team,
            }));
    }

    /// Removes `entity_id` from the team table and emits `RemoveTeam` if an entry was present.
    pub fn remove_from_team(&mut self, entity_id: u32) {
        let mut data = self.data.lock().unwrap();
        if data.teams.remove(&entity_id).is_some() {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::RemoveTeam(ge::RemoveTeamEvent { entity_id }));
        }
    }

    /// Looks up the team assigned to `entity_id`.
    pub fn get_team(&self, entity_id: u32) -> Option<GraphwarTeam> {
        self.data.lock().unwrap().get_team(entity_id)
    }

    /// Broadcasts `TeamInfo` for all currently assigned entities on a new connection.
    pub fn send_all_info_events(&mut self, _event: &GraphwarEvent) {
        let data = self.data.lock().unwrap();
        for (entity_id, team) in &data.teams {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
                    entity_id: *entity_id,
                    team: *team,
                }));
        }
    }

    /// Removes a deleted entity from the team table.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.remove_from_team(*entity_id);
    }

    /// Returns the team with fewer assigned entities, breaking ties in favor of `Team1`.
    pub fn get_most_empty_team(&self) -> GraphwarTeam {
        Self::pick_team_from(self.data.lock().unwrap().teams.values().map(|t| t.as_byte()))
    }

    /// Core team-selection accumulator over raw team bytes (`0` = `Team1`, `1` = `Team2`).
    pub fn pick_team_from<I: IntoIterator<Item = u8>>(bytes: I) -> GraphwarTeam {
        let mut sum: i32 = 0;
        let mut flipped: i32 = 0;
        for byte in bytes {
            let v = i32::from(byte);
            sum = sum.wrapping_add(v);
            flipped = flipped.wrapping_add(v ^ 1);
        }
        if sum < flipped {
            GraphwarTeam::Team2
        } else {
            GraphwarTeam::Team1
        }
    }

    /// Returns `(team1_count, team2_count)` across all assigned entities.
    pub fn counts(&self) -> (u32, u32) {
        let mut c = (0u32, 0u32);
        for team in self.data.lock().unwrap().teams.values() {
            match team {
                GraphwarTeam::Team1 => c.0 += 1,
                GraphwarTeam::Team2 => c.1 += 1,
            }
        }
        c
    }

    pub fn len(&self) -> usize {
        self.data.lock().unwrap().teams.len()
    }

    pub fn is_empty(&self) -> bool {
        self.data.lock().unwrap().teams.is_empty()
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_team_manager.rs"]
mod tests;

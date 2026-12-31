//! Team assignments, balance and connection updates.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, serde::Serialize, serde::Deserialize,
)]
pub enum GraphwarTeam {
    Team1 = 0,
    Team2 = 1,
}

/// Thread-safe entity-to-team mapping shared with shot and AI worker threads.
#[derive(Debug, Default, Clone)]
pub struct GraphwarTeamData {
    pub teams: HashMap<u32, GraphwarTeam>,
}

impl GraphwarTeamData {
    pub fn new() -> Self {
        Self { teams: HashMap::new() }
    }

    pub fn get_team(&self, entity_id: u32) -> Option<GraphwarTeam> {
        self.teams.get(&entity_id).copied()
    }
}

/// Manages team assignments and synchronizes `TeamInfo` and `RemoveTeam` events.
#[repr(C)]
#[derive(Debug)]
#[cfg_attr(not(feature = "player-build"), derive(Default))]
pub struct GraphwarTeamManager {
    pub self_weak: Weak<RefCell<Self>>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub container: Weak<RefCell<GraphwarModuleContainer>>,
    pub data: Arc<Mutex<GraphwarTeamData>>,
}

impl GraphwarTeamManager {
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        let team_manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                container,
                data: Arc::new(Mutex::new(GraphwarTeamData::new())),
            })
        });
        team_manager.borrow_mut().subscribe_to_events_event_handler(handler);
        team_manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let replay = self.self_weak.clone();
        handler.subscribe_to_event(
            "new_connection_event",
            Box::new(move |event| {
                WeakCaller::call(replay.clone(), Self::send_all_info_events, event);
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

    pub fn get_data(&self) -> Arc<Mutex<GraphwarTeamData>> {
        Arc::clone(&self.data)
    }

    pub fn add_to_team(&mut self, entity_id: u32, team: GraphwarTeam) {
        let mut data = self.data.lock().unwrap();
        data.teams.insert(entity_id, team);
        self.event_queue.borrow_mut().add_event(GraphwarEvent::TeamInfo(
            ge::TeamInfoEvent { entity_id, team }));
    }

    pub fn remove_from_team(&mut self, entity_id: u32) {
        let mut data = self.data.lock().unwrap();
        if data.teams.remove(&entity_id).is_some() {
            self.event_queue.borrow_mut().add_event(GraphwarEvent::RemoveTeam(ge::RemoveTeamEvent { entity_id }));
        }
    }

    pub fn get_team(&self, entity_id: u32) -> Option<GraphwarTeam> {
        self.data.lock().unwrap().get_team(entity_id)
    }

    pub fn get_most_empty_team(&self) -> GraphwarTeam {
        let data = self.data.lock().unwrap();
        let mut team1 = 0;
        let mut team2 = 0;

        for team in data.teams.values() {
            match team {
                GraphwarTeam::Team1 => team1 += 1,
                GraphwarTeam::Team2 => team2 += 1,
            }
        }

        if team1 <= team2 {
            GraphwarTeam::Team1
        } else {
            GraphwarTeam::Team2
        }
    }

    /// Send each current assignment when a connection joins.
    pub fn send_all_info_events(&mut self, _event: &GraphwarEvent) {
        let data = self.data.lock().unwrap();
        for (entity_id, team) in &data.teams {
            self.event_queue.borrow_mut().add_event(GraphwarEvent::TeamInfo(
                ge::TeamInfoEvent { entity_id: *entity_id, team: *team }));
        }
    }

    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        match *event {
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) => {
                self.remove_from_team(entity_id);
            }
            _ => panic!(),
        }
    }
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

const _: () = {
    assert!(std::mem::size_of::<GraphwarTeamData>() == 48);
    assert!(std::mem::size_of::<GraphwarTeamManager>() == 32);
    assert!(std::mem::offset_of!(GraphwarTeamManager, container) == 0x10);
    assert!(std::mem::offset_of!(GraphwarTeamManager, data) == 0x18);
};

pub type TeamTable = GraphwarTeamManager;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_team_manager.rs"]
mod tests;

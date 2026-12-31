//! Reverse-engineering audit metadata for `graphwar_team_manager`.

use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};

/// Niche discriminant byte returned by `Option<GraphwarTeam>::None`.
pub const MISSING_TEAM_BYTE: u8 = 2;

/// Low-byte discriminant for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u8 = 14;
/// Low-byte discriminant for `team_info_event`.
pub const EVENT_TEAM_INFO: u8 = 24;
/// Low-byte discriminant for `remove_team_event`.
pub const EVENT_REMOVE_TEAM: u8 = 25;

/// In-memory `GraphwarEvent` tag word for `TeamInfo`.
pub const TAG_TEAM_INFO: u64 = 0x8000_0000_0000_0018;
/// In-memory `GraphwarEvent` tag word for `RemoveTeam`.
pub const TAG_REMOVE_TEAM: u64 = 0x8000_0000_0000_0019;
/// In-memory `GraphwarEvent` tag word for `EntityRemoved`.
pub const TAG_ENTITY_REMOVED: u64 = 0x8000_0000_0000_000e;

/// Audit descriptor for an outbound team event.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TeamEvent {
    TeamInfo { player_id: u32, team: GraphwarTeam },
    RemoveTeam { player_id: u32 },
}

impl TeamEvent {
    pub const fn tag(&self) -> u64 {
        match self {
            TeamEvent::TeamInfo { .. } => TAG_TEAM_INFO,
            TeamEvent::RemoveTeam { .. } => TAG_REMOVE_TEAM,
        }
    }

    pub const fn discriminant_low(&self) -> u8 {
        match self {
            TeamEvent::TeamInfo { .. } => EVENT_TEAM_INFO,
            TeamEvent::RemoveTeam { .. } => EVENT_REMOVE_TEAM,
        }
    }

    pub const fn payload_len(&self) -> usize {
        match self {
            TeamEvent::TeamInfo { .. } => 5,
            TeamEvent::RemoveTeam { .. } => 4,
        }
    }
}

/// Event subscriptions registered by `GraphwarTeamManager::new` as `(name, byte_len)`.
pub const SUBSCRIBED_EVENTS: [(&str, usize); 2] = [
    ("new_connection_event", 20),
    ("entity_removed_event", 20),
];

impl GraphwarTeamManager {
    /// Raw discriminant calculation for comparison with the typed team counts.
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

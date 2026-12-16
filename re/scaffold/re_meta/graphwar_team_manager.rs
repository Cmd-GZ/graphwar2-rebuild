//! Reverse-engineering audit metadata for `graphwar_team_manager`.

use crate::graphwar_team_manager::GraphwarTeam;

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

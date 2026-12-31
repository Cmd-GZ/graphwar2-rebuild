//! Team orientation helpers used by the battlefield, entity, and effect drawers.

use crate::graphwar_computer_player_manager::ComputerPlayers;
use crate::graphwar_game_client::GraphwarGameClient;
use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use crate::graphwar_turn_manager::GraphwarTurnManager;

/// Local human team presence and turn flags used to orient the game board.
#[repr(C)]
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct TeamOverview {
    pub has_local_team1: bool,
    pub has_local_team2: bool,
    pub team1_on_turn: bool,
    pub team2_on_turn: bool,
}

pub struct GraphwarDrawUtil;
impl GraphwarDrawUtil {
    pub fn get_team_overview(client: Option<&GraphwarGameClient>) -> TeamOverview {
        let mut overview = TeamOverview::default();
        if let Some(client) = client {
            let local_player_manager = client.get_module::<GraphwarLocalPlayerManager>();
            let bot_manager = client.get_module::<ComputerPlayers>();
            let team_manager = client.get_module::<GraphwarTeamManager>();
            let turn_manager = client.get_module::<GraphwarTurnManager>();
            let current_turn_players = turn_manager.borrow().get_current_turn_players();

            for player_id in local_player_manager.borrow().player_ids.iter() {
                let team = team_manager.borrow().get_team(*player_id);
                let on_turn = current_turn_players.contains(player_id);
                let is_bot = bot_manager.borrow().is_computer_player(*player_id);
                if !is_bot {
                    overview.include_local(team, on_turn);
                }
            }
        }
        overview
    }
}

impl TeamOverview {
    pub const fn packed(self) -> u32 {
        u32::from_le_bytes([
            self.has_local_team1 as u8,
            self.has_local_team2 as u8,
            self.team1_on_turn as u8,
            self.team2_on_turn as u8,
        ])
    }

    pub(crate) fn include_local(&mut self, team: Option<GraphwarTeam>, on_turn: bool) {
        match team {
            Some(GraphwarTeam::Team1) => {
                self.has_local_team1 = true;
                self.team1_on_turn |= on_turn;
            }
            Some(GraphwarTeam::Team2) => {
                self.has_local_team2 = true;
                self.team2_on_turn |= on_turn;
            }
            None => {}
        }
    }
}

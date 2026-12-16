//! Team orientation helpers used by the battlefield, entity, and effect drawers.

use crate::graphwar_computer_player_manager::ComputerPlayers;
use crate::graphwar_game_client::GraphwarGameClient;
use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use crate::graphwar_module_container::GraphwarModuleContainer;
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

pub struct GraphwarDrawUtil;

impl GraphwarDrawUtil {
    pub fn get_team_overview(client: Option<&GraphwarGameClient>) -> TeamOverview {
        let Some(client) = client else {
            return TeamOverview::default();
        };
        Self::from_modules(&client.modules.borrow())
    }

    pub fn is_reversed(client: Option<&GraphwarGameClient>) -> bool {
        let overview = Self::get_team_overview(client);
        (!overview.has_local_team1 && overview.has_local_team2)
            || (!overview.team1_on_turn && overview.team2_on_turn)
    }

    #[cfg(feature = "gdext-bindings")]
    pub fn set_plane_transform(
        control: &mut godot::obj::Gd<godot::classes::Control>,
        client: Option<&GraphwarGameClient>,
    ) {
        use godot::builtin::{Transform2D, Vector2};
        let size = control.get_size();
        let unit = size.x / 50.0;
        let x_scale = if Self::is_reversed(client) { -unit } else { unit };
        control.draw_set_transform_matrix(Transform2D::from_cols(
            Vector2::new(x_scale, 0.0),
            Vector2::new(0.0, -unit),
            size * 0.5,
        ));
    }

    pub(crate) fn from_modules(modules: &GraphwarModuleContainer) -> TeamOverview {
        let mut overview = TeamOverview::default();
        let local = modules.get_module::<GraphwarLocalPlayerManager>().unwrap();
        let bots = modules.get_module::<ComputerPlayers>().unwrap();
        let teams = modules.get_module::<GraphwarTeamManager>().unwrap();
        let turns = modules.get_module::<GraphwarTurnManager>().unwrap();
        let current = turns.borrow().get_current_turn_players();
        for &id in &local.borrow().player_ids {
            let team = teams.borrow().get_team(id);
            let on_turn = current.contains(&id);
            // Computer-controlled players do not contribute to local human orientation flags.
            if !bots.borrow().is_computer_player(id) {
                overview.include_local(team, on_turn);
            }
        }
        overview
    }
}

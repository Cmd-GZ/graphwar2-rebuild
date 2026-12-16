//! GraphwarDrawUtil 的唯一导出方法（Android 2.0.60 `0x4c3b38`）。
//!
//! 〔观测〕Linux `0x4be6e0` 读取可空客户端的 +0x40 容器。四次查找分别是
//! 本地玩家、电脑玩家、队伍、回合。`0x4beb95..0x4bebb6` 将四个布尔值
//! 按低到高字节装进 eax，供棋盘、实体、特效和结算弹窗读取。
//! 〔逐位〕受控玩家与回合输入见 `tools/draw_util_oracle.py`。
//! 〔推断〕原始类型的字段拼写及工具类型是否为空结构体。

use crate::graphwar_computer_player_manager::ComputerPlayers;
use crate::graphwar_game_client::GraphwarGameClient;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use crate::graphwar_turn_manager::GraphwarTurnManager;

/// 位 0、8、16、24 均只统计本机且不在电脑玩家表中的玩家。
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
        let local = modules.get_module::<GraphwarLocalPlayerManager>().unwrap(); // 0x46c430
        let bots = modules.get_module::<ComputerPlayers>().unwrap(); // 0x46b460
        let teams = modules.get_module::<GraphwarTeamManager>().unwrap(); // 0x46b8b0
        let turns = modules.get_module::<GraphwarTurnManager>().unwrap(); // 0x46b740
        let current = turns.borrow().get_current_turn_players(); // 0x4be7f1
        for &id in &local.borrow().player_ids {
            let team = teams.borrow().get_team(id); // 0x4be997
            let on_turn = current.contains(&id);
            // 0x4be904 → 0x4be950，命中电脑玩家键后跳过全部四个标志。
            if !bots.borrow().is_computer_player(id) {
                overview.include_local(team, on_turn);
            }
        }
        overview
    }
}

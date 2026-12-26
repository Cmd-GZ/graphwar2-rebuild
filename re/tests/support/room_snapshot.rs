//! Snapshot of the Linux #7 state, result vectors and obstacle grid.
use gw2_rebuild::_scaffold::id_probe::IdProbe;
use gw2_rebuild::graphwar_game_state_manager::{GraphwarGameStateManager, ShotResult};
use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;
use serde_json::{Value, json};

pub fn digest(bytes: impl IntoIterator<Item = u8>) -> String {
    let h = bytes.into_iter().fold(0xcbf29ce484222325u64, |h, byte| {
        (h ^ u64::from(byte)).wrapping_mul(0x100000001b3)
    });
    format!("{h:016x}")
}

fn shot(result: &ShotResult) -> Value {
    match result {
        ShotResult::Path { points, owner, .. } => {
            let hash = digest(
                points
                    .iter()
                    .flat_map(|&(x, y)| x.to_le_bytes().into_iter().chain(y.to_le_bytes())),
            );
            json!(["path", owner, points.len(), hash])
        }
        ShotResult::Hit { target, index } => json!(["hit", target, index]),
        ShotResult::Miss {
            owner,
            target,
            distance,
        } => json!(["miss", owner, target, distance.to_bits()]),
        ShotResult::Obstacle { x, y, owner, index } => {
            json!(["obstacle", owner, index, x.to_bits(), y.to_bits()])
        }
        ShotResult::Count { .. } => panic!("count_obstacles is false for 0x470eb0"),
    }
}

pub fn snapshot(
    g: &GraphwarGameStateManager,
    grid: &GraphwarObstacleManager,
    ids: &IdProbe,
) -> Value {
    let mut triggers: Vec<_> = g
        .pending_tick_triggers
        .iter()
        .map(|(&tick, group)| (tick, group.len()))
        .collect();
    triggers.sort_unstable();
    let hash = digest(grid.data.lock().unwrap().cells.iter().copied());
    json!({
        "ids":ids.cursor(), "phase":g.state.index(), "turn":g.turn_count,
        "winner":g.winner.map_or(3, |value| value as u8), "back":g.return_to_setup_tick, "pending":g.pending_fire,
        "sync":g.sync_waiting, "triggers":triggers, "grid":hash,
        "shots":g.shot_results.iter().map(shot).collect::<Vec<_>>()
    })
}

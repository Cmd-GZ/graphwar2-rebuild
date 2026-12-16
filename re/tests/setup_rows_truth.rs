//! The setup row pass in the supplied Linux build, driven in tools/setup_rows_oracle.py.
//! Run the same inputs through the live client managers. The Godot companion
//! inspects the actual scene nodes and retained textures after socket delivery.
use gw2_rebuild::{
    graphwar_event::GraphwarEvent,
    graphwar_game_client::live_runtime::LiveGameClient,
    graphwar_setup_control::{soldier_slot_visibility, Team},
    graphwar_team_manager::GraphwarTeam,
    graphwar_texture_loader::{FACES, HATS, SKINS},
};
use serde::Deserialize;

#[derive(Debug, Deserialize, PartialEq)]
struct Row {
    pid: u32,
    team: u8,
    visible: Vec<bool>,
    name: Option<String>,
    textures: [Option<String>; 3],
}

#[derive(Deserialize)]
struct Frame {
    events: Vec<GraphwarEvent>,
    rows: Vec<Row>,
}

#[test]
fn delayed_player_fields_match_the_original_setup_pass() {
    let mut client = LiveGameClient::from_replay(Vec::new(), None, Default::default());
    let trace = include_str!("../fixtures/setup_rows_truth.jsonl");
    for (i, text) in trace.lines().enumerate() {
        let mut frame: Frame = serde_json::from_str(text).unwrap();
        for event in frame.events {
            client.dispatch_inbound_event(event);
            client.drain_client_events();
        }
        let mut rows = Vec::new();
        let players = client.players_snapshot();
        if i == 0 {
            // Even with neither team, name nor skin, this player still participates
            // in the leader calculation and player count.
            assert_eq!(players.len(), 1);
            assert_eq!(players[0].team, None);
            assert_eq!(players[0].name, None);
            assert_eq!(players[0].skin, None);
            assert_eq!(players[0].color, None);
        }
        for p in players {
            let Some(team) = p.team else { continue };
            let side = match team {
                GraphwarTeam::Team1 => Team::One,
                GraphwarTeam::Team2 => Team::Two,
            };
            rows.push(Row {
                pid: p.player_id,
                team: team.as_byte(),
                name: p.name,
                visible: soldier_slot_visibility(Some(side), usize::from(p.soldiers), 5),
                textures: [
                    p.skin.filter(|s| SKINS.contains(&s.as_str())),
                    p.face.filter(|s| FACES.contains(&s.as_str())),
                    p.hat.filter(|s| HATS.contains(&s.as_str())),
                ],
            });
        }
        frame.rows.sort_by_key(|r| r.pid);
        assert_eq!(rows, frame.rows, "frame {}", i + 1);
    }
    assert_eq!(trace.lines().count(), 24);
}

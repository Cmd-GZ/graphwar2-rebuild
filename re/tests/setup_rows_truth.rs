//! The setup row pass in the supplied Linux build, driven in tools/setup_rows_oracle.py.
//! Run the same inputs through the live client managers. The Godot companion
//! inspects the actual scene nodes and retained textures after socket delivery.
use gw2_rebuild::{
    graphwar_event::GraphwarEvent,
    _scaffold::live_runtime::LiveGameClient,
    graphwar_setup_control::{resolve_rank_icon, soldier_slot_visibility, Team},
    graphwar_team_manager::GraphwarTeam,
    graphwar_texture_loader::{TextureCatalog, FACES, HATS, SKINS},
};
use serde::Deserialize;

#[derive(Debug, Deserialize, PartialEq)]
struct Row {
    pid: u32,
    team: u8,
    visible: Vec<bool>,
    name: Option<String>,
    rank_icon: String,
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
    let loader = TextureCatalog::paths();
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
                rank_icon: resolve_rank_icon(p.rank, |rank| loader.get_rank_texture(rank)),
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
    assert_eq!(trace.lines().count(), 60);
}

#[test]
fn each_setup_entry_template_has_the_original_required_children() {
    let expected = [
        ("ChangeTeamButton", "GraphwarButton", 1),
        ("PlayerNameLabel", "Label", 1),
        ("RankIcon", "TextureRect", 1),
        ("SoldierIconContainer", "HBoxContainer", 1),
        ("SkinIcon", "TextureRect", 5),
        ("FaceIcon", "TextureRect", 5),
        ("HatIcon", "TextureRect", 5),
        ("EmptyIcon", "TextureRect", 5),
    ];
    let setups = [
        include_str!("../recovered-src/GameSetup.tscn"),
        include_str!("../../client/scenes/screens/game_setup.tscn"),
    ];
    for (team, arrow, original, rebuilt) in [
        (
            "Team1",
            "res://arrow_right.svg",
            include_str!("../recovered-src/team1_entry.tscn"),
            include_str!("../../client/scenes/screens/team1_entry.tscn"),
        ),
        (
            "Team2",
            "res://arrow_left.svg",
            include_str!("../recovered-src/team2_entry.tscn"),
            include_str!("../../client/scenes/screens/team2_entry.tscn"),
        ),
    ] {
        for setup in setups {
            assert!(setup.contains(&format!(
                r#"[node name="{team}Container" type="VBoxContainer""#
            )));
        }
        for scene in [original, rebuilt] {
            let button = scene
                .split_once(r#"[node name="ChangeTeamButton" type="GraphwarButton""#)
                .expect("missing ChangeTeamButton")
                .1;
            let icon = button
                .lines()
                .take_while(|line| !line.starts_with('['))
                .find_map(|line| line.strip_prefix("icon = ExtResource("))
                .and_then(|value| value.strip_suffix(')'))
                .expect("missing change-team icon");
            let texture = format!(r#"[ext_resource type="Texture2D" path="{arrow}" id={icon}]"#);
            assert!(scene.lines().any(|line| line == texture), "{team} {arrow}");
        }
        for (node, class, count) in expected {
            let key = format!(r#"[node name="{node}" type="{class}""#);
            for scene in [original, rebuilt] {
                assert_eq!(scene.matches(&key).count(), count, "{team} {node}");
            }
        }
    }
}

//! Linux 0x3e2830 → 0x473520 / 0x4780c0, projected inputs in tools/replay_endings_oracle.py.
use gw2_rebuild::_scaffold::replaydiff::{Inputs, Replay};
use gw2_rebuild::graphwar_event::GraphwarEvent;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_state_manager::{GraphwarGameState, GraphwarGameStateManager};
use gw2_rebuild::graphwar_life_manager::LifeState;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, TeamTable};
use serde::Deserialize;
use serde_json::json;

#[derive(Deserialize)]
struct Ending {
    file: String,
    tick: i64,
    count: u32,
    limit: Option<u32>,
    teams: Vec<(u32, u8)>,
    life: Vec<(u32, u8)>,
    flags: [u8; 2],
    winner: u8,
}

fn rows() -> impl Iterator<Item = Ending> {
    include_str!("../fixtures/replay_endings_truth.jsonl")
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
}

fn compare(row: &Ending, replay: &Replay) {
    let file = &row.file;
    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    client.process_events();
    let stop = replay
        .msgs
        .iter()
        .position(|m| {
            m.kind == "GameStateInfo" && m.get_str("game_state").as_deref() == Some("EndingGame")
        })
        .unwrap();
    assert_eq!(replay.msgs[stop].tick, row.tick, "{file}");
    for (i, m) in replay.msgs[..=stop].iter().enumerate() {
        if i == stop
            || matches!(
                m.kind.as_str(),
                "TeamInfo"
                    | "RemoveTeam"
                    | "LifeInfo"
                    | "EntityRemoved"
                    | "TurnCountInfo"
                    | "TurnLimitInfo"
                    | "PlayerInfo"
                    | "SoldierInfo"
                    | "TargetInfo"
            )
        {
            client.inject_event(GraphwarEvent::deserialize(m.canonical().as_bytes()).unwrap());
            client.process_events();
        }
    }
    let modules = client.modules.borrow();
    let gsm = modules.get_module::<GraphwarGameStateManager>().unwrap();
    let teams = modules.get_module::<TeamTable>().unwrap();
    let life = modules.get_module::<LifeState>().unwrap();
    let gsm = gsm.borrow();
    let expected = (row.flags[0] != 0, row.flags[1] != 0);
    assert_eq!(gsm.get_alive_teams(), expected, "{file}");
    assert_eq!(gsm.state, GraphwarGameState::EndingGame, "{file}");
    assert_eq!(gsm.winner.map(|r| r as u8), Some(row.winner), "{file}");
    assert_eq!(gsm.turn_count, row.count, "{file}");
    assert_eq!(gsm.turn_limit, row.limit, "{file}");

    // The offline calculator uses team IDs 1/2. The client stores the raw 0/1 bytes.
    let model = Inputs::scan(replay, stop).offline_match(row.tick);
    assert_eq!(model.get_alive_teams(), expected, "{file}");
    assert_eq!(model.turn_count, i64::from(row.count), "{file}");
    assert_eq!(model.turn_limit, row.limit.map(i64::from), "{file}");
    let winner = model
        .ending()
        .unwrap_or_else(|| panic!("no ending for {file}"))
        .winner;
    assert_eq!(winner, (row.winner < 2).then_some(row.winner + 1), "{file}");

    assert_eq!(teams.borrow().len(), row.teams.len(), "{file}");
    assert_eq!(model.teams.len(), row.teams.len(), "{file}");
    for &(id, byte) in &row.teams {
        assert_eq!(
            teams.borrow().get_team(id),
            GraphwarTeam::from_byte(byte),
            "{file}/{id}"
        );
        assert_eq!(
            model.teams.get(&i64::from(id)),
            Some(&(byte + 1)),
            "{file}/{id}"
        );
    }
    assert_eq!(
        life.borrow().get_all_entities().len(),
        row.life.len(),
        "{file}"
    );
    assert_eq!(
        model.life().get_all_entities().len(),
        row.life.len(),
        "{file}"
    );
    for &(id, byte) in &row.life {
        assert_eq!(life.borrow().get_alive(id), Some(byte != 0), "{file}/{id}");
        assert_eq!(model.life().get_alive(id), Some(byte != 0), "{file}/{id}");
    }
}

#[test]
fn ending_bytes_from_original_tables_without_geometry() {
    let mut results = [0; 3];
    for row in rows() {
        let mut lines = String::new();
        let mut send = |event| {
            lines.push_str(&json!({"tick":row.tick,"event":event}).to_string());
            lines.push('\n');
        };
        for &(id, byte) in &row.teams {
            let team = GraphwarTeam::from_byte(byte).unwrap().wire_name();
            send(json!({"TeamInfo":{"entity_id":id,"team":team}}));
        }
        for &(id, byte) in &row.life {
            send(json!({"LifeInfo":{"entity_id":id,"alive":byte==1}}));
        }
        if let Some(limit) = row.limit {
            send(json!({"TurnLimitInfo":{"turn_limit":limit}}));
        }
        send(json!({"TurnCountInfo":{"turn_count":row.count}}));
        send(json!({"GameStateInfo":{"game_state":"EndingGame"}}));
        compare(&row, &Replay::from_bytes(lines.as_bytes()).unwrap());
        results[row.winner as usize] += 1;
    }
    assert_eq!(results, [129, 64, 24]);
}

#[test]
#[ignore = "requires the private frozen replay snapshot"]
fn recorded_inputs_up_to_each_ending() {
    let dir_buf = gw2_re::repo_root().join(".reference/replays/gw2-replays-snapshot/replays");
    let dir = dir_buf.as_path();
    for row in rows() {
        compare(&row, &Replay::load(&dir.join(&row.file)).unwrap());
    }
}

#[test]
fn losing_team_membership_does_not_remove_a_live_circle() {
    use gw2_rebuild::_scaffold::replay::Replay as Display;
    use gw2_rebuild::_scaffold::replaydiff::split_batches;

    let mut rows = vec![
        json!({"TeamInfo":{"entity_id":71,"team":"Team2"}}),
        json!({"LifeInfo":{"entity_id":71,"alive":true}}),
        json!({"PosInfo":{"entity_id":71,"pos_x":-4,"pos_y":0,"radius":0.4}}),
    ];
    for event in [
        None,
        Some(json!({"RemoveTeam":{"entity_id":71}})),
        Some(json!({"TeamInfo":{"entity_id":71,"team":"Team2"}})),
        Some(json!({"EntityRemoved":{"entity_id":71}})),
    ] {
        rows.extend(event);
        rows.extend([
            json!({"GameStateInfo":{"game_state":"CalculatingResults"}}),
            json!({"FunctionPoints":{"owner_id":71,"start_x":-4,"start_y":0,"end_x":4}}),
            json!({"GameStateInfo":{"game_state":"ExecutingResults"}}),
        ]);
    }
    let stream = rows
        .iter()
        .enumerate()
        .map(|(i, event)| json!({"event":event, "tick":i+1}).to_string())
        .collect::<Vec<_>>()
        .join("\n");
    let replay = Replay::from_bytes(stream.as_bytes()).unwrap();
    let display = Display::parse_bytes(stream.as_bytes()).unwrap();
    let batches = split_batches(&replay);
    assert_eq!(batches.len(), 4);
    for (i, b) in batches.iter().enumerate() {
        let member = i == 0 || i == 2;
        let present = i != 3;
        let state = display.state_at(b.start as i64);
        assert_eq!(state.team_index(71), if member { 1 } else { -1 });
        assert_eq!(state.visible_entities().len(), usize::from(present));
        assert_eq!(b.shots[0].flip, member);
        let model = Inputs::scan(&replay, b.start).offline_match(1);
        assert_eq!(model.get_alive_teams(), (false, member));
        assert_eq!(model.life().get_alive(71), present.then_some(true));
        assert_eq!(model.soldiers.len(), usize::from(present));
    }
}

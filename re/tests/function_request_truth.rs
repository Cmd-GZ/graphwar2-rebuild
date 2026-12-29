//! The fixtures observe real manager lookups and event pushes in 0x4754c0 and
//! 0x475f50. The AArch64 fire path checks the same pending IDs up to 0x4a7160.
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_turn_manager::{TurnManager, TurnMode};
use gw2_rebuild::_scaffold::turnstate::GameState;
use serde::Deserialize;
use serde_json::Value;
use std::cell::RefCell;
use std::rc::Rc;

const TRUTH: &str = include_str!("../fixtures/function_request_truth.jsonl");

#[derive(Deserialize)]
struct Cases {
    roster: Vec<(u32, u32)>,
    fire: Vec<Fire>,
    flush: Vec<Flush>,
}

#[derive(Deserialize)]
struct Fire {
    state: usize,
    server: bool,
    pending: Vec<u32>,
    player: u32,
    #[serde(flatten)]
    observed: Observed,
}

#[derive(Deserialize)]
struct Flush {
    pending: Vec<u32>,
    #[serde(flatten)]
    observed: Observed,
}

#[derive(Deserialize)]
struct Turns {
    mode: u8,
    turns: Vec<(u32, u32)>,
    updates: Vec<Update>,
}

#[derive(Deserialize)]
struct Update {
    state: usize,
    player: u32,
    text: String,
    #[serde(flatten)]
    observed: Observed,
}

#[derive(Deserialize)]
struct Observed {
    calls: Vec<String>,
    kept: Vec<u32>,
    events: Vec<Value>,
    after: u8,
}

fn room(roster: &[(u32, u32)]) -> (GraphwarGameClient, Rc<RefCell<GraphwarGameStateManager>>) {
    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    client.event_handler.process_events();
    let soldiers = client
        .modules
        .borrow()
        .get_module::<SoldierTable>()
        .unwrap();
    for &(id, player) in roster {
        soldiers.borrow_mut().set_silent(id, player);
    }
    let gsm = client
        .modules
        .borrow()
        .get_module::<GraphwarGameStateManager>()
        .unwrap();
    (client, gsm)
}

fn compare(
    client: &GraphwarGameClient,
    gsm: &GraphwarGameStateManager,
    expected: &Observed,
    simultaneous_updates: bool,
) {
    assert_eq!(gsm.state.index(), expected.after);
    assert_eq!(gsm.pending_fire, expected.kept);
    let mut events: Vec<Value> = client
        .event_queue
        .borrow_mut()
        .drain_entries()
        .iter()
        .map(|e| {
            serde_json::from_slice(&e.serialize().unwrap()).unwrap()
        })
        .collect();
    // Only the order between simultaneous players depends on RandomState.
    if simultaneous_updates {
        events.sort_by_key(|e| e["FunctionInfo"]["owner_id"].as_u64().unwrap());
    }
    assert_eq!(events, expected.events);
}

#[test]
fn retain_and_timeout_preserve_the_pending_allocation_and_event_order() {
    let cases: Cases = serde_json::from_str(TRUTH.lines().next().unwrap()).unwrap();
    let (client, manager) = room(&cases.roster);
    let mut gsm = manager.borrow_mut();
    assert_eq!(cases.fire.len(), 36);
    for case in cases.fire {
        gsm.state = GameState::VARIANTS[case.state];
        gsm.is_server = case.server;
        gsm.pending_fire = case.pending;
        let storage = (gsm.pending_fire.as_ptr(), gsm.pending_fire.capacity());
        let waiting = gsm.state == GameState::WaitingForFunctions;
        gsm.request_fire_function(case.player);
        let calculated = waiting && gsm.state != GameState::WaitingForFunctions;
        assert_eq!(
            calculated,
            case.observed.calls.iter().any(|s| s == "calculate")
        );
        assert_eq!(
            storage,
            (gsm.pending_fire.as_ptr(), gsm.pending_fire.capacity())
        );
        compare(&client, &gsm, &case.observed, false);
    }
    assert_eq!(cases.flush.len(), 3);
    for case in cases.flush {
        gsm.state = GameState::WaitingForFunctions;
        gsm.is_server = true;
        gsm.pending_fire = case.pending;
        let storage = (gsm.pending_fire.as_ptr(), gsm.pending_fire.capacity());
        gsm.fire_functions();
        assert_eq!(
            storage,
            (gsm.pending_fire.as_ptr(), gsm.pending_fire.capacity())
        );
        compare(&client, &gsm, &case.observed, false);
    }
}

#[test]
fn update_uses_current_turn_instead_of_the_pending_list() {
    let cases: Cases = serde_json::from_str(TRUTH.lines().next().unwrap()).unwrap();
    let mut checked = 0;
    for line in TRUTH.lines().skip(1) {
        let group: Turns = serde_json::from_str(line).unwrap();
        let (client, manager) = room(&cases.roster);
        let turns = client.modules.borrow().get_module::<TurnManager>().unwrap();
        turns.borrow_mut().set_turn_mode(match group.mode {
            0 => TurnMode::SequentialTurns,
            1 => TurnMode::SimultaneousTurns,
            _ => unreachable!(),
        });
        for (player, soldier) in group.turns {
            turns.borrow_mut().set_turn(player, soldier);
        }
        client.event_queue.borrow_mut().clear();
        let mut gsm = manager.borrow_mut();
        gsm.is_server = true;
        gsm.pending_fire = vec![99, 20, 42];
        let storage = gsm.pending_fire.as_ptr();
        for request in group.updates {
            gsm.state = GameState::VARIANTS[request.state];
            gsm.request_update_function(request.player, &request.text);
            assert_eq!(storage, gsm.pending_fire.as_ptr());
            compare(&client, &gsm, &request.observed, group.mode == 1);
            checked += 1;
        }
    }
    assert_eq!(checked, 90);
}

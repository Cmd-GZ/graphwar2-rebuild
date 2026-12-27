//! Slot captures and game-client requests from tools/input_delivery_oracle.py.
//! No sockets or game loop. Read each new event at the return of the callback.
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::_scaffold::function_probe::{button_requests, ButtonRequest};
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use gw2_rebuild::graphwar_turn_manager::{GraphwarTurnManager, TurnMode};
use serde_json::{Value, json};

fn cases() -> impl Iterator<Item = Value> {
    include_str!("../fixtures/input_delivery.jsonl")
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
}

fn id(x: &Value) -> u32 {
    x.as_u64().unwrap().try_into().unwrap()
}

fn prepare(backend: &mut GraphwarBackend, state: &Value) -> Vec<u32> {
    let client = backend
        .client
        .insert(GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None));
    let mut feed = |e| {
        client.inject_event(e);
        client.process_events();
    };
    feed(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 18 }));
    let turn_mode = match state["mode"].as_str().unwrap() {
        "SequentialTurns" => TurnMode::SequentialTurns,
        "SimultaneousTurns" => TurnMode::SimultaneousTurns,
        other => panic!("unknown mode {other}"),
    };
    feed(GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent { turn_mode }));
    for p in state["players"].as_array().unwrap() {
        feed(GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: id(&p[0]),
            connection_id: id(&p[1]),
        }));
    }
    for t in state["turns"].as_array().unwrap() {
        feed(GraphwarEvent::TurnInfo(ge::TurnInfoEvent { player_id: id(&t[0]), soldier_id: id(&t[1]) }));
    }
    if !state["game_state"].is_null() {
        let game_state = serde_json::from_value(state["game_state"].clone()).unwrap();
        feed(GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state }));
    }
    let modules = client.modules.borrow();
    let local = modules.get_module::<GraphwarLocalPlayerManager>().unwrap();
    assert_eq!(json!(local.borrow().player_ids), state["local"]);
    let turns = modules.get_module::<GraphwarTurnManager>().unwrap();
    let order = turns.borrow().get_current_turn_players();
    order
}

fn exercise(backend: &mut GraphwarBackend, steps: &Value) {
    for step in steps.as_array().unwrap() {
        let text = step["text"].as_str().unwrap();
        let calls = &step["calls"];
        match step["role"].as_str().unwrap() {
            "edit" => {
                let sent = backend.function_text_update(text);
                assert_eq!(sent, calls == &json!(["update", "players"]), "{step}");
            }
            "submit" | "keypad" => {
                let requests = button_requests(backend, text);
                let expected =
                    if calls == &json!(["button", "fire", "update", "players", "players"]) {
                        vec![ButtonRequest::Fire(step["cached"].as_str().unwrap().to_owned())]
                    } else if step["added"][0][0] == 31 {
                        vec![ButtonRequest::StartGame]
                    } else {
                        Vec::new()
                    };
                assert_eq!(requests, expected, "{step}");
            }
            role => panic!("unknown callback {role}"),
        }
        assert_eq!(backend.function_text, step["cached"]);
        let mut added = Vec::new();
        if let Some(client) = backend.client.as_ref() {
            let mut queue = client.event_queue.borrow_mut();
            while let Some(e) = queue.get_event() {
                let wire = e.serialize().unwrap();
                added.push(json!([e.wire_tag(), String::from_utf8(wire).unwrap()]));
            }
        }
        assert_eq!(json!(added), step["added"], "{step}");
    }
}

#[test]
fn input_cache_survives_client_changes_and_only_eligible_turns_enqueue() {
    for row in cases().filter(|r| r["case"] != "sim") {
        let mut backend = GraphwarBackend::default();
        exercise(&mut backend, &row["start"]);
        let state = &row["state"];
        let mut order = prepare(&mut backend, state);
        let mut expected: Vec<_> = state["order"].as_array().unwrap().iter().map(id).collect();
        // With no known players, order has no effect on eligibility.
        if row["case"] == "unknown" {
            order.sort_unstable();
            expected.sort_unstable();
        }
        assert_eq!(order, expected, "{}", row["case"]);
        exercise(&mut backend, &row["steps"]);
        backend.client = None;
        exercise(&mut backend, &row["end"]);
    }
}

#[test]
fn simultaneous_clients_follow_their_actual_bucket_order_skipping_remote_and_bot_players() {
    let rows: Vec<_> = cases().filter(|r| r["case"] == "sim").collect();
    // Confirm native selection for both possible first locals across all six orders.
    assert_eq!(rows.len(), 6);
    for row in &rows {
        let state = &row["state"];
        for variant in row["variants"].as_array().unwrap() {
            let first = state["order"].as_array().unwrap().iter().find(|p| {
                state["local"].as_array().unwrap().contains(p)
                    && !variant["bots"].as_array().unwrap().contains(p)
            });
            for step in variant["callbacks"].as_array().unwrap() {
                let events = step["added"].as_array().unwrap();
                let count = if first.is_none() {
                    0
                } else if step["role"] == "edit" {
                    1
                } else {
                    2
                };
                assert_eq!(events.len(), count);
                for entry in events {
                    let body: Value = serde_json::from_str(entry[1].as_str().unwrap()).unwrap();
                    let event = match id(&entry[0]) {
                        34 => "FunctionUpdateRequest",
                        32 => "FunctionFireRequest",
                        tag => panic!("unexpected tag {tag}"),
                    };
                    assert_eq!(&body[event]["player_id"], first.unwrap());
                }
            }
        }
    }
    // A Rust HashMap chooses its own seed. Match by order, without sorting IDs,
    // pinning a platform-specific hash or requiring a lucky random permutation.
    let mut backend = GraphwarBackend::default();
    let order = prepare(&mut backend, &rows[0]["state"]);
    let row = rows
        .iter()
        .find(|r| r["state"]["order"] == json!(order))
        .unwrap();
    let client = backend.client.as_ref().unwrap();
    let bots = client
        .modules
        .borrow()
        .get_module::<GraphwarComputerPlayerManager>()
        .unwrap();
    for variant in row["variants"].as_array().unwrap() {
        for pid in variant["bots"].as_array().unwrap().iter().map(id) {
            bots.borrow_mut()
                .add_computer_player(pid, 0, 0, 0, 0);
        }
        // Bot profile events precede this input. Only compare the new requests.
        while backend
            .client
            .as_ref()
            .unwrap()
            .event_queue
            .borrow_mut()
            .get_event()
            .is_some()
        {}
        exercise(&mut backend, &variant["callbacks"]);
        for pid in variant["bots"].as_array().unwrap().iter().map(id) {
            assert!(bots.borrow().is_computer_player(pid));
            bots.borrow_mut().handle_entity_removed_event(&GraphwarEvent::EntityRemoved(
                ge::EntityRemovedEvent { entity_id: pid },
            ));
            assert!(!bots.borrow().is_computer_player(pid));
        }
    }
}

// The original enters the TurnManager borrow error before trying the missing
// local player slot. See function_requests.py for both passes of a submit.
#[test]
fn turn_borrow_precedes_local_lookup() {
    use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
    use std::panic::{catch_unwind, AssertUnwindSafe};
    use std::rc::Rc;

    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let turns = client.get_module::<GraphwarTurnManager>();
    let queued = client.event_queue.borrow().len();
    let mut partial = GraphwarModuleContainer::new();
    partial.add_module(turns.clone());
    let original = client.modules.replace(partial);
    let owners = Rc::strong_count(&turns);
    let busy = turns.borrow_mut();
    for request in [GraphwarGameClient::update_function, GraphwarGameClient::fire_function] {
        let error = catch_unwind(AssertUnwindSafe(|| request(&mut client, "x"))).unwrap_err();
        let msg = error.downcast_ref::<String>().map(String::as_str)
            .or_else(|| error.downcast_ref::<&str>().copied()).unwrap();
        assert!(msg.contains("already mutably borrowed"), "{msg}");
        assert_eq!(Rc::strong_count(&turns), owners);
        assert_eq!(client.event_queue.borrow().len(), queued);
        assert_eq!(client.event_queue.borrow().staged_len(), 0);
    }
    drop(busy);
    client.modules.replace(original);
    client.fire_function("x");
    assert_eq!(client.event_queue.borrow().len(), queued);
    assert_eq!(client.event_queue.borrow().staged_len(), 0);
    assert!(turns.try_borrow_mut().is_ok());
}

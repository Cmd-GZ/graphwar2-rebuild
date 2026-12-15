//! 0x477bc0 and the seven real 0x3d3630 callback paths. See tools/state_callbacks_oracle.py.
use gw2_rebuild::events::Event;
use gw2_rebuild::graphwar_event::GraphwarEvent;
use gw2_rebuild::graphwar_event_handler::{DISPATCH_NAME_TAGS, GraphwarEventHandler};
use gw2_rebuild::graphwar_event_queue::{GraphwarEventQueue, QueuedEvent};
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_remote_event_handler::queued_event_to_graphwar_event;
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::TurnManager;
use gw2_rebuild::turnstate::GameState;
use serde_json::{Value, json};
use std::cell::RefCell;
use std::rc::{Rc, Weak};

fn rows() -> impl Iterator<Item = Value> {
    include_str!("../fixtures/state_callbacks_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
}

fn snapshot(g: &GraphwarGameStateManager) -> Value {
    let mut triggers: Vec<_> = g
        .pending_tick_triggers
        .iter()
        .map(|(&tick, group)| (tick, group.len()))
        .collect();
    triggers.sort_unstable();
    assert!(g.shot_results.is_empty());
    assert!(g.disconnection_reason.is_none());
    json!({
        "name":g.game_name, "players":g.players, "pending":g.pending_fire,
        "sync":g.sync_waiting, "votes":g.skip_votes, "removed":g.removed_entities,
        "back":g.return_to_setup_tick, "limit":g.turn_limit, "triggers":triggers,
        "turn":g.turn_count, "server":g.is_server as u8,
        "reset":g.reset_targets_on_partial_hit as u8, "lock":g.lock as u8,
        "winner":g.winner, "state":g.state.index()
    })
}

fn serialized(ev: &QueuedEvent) -> Value {
    let wire = queued_event_to_graphwar_event(ev).unwrap();
    serde_json::from_slice(&wire.serialize().unwrap()).unwrap()
}

#[test]
fn initial_state_and_first_notification_for_each_role() {
    assert_eq!(std::mem::size_of::<GraphwarGameStateManager>(), 296);
    let mut roles = Vec::new();
    for case in rows().filter(|r| r.get("ctor").is_some()) {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::with_queue(queue.clone());
        let server = case["ctor"] == 1;
        roles.push(server);
        let gsm = GraphwarGameStateManager::new(&mut handler, queue.clone(), Weak::new(), server);
        assert_eq!(snapshot(&gsm.borrow()), case["after"]);
        let events = queue
            .borrow_mut()
            .drain_entries()
            .iter()
            .map(serialized)
            .collect::<Vec<_>>();
        assert_eq!(&events, case["stream"].as_array().unwrap());
    }
    assert_eq!(roles, [false, true]);
}

fn local(value: &Value) -> QueuedEvent {
    let event = GraphwarEvent::deserialize(value.to_string().as_bytes()).unwrap();
    match event {
        GraphwarEvent::Tick(t) => QueuedEvent::TickEvent {
            current_tick: t.current_tick as u32,
        },
        GraphwarEvent::NewConnection(c) => QueuedEvent::NewConnection {
            connection_id: c.connection_id as u32,
        },
        GraphwarEvent::ConnectionRemoved(c) => QueuedEvent::ConnectionRemoved {
            connection_id: c.connection_id as u32,
            reason: c.reason,
        },
        GraphwarEvent::EntityRemoved(e) => QueuedEvent::EntityRemoved {
            entity_id: e.entity_id as u32,
        },
        GraphwarEvent::FunctionPoints(f) => QueuedEvent::FunctionPoints {
            owner_id: f.owner_id as u32,
            start_x: f.start_x,
            start_y: f.start_y,
            end_x: f.end_x,
        },
        GraphwarEvent::SkinGraphicsInfo(s) => QueuedEvent::SkinGraphicsInfo {
            entity_id: s.entity_id as u32,
            graphics_str: s.graphics_str,
        },
        GraphwarEvent::ChatMessage(m) => QueuedEvent::ChatMessage {
            entity_id: m.entity_id as u32,
            message: m.message,
        },
        _ => panic!("unexpected input {value}"),
    }
}

#[test]
fn seven_callbacks_match_the_linux_state_and_queue() {
    let mut tags = std::collections::BTreeSet::new();
    for (line, case) in rows().enumerate() {
        let Some(tag) = case["tag"].as_u64() else {
            continue;
        };
        tags.insert(tag);
        let mut c = GraphwarGameClient::new(None, None, || None);
        c.event_handler.process_events();
        let modules = c.modules.borrow();
        let state = modules.get_module::<GraphwarGameStateManager>().unwrap();
        let players = modules.get_module::<GraphwarPlayerManager>().unwrap();
        let soldiers = modules.get_module::<SoldierTable>().unwrap();
        let tick = modules.get_module::<GraphwarTickHandler>().unwrap();
        let turns = modules.get_module::<TurnManager>().unwrap();
        drop(modules);
        tick.borrow_mut().set_tick(1200);
        if let Some(timer) = case["timer"].as_u64() {
            turns.borrow_mut().set_end_of_turn_tick(1, timer as u32);
        }
        for i in 0..case["roster"].as_u64().unwrap() as u32 {
            players.borrow_mut().add_player(100 + i, 7 + i);
        }
        if tag == 51 {
            for id in [200, 201] {
                soldiers.borrow_mut().add_soldier(id, 100);
            }
        }
        c.event_handler.process_events();
        {
            let b = &case["before"];
            let mut g = state.borrow_mut();
            g.is_server = b["server"] == 1;
            g.lock = b["lock"] == 1;
            g.state = GameState::VARIANTS[b["state"].as_u64().unwrap() as usize];
            g.turn_count = b["turn"].as_u64().unwrap() as u32;
            g.return_to_setup_tick = b["back"].as_u64().map(|x| x as u32);
            let ids = |key: &str| serde_json::from_value::<Vec<u32>>(b[key].clone()).unwrap();
            g.players = ids("players");
            g.pending_fire = ids("pending");
            g.sync_waiting = ids("sync");
            g.skip_votes = ids("votes");
            g.removed_entities = ids("removed");
            if b["triggers"] != json!([]) {
                g.execute_results();
                assert_eq!(
                    c.event_queue.borrow_mut().drain_tags(),
                    [Event::GameStateInfo]
                );
            }
            assert_eq!(&snapshot(&g), b, "precondition on line {}", line + 1);
        }
        let seen = observe(&mut c);
        let mut expected = case["stream"].as_array().unwrap().clone();
        let input = local(&expected[0]);
        assert_eq!(u64::from(input.wire_tag()), tag);
        c.event_queue.borrow_mut().add_event(input);
        c.event_handler.process_events();
        let mut actual = seen.take();
        let context = format!("line {}, tag {tag}, before {}", line + 1, case["before"]);
        // Independent subscribers to NewConnection and the soldier ownership
        // table iterate in bucket order. Preserve order inside the GSM reply.
        if tag == 5 || tag == 51 {
            if let Some(start) = actual.iter().position(|v| v.get("GameStateInfo").is_some()) {
                assert!(actual[start + 1].get("GameNameInfo").is_some(), "{context}");
            }
            actual[1..].sort_by_key(Value::to_string);
            expected[1..].sort_by_key(Value::to_string);
        }
        assert_eq!(actual, expected, "{context}");
        assert_eq!(snapshot(&state.borrow()), case["after"], "{context}");
        assert!(c.event_queue.borrow().is_empty());
    }
    assert_eq!(
        tags.into_iter().collect::<Vec<_>>(),
        [0, 5, 6, 14, 37, 51, 71]
    );
}

#[test]
fn setters_use_live_turn_and_team_tables_for_all_eight_states() {
    use gw2_rebuild::graphwar_life_manager::LifeState;
    use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, TeamTable};

    let mut count = 0;
    for row in rows().filter(|r| r.get("alive").is_some()) {
        let mut client = GraphwarGameClient::new(None, None, || None);
        let modules = client.modules.borrow();
        let turns = modules.get_module::<TurnManager>().unwrap();
        let life = modules.get_module::<LifeState>().unwrap();
        let teams = modules.get_module::<TeamTable>().unwrap();
        let gsm = modules.get_module::<GraphwarGameStateManager>().unwrap();
        let mut gsm = gsm.borrow_mut();
        let alive = row["alive"].as_u64().unwrap();
        turns.borrow_mut().set_turn(7, 27);
        for side in [0, 1] {
            teams
                .borrow_mut()
                .add_to_team(27 + side, GraphwarTeam::from_byte(side as u8).unwrap());
            life.borrow_mut()
                .set_alive(27 + side, (alive >> side) & 1 != 0, None);
        }
        life.borrow_mut().set_alive(99, true, None);
        client.event_handler.process_events();
        let (a, b) = gsm.get_alive_teams();
        assert_eq!(json!([a as u8, b as u8]), row["teams"]);
        gsm.set_turn_limit(row["limit"].as_u64().map(|v| v as u32));
        assert_eq!(json!(gsm.turn_limit), row["limit"]);
        let mut states = Vec::new();
        for phase in GameState::VARIANTS {
            gsm.pending_fire = vec![9, 9, 10];
            gsm.set_state(phase);
            states.push(json!([gsm.state.index(), gsm.winner, gsm.pending_fire]));
        }
        assert_eq!(Value::Array(states), row["states"], "{row}");
        let stream = client
            .event_queue
            .borrow_mut()
            .drain_entries()
            .iter()
            .map(serialized)
            .collect::<Vec<_>>();
        assert_eq!(Value::Array(stream), row["stream"]);
        count += 1;
    }
    assert_eq!(count, 16);
}

#[test]
fn soldier_count_runs_the_original_add_and_deferred_remove_loops() {
    use gw2_rebuild::_scaffold::id_probe::IdProbe;
    use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
    use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, TeamTable};

    let mut count = 0;
    for row in rows().filter(|r| r.get("soldiers").is_some()) {
        let mut c = GraphwarGameClient::new(None, None, || None);
        let modules = c.modules.borrow();
        let gsm = modules.get_module::<GraphwarGameStateManager>().unwrap();
        let soldiers = modules.get_module::<SoldierTable>().unwrap();
        gsm.borrow_mut().is_server = true;
        modules
            .get_module::<GraphwarPlayerManager>()
            .unwrap()
            .borrow_mut()
            .add_player(47, 55);
        if let Some(skin) = row["skin"].as_str() {
            modules
                .get_module::<TeamTable>()
                .unwrap()
                .borrow_mut()
                .add_to_team(47, GraphwarTeam::Team2);
            let graphics = modules.get_module::<GraphwarGraphicsManager>().unwrap();
            let mut graphics = graphics.borrow_mut();
            graphics.set_skin_graphics(47, skin.to_owned());
            graphics.set_face_graphics(47, "face".to_owned());
            graphics.set_hat_graphics(47, "hat".to_owned());
        }
        drop(modules);
        c.event_handler.process_events();
        let seen = observe(&mut c);
        let ids = IdProbe::install(70);
        for op in row["soldiers"].as_array().unwrap() {
            let owned = || soldiers.borrow().get_soldiers_from_owner(47);
            let mut actual = owned();
            let before = op["before"].as_array().unwrap();
            assert_eq!(actual.len(), before.len());
            gsm.borrow_mut().state = GameState::VARIANTS[op["state"].as_u64().unwrap() as usize];
            let plan = gsm
                .borrow_mut()
                .set_player_num_soldiers(47, op["want"].as_u64().unwrap() as u32);
            assert_eq!(json!(ids.cursor()), op["cursor"]);
            let calls = std::iter::repeat_n("add", plan.add as usize)
                .chain(std::iter::repeat_n("remove", plan.remove as usize))
                .collect::<Vec<_>>();
            assert_eq!(json!(calls), op["calls"]);
            let mut expected = op["stream"].clone();
            if plan.remove != 0 {
                // Both sides must select their last occupied bucket on every
                // iteration. No subscriber consumes an event inside the loop.
                let last = actual.pop().unwrap();
                let native = before.last().unwrap();
                assert_eq!(json!(vec![native; plan.remove as usize]), op["pending"]);
                assert_eq!(
                    gsm.borrow().removed_entities,
                    vec![last; plan.remove as usize]
                );
                for ev in expected.as_array_mut().unwrap() {
                    let id =
                        &mut ev.as_object_mut().unwrap().values_mut().next().unwrap()["entity_id"];
                    assert_eq!(id, native);
                    *id = json!(last);
                }
            } else {
                assert!(gsm.borrow().removed_entities.is_empty());
                let mut target = op["after"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|v| v.as_u64().unwrap() as u32)
                    .collect::<Vec<_>>();
                target.sort_unstable();
                actual = target;
            }
            assert!(seen.borrow().is_empty());
            c.event_handler.process_events();
            assert_eq!(Value::Array(seen.take()), expected, "{op}");
            assert!(gsm.borrow().removed_entities.is_empty());
            let mut after = owned();
            after.sort_unstable();
            actual.sort_unstable();
            assert_eq!(after, actual, "{op}");
            assert_eq!(after.len(), op["after"].as_array().unwrap().len());
            count += 1;
        }
    }
    assert_eq!(count, 70);
}

fn observe(c: &mut GraphwarGameClient) -> Rc<RefCell<Vec<Value>>> {
    let seen = Rc::new(RefCell::new(Vec::new()));
    for &(name, _) in DISPATCH_NAME_TAGS {
        let seen = seen.clone();
        assert!(c.event_handler.subscribe_to_payload(name, move |ev| {
            seen.borrow_mut().push(serialized(ev));
        }));
    }
    seen
}

#[test]
fn spectator_vote_generates_the_native_terrain_and_first_turn_only_when_eligible() {
    use gw2_rebuild::_scaffold::id_probe::IdProbe;
    use gw2_rebuild::graphwar_remote_event_handler::ModuleContainerClientRemoteHost;
    use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
    use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, TeamTable};

    let mut count = 0;
    for row in rows().filter(|r| r.get("votes").is_some()) {
        let mut c = GraphwarGameClient::new(None, None, || None);
        let mut host =
            ModuleContainerClientRemoteHost::new(c.event_queue.clone(), Rc::downgrade(&c.modules))
                .with_live_lifecycle(true);
        host.set_level_rng_seed(std::array::from_fn(|i| i as u8));
        let modules = c.modules.borrow();
        let gsm = modules.get_module::<GraphwarGameStateManager>().unwrap();
        let teams = modules.get_module::<TeamTable>().unwrap();
        gsm.borrow_mut().is_server = true;
        gsm.borrow_mut().set_state(GameState::Setup);
        c.event_queue
            .borrow_mut()
            .add_event(QueuedEvent::NewConnection { connection_id: 11 });
        modules
            .get_module::<GraphwarPlayerManager>()
            .unwrap()
            .borrow_mut()
            .add_player(171, 11);
        modules
            .get_module::<SoldierTable>()
            .unwrap()
            .borrow_mut()
            .add_soldier(172, 171);
        for id in [171, 172] {
            teams.borrow_mut().add_to_team(id, GraphwarTeam::Team1);
        }
        c.event_queue
            .borrow_mut()
            .add_event(QueuedEvent::NewConnection { connection_id: 12 });
        modules
            .get_module::<GraphwarTargetManager>()
            .unwrap()
            .borrow_mut()
            .add_target(175);
        if row["condition"] != "one_team" {
            teams.borrow_mut().add_to_team(175, GraphwarTeam::Team2);
        }
        if row["condition"] == "removed" {
            gsm.borrow_mut().removed_entities.push(99);
        }
        if row["condition"] == "level" {
            gsm.borrow_mut().set_name("Level 2");
        }
        drop(modules);
        c.event_handler.process_events();
        gsm.borrow_mut().set_state(GameState::WaitingForFunctions);
        c.event_handler.process_events();
        let seen = observe(&mut c);
        let _ids = IdProbe::install(70);
        for vote in row["votes"].as_array().unwrap() {
            // Feed the actual tag 71 at the callback boundary with getrandom
            // bytes 00..1f. The seven-callback matrix separately tests delivery.
            let cid = vote["cid"].as_u64().unwrap() as u32;
            host.handle_server_chat_message(cid, "-skip");
            c.event_handler.process_events();
            let mut expected = vote["stream"].as_array().unwrap()[1..].to_vec();
            let mut actual = seen.take();
            assert_eq!(snapshot(&gsm.borrow()), vote["after"]);
            let calls = vote["calls"].as_array().unwrap();
            if calls.contains(&json!("0x474490")) {
                assert_eq!(
                    host.setup_and_start_results,
                    [calls.contains(&json!("0x46f690"))]
                );
            } else {
                assert!(host.setup_and_start_results.is_empty());
            }
            // Only the trailing join snapshots come from independently ordered subscribers.
            for events in [&mut expected, &mut actual] {
                if let Some(i) = events.iter().position(|e| e.get("GameStateInfo").is_some()) {
                    events[i + 1..].sort_by_key(Value::to_string);
                }
            }
            assert_eq!(actual.len(), expected.len(), "{}", row["condition"]);
            for (i, (a, b)) in actual.iter().zip(expected.iter()).enumerate() {
                assert_eq!(a, b, "{} vote {cid}, index {i}", row["condition"]);
            }
            count += 1;
        }
    }
    assert_eq!(count, 12);
}

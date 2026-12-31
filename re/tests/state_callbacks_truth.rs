//! 0x477bc0 and the seven real 0x3d3630 callback paths. See tools/state_callbacks_oracle.py.
use gw2_rebuild::_scaffold::events::Event;
use gw2_rebuild::graphwar_event_handler::{DISPATCH_NAME_TAGS, GraphwarEventHandler};
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::TurnManager;
use gw2_rebuild::_scaffold::turnstate::GameState;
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
        "winner":g.winner.map_or(3, |value| value as u8), "state":g.state.index()
    })
}

fn serialized(ev: &GraphwarEvent) -> Value {
    serde_json::from_slice(&ev.serialize().unwrap()).unwrap()
}

#[test]
fn initial_state_and_first_notification_for_each_role() {
    assert_eq!(std::mem::size_of::<GraphwarGameStateManager>(), 296);
    let mut roles = Vec::new();
    for case in rows().filter(|r| r.get("ctor").is_some()) {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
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

fn local(value: &Value) -> GraphwarEvent {
    let event = GraphwarEvent::deserialize(value.to_string().as_bytes()).unwrap();
    match event {
        GraphwarEvent::Tick(t) => GraphwarEvent::Tick(ge::TickEvent {
            current_tick: t.current_tick as u32,
        }),
        GraphwarEvent::NewConnection(c) => GraphwarEvent::NewConnection(ge::NewConnectionEvent {
            connection_id: c.connection_id as u32,
        }),
        GraphwarEvent::ConnectionRemoved(c) => GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id: c.connection_id as u32,
            reason: c.reason,
        }),
        GraphwarEvent::EntityRemoved(e) => GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: e.entity_id as u32,
        }),
        GraphwarEvent::FunctionPoints(f) => GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
            owner_id: f.owner_id as u32,
            start_x: f.start_x,
            start_y: f.start_y,
            end_x: f.end_x,
        }),
        GraphwarEvent::SkinGraphicsInfo(s) => GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
            entity_id: s.entity_id as u32,
            graphics_str: s.graphics_str,
        }),
        GraphwarEvent::ChatMessage(m) => GraphwarEvent::ChatMessage(ge::ChatMessageEvent {
            entity_id: m.entity_id as u32,
            message: m.message,
        }),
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
        let mut c = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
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
            turns.borrow_mut().set_end_of_turn_tick(Some(timer as u32).into());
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
        let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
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
            states.push(json!([gsm.state.index(), gsm.winner.map_or(3, |value| value as u8), gsm.pending_fire]));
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
        let mut c = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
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
            gsm.borrow_mut().set_player_num_soldiers(47, op["want"].as_u64().unwrap() as u32);
            assert_eq!(json!(ids.cursor()), op["cursor"]);
            let mut expected = op["stream"].clone();
            let remove = op["calls"].as_array().unwrap().iter().filter(|c| *c == "remove").count();
            if remove != 0 {
                // Both sides must select their last occupied bucket on every
                // iteration. No subscriber consumes an event inside the loop.
                let last = actual.pop().unwrap();
                let native = before.last().unwrap();
                assert_eq!(json!(vec![native; remove]), op["pending"]);
                assert_eq!(
                    gsm.borrow().removed_entities,
                    vec![last; remove]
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

#[test]
fn count_requests_see_new_soldiers_but_not_queued_deletions() {
    use gw2_rebuild::_scaffold::id_probe::IdProbe;

    let mut c = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let gsm = c.modules.borrow().get_module::<GraphwarGameStateManager>().unwrap();
    let soldiers = c.modules.borrow().get_module::<SoldierTable>().unwrap();
    gsm.borrow_mut().state = GameState::Setup;
    gsm.borrow_mut().is_server = true;
    c.event_handler.process_events();
    let ids = IdProbe::install(70);
    assert_eq!(gsm.borrow_mut().request_new_player(123), Some(70));
    c.event_handler.process_events();

    let owned = || soldiers.borrow().get_soldiers_from_owner(70);
    let set = |n| gsm.borrow_mut().set_player_num_soldiers(70, n);
    set(7);
    assert_eq!(ids.cursor(), 76);
    c.event_handler.process_events();
    assert_eq!(owned().len(), 5);

    // The next two requests both see five soldiers in the same bucket order.
    let first = *owned().last().unwrap();
    set(2);
    set(2);
    set(5);
    assert_eq!(gsm.borrow().removed_entities, [first; 6]);
    assert_eq!(ids.cursor(), 76);
    assert_eq!(owned().len(), 5);
    c.event_handler.process_events();
    assert_eq!(owned().len(), 4);
    assert!(!owned().contains(&first));
    assert!(gsm.borrow().removed_entities.is_empty());

    let second = *owned().last().unwrap();
    set(2);
    set(5);
    assert_eq!(gsm.borrow().removed_entities, [second; 2]);
    assert_eq!(ids.cursor(), 77);
    assert_eq!(owned().len(), 5);
    assert!(owned().contains(&76));
    c.event_handler.process_events();
    assert_eq!(owned().len(), 4);
    assert!(owned().contains(&76));
    assert!(!owned().contains(&second));
    assert!(gsm.borrow().removed_entities.is_empty());
}

fn observe(c: &mut GraphwarGameClient) -> Rc<RefCell<Vec<Value>>> {
    let seen = Rc::new(RefCell::new(Vec::new()));
    for &(name, _) in DISPATCH_NAME_TAGS {
        let seen = seen.clone();
        c.event_handler.subscribe_to_event(name, Box::new(move |ev| {
            seen.borrow_mut().push(serialized(ev));
        }));
    }
    seen
}

#[test]
fn spectator_vote_generates_the_native_terrain_and_first_turn_only_when_eligible() {
    use gw2_rebuild::_scaffold::id_probe::IdProbe;
    use gw2_rebuild::_scaffold::remote::ModuleContainerClientRemoteHost;
    use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
    use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, TeamTable};

    let mut count = 0;
    for row in rows().filter(|r| r.get("votes").is_some()) {
        let mut c = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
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
            .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 11 }));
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
            .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 12 }));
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
            gsm.borrow_mut().set_name("Level 2".into());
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

fn slot_payload(event: &GraphwarEvent) -> Value {
    match event {
        GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
            pos_x,
            pos_y,
            start_tick,
            effect_type,
            ..
        }) => json!([44, pos_x, pos_y, start_tick, effect_type.code()]),
        GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent {
            entity_id,
            effect_type,
        }) => json!([56, entity_id, effect_type.code()]),
        GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state }) => json!([30, game_state.index()]),
        GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent { game_name }) => json!([29, game_name]),
        GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id,
            reason: None,
        }) => json!([6, connection_id]),
        GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) => json!([14, entity_id]),
        GraphwarEvent::FunctionsCalculated(ge::FunctionsCalculatedEvent {}) => json!([38]),
        GraphwarEvent::ClearBansRequest(ge::ClearBansRequestEvent {}) => json!([73]),
        _ => panic!("unexpected slot output {event:?}"),
    }
}

#[test]
fn installed_slots_match_the_ten_image_trace() {
    use gw2_rebuild::graphwar_life_manager::LifeState;
    use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;

    for line in include_str!("../fixtures/state_slot_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let args = &row["args"];
        let value = args["value"].as_u64().unwrap_or(7) as u32;
        let c = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let state = c.get_module::<GraphwarGameStateManager>();
        let mut g = state.borrow_mut();
        g.game_name = args["name"].as_str().unwrap_or("Test").to_owned();
        g.is_server = args["role"] == 1;
        g.lock = args["lock"] == 1;
        g.state = GameState::VARIANTS[args["state"].as_u64().unwrap_or(1) as usize];
        g.return_to_setup_tick = args["back"].as_u64().map(|t| t as u32);
        let ids = |k: &str| {
            args.get(k)
                .map(|v| serde_json::from_value::<Vec<u32>>(v.clone()).unwrap())
                .unwrap_or_default()
        };
        g.players = ids("players");
        g.pending_fire = ids("pending");
        g.sync_waiting = ids("sync");
        g.skip_votes = ids("votes");
        g.removed_entities = ids("removed");
        let players = c.get_module::<GraphwarPlayerManager>();
        for n in 0..args["roster"].as_u64().unwrap_or(3) as u32 {
            players.borrow_mut().add_player(n + 80, 7 + n / 2);
        }
        let soldiers = c.get_module::<SoldierTable>();
        for id in [220, 221, 222, 223, 230] {
            soldiers
                .borrow_mut()
                .add_soldier(id, if id == 230 { 8 } else { 7 });
            if id != 223 {
                c.get_module::<LifeState>()
                    .borrow_mut()
                    .set_alive(id, id != 221, None);
            }
            if id != 222 {
                c.get_module::<GraphwarPlanePosManager>()
                    .borrow()
                    .set_position(id, [f64::from(id) + 0.25, -1.5, 10.].into());
            }
        }
        c.get_module::<GraphwarTickHandler>()
            .borrow_mut()
            .set_tick(241);
        if let Some(t) = args["deadline"].as_u64() {
            c.get_module::<TurnManager>()
                .borrow_mut()
                .set_end_of_turn_tick(Some(t as u32).into());
        }
        c.event_queue.borrow_mut().drain_tags();
        let text = || args["text"].as_str().unwrap().to_owned();
        let tag = row["tag"].as_u64().unwrap();
        match tag {
            0 => g.handle_tick(&GraphwarEvent::Tick(ge::TickEvent {
                current_tick: value,
            })),
            5 => g.handle_new_connection_event(&GraphwarEvent::NewConnection(ge::NewConnectionEvent {
                connection_id: value,
            })),
            6 => g.handle_connection_removed_event(&GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
                connection_id: value,
                reason: None,
            })),
            14 => g.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: value })),
            37 => g.handle_function_points(&GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
                owner_id: value,
                start_x: 0.25,
                start_y: -1.,
                end_x: 0.,
            })),
            51 => g.handle_graphics_info(&GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
                entity_id: value,
                graphics_str: text(),
            })),
            71 => g.handle_chat_message(&GraphwarEvent::ChatMessage(ge::ChatMessageEvent {
                entity_id: value,
                message: text(),
            })),
            _ => panic!("{line}"),
        }
        let mut events = c.event_queue.borrow_mut().drain_entries();
        let trace = row["trace"].as_array().unwrap();
        if trace.contains(&json!("fire_functions")) {
            // The native probe stops at entry. Full Linux results use the separate pump fixture.
            let end = events
                .iter()
                .position(|e| e.event() == Event::GameStateInfo)
                .unwrap();
            events.truncate(end);
            assert_ne!(g.state, GameState::WaitingForFunctions);
        } else if trace.contains(&json!("execute_results")) {
            assert_eq!(g.state, GameState::ExecutingResults);
            let i = events
                .iter()
                .position(|e| e.event() == Event::GameStateInfo)
                .unwrap();
            assert!(events[..i]
                .iter()
                .all(|e| e.event() == Event::EntityRemoved));
            assert!(events[i + 1..]
                .iter()
                .all(|e| e.event() == Event::ClearBansRequest));
            events.remove(i);
        } else {
            let s = snapshot(&g);
            for (key, val) in row["after"].as_object().unwrap() {
                if tag == 6 && key == "removed" {
                    let removed: Vec<_> = events
                        .iter()
                        .filter_map(|e| match e {
                            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) => Some(*entity_id),
                            _ => None,
                        })
                        .collect();
                    assert_eq!(g.removed_entities, removed, "{line}");
                    let expected: Vec<_> = row["out"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .filter(|r| r[0] == 14)
                        .map(|r| &r[1])
                        .collect();
                    assert_eq!(&json!(expected), val, "{line}");
                } else {
                    assert_eq!(&s[key], val, "{key} {line}");
                }
            }
        }
        let mut got: Vec<_> = events.iter().map(slot_payload).collect();
        let mut want = row["out"].as_array().unwrap().clone();
        // Hash seeds differ. Only sort the same-tag payloads, preserving lifecycle order.
        for t in [14, 56] {
            for rows in [&mut got, &mut want] {
                let n = rows.iter().take_while(|r| r[0] == t).count();
                rows[..n].sort_by_key(|r| r[1].as_u64());
            }
        }
        assert_eq!(got, want, "{line}");
    }
}

#[test]
fn entity_registration_queues_first_but_death_effects_are_stored_first() {
    use gw2_rebuild::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
    use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
    use std::panic::{catch_unwind, AssertUnwindSafe};

    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let entity = client.get_module::<GraphwarEntityEffectManager>();
    let effect = client.get_module::<GraphwarEffectManager>();
    entity.borrow_mut().set_entity_effect(7, EffectType::Death);
    // Interrupt at the queue borrow to distinguish the two writes. Do not unwind in production.
    let _busy = client.event_queue.borrow_mut();
    assert!(catch_unwind(AssertUnwindSafe(|| {
        entity.borrow_mut().set_entity_effect(7, EffectType::Ash);
    }))
    .is_err());
    assert_eq!(entity.borrow().get(7), Some(EffectType::Death));
    assert!(catch_unwind(AssertUnwindSafe(|| {
        effect
            .borrow_mut()
            .add_effect(9, [1., 2.], EffectType::Death, 241);
    }))
    .is_err());
    assert_eq!(effect.borrow().get_effect(9).unwrap().start_tick, 241);
    #[cfg(not(feature = "player-build"))]
    assert_eq!(effect.borrow().last_effect_info(9).unwrap().start_tick, 241);
}

#[test]
fn mode_and_turn_announcements_are_independent_for_every_combination() {
    use gw2_rebuild::graphwar_mode_manager::{
        AxisMode, FunctionMode, GraphwarModeManager, TimeMode,
    };
    use gw2_rebuild::graphwar_turn_manager::TurnMode;

    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let modes = GraphwarModeManager::new(&mut handler, queue.clone(), Weak::new());
    let turns = TurnManager::new(&mut handler, queue.clone(), Weak::new());
    let pair = |event: GraphwarEvent| {
        let tag = event.wire_tag();
        let arg = match event {
            GraphwarEvent::AxisModeInfo(ge::AxisModeInfoEvent { axis_mode }) => axis_mode as u8,
            GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent { function_mode }) => function_mode as u8,
            GraphwarEvent::TimeModeInfo(ge::TimeModeInfoEvent { time_mode }) => time_mode as u8,
            GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent { turn_mode }) => turn_mode.byte(),
            _ => panic!("{event:?}"),
        };
        json!([tag, arg])
    };
    for line in include_str!("../fixtures/mode_publish.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let [axis, function, turn, time]: [usize; 4] =
            serde_json::from_value(row["values"].clone()).unwrap();
        modes.borrow_mut().set_axis_mode(
            [
                AxisMode::NoAxis,
                AxisMode::OnlyMain,
                AxisMode::EveryFive,
                AxisMode::EveryUnit,
            ][axis],
        );
        modes.borrow_mut().set_function_mode(
            [FunctionMode::NormalFunction, FunctionMode::DiffEqFunction][function],
        );
        turns
            .borrow_mut()
            .set_turn_mode(TurnMode::from_known_byte(turn as u8).unwrap());
        modes.borrow_mut().set_time_mode(
            [
                TimeMode::Timer30s,
                TimeMode::Timer1m,
                TimeMode::Timer2m,
                TimeMode::Timer3m,
                TimeMode::Timer5m,
                TimeMode::TimerInf,
            ][time],
        );
        let setters: Vec<_> = queue
            .borrow_mut()
            .drain_entries()
            .into_iter()
            .map(pair)
            .collect();
        assert_eq!(
            setters,
            [
                json!([45, axis]),
                json!([46, function]),
                json!([47, turn]),
                json!([48, time])
            ]
        );
        queue
            .borrow_mut()
            .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 42 }));
        assert!(handler.process_next_event().unwrap().1);
        let mut replay: Vec<_> = queue
            .borrow_mut()
            .drain_entries()
            .into_iter()
            .map(pair)
            .collect();
        // Independent subscribers can run in either order, each publishes a contiguous group.
        let separate = if replay.first() == Some(&row["Turn"][0]) {
            replay.remove(0)
        } else {
            replay.pop().unwrap()
        };
        assert_eq!(json!([separate]), row["Turn"], "{line}");
        assert_eq!(json!(replay), row["Mode"], "{line}");
    }
}

#[test]
fn opening_uses_one_id_before_the_first_queue_loan() {
    use gw2_rebuild::_scaffold::id_probe::IdProbe;
    use std::panic::{AssertUnwindSafe, catch_unwind};

    for seed in [70, 0, u32::MAX] {
        let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        client.process_events();
        let manager = client.modules.borrow().get_module::<GraphwarGameStateManager>().unwrap();
        let mut gsm = manager.borrow_mut();
        client.event_queue.borrow_mut().clear();
        gsm.skip_votes.push(47);
        {
            let ids = IdProbe::install(seed);
            let queued = client.event_queue.borrow();
            assert!(catch_unwind(AssertUnwindSafe(|| gsm.start_game())).is_err());
            assert_eq!(ids.cursor(), seed.wrapping_add(1));
            assert!(queued.is_empty());
            assert_eq!(gsm.skip_votes, [47]);
        }
        let ids = IdProbe::install(seed);
        gsm.start_game();
        let events = client.event_queue.borrow_mut().drain_entries();
        assert_eq!(ids.cursor(), seed.wrapping_add(1));
        assert_eq!(serialized(&events[0]), json!({"NewConnection":{"connection_id":seed}}));
        assert_eq!(serialized(&events[1]), json!({"ConnectionRemoved":{"connection_id":seed,"reason":null}}));
        assert!(gsm.skip_votes.is_empty());
    }
}

#[test]
fn setup_requests_check_state_before_accessing_any_other_manager() {
    // No registry or server RNG. All setup request gates must precede the lookups.
    for phase in GameState::VARIANTS {
        if phase == GameState::Setup {
            continue;
        }
        let mut gsm = GraphwarGameStateManager::default();
        gsm.state = phase;
        let before = snapshot(&gsm);
        gsm.request_start_game();
        gsm.request_axis_mode_change();
        gsm.request_function_mode_change();
        gsm.request_turn_mode_change();
        gsm.request_time_mode_change();
        for player in [0, 35, u32::MAX] {
            assert_eq!(gsm.request_new_player(player), None);
            gsm.request_change_team(player);
            gsm.request_remove_player(player);
            gsm.request_add_soldier(player);
            gsm.request_remove_soldier(player);
        }
        assert_eq!(snapshot(&gsm), before);
    }
}

#[test]
fn setup_requests_keep_the_owners_id_and_defer_removal() {
    use gw2_rebuild::_scaffold::id_probe::IdProbe;
    use gw2_rebuild::_scaffold::remote::ModuleContainerClientRemoteHost;

    for player in [0, 35, u32::MAX] {
        let (modules, host) = ModuleContainerClientRemoteHost::with_live_server_modules();
        let soldiers = modules.borrow().get_module::<SoldierTable>().unwrap();
        let manager = host.game_state_manager();
        let mut gsm = manager.borrow_mut();
        gsm.state = GameState::Setup;
        host.event_queue().borrow_mut().clear();
        let ids = IdProbe::install(123);
        gsm.request_add_soldier(player);
        assert_eq!(ids.cursor(), 124);
        assert_eq!(soldiers.borrow().get_soldier_owner(123), Some(player));
        assert_eq!(
            host.event_queue().borrow_mut().drain_tags(),
            [Event::SoldierInfo, Event::EntityEffectInfo]
        );
        gsm.request_remove_soldier(player);
        assert_eq!(gsm.removed_entities, [123]);
        assert_eq!(soldiers.borrow().get_soldier_owner(123), Some(player));
        assert_eq!(host.event_queue().borrow_mut().drain_tags(), [Event::EntityRemoved]);
        gsm.request_start_game();
        assert_eq!(gsm.game_state(), GameState::Setup);
        assert!(host.event_queue().borrow().is_empty());
        assert_eq!(ids.cursor(), 124);
    }
}

/// Verify the Android room's soldier events and the owner's separate effect updates.
#[test]
fn soldier_creation_inherits_graphics_and_keeps_existing_skins() {
    use gw2_rebuild::_scaffold::id_probe::IdProbe;
    use gw2_rebuild::graphwar_effect_manager::EffectType::{Ash, Death};
    use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
    use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
    use gw2_rebuild::graphwar_remote_event_handler::GraphwarRemoteEventHandler;

    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let modules = Rc::downgrade(&client.modules);
    let gsm = client.get_module::<GraphwarGameStateManager>();
    let graphics = client.get_module::<GraphwarGraphicsManager>();
    let effects = client.get_module::<GraphwarEntityEffectManager>();
    client.inject_event(GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent {
        game_state: GameState::Setup,
    }));
    client.process_events();
    gsm.borrow_mut().is_server = true;
    let ids = IdProbe::install(70);
    for (conn, player) in [(11, 70), (22, 71)] {
        assert_eq!(gsm.borrow_mut().request_new_player(conn), Some(player));
        client.process_events();
    }

    let skins = [None, Some("bot_gold"), Some("bot"), Some(""), Some("bot_"), Some("some")];
    let mut expected = include_str!("../fixtures/soldier_spawn_room.jsonl").lines();
    for (i, skin) in skins.into_iter().enumerate() {
        if let Some(skin) = skin {
            for info in [
                GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
                    entity_id: 70, graphics_str: skin.into(),
                }),
                GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent {
                    entity_id: 70, graphics_str: "face".into(),
                }),
                GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent {
                    entity_id: 70, graphics_str: "hat".into(),
                }),
            ] {
                client.inject_event(info);
                client.process_events();
            }
        }
        let check = |count: usize| {
            let gfx = graphics.borrow();
            assert_eq!(ids.cursor(), 72 + count as u32);
            for (idx, &original) in skins.iter().take(count).enumerate() {
                let id = 72 + idx as u32;
                assert_eq!(gfx.get_skin_graphics(id).map(String::as_str), original);
                assert_eq!(gfx.get_face_graphics(id).map(String::as_str), original.map(|_| "face"));
                assert_eq!(gfx.get_hat_graphics(id).map(String::as_str), original.map(|_| "hat"));
                // The two bot_ updates apply to all existing soldiers. Others do not reset them.
                let ash = match i {
                    0 => false,
                    1..=3 => idx < 2,
                    _ => true,
                };
                assert_eq!(effects.borrow().get_entity_effect(id), Some(if ash { Ash } else { Death }));
            }
        };
        for (conn, player_id) in [(22, 71), (11, 70)] {
            GraphwarRemoteEventHandler::handle_client_remote_event(
                conn,
                GraphwarEvent::AddSoldierRequest(ge::AddSoldierRequestEvent { player_id }),
                &mut std::io::sink(),
                &client.event_queue,
                &modules,
            );
            let events = client.event_queue.borrow_mut().drain_entries();
            if conn == 22 || i == 5 {
                assert!(events.is_empty());
                check(i);
            } else {
                assert_eq!(events.len(), if i == 0 { 3 } else { 6 });
                for event in events {
                    assert_eq!(event.serialize().unwrap(), expected.next().unwrap().as_bytes());
                    client.event_queue.borrow_mut().add_event(event);
                }
                check(i + 1);
                client.process_events();
                check(i + 1);
            }
        }
    }
    assert_eq!(expected.next(), None);
}

/// Serialized Android room events, including seven repeated lock values.
#[test]
fn setup_modes_publish_once_per_authorized_request() {
    use gw2_rebuild::_scaffold::remote::ModuleContainerClientRemoteHost;

    let (modules, mut host) = ModuleContainerClientRemoteHost::with_live_server_modules();
    let players = modules.borrow().get_module::<GraphwarPlayerManager>().unwrap();
    players.borrow_mut().add_player(102, 22);
    players.borrow_mut().add_player(101, 11);
    let manager = host.game_state_manager();
    manager.borrow_mut().state = GameState::Setup;
    host.event_queue().borrow_mut().clear();
    let mut expected = include_str!("../fixtures/setup_modes_room.jsonl").lines();
    for i in 0..12 {
        let lock = (i / 2) % 2 != 0;
        for id in [22, 11] {
            let before = manager.borrow().lock;
            for event in [
                GraphwarEvent::AxisModeChangeRequest(ge::AxisModeChangeRequestEvent {}),
                GraphwarEvent::FunctionModeChangeRequest(ge::FunctionModeChangeRequestEvent {}),
                GraphwarEvent::TurnModeChangeRequest(ge::TurnModeChangeRequestEvent {}),
                GraphwarEvent::TimeModeChangeRequest(ge::TimeModeChangeRequestEvent {}),
                GraphwarEvent::LockRequest(ge::LockRequestEvent { lock }),
            ] {
                host.dispatch_graphwar_event(id, event);
            }
            let events = host.event_queue().borrow_mut().drain_entries();
            if id == 22 {
                assert!(events.is_empty());
                assert_eq!(manager.borrow().lock, before);
            } else {
                assert_eq!(events.len(), 5);
                assert_eq!(manager.borrow().lock, lock);
                for event in events {
                    assert_eq!(event.serialize().unwrap(), expected.next().unwrap().as_bytes());
                }
            }
        }
    }
    assert!(expected.next().is_none());
}

/// Linux 0x4764b0, 0x477410, 0x476730, 0x4765f0. See tools/mode_requests.py.
#[test]
fn mode_requests_read_live_state_and_forward_only_in_setup() {
    use gw2_rebuild::graphwar_mode_manager::GraphwarModeManager;

    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let gsm = client.get_module::<GraphwarGameStateManager>();
    let modes = client.get_module::<GraphwarModeManager>();
    let turns = client.get_module::<TurnManager>();
    let values = || {
        let modes = modes.borrow();
        [
            modes.get_axis_mode() as u8,
            modes.get_function_mode() as u8,
            turns.borrow().get_turn_mode() as u8,
            modes.get_time_mode() as u8,
        ]
    };
    let rows = include_str!("../fixtures/mode_requests_truth.jsonl").lines();
    let mut cases = 0;
    for line in rows {
        let row: Value = serde_json::from_str(line).unwrap();
        let tag = row["tag"].as_u64().unwrap() as usize;
        let mut manager = gsm.borrow_mut();
        for phase in GameState::VARIANTS {
            manager.state = phase;
            match serde_json::from_value(row["initial"].clone()).unwrap() {
                GraphwarEvent::AxisModeInfo(e) => modes.borrow_mut().set_axis_mode(e.axis_mode),
                GraphwarEvent::FunctionModeInfo(e) => {
                    modes.borrow_mut().set_function_mode(e.function_mode)
                }
                GraphwarEvent::TurnModeInfo(e) => turns.borrow_mut().set_turn_mode(e.turn_mode),
                GraphwarEvent::TimeModeInfo(e) => modes.borrow_mut().set_time_mode(e.time_mode),
                other => panic!("unexpected initial mode {other:?}"),
            }
            client.event_queue.borrow_mut().clear();
            let mut expected = values();
            assert_eq!(row["prior"], expected[tag - 45]);
            match tag {
                45 => manager.request_axis_mode_change(),
                46 => manager.request_function_mode_change(),
                47 => manager.request_turn_mode_change(),
                48 => manager.request_time_mode_change(),
                _ => unreachable!(),
            }
            let want = &row["phases"][phase.as_u8() as usize];
            expected[tag - 45] = want[0].as_u64().unwrap() as u8;
            assert_eq!(values(), expected);
            assert_eq!(manager.game_state(), phase);
            let events = client.event_queue.borrow_mut().drain_entries();
            assert_eq!(Value::Array(events.iter().map(serialized).collect()), want[1]);
            cases += 1;
        }
    }
    assert_eq!(cases, 112);
}

/// Linux 0x4739c0, 0x473e50 and 0x475590. Compare the queue before subscribers run.
#[test]
fn roster_requests_preserve_ids_colors_and_the_pending_removal_list() {
    use gw2_rebuild::_scaffold::{id_probe::IdProbe, rng::ChaCha12, server_scope::ServerScope};
    use gw2_rebuild::_scaffold::remote::ModuleContainerClientRemoteHost;
    use gw2_rebuild::graphwar_team_manager::TeamTable;

    let mut count = 0;
    for line in include_str!("../fixtures/roster_requests_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let (modules, host) = ModuleContainerClientRemoteHost::with_default_modules();
        let manager = host.game_state_manager();
        let soldiers = modules.borrow().get_module::<SoldierTable>().unwrap();
        let teams = modules.borrow().get_module::<TeamTable>().unwrap();
        let players = modules.borrow().get_module::<GraphwarPlayerManager>().unwrap();
        let ids = IdProbe::install(row["seed"].as_u64().unwrap() as u32);
        let rng = ChaCha12::from_seed(&std::array::from_fn(|i| i as u8));
        let scope = ServerScope::new(host.event_queue(), Rc::new(RefCell::new(rng)));
        host.event_queue().borrow_mut().clear();
        let mut gsm = manager.borrow_mut();
        for (index, step) in row["steps"].as_array().unwrap().iter().enumerate() {
            let label = format!("{} step {index}", row["case"]);
            let id = step["arg"].as_u64().unwrap() as u32;
            let op = step["op"].as_str().unwrap();
            let phase = GameState::from_u8(step["phase"].as_u64().unwrap() as u8).unwrap();
            gsm.state = phase;
            gsm.lock = step["lock"].as_bool().unwrap();
            let owned = soldiers.borrow().get_soldiers_from_owner(id);
            let owner = players.borrow().get_player_connection_id(id);
            scope.during(|| match op {
                "join" => assert_eq!(json!(gsm.request_new_player(id)), step["result"], "{label}"),
                "soldier" => gsm.request_add_soldier(id),
                "change" => gsm.request_change_team(id),
                "remove" => {
                    gsm.request_remove_player(id);
                    assert_eq!(players.borrow().get_player_connection_id(id), owner);
                }
                _ => panic!("unknown request {step}"),
            });
            assert_eq!(gsm.state, phase);
            assert_eq!(json!(gsm.removed_entities), step["removed"], "{label}");
            assert_eq!(ids.cursor(), step["cursor"], "{label}");
            let events = host.event_queue().borrow_mut().drain_entries();
            let got: Vec<_> = events.iter().map(serialized).collect();
            let expected = step["events"].as_array().unwrap();
            if op == "change" && !expected.is_empty() {
                // HashMap order varies across processes. Check the actual local bucket
                // order and compare all team payloads by soldier ID against the ELF.
                assert_eq!(&got[..2], &expected[..2], "{label}");
                assert_eq!(got.len(), expected.len());
                assert_eq!(owned.len() + 2, got.len());
                for (soldier, info) in owned.iter().zip(&got[2..]) {
                    assert_eq!(info["TeamInfo"]["entity_id"], *soldier);
                    assert!(expected[2..].contains(info), "{label}: {info}");
                    assert_eq!(teams.borrow().get_team(*soldier), teams.borrow().get_team(id));
                }
            } else {
                assert_eq!(&got, expected, "{label}");
            }
            count += 1;
        }
    }
    assert_eq!(count, 73);
}

#[test]
fn entity_setup_compares_immediate_events_and_per_table_iteration_order() {
    use gw2_rebuild::_scaffold::id_probe::IdProbe;
    use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
    use gw2_rebuild::graphwar_life_manager::LifeState;
    use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
    use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, TeamTable};

    let mut steps = 0;
    for line in include_str!("../fixtures/entity_setup_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let manager = client.get_module::<GraphwarGameStateManager>();
        let soldiers = client.get_module::<SoldierTable>();
        let targets = client.get_module::<GraphwarTargetManager>();
        let life = client.get_module::<LifeState>();
        let graphics = client.get_module::<GraphwarGraphicsManager>();
        if let Some(team) = row["team"].as_u64() {
            client
                .get_module::<TeamTable>()
                .borrow_mut()
                .add_to_team(47, GraphwarTeam::from_byte(team as u8).unwrap());
        }
        if let Some(skin) = row["style"][0].as_str() {
            graphics.borrow_mut().set_skin_graphics(47, skin.into());
        }
        if let Some(face) = row["style"][1].as_str() {
            graphics.borrow_mut().set_face_graphics(47, face.into());
        }
        if let Some(hat) = row["style"][2].as_str() {
            graphics.borrow_mut().set_hat_graphics(47, hat.into());
        }
        client.event_queue.borrow_mut().clear();
        let ids = IdProbe::install(row["seed"].as_u64().unwrap() as u32);
        let mut gsm = manager.borrow_mut();
        gsm.is_server = true;
        let mut removed = Vec::new();
        let mut native_removed = Vec::new();
        for step in row["steps"].as_array().unwrap() {
            gsm.state = GameState::VARIANTS[step["phase"].as_u64().unwrap() as usize];
            let phase = gsm.state;
            let arg = |i: usize| step["args"][i].as_u64().unwrap() as u32;
            let op = step["op"].as_str().unwrap();
            match op {
                "add" => gsm.add_soldier_to_player(arg(0)),
                "remove" => gsm.remove_soldier_from_player(arg(0)),
                "count" => gsm.set_player_num_soldiers(arg(0), arg(1)),
                "target" => gsm.add_target(GraphwarTeam::from_byte(arg(0) as u8).unwrap()),
                "alive" => gsm.set_all_alive(),
                _ => panic!("{op}"),
            }
            assert_eq!(gsm.state, phase);
            assert_eq!(ids.cursor(), step["cursor"]);
            let events = client.event_queue.borrow_mut().drain_entries();
            let got: Vec<_> = events.iter().map(serialized).collect();
            let expected = step["events"].as_array().unwrap();
            assert_eq!(got.len(), expected.len(), "{step}");
            if op == "alive" {
                let soldiers = soldiers.borrow();
                let targets = targets.borrow();
                for (id, event) in soldiers
                    .get_all_soldiers()
                    .chain(targets.get_all_targets())
                    .zip(&got)
                {
                    assert_eq!(event["LifeInfo"]["entity_id"], *id);
                    assert!(expected.contains(event));
                    assert_eq!(life.borrow().get_alive(*id), Some(true));
                }
                assert_eq!(
                    got.len(),
                    soldiers.get_all_soldiers().count() + targets.get_all_targets().count()
                );
            } else if !expected.is_empty() && expected[0].get("EntityRemoved").is_some() {
                let local = *soldiers
                    .borrow()
                    .get_soldiers_from_owner(arg(0))
                    .last()
                    .unwrap();
                let native = expected[0]["EntityRemoved"]["entity_id"].as_u64().unwrap() as u32;
                assert!(
                    expected
                        .iter()
                        .all(|e| e["EntityRemoved"]["entity_id"] == native)
                );
                assert!(got.iter().all(|e| e["EntityRemoved"]["entity_id"] == local));
                removed.extend(std::iter::repeat_n(local, got.len()));
                native_removed.extend(std::iter::repeat_n(native, got.len()));
            } else {
                assert_eq!(&got, expected, "{step}");
            }
            assert_eq!(gsm.removed_entities, removed);
            assert_eq!(json!(native_removed), step["removed"]);
            steps += 1;
        }
    }
    assert_eq!(steps, 94);
}

#[test]
fn room_properties_publish_every_assignment_including_repeated_values() {
    let row: Value = serde_json::from_str(
        include_str!("../fixtures/start_conditions_truth.jsonl")
            .lines()
            .last()
            .unwrap(),
    )
    .unwrap();
    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let manager = client.get_module::<GraphwarGameStateManager>();
    let mut gsm = manager.borrow_mut();
    client.event_queue.borrow_mut().clear();
    let mut total = 0;
    for (setter, values) in row["setters"].as_object().unwrap() {
        for value in values.as_array().unwrap() {
            match setter.as_str() {
                "set_name" => {
                    let input = value.as_str().unwrap().to_owned();
                    let ptr = input.as_ptr();
                    gsm.set_name(input);
                    assert_eq!(gsm.game_name.as_ptr(), ptr);
                }
                "set_lock" => gsm.set_lock(value.as_bool().unwrap()),
                "set_turn_count" => gsm.set_turn_count(value.as_u64().unwrap() as u32),
                "set_turn_limit" => gsm.set_turn_limit(value.as_u64().map(|v| v as u32)),
                _ => panic!("{setter}"),
            }
            let events = client.event_queue.borrow_mut().drain_entries();
            assert_eq!(events.len(), 1);
            let actual = match &events[0] {
                GraphwarEvent::GameNameInfo(e) => {
                    assert_eq!(setter, "set_name");
                    assert_eq!(e.game_name, gsm.game_name);
                    if !e.game_name.is_empty() {
                        assert_ne!(e.game_name.as_ptr(), gsm.game_name.as_ptr());
                    }
                    json!(e.game_name)
                }
                GraphwarEvent::LockInfo(e) => {
                    assert_eq!(setter, "set_lock");
                    assert_eq!(e.lock, gsm.lock);
                    json!(e.lock)
                }
                GraphwarEvent::TurnCountInfo(e) => {
                    assert_eq!(setter, "set_turn_count");
                    assert_eq!(e.turn_count, gsm.turn_count);
                    json!(e.turn_count)
                }
                GraphwarEvent::TurnLimitInfo(e) => {
                    assert_eq!(setter, "set_turn_limit");
                    assert_eq!(e.turn_limit, gsm.turn_limit);
                    json!(e.turn_limit)
                }
                _ => panic!("{setter}"),
            };
            assert_eq!(&actual, value);
            total += 1;
        }
    }
    assert_eq!(total, 24);
}

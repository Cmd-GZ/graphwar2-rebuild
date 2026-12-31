//! Linux 0x514b40 → 0x515320 → 0x3d38f0 → 0x5153f0.
//! Compare actual handler IDs independently of per-map RandomState.

use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet};
use std::rc::Rc;

use gw2_rebuild::_scaffold::id_probe::IdProbe;
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_client_connection_handler::GraphwarClientConnectionHandler;
use gw2_rebuild::graphwar_effect_manager::EffectType;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder;
use serde::Deserialize;

#[derive(Deserialize)]
struct Step {
    op: String,
    arg: u32,
    next_id: u32,
    registry: Vec<(u32, String, u32)>,
    proxies: Vec<(u16, u32)>,
    ids: Vec<u32>,
    profile: usize,
    seen: Vec<(u32, u16, u32)>,
}

#[test]
fn linux_backend_registration_delivery_and_replacement() {
    let mut ids = IdProbe::install(1);
    let mut backend = GraphwarBackend::default();
    let seen = Rc::new(RefCell::new(Vec::new()));
    let mut tokens = BTreeMap::new();
    let mut manager_ids = BTreeSet::new();
    for (index, line) in include_str!("../fixtures/backend_subscription_truth.jsonl")
        .lines()
        .enumerate()
    {
        let step: Step = serde_json::from_str(line).unwrap();
        let ctx = format!("step {index}: {}({})", step.op, step.arg);
        let arg = step.arg;
        match step.op.as_str() {
            name @ ("tick_event" | "effect_info_event") => {
                let log = seen.clone();
                tokens.insert(ids.cursor(), arg);
                backend.subscribe_to_event(name, Box::new(move |ev| {
                    let (tag, value) = match ev {
                        GraphwarEvent::Tick(ge::TickEvent { current_tick }) => (0, *current_tick),
                        GraphwarEvent::EffectInfo(ge::EffectInfoEvent { effect_id, .. }) => (44, *effect_id),
                        other => panic!("unexpected payload {other:?}"),
                    };
                    log.borrow_mut().push((arg, tag, value));
                }));
                assert_eq!(backend.has_client(), !step.proxies.is_empty(), "{ctx}");
            }
            "seed" => {
                drop(ids);
                ids = IdProbe::install(arg);
            }
            "open" => {
                let first = ids.cursor();
                manager_ids = (0..69).map(|i| first.wrapping_add(i)).collect();
                backend.start_client_to_replay(
                    vec![],
                    #[cfg(not(feature = "player-build"))]
                    |_| (),
                );
            }
            "stop" => {
                backend.stop_client();
                assert!(!backend.has_client() && !backend.is_replay_active());
            }
            "again" => {
                backend.resubscribe_to_events();
            }
            "missing" => GraphwarBackend::subscribe_to_event_with_id(
                Rc::clone(&backend.subscriptions),
                backend.client.as_mut(),
                "tick_event",
                arg,
            ),
            "tick" | "effect" => {
                let client = backend.client.as_mut().unwrap();
                if step.op == "tick" {
                    client.tick();
                } else {
                    client
                        .event_queue
                        .borrow_mut()
                        .add_event(GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
                            effect_id: arg,
                            effect_type: EffectType::Explosion,
                            start_tick: 9,
                            pos_x: -2.5,
                            pos_y: 4.0,
                        }));
                }
                client.event_handler.process_events();
            }
            _ => panic!("{ctx}"),
        }
        assert_eq!(ids.cursor(), step.next_id, "{ctx}");
        assert_eq!(
            Rc::strong_count(&backend.player_config) - 1,
            step.profile,
            "{ctx}"
        );
        assert_eq!(
            Rc::strong_count(&backend.subscriptions),
            1 + step.proxies.len(),
            "{ctx} one owner plus one reference per installed proxy"
        );
        let registered: Vec<_> = backend
            .subscription_names()
            .into_iter()
            .map(|(id, name)| (id, name, tokens[&id]))
            .collect();
        assert_eq!(registered, step.registry, "{ctx}");
        let mut actual_ids = vec![];
        if let Some(core) = backend.client.as_ref() {
            for (tag, name) in [(0, "tick_event"), (44, "effect_info_event")] {
                let proxies: Vec<_> = core
                    .event_handler
                    .subscriber_ids(name)
                    .into_iter()
                    .filter(|id| !manager_ids.contains(id))
                    .collect();
                assert_eq!(
                    proxies.len(),
                    step.proxies.iter().filter(|r| r.0 == tag).count(),
                    "{ctx}"
                );
                actual_ids.extend(proxies);
            }
        }
        actual_ids.sort_unstable();
        assert_eq!(actual_ids, step.ids, "{ctx}");
        let mut actual = seen.take();
        actual.sort_unstable();
        assert_eq!(actual, step.seen, "{ctx}");
    }
}

#[derive(Deserialize)]
struct Route {
    op: String,
    next_id: u32,
    queued: Vec<u16>,
    room: String,
    replay: bool,
    port: Vec<(u32, u16)>,
    proxy_ids: Vec<u32>,
    profile: usize,
}

#[test]
fn linux_ctor_guards_replacement_and_network_routes() {
    let ids = IdProbe::install(1);
    let mut backend = GraphwarBackend::default();
    backend.subscribe_to_event("tick_event", Box::new(|_| {}));
    for line in include_str!("../fixtures/backend_route_truth.jsonl").lines() {
        let row: Route = serde_json::from_str(line).unwrap();
        let first = ids.cursor();
        match row.op.as_str() {
            "empty" => {}
            "no-server" => assert!(!backend.connect_local_server()),
            "no-port" => {
                backend.server = Some(gw2_rebuild::graphwar_game_server::GraphwarGameServer::new(None, false));
                assert!(!backend.connect_local_server());
            }
            "replay" => {
                backend.start_client_to_replay(
                    vec![],
                    #[cfg(not(feature = "player-build"))]
                    |_| (),
                );
            }
            "local" => {
                backend.room_name = "old".into();
                backend.server.as_mut().unwrap().cached_port = Some(11000);
                assert!(backend.connect_local_server());
            }
            "remote" => {
                backend.connect_remote_server(&"[::1]:12000".parse().unwrap());
            }
            "stop" => {
                backend.stop_client();
            }
            _ => panic!("{line}"),
        }
        assert_eq!(ids.cursor(), row.next_id, "{line}");
        assert_eq!(backend.replay.is_some(), row.replay, "{line}");
        assert_eq!(backend.room_name, row.room, "{line}");
        assert_eq!(
            Rc::strong_count(&backend.player_config) - 1,
            row.profile,
            "{line}"
        );
        let mut queued = vec![];
        let mut proxies = vec![];
        let mut ports = vec![];
        if let Some(core) = backend.client.as_ref() {
            for ev in core.event_queue.borrow_mut().drain_entries() {
                queued.push(ev.wire_tag());
                match ev {
                    GraphwarEvent::GameNameRequest(ge::GameNameRequestEvent { game_name }) => assert_eq!(game_name, row.room),
                    GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state }) => {
                        assert_eq!(game_state, gw2_rebuild::_scaffold::turnstate::GameState::Connecting)
                    }
                    _ => panic!("{ev:?}"),
                }
            }
            let modules = core.modules.borrow();
            let recorder = modules.get_module::<GraphwarGameRecorder>().is_some();
            let end = first + if recorder { 101 } else { 69 };
            if recorder {
                let conn = modules
                    .get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>()
                    .unwrap();
                ports.push((end, conn.borrow().addr.port()));
            }
            proxies.extend(
                core.event_handler
                    .subscriber_ids("tick_event")
                    .into_iter()
                    .filter(|&i| i >= end),
            );
        }
        assert_eq!(ports, row.port, "{line}");
        assert_eq!(proxies, row.proxy_ids, "{line}");
        assert_eq!(queued, row.queued, "{line}");
    }
}

/// Windows COFF 0x12e510..0x1305a0. The query at 0x12f190 only needs a player.
#[test]
fn replay_commands_require_both_slots_but_clip_queries_can_run_without_client() {
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
    use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;

    let mut b = GraphwarBackend::default();
    for slots in 0..=3 {
        b.client = (slots & 1 != 0).then(|| GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None));
        b.replay = (slots & 2 != 0).then(Default::default);
        if let Some(player) = &mut b.replay {
            player.clip_checkpoints = vec![0, 1, 1, u32::MAX];
            player.cursor = Some(usize::MAX);
            player.tick = u32::MAX;
            assert_eq!(player.get_next_clip_checkpoint(1), Some(u32::MAX));
            assert_eq!(player.get_next_clip_checkpoint(u32::MAX), None);
        }
        assert_eq!(b.get_next_clip_checkpoint(1), (slots & 2 != 0).then_some(u32::MAX));
        let clock = b.client.as_ref().map(|c| c.get_module::<GraphwarTickHandler>());
        if let Some(t) = &clock {
            t.borrow_mut().pause();
        }
        let active = slots == 3;
        assert_eq!(b.is_paused(), active);
        b.toggle_replay_pause();
        assert!(!b.is_paused());
        if let Some(t) = &clock {
            assert_eq!(t.borrow().is_paused(), !active);
        }
        b.pause_replay();
        b.pause_replay();
        assert_eq!(b.is_paused(), active);

        b.advance_replay_tick();
        if let Some(player) = &b.replay {
            assert_eq!(player.tick, if active { 0 } else { u32::MAX });
        }
        for command in [
            GraphwarBackend::go_to_first_replay_checkpoint,
            GraphwarBackend::go_to_next_replay_checkpoint,
            GraphwarBackend::go_to_previous_replay_checkpoint,
        ] {
            if let Some(clock) = &clock {
                clock.borrow_mut().clear_now();
            }
            command(&mut b);
            if let Some(clock) = &clock {
                assert_eq!(clock.borrow().is_paused(), active);
            }
            if let Some(player) = &b.replay {
                assert_eq!(player.tick, if active { 0 } else { u32::MAX });
            }
        }
    }
}

/// 0x130fc0 dispatches with a temporary weak reference. Pumping is a separate call.
#[test]
fn client_injects_before_it_pumps_the_event_handler() {
    use gw2_rebuild::graphwar_event::{GraphwarEvent, TeamInfoEvent};
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
    use gw2_rebuild::graphwar_team_manager::GraphwarTeam;

    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let seen = Rc::new(RefCell::new(Vec::new()));
    let cb = seen.clone();
    client.subscribe_to_event("team_info_event", Box::new(move |e| {
        if let GraphwarEvent::TeamInfo(ge::TeamInfoEvent { entity_id, .. }) = e {
            cb.borrow_mut().push(*entity_id);
        }
    }));
    let weak = Rc::weak_count(&client.modules);
    client.inject_event(GraphwarEvent::TeamInfo(TeamInfoEvent {
        entity_id: 721,
        team: GraphwarTeam::Team2,
    }));
    assert_eq!(Rc::weak_count(&client.modules), weak);
    assert!(!client.event_queue.borrow().is_empty());
    assert!(seen.borrow().is_empty());
    client.process_events();
    assert_eq!(*seen.borrow(), [721]);
    assert!(client.event_queue.borrow().is_empty());
}

/// Repeated entry into the Linux 0x515611 block replaces the value under one TypeId.
#[test]
fn starting_a_second_recorder_leaves_only_weak_callbacks_on_the_first() {
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let count = |c: &GraphwarGameClient| c.event_handler.subscribers().iter().map(|(_, n)| n).sum::<usize>();
    assert_eq!(count(&client), 69);
    client.start_game_recorder();
    let first = client.get_module::<GraphwarGameRecorder>();
    assert_eq!(Rc::weak_count(&first), 33);
    let old = Rc::downgrade(&first);
    drop(first);
    client.start_game_recorder();
    assert!(old.upgrade().is_none());
    assert_eq!(count(&client), 133);
    assert_eq!(client.modules.borrow().len(), 23);
    let second = client.get_module::<GraphwarGameRecorder>();
    assert_eq!(Rc::weak_count(&second), 33);
}

/// Windows backend_requests.py executes both the wrappers and the matching
/// client queue operations. Linux setup_requests.jsonl checks the UI closures.
#[test]
fn setup_requests_use_the_attached_client_and_respect_buffering() {
    use gw2_rebuild::_scaffold::events::Event;

    let mut backend = GraphwarBackend::default();
    for has_client in [false, true] {
        if has_client {
            backend.start_client_to_replay(
                Vec::new(),
                #[cfg(not(feature = "player-build"))]
                |_| (),
            );
            let core = backend.client.as_ref().unwrap();
            assert_eq!(core.event_queue.borrow_mut().drain_tags(), [Event::GameStateInfo]);
        }
        for staged in [false, true] {
            if let Some(core) = &backend.client {
                core.event_queue.borrow_mut().set_buffering(staged);
            }
            let mut name = String::with_capacity(64);
            name.push_str("一 二");
            let buf = name.as_ptr();
            assert_eq!(backend.set_game_name(name), has_client);
            assert_eq!(backend.room_name.as_ptr(), buf);
            let text = " π + x ".to_owned();
            assert_eq!(backend.function_text_update(&text), has_client);
            assert_eq!(backend.function_text, text);
            assert_ne!(backend.function_text.as_ptr(), text.as_ptr());
            backend.request_add_bot(25); // neither state has a connection ID
            assert_eq!(backend.request_lock_change(), has_client);
            assert_eq!(backend.request_team_change(0), has_client);
            assert_eq!(backend.request_remove_player(12), has_client);
            assert_eq!(backend.request_add_soldier(0x12345678), has_client);
            assert_eq!(backend.request_remove_soldier(u32::MAX), has_client);
            assert_eq!(backend.request_axis_mode_change(), has_client);
            assert_eq!(backend.request_function_mode_change(), has_client);
            assert_eq!(backend.request_turn_mode_change(), has_client);
            assert_eq!(backend.request_time_mode_change(), has_client);
            backend.button_pressed("start_game");
            if !has_client {
                assert!(!backend.has_client());
                continue;
            }
            let mut q = backend.client.as_ref().unwrap().event_queue.borrow_mut();
            if staged {
                assert_eq!(q.staged_len(), 11);
                assert!(q.get_event().is_none());
                q.send_buffer();
                q.send_buffer();
                assert!(q.is_buffering());
            }
            assert_eq!(q.get_event(), Some(GraphwarEvent::GameNameRequest(ge::GameNameRequestEvent { game_name: "一 二".into() })));
            assert_eq!(q.get_event().unwrap().event(), Event::LockRequest);
            assert_eq!(q.get_event(), Some(GraphwarEvent::ChangeTeamRequest(ge::ChangeTeamRequestEvent { player_id: 0 })));
            assert_eq!(q.get_event(), Some(GraphwarEvent::RemovePlayerRequest(ge::RemovePlayerRequestEvent { player_id: 12 })));
            assert_eq!(q.get_event(), Some(GraphwarEvent::AddSoldierRequest(ge::AddSoldierRequestEvent { player_id: 0x12345678 })));
            assert_eq!(q.get_event(), Some(GraphwarEvent::RemoveSoldierRequest(ge::RemoveSoldierRequestEvent { player_id: u32::MAX })));
            assert_eq!(q.drain_tags(), [
                Event::AxisModeChangeRequest,
                Event::FunctionModeChangeRequest,
                Event::TurnModeChangeRequest,
                Event::TimeModeChangeRequest,
                Event::GameStartRequest,
            ]);
        }
    }
}

#[test]
fn client_reads_the_connection_handler_under_a_shared_borrow() {
    use gw2_rebuild::graphwar_client_connection_handler::ConnectionState::*;
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let handler = client.get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>();
    let guard = handler.borrow();
    for state in [Disconnected, Connecting, Connected, Failed] {
        *guard.connection_state.lock().unwrap() = state;
        assert_eq!(client.get_connection_state(), state);
    }
}

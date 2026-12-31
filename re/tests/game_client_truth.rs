//! Full constructor and event runs from tools/game_client_oracle.py.
use gw2_rebuild::_scaffold::re_meta::{
    graphwar_game_client::WIRED_MANAGERS, graphwar_module_container::MODULES,
};
use gw2_rebuild::_scaffold::events::Event;
use gw2_rebuild::graphwar_client_connection_handler::GraphwarClientConnectionHandler;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use serde_json::{Value, json};
use std::cell::RefCell;
use std::mem::{offset_of, size_of};
use std::net::TcpStream;
use std::rc::Rc;
use std::time::Duration;

fn rows() -> impl Iterator<Item = Value> {
    include_str!("../fixtures/game_client_truth.jsonl")
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
}

#[test]
fn offline_dispatchers_keep_their_own_module_sets() {
    use gw2_rebuild::function_history_recorder::FunctionHistoryRecorder;
    use gw2_rebuild::graphwar_ban_list::GraphwarBanList;
    use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
    use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
    use gw2_rebuild::_scaffold::remote::{assemble_remote_modules, assemble_server_remote_modules};

    for server in [false, true] {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let modules = if server {
            assemble_server_remote_modules(queue.clone())
        } else {
            assemble_remote_modules(queue.clone())
        };
        let registry = modules.borrow();
        let state = registry.get_module::<GraphwarGameStateManager>().unwrap();
        assert_eq!(state.borrow().is_server, server);
        assert_eq!(registry.len(), if server { 20 } else { 19 });
        assert_eq!(registry.get_module::<GraphwarBanList>().is_some(), server);
        assert!(registry.get_module::<GraphwarTickHandler>().is_some());
        assert!(registry.get_module::<GraphwarLocalPlayerManager>().is_none());
        assert!(registry.get_module::<FunctionHistoryRecorder>().is_none());
        assert!(
            registry
                .get_module::<GraphwarClientConnectionHandler<TcpStream>>()
                .is_none()
        );
        assert!(queue.borrow_mut().get_event().is_none());
    }
}

#[test]
fn constructor_slots_match_the_original_add_monomorphizations() {
    type C = GraphwarGameClient;
    assert_eq!(size_of::<C>(), 72);
    assert_eq!(offset_of!(C, event_queue), 0);
    assert_eq!(offset_of!(C, event_handler), 8);
    assert_eq!(offset_of!(C, modules), 64);
    let c = C::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let modules = c.modules.borrow();
    assert_eq!(modules.len(), WIRED_MANAGERS.len());
    let mut previous = 0;
    let mut index = 0;
    for slot in rows().take_while(|r| r["op"] == "add") {
        let m = MODULES.iter().find(|m| m.name == slot["name"]).unwrap();
        let site = slot["site"].as_u64().unwrap();
        assert!(site > previous);
        previous = site;
        assert_eq!(m.x86.add, slot["add"]);
        assert_eq!(m.size, slot["size"]);
        assert_eq!(format!("{}.rs", m.module_path), WIRED_MANAGERS[index].0);
        index += 1;
    }
    assert_eq!(index, modules.len());
    let observed: Vec<Value> = include_str!("../fixtures/manager_constructor_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    let mut slots = observed.iter();
    macro_rules! check_slots {
        ($($ty:ty),*) => {$({
            let value = modules.get_module::<$ty>().unwrap();
            let slot = slots.next().unwrap();
            let entry = MODULES.iter().find(|m| m.name == slot["name"]).unwrap();
            let subs = slot["subscriptions"].as_array().unwrap().len();
            assert_eq!(size_of::<$ty>(), entry.size as usize, "{}", entry.name);
            assert_eq!(slot["arm64"]["add"][1], entry.arm64.add);
            assert_eq!(slot["linux"]["add"][1], entry.x86.add);
            assert_eq!(Rc::strong_count(&value), 2, "{}", entry.name);
            // Rust's public weak_count omits the implicit weak ref in the allocation.
            assert_eq!(Rc::weak_count(&value), 1 + subs, "{}", entry.name);
            assert!(value.try_borrow_mut().is_ok());
        })*};
    }
    check_slots!(
        gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler,
        GraphwarClientConnectionHandler<TcpStream>,
        gw2_rebuild::graphwar_local_player_manager::GraphwarLocalPlayerManager,
        gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager,
        gw2_rebuild::graphwar_soldier_manager::SoldierTable,
        gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager,
        gw2_rebuild::_scaffold::offline_match::GraphwarGameStateManager,
        gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager,
        gw2_rebuild::graphwar_target_manager::GraphwarTargetManager,
        gw2_rebuild::graphwar_team_manager::GraphwarTeamManager,
        gw2_rebuild::graphwar_life_manager::GraphwarLifeManager,
        gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager,
        gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager,
        gw2_rebuild::graphwar_effect_manager::GraphwarEffectManager,
        gw2_rebuild::graphwar_mode_manager::GraphwarModeManager,
        gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager,
        gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager,
        gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager,
        gw2_rebuild::function_history_recorder::FunctionHistoryRecorder,
        gw2_rebuild::graphwar_name_manager::GraphwarNameManager,
        gw2_rebuild::graphwar_color_manager::GraphwarColorManager,
        gw2_rebuild::graphwar_rank_manager::GraphwarRankManager
    );
    assert!(slots.next().is_none());
    assert_eq!(Rc::strong_count(&c.event_queue), 24);
    assert_eq!(Rc::weak_count(&c.modules), 19);
    let expected: Vec<_> = observed
        .iter()
        .flat_map(|row| row["subscriptions"].as_array().unwrap())
        .map(|sub| sub[1].as_str().unwrap())
        .collect();
    let mut by_id = Vec::new();
    for (name, count) in c.event_handler.subscribers() {
        let ids = c.event_handler.subscriber_ids(name);
        assert_eq!(ids.len(), count);
        by_id.extend(ids.into_iter().map(|id| (id, name)));
    }
    by_id.sort_unstable();
    assert_eq!(by_id.iter().map(|x| x.1).collect::<Vec<_>>(), expected);

    let modes = modules
        .get_module::<gw2_rebuild::graphwar_mode_manager::GraphwarModeManager>()
        .unwrap();
    let m = modes.borrow();
    assert_eq!(
        json!([m.time_mode as u8, m.axis_mode as u8, m.function_mode as u8]),
        observed[14]["initial"]["modes"]
    );
    let history = modules
        .get_module::<gw2_rebuild::function_history_recorder::FunctionHistoryRecorder>()
        .unwrap();
    assert_eq!(
        observed[18]["initial"]["entries"][2],
        history.borrow().entries().len()
    );
    let effects = modules
        .get_module::<gw2_rebuild::graphwar_effect_manager::GraphwarEffectManager>()
        .unwrap();
    assert_eq!(observed[13]["initial"]["length"], effects.borrow().len());
    let names = modules
        .get_module::<gw2_rebuild::graphwar_name_manager::GraphwarNameManager>()
        .unwrap();
    assert_eq!(observed[19]["initial"]["length"], names.borrow().len());
    let tick = modules.get_module::<GraphwarTickHandler>().unwrap();
    let tick = tick.borrow();
    assert_eq!(observed[0]["initial"]["tick"], tick.current_tick);
    assert_eq!(observed[0]["initial"]["elapsed"], json!(tick.accum()));
    assert!(!tick.is_paused());

    let conn = modules
        .get_module::<GraphwarClientConnectionHandler<TcpStream>>()
        .unwrap();
    assert!(Rc::ptr_eq(&conn.borrow().event_queue, &c.event_queue));
    assert!(Rc::ptr_eq(
        &conn.borrow().modules.upgrade().unwrap(),
        &c.modules
    ));
    assert_eq!(Rc::strong_count(&c.modules), 1);
}

fn observe(event: &GraphwarEvent) -> Value {
    let tag = event.wire_tag();
    match event {
        GraphwarEvent::Tick(ge::TickEvent { current_tick }) => json!([tag, current_tick]),
        GraphwarEvent::TickRequest(ge::TickRequestEvent {}) => json!([tag]),
        GraphwarEvent::NewPlayerRequest(ge::NewPlayerRequestEvent { connection_id }) => json!([tag, connection_id]),
        GraphwarEvent::NameRequest(ge::NameRequestEvent { entity_id, name }) => json!([tag, entity_id, name]),
        GraphwarEvent::SkinGraphicsRequest(ge::SkinGraphicsRequestEvent {
            entity_id,
            graphics_str,
        })
        | GraphwarEvent::FaceGraphicsRequest(ge::FaceGraphicsRequestEvent {
            entity_id,
            graphics_str,
        })
        | GraphwarEvent::HatGraphicsRequest(ge::HatGraphicsRequestEvent {
            entity_id,
            graphics_str,
        }) => {
            json!([tag, entity_id, graphics_str])
        }
        GraphwarEvent::RankRequest(ge::RankRequestEvent { entity_id, rank }) => json!([tag, entity_id, rank]),
        _ => panic!("unexpected callback {event:?}"),
    }
}

fn u32_of(n: &Value) -> u32 {
    u32::try_from(n.as_u64().unwrap()).unwrap()
}

#[test]
fn client_clock_and_local_player_events_match_the_linux_queue() {
    let mut client = None;
    let output = Rc::new(RefCell::new(Vec::new()));
    for (i, row) in rows().enumerate() {
        let op = row["op"].as_str().unwrap();
        if op == "add" {
            continue;
        }
        if op == "new" {
            let config = row["profile"].as_array().map(|values| {
                let text = |i: usize| values[i].as_str().unwrap().to_owned();
                Rc::new(RefCell::new(GraphwarPlayerConfig {
                    name: text(0),
                    saved_skin: text(1),
                    saved_face: text(2),
                    saved_hat: text(3),
                    skin: text(4),
                    face: text(5),
                    hat: text(6),
                    ..Default::default()
                }))
            });
            let level = row["level"].as_u64().map(|x| x as u32);
            let mut c = GraphwarGameClient::with_transport::<std::net::TcpStream>(
                (std::net::Ipv6Addr::LOCALHOST, 0).into(), config, Some(Box::new(move || level)),
            );
            for (name, event) in gw2_rebuild::graphwar_event_handler::DISPATCH_NAME_TAGS {
                if matches!(event.wire_tag(), 0 | 1 | 8 | 50 | 52 | 54 | 59 | 66) {
                    let output = Rc::clone(&output);
                    c.event_handler.subscribe_to_event(name, Box::new(move |ev| {
                        output.borrow_mut().push(observe(ev));
                    }));
                }
            }
            client = Some(c);
            continue;
        }
        let c = client.as_mut().unwrap();
        let h = c
            .modules
            .borrow()
            .get_module::<GraphwarTickHandler>()
            .unwrap();
        let args = &row["args"];
        match op {
            "frame" => {
                h.borrow_mut()
                    .set_elapsed_time(Duration::from_nanos(args[0].as_u64().unwrap()));
                let counts = c.process_counted(GraphwarGameClient::process_events);
                assert_eq!(counts.probes, counts.ticks + 1);
                assert_eq!(counts.pumps, counts.ticks);
                assert_eq!(
                    counts.ticks as usize,
                    row["emits"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .filter(|e| e[0] == 0)
                        .count()
                );
            }
            "tick" => {
                if !args.as_array().unwrap().is_empty() {
                    let mut tick = h.borrow_mut();
                    tick.current_tick = u32_of(&args[0]);
                    tick.elapsed = Duration::new(args[1].as_u64().unwrap(), u32_of(&args[2]));
                }
                c.tick();
                assert!(output.borrow().is_empty(), "tick must not pump the queue");
                assert_eq!(
                    c.event_queue.borrow().len(),
                    row["emits"].as_array().unwrap().len()
                );
                c.event_handler.process_events();
            }
            _ => {
                let arg = u32_of(&args[0]);
                let event = match op {
                    "connected" => GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: arg }),
                    "player" => GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
                        player_id: arg,
                        connection_id: u32_of(&args[1]),
                    }),
                    "remove" => GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: arg }),
                    _ => panic!("{row}"),
                };
                c.event_queue.borrow_mut().add_event(event);
                c.event_handler.process_events();
            }
        }
        let mut actual = output.take();
        let mut expected = row["emits"].as_array().unwrap().to_owned();
        // Two independent subscribers, randomized by HashMap. Order elsewhere matters.
        if op == "connected" {
            actual.sort_by_key(|ev| u32_of(&ev[0]));
            expected.sort_by_key(|ev| u32_of(&ev[0]));
        }
        assert_eq!(actual, expected, "line {} {op}", i + 1);
        assert_eq!(h.borrow().current_tick, row["tick"]);
        assert_eq!(json!(h.borrow().accum()), row["elapsed"]);
        let m = c
            .modules
            .borrow()
            .get_module::<GraphwarLocalPlayerManager>()
            .unwrap();
        let m = m.borrow();
        assert_eq!(json!(m.player_ids), row["ids"]);
        assert_eq!(
            json!(m.connection_id),
            row["connection"]
        );
        assert!(c.event_queue.borrow().is_empty());
    }
}

struct Capture {
    bytes: std::sync::Arc<std::sync::Mutex<Vec<u8>>>,
    chunk: usize,
}

impl std::io::Write for Capture {
    fn write(&mut self, part: &[u8]) -> std::io::Result<usize> {
        let n = part.len().min(self.chunk);
        self.bytes.lock().unwrap().extend_from_slice(&part[..n]);
        Ok(n)
    }

    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

impl gw2_rebuild::graphwar_stream_buffer::PeekRead for Capture {
    fn peek(&mut self, _: &mut [u8]) -> std::io::Result<usize> {
        unreachable!("forwarding must not read")
    }
    fn read_exact(&mut self, _: &mut [u8]) -> std::io::Result<()> {
        unreachable!("forwarding must not read")
    }
}

impl gw2_rebuild::graphwar_client_connection_handler::Transport for Capture {
    fn connect_timeout(_: &std::net::SocketAddr, _: Duration) -> std::io::Result<Self> {
        unreachable!("constructor must not connect")
    }
    fn set_nonblocking(&mut self, _: bool) -> std::io::Result<()> {
        unreachable!()
    }
}

fn request(tag: u32, n: u32, text: String) -> GraphwarEvent {
    use GraphwarEvent::*;
    match tag {
        1 => TickRequest(ge::TickRequestEvent {}),
        4 => GraphwarEvent::make_new_connection_request_event(),
        8 => NewPlayerRequest(ge::NewPlayerRequestEvent { connection_id: n }),
        9 => NewBotRequest(ge::NewBotRequestEvent {
            connection_id: n,
            level: !n,
        }),
        11 => ChangeTeamRequest(ge::ChangeTeamRequestEvent { player_id: n }),
        12 => RemovePlayerRequest(ge::RemovePlayerRequestEvent { player_id: n }),
        16 => AddSoldierRequest(ge::AddSoldierRequestEvent { player_id: n }),
        17 => RemoveSoldierRequest(ge::RemoveSoldierRequestEvent { player_id: n }),
        18 => AxisModeChangeRequest(ge::AxisModeChangeRequestEvent {}),
        19 => FunctionModeChangeRequest(ge::FunctionModeChangeRequestEvent {}),
        20 => TurnModeChangeRequest(ge::TurnModeChangeRequestEvent {}),
        21 => TimeModeChangeRequest(ge::TimeModeChangeRequestEvent {}),
        22 => GameNameRequest(ge::GameNameRequestEvent { game_name: text }),
        31 => GameStartRequest(ge::GameStartRequestEvent {}),
        32 => FunctionFireRequest(ge::FunctionFireRequestEvent { player_id: n }),
        34 => FunctionUpdateRequest(ge::FunctionUpdateRequestEvent {
            player_id: n,
            function: text,
        }),
        38 => FunctionsCalculated(ge::FunctionsCalculatedEvent {}),
        50 => SkinGraphicsRequest(ge::SkinGraphicsRequestEvent {
            entity_id: n,
            graphics_str: text,
        }),
        52 => FaceGraphicsRequest(ge::FaceGraphicsRequestEvent {
            entity_id: n,
            graphics_str: text,
        }),
        54 => HatGraphicsRequest(ge::HatGraphicsRequestEvent {
            entity_id: n,
            graphics_str: text,
        }),
        59 => NameRequest(ge::NameRequestEvent {
            entity_id: n,
            name: text,
        }),
        66 => RankRequest(ge::RankRequestEvent {
            entity_id: n,
            rank: (n & 1 == 1).then_some(!n),
        }),
        68 => LockRequest(ge::LockRequestEvent { lock: n & 1 == 1 }),
        70 => ChatMessageRequest(ge::ChatMessageRequestEvent {
            entity_id: n,
            message: text,
        }),
        _ => panic!("unhandled request {tag}"),
    }
}

#[test]
fn all_connection_subscriptions_write_the_original_framed_bytes() {
    use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
    use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
    use std::sync::{Arc, Mutex};
    let bytes = Arc::new(Mutex::new(Vec::new()));
    let q = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut h = GraphwarEventHandler::new(q.clone());
    let conn = GraphwarClientConnectionHandler::<Capture>::new(
        &mut h,
        q.clone(),
        Default::default(),
        ([127, 0, 0, 1], 0).into(),
    );
    assert_eq!(Rc::weak_count(&conn), 27);
    let layout = rows().nth(1).unwrap();
    let expected = layout["subs"].as_array().unwrap();
    assert_eq!(h.subscribers().len(), expected.len());
    for sub in expected {
        let name = sub[1].as_str().unwrap();
        assert_eq!(h.subscriber_count(name), 1);
        assert_eq!(Event::from_dispatch_name(name).unwrap().wire_tag(), sub[0]);
    }
    let mut seen = std::collections::HashSet::new();
    for line in include_str!("../fixtures/client_request_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let tag = u32_of(&row["tag"]);
        let number = u32_of(&row["number"]);
        let sink = Capture {
            bytes: bytes.clone(),
            chunk: u32_of(&row["chunk"]) as usize,
        };
        *conn.borrow().tcp_stream.lock().unwrap() = Some(sink);
        if tag == 6 {
            q.borrow_mut().add_event(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent {
                connection_id: number,
            }));
            h.process_events();
            assert_eq!(conn.borrow().connection_id, Some(number));
            conn.borrow_mut().disconnect();
            conn.borrow_mut().disconnect();
        } else {
            let event = request(tag, number, row["text"].as_str().unwrap().into());
            seen.insert(tag);
            assert_eq!(u32::from(event.wire_tag()), tag);
            assert!(event.is_client_request());
            q.borrow_mut().add_event(event);
            assert!(bytes.lock().unwrap().is_empty());
            h.process_events();
        }
        let actual = std::mem::take(&mut *bytes.lock().unwrap());
        let hex: String = actual.iter().map(|b| format!("{b:02x}")).collect();
        assert_eq!(hex, row["frame"], "tag {tag}, input {number}");
    }
    assert_eq!(seen.len(), 24);
    drop(conn);
    q.borrow_mut().add_event(GraphwarEvent::TickRequest(ge::TickRequestEvent {}));
    h.process_events();
    assert!(bytes.lock().unwrap().is_empty());
}

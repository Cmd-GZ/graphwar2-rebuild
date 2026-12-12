//! Full constructor and event runs from tools/game_client_oracle.py.
use gw2_rebuild::events::Event;
use gw2_rebuild::graphwar_client_connection_handler::GraphwarClientConnectionHandler;
use gw2_rebuild::graphwar_event_queue::QueuedEvent;
use gw2_rebuild::graphwar_game_client::{GraphwarGameClient, WIRED_MANAGERS};
use gw2_rebuild::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use gw2_rebuild::graphwar_module_container::MODULES;
use gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig;
use gw2_rebuild::graphwar_server_connection_handler::{
    Connection, Event as ServerEvent, GraphwarServerConnectionHandler,
};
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
fn constructor_slots_match_the_original_add_monomorphizations() {
    type C = GraphwarGameClient;
    assert_eq!(size_of::<C>(), 72);
    assert_eq!(offset_of!(C, event_queue), 0);
    assert_eq!(offset_of!(C, event_handler), 8);
    assert_eq!(offset_of!(C, modules), 64);
    let c = C::new(None, None, || None);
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
    macro_rules! has {
        ($($module:ident::$ty:ident),*) => {$(
            assert!(modules.contains::<gw2_rebuild::$module::$ty>(), stringify!($ty));
        )*};
    }
    has!(
        graphwar_tick_handler::GraphwarTickHandler,
        graphwar_local_player_manager::GraphwarLocalPlayerManager,
        graphwar_player_manager::GraphwarPlayerManager,
        graphwar_soldier_manager::SoldierTable,
        graphwar_plane_pos_manager::GraphwarPlanePosManager,
        game::GraphwarGameStateManager,
        graphwar_function_manager::GraphwarFunctionManager,
        graphwar_target_manager::GraphwarTargetManager,
        graphwar_team_manager::GraphwarTeamManager,
        graphwar_life_manager::GraphwarLifeManager,
        graphwar_obstacle_manager::GraphwarObstacleManager,
        graphwar_turn_manager::GraphwarTurnManager,
        graphwar_effect_manager::GraphwarEffectManager,
        graphwar_mode_manager::GraphwarModeManager,
        graphwar_graphics_manager::GraphwarGraphicsManager,
        graphwar_entity_effect_manager::GraphwarEntityEffectManager,
        graphwar_computer_player_manager::GraphwarComputerPlayerManager,
        function_history_recorder::FunctionHistoryRecorder,
        graphwar_name_manager::GraphwarNameManager,
        graphwar_color_manager::GraphwarColorManager,
        graphwar_rank_manager::GraphwarRankManager
    );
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

fn observe(event: &QueuedEvent) -> Value {
    let tag = event.wire_tag();
    match event {
        QueuedEvent::TickEvent { current_tick } => json!([tag, current_tick]),
        QueuedEvent::TickRequest => json!([tag]),
        QueuedEvent::NewPlayerRequest { connection_id } => json!([tag, connection_id]),
        QueuedEvent::NameRequest { entity_id, name } => json!([tag, entity_id, name]),
        QueuedEvent::SkinGraphicsRequest {
            entity_id,
            graphics_str,
        }
        | QueuedEvent::FaceGraphicsRequest {
            entity_id,
            graphics_str,
        }
        | QueuedEvent::HatGraphicsRequest {
            entity_id,
            graphics_str,
        } => {
            json!([tag, entity_id, graphics_str])
        }
        QueuedEvent::RankRequest { entity_id, rank } => json!([tag, entity_id, rank]),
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
            let mut c = GraphwarGameClient::new(None, config, move || level);
            for (name, event) in gw2_rebuild::graphwar_event_handler::DISPATCH_NAME_TAGS {
                if matches!(event.wire_tag(), 0 | 1 | 8 | 50 | 52 | 54 | 59 | 66) {
                    let output = Rc::clone(&output);
                    assert!(c.event_handler.subscribe_to_payload(name, move |ev| {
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
                let counts = c.process();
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
                    "connected" => QueuedEvent::ConnectedToServer { connection_id: arg },
                    "player" => QueuedEvent::PlayerInfo {
                        player_id: arg,
                        connection_id: u32_of(&args[1]),
                    },
                    "remove" => QueuedEvent::EntityRemoved { entity_id: arg },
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
            json!(m.is_connected().then_some(m.connection_id)),
            row["connection"]
        );
        assert!(c.event_queue.borrow().is_empty());
    }
}

#[test]
fn server_routes_only_to_the_elf_selected_connection() {
    for line in include_str!("../fixtures/connection_route_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let mut h = GraphwarServerConnectionHandler::default();
        let fail = row["fail"].as_bool().unwrap();
        for cid in row["ids"].as_array().unwrap() {
            let id = u32_of(cid) as i32;
            h.connections.insert(
                id,
                Connection {
                    id,
                    dead: fail,
                    ..Default::default()
                },
            );
        }
        let tag = row["tag"].as_u64().unwrap();
        let mut ev = ServerEvent::tagged(tag);
        ev.set_u32_at(8, u32_of(&row["target"]));
        ev.set_u32_at(12, 99);
        ev.set_u32_at(16, 5);
        let attempted = h.forward_connection_specific_event(&ev);
        let sent: Vec<_> = h
            .connections
            .values()
            .flat_map(|c| {
                c.sent.iter().map(|e| {
                    assert_eq!(e, &ev);
                    c.id as u32
                })
            })
            .collect();
        let removed: Vec<_> = h
            .event_bus
            .iter()
            .map(|e| {
                assert_eq!(
                    e.variant(),
                    Some(Event::ConnectionRemoved.wire_tag().into())
                );
                e.u32_at(32)
            })
            .collect();
        assert_eq!(json!(removed), row["removed"]);
        assert_eq!(json!(if fail { &removed } else { &sent }), row["attempts"]);
        assert_eq!(attempted, !row["attempts"].as_array().unwrap().is_empty());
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

fn request(tag: u32, n: u32, text: String) -> QueuedEvent {
    use QueuedEvent::*;
    match tag {
        1 => TickRequest,
        4 => NewConnectionRequest,
        8 => NewPlayerRequest { connection_id: n },
        9 => NewBotRequest {
            connection_id: n,
            level: !n,
        },
        11 => ChangeTeamRequest { player_id: n },
        12 => RemovePlayerRequest { player_id: n },
        16 => AddSoldierRequest { player_id: n },
        17 => RemoveSoldierRequest { player_id: n },
        18 => AxisModeChangeRequest,
        19 => FunctionModeChangeRequest,
        20 => TurnModeChangeRequest,
        21 => TimeModeChangeRequest,
        22 => GameNameRequest { game_name: text },
        31 => GameStartRequest,
        32 => FunctionFireRequest { player_id: n },
        34 => FunctionUpdateRequest {
            player_id: n,
            function: text,
        },
        38 => FunctionsCalculated,
        50 => SkinGraphicsRequest {
            entity_id: n,
            graphics_str: text,
        },
        52 => FaceGraphicsRequest {
            entity_id: n,
            graphics_str: text,
        },
        54 => HatGraphicsRequest {
            entity_id: n,
            graphics_str: text,
        },
        59 => NameRequest {
            entity_id: n,
            name: text,
        },
        66 => RankRequest {
            entity_id: n,
            rank: (n & 1 == 1).then_some(!n),
        },
        68 => LockRequest { lock: n & 1 == 1 },
        70 => ChatMessageRequest {
            entity_id: n,
            message: text,
        },
        _ => panic!("unhandled request {tag}"),
    }
}

#[test]
fn all_connection_subscriptions_write_the_original_framed_bytes() {
    use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
    use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
    use gw2_rebuild::graphwar_stream_buffer::GraphwarStreamBuffer;
    use std::sync::{Arc, Mutex};
    let bytes = Arc::new(Mutex::new(Vec::new()));
    let q = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut h = GraphwarEventHandler::with_queue(q.clone());
    let conn = GraphwarClientConnectionHandler::<Capture>::new(
        &mut h,
        ([127, 0, 0, 1], 0).into(),
        q.clone(),
        Default::default(),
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
        *conn.borrow().stream.lock().unwrap() = Some(GraphwarStreamBuffer::new(sink));
        if tag == 6 {
            q.borrow_mut().add_event(QueuedEvent::ConnectedToServer {
                connection_id: number,
            });
            h.process_events();
            assert_eq!(conn.borrow().connection_id, number);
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
    q.borrow_mut().add_event(QueuedEvent::TickRequest);
    h.process_events();
    assert!(bytes.lock().unwrap().is_empty());
}

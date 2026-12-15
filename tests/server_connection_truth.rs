//! Linux 0x4500c0 server and 0x517690 client, driven by tools/server_connection_oracle.py.

#[path = "support/server_io.rs"]
mod server_io;

use gw2_rebuild::_scaffold::{id_probe::IdProbe, rng::ChaCha12, server_scope::ServerScope};
use gw2_rebuild::events::Event;
use gw2_rebuild::graphwar_ban_list::GraphwarBanList;
use gw2_rebuild::graphwar_event::GraphwarEvent;
use gw2_rebuild::graphwar_event_handler::dispatch_name;
use gw2_rebuild::graphwar_event_queue::QueuedEvent;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_server::{GameServerData, SERVER_MANAGER_NAMES, ROOM_INFO_UPDATE_EVENTS};
use gw2_rebuild::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_remote_event_handler::{
    ModuleContainerRemoteHost, queued_event_to_graphwar_event,
};
use gw2_rebuild::graphwar_server_connection_handler::{ConnectionInfo, GraphwarServerConnectionHandler, SUBSCRIPTIONS};
use gw2_rebuild::graphwar_team_manager::GraphwarTeam;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use serde_json::{Value, json};
use server_io::Listener;
use std::cell::RefCell;
use std::collections::BTreeMap;
use std::mem::{offset_of, size_of};
use std::net::SocketAddr;
use std::rc::Rc;

type Handler = GraphwarServerConnectionHandler<Listener>;

fn rows() -> impl Iterator<Item = Value> {
    include_str!("../fixtures/server_connection_truth.jsonl")
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
}

fn number(v: &Value) -> u32 {
    v.as_u64().unwrap().try_into().unwrap()
}

fn bytes(v: &Value) -> Vec<u8> {
    let text = v.as_str().unwrap();
    assert_eq!(text.len() % 2, 0);
    (0..text.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&text[i..i + 2], 16).unwrap())
        .collect()
}

fn module<M: 'static>(server: &GameServerData) -> Rc<RefCell<M>> {
    server.modules.borrow().get_module().unwrap()
}

fn room(listener: Listener, single: bool) -> GameServerData {
    let mut server = GameServerData::new(
        Rc::new(RefCell::new(GraphwarModuleContainer::new())),
        Default::default(),
        Default::default(),
    );
    server.assemble(listener, single);
    assert_eq!(
        server.event_handler.process_events(),
        [Event::GameStateInfo]
    );
    server
}

#[test]
fn server_object_graph_and_subscriptions() {
    let _ids = IdProbe::install(1);
    let mut server = room(Listener::default(), false);
    let rows = rows().take(21).collect::<Vec<_>>();
    assert_eq!(server.modules.borrow().len(), 20);
    let mut counts = BTreeMap::new();
    for (i, r) in rows.iter().enumerate() {
        if i < 20 {
            assert_eq!(SERVER_MANAGER_NAMES[i], r["name"]);
            let entry =
                gw2_rebuild::graphwar_module_container::find(SERVER_MANAGER_NAMES[i]).unwrap();
            assert_eq!(json!(entry.x86.add), r["add"]);
            assert_eq!(json!(entry.size), r["size"]);
        }
        for sub in r["subs"].as_array().unwrap() {
            let name = sub[1].as_str().unwrap();
            let event = Event::from_dispatch_name(name).unwrap();
            assert_eq!(event.wire_tag(), sub[0]);
            *counts.entry(name).or_insert(0usize) += 1;
        }
    }
    assert_eq!(counts.values().sum::<usize>(), 88);
    assert_eq!(
        server
            .event_handler
            .subscribers()
            .into_iter()
            .collect::<BTreeMap<_, _>>(),
        counts
    );
    assert_eq!(rows[2]["offsets"], json!([0, 104, 112]));
    assert_eq!(
        rows[2]["subs"].as_array().unwrap().len(),
        SUBSCRIPTIONS.len()
    );
    for (&kind, sub) in SUBSCRIPTIONS
        .iter()
        .zip(rows[2]["subs"].as_array().unwrap())
    {
        assert_eq!(dispatch_name(kind).unwrap(), sub[1]);
        let target = match kind {
            Event::TickEvent => 0x45acd0,
            Event::NewConnection | Event::BotAdded => 0x45ac70,
            Event::ConnectionRemoved => 0x45acf0,
            Event::BanConnectionRequest => 0x45acb0,
            Event::ClearBansRequest => 0x45ad10,
            _ => 0x45ac90,
        };
        assert_eq!(target, sub[2]);
    }
    for (name, sub) in ROOM_INFO_UPDATE_EVENTS
        .iter()
        .zip(rows[20]["subs"].as_array().unwrap())
    {
        assert_eq!(*name, sub[1]);
        assert_eq!(0x44e8f0, sub[2]);
    }
    assert_eq!(Rc::strong_count(&server.modules), 10);
    let h = module::<Handler>(&server);
    assert_eq!(Rc::weak_count(&h), 44);
    let weak = Rc::downgrade(&h);
    assert!(weak.ptr_eq(&h.borrow().weak_self));
    assert!(Rc::ptr_eq(&h.borrow().event_queue, &server.event_queue));
    assert_eq!(h.borrow().local_port, rows[20]["port"]);
    assert_eq!(server.room_info.lock().unwrap().address.to_string(), "[::1]:9876");
    // The room update reads managers, not a cached value of the queued payload.
    let gsm = module::<gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager>(&server);
    gsm.borrow_mut().set_name("new room");
    gsm.borrow_mut().set_lock(true);
    assert_ne!(server.room_info.lock().unwrap().room_name, "new room");
    server.event_handler.process_next_event().unwrap();
    assert_eq!(server.room_info.lock().unwrap().room_name, "new room");
    assert!(server.room_info.lock().unwrap().locked);
    drop(h);
    drop(server);
    assert!(weak.upgrade().is_none());
}

#[test]
#[cfg(all(target_os = "linux", target_pointer_width = "64"))]
fn linux_server_offsets() {
    type S = GraphwarServerConnectionHandler;
    assert_eq!(size_of::<S>(), 128);
    assert_eq!(size_of::<(u32, ConnectionInfo)>(), 40);
    assert_eq!(offset_of!(ConnectionInfo, address), 0);
    assert_eq!(offset_of!(ConnectionInfo, stream), 32);
    assert_eq!(offset_of!((u32, ConnectionInfo), 1), 4);
    assert_eq!(size_of::<(u32, u32)>(), 8);
    assert_eq!(offset_of!(S, weak_self), 0);
    assert_eq!(offset_of!(S, connections), 8);
    assert_eq!(offset_of!(S, last_received), 56);
    assert_eq!(offset_of!(S, event_queue), 104);
    assert_eq!(offset_of!(S, modules), 112);
    assert_eq!(offset_of!(S, listener), 120);
    assert_eq!(offset_of!(S, local_port), 124);
    assert_eq!(offset_of!(S, check_single_connection), 126);
    type D = GameServerData;
    assert_eq!(size_of::<D>(), 120);
    assert_eq!(offset_of!(D, default_name), 0);
    assert_eq!(offset_of!(D, event_queue), 24);
    assert_eq!(offset_of!(D, event_handler), 32);
    assert_eq!(offset_of!(D, modules), 88);
    assert_eq!(offset_of!(D, room_info), 96);
    assert_eq!(offset_of!(D, state), 104);
    assert_eq!(offset_of!(D, running), 112);
}

#[test]
fn clearing_bans_ignores_the_payload_and_preserves_connected_addresses() {
    use gw2_rebuild::graphwar_ban_list::GraphwarBanList;
    let server = room(Listener::default(), false);
    let list = module::<GraphwarBanList>(&server);
    let ip: std::net::IpAddr = "192.0.2.7".parse().unwrap();
    list.borrow_mut().by_connection.insert(89, ip);
    list.borrow_mut().banned.insert(ip);
    module::<Handler>(&server)
        .borrow_mut()
        .handle_clear_bans_request_event(&QueuedEvent::NewConnection { connection_id: 89 });
    assert!(list.borrow().banned.is_empty());
    assert_eq!(list.borrow().by_connection.get(&89), Some(&ip));
}

#[test]
fn server_routes_only_to_the_elf_selected_connection() {
    for line in include_str!("../fixtures/connection_route_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let listener = Listener::default();
        let server = room(listener.clone(), false);
        let h = module::<Handler>(&server);
        let target = number(&row["target"]);
        if row["fail"] == true {
            listener.0.borrow_mut().fail.push(target);
        }
        for cid in row["ids"].as_array().unwrap() {
            let id = number(cid);
            h.borrow_mut()
                .connections
                .insert(id, ConnectionInfo {
                    address: "127.0.0.1:0".parse().unwrap(),
                    stream: listener.stream(id),
                });
        }
        let event = match number(&row["tag"]) {
            5 => QueuedEvent::NewConnection {
                connection_id: target,
            },
            10 => QueuedEvent::BotAdded {
                connection_id: target,
                player_id: 99,
                level: 5,
            },
            _ => unreachable!(),
        };
        h.borrow_mut().forward_connection_specific_event(&event);
        let removed = server
            .event_queue
            .borrow_mut()
            .drain_payload_events()
            .into_iter()
            .map(|event| {
                let QueuedEvent::ConnectionRemoved {
                    connection_id,
                    reason: None,
                } = event
                else {
                    panic!("{event:?}")
                };
                connection_id
            })
            .collect::<Vec<_>>();
        assert_eq!(json!(removed), row["removed"]);
        let io = listener.0.borrow();
        let mut tried = io.errors.clone();
        for (&fd, frame) in &io.output {
            tried.push(fd);
            let wire = queued_event_to_graphwar_event(&event)
                .unwrap()
                .serialize()
                .unwrap();
            assert_eq!(frame[2..], wire);
        }
        assert_eq!(json!(tried), row["attempts"]);
    }
}

// Only the local event type conversions live here. Check round-trip against
// the original serialized payload before letting it enter any subscriber.
fn local(v: &Value) -> QueuedEvent {
    use QueuedEvent::*;
    let (name, e) = v.as_object().unwrap().iter().next().unwrap();
    let u = |key: &str| number(&e[key]);
    let s = |key: &str| e[key].as_str().unwrap().to_owned();
    let f = |key: &str| e[key].as_f64().unwrap();
    match name.as_str() {
        "ConnectionRemoved" => ConnectionRemoved {
            connection_id: u("connection_id"),
            reason: e["reason"].as_str().map(String::from),
        },
        "BotAdded" => BotAdded {
            connection_id: u("connection_id"),
            player_id: u("player_id"),
            level: u("level"),
        },
        "PlayerInfo" => PlayerInfo {
            connection_id: u("connection_id"),
            player_id: u("player_id"),
        },
        "EntityRemoved" => EntityRemoved {
            entity_id: u("entity_id"),
        },
        "SoldierInfo" => SoldierInfo {
            soldier_id: u("soldier_id"),
            player_id: u("player_id"),
        },
        "TargetInfo" => TargetInfo {
            target_id: u("target_id"),
        },
        "TeamInfo" => TeamInfo {
            entity_id: u("entity_id"),
            team: GraphwarTeam::Team1,
        },
        "RemoveTeam" => RemoveTeam {
            entity_id: u("entity_id"),
        },
        "PosInfo" => PosInfo {
            entity_id: u("entity_id"),
            pos_x: f("pos_x"),
            pos_y: f("pos_y"),
            radius: f("radius"),
        },
        "LifeInfo" => LifeInfo {
            entity_id: u("entity_id"),
            alive: e["alive"].as_bool().unwrap(),
        },
        "LifeQueuedDeath" => LifeQueuedDeath {
            entity_id: u("entity_id"),
            tick: u("tick"),
        },
        "GameStateInfo" => GameStateInfo {
            game_state: serde_json::from_value(e["game_state"].clone()).unwrap(),
        },
        "FunctionFire" => FunctionFire {
            soldier_id: u("soldier_id"),
        },
        "FunctionInfo" => FunctionInfo {
            owner_id: u("owner_id"),
            function: s("function"),
            corrected_function: e["corrected_function"].as_str().map(String::from),
        },
        "FunctionActive" => FunctionActive {
            owner_id: u("owner_id"),
            active_tick: u("active_tick"),
        },
        "FunctionPoints" => FunctionPoints {
            owner_id: u("owner_id"),
            start_x: f("start_x"),
            start_y: f("start_y"),
            end_x: f("end_x"),
        },
        "ClearObstacles" => ClearObstacles,
        "AddObstacle" => AddObstacle {
            pos_x: f("pos_x"),
            pos_y: f("pos_y"),
            radius: f("radius"),
        },
        "DestroyObstacle" => DestroyObstacle {
            pos_x: f("pos_x"),
            pos_y: f("pos_y"),
            radius: f("radius"),
        },
        "QueueDestroyObstacle" => QueueDestroyObstacle {
            pos_x: f("pos_x"),
            pos_y: f("pos_y"),
            radius: f("radius"),
            tick: u("tick"),
        },
        "TurnInfo" => TurnInfo {
            player_id: u("player_id"),
            soldier_id: u("soldier_id"),
        },
        "EffectInfo" => EffectInfo {
            effect_id: u("effect_id"),
            pos_x: f("pos_x"),
            pos_y: f("pos_y"),
            effect_type: serde_json::from_value(e["effect_type"].clone()).unwrap(),
            start_tick: u("start_tick"),
        },
        "AxisModeInfo" => AxisModeInfo {
            axis_mode: serde_json::from_value(e["axis_mode"].clone()).unwrap(),
        },
        "FunctionModeInfo" => FunctionModeInfo {
            function_mode: serde_json::from_value(e["function_mode"].clone()).unwrap(),
        },
        "TurnModeInfo" => TurnModeInfo {
            turn_mode: serde_json::from_value(e["turn_mode"].clone()).unwrap(),
        },
        "TimeModeInfo" => TimeModeInfo {
            time_mode: serde_json::from_value(e["time_mode"].clone()).unwrap(),
        },
        "EndOfTurnInfo" => EndOfTurnInfo {
            end_of_turn_tick: u("end_of_turn_tick"),
            time_mode: serde_json::from_value(e["time_mode"].clone()).unwrap(),
        },
        "GameNameInfo" => GameNameInfo {
            game_name: s("game_name"),
        },
        "SkinGraphicsInfo" => SkinGraphicsInfo {
            entity_id: u("entity_id"),
            graphics_str: s("graphics_str"),
        },
        "FaceGraphicsInfo" => FaceGraphicsInfo {
            entity_id: u("entity_id"),
            graphics_str: s("graphics_str"),
        },
        "HatGraphicsInfo" => HatGraphicsInfo {
            entity_id: u("entity_id"),
            graphics_str: s("graphics_str"),
        },
        "EntityEffectInfo" => EntityEffectInfo {
            entity_id: u("entity_id"),
            effect_type: serde_json::from_value(e["effect_type"].clone()).unwrap(),
        },
        "TurnLimitInfo" => TurnLimitInfo { turn_limit: None },
        "TurnCountInfo" => TurnCountInfo {
            turn_count: u("turn_count"),
        },
        "NameInfo" => NameInfo {
            entity_id: u("entity_id"),
            name: s("name"),
        },
        "ColorInfo" => ColorInfo {
            entity_id: u("entity_id"),
            r: number(&e["color"]["r"]) as u8,
            g: number(&e["color"]["g"]) as u8,
            b: number(&e["color"]["b"]) as u8,
        },
        "RankInfo" => RankInfo {
            entity_id: u("entity_id"),
            rank: None,
        },
        "LockInfo" => LockInfo {
            lock: e["lock"].as_bool().unwrap(),
        },
        "ChatMessage" => ChatMessage {
            entity_id: u("entity_id"),
            message: s("message"),
        },
        "FunctionsCalculated" => FunctionsCalculated,
        "BanConnectionRequest" => BanConnectionRequest {
            player_connection_id: u("player_connection_id"),
            leader_connection_id: u("leader_connection_id"),
        },
        "ClearBansRequest" => ClearBansRequest,
        _ => panic!("{name}"),
    }
}

fn payload(event: &QueuedEvent) -> Value {
    serde_json::from_slice(
        &queued_event_to_graphwar_event(event)
            .unwrap()
            .serialize()
            .unwrap(),
    )
    .unwrap()
}

fn frames(mut bytes: &[u8]) -> Vec<Vec<u8>> {
    let mut frames = vec![];
    while !bytes.is_empty() {
        let n = u16::from_be_bytes(bytes[..2].try_into().unwrap()) as usize;
        frames.push(bytes[..2 + n].to_vec());
        bytes = &bytes[2 + n..];
    }
    frames
}

fn feed(client: &mut GraphwarGameClient, buf: &[u8]) -> Value {
    let mut remote =
        ModuleContainerRemoteHost::new(client.event_queue.clone(), Rc::downgrade(&client.modules));
    for f in frames(buf) {
        let wire = GraphwarEvent::deserialize(&f[2..]).unwrap();
        remote.dispatch_graphwar_event(wire);
    }
    client.event_handler.process_events();
    let m = client
        .modules
        .borrow()
        .get_module::<GraphwarLocalPlayerManager>()
        .unwrap();
    let players = m.borrow();
    json!(players.player_ids)
}

fn with_input(listener: &Listener, op: &Value) {
    let mut io = listener.0.borrow_mut();
    io.output.clear();
    io.closed.clear();
    io.errors.clear();
    io.fail = op["fail"].as_array().unwrap().iter().map(number).collect();
    for pair in op["accept"].as_array().unwrap() {
        io.accept
            .push_back((number(&pair[0]), pair[1].as_str().unwrap().parse().unwrap()));
    }
    for pair in op["receive"].as_array().unwrap() {
        let id = number(&pair[0]);
        if pair[1].is_null() {
            io.input.insert(id, None);
        } else {
            io.input
                .entry(id)
                .or_insert_with(|| Some(Default::default()))
                .as_mut()
                .unwrap()
                .extend(bytes(&pair[1]));
        }
    }
}

// NewConnection 的订阅者来自 HashMap。仅消除回调间和各自表内的遍历次序，
// 保留触发帧、回调内固定的事件顺序和每个重复项。换队仅忽略士兵间的顺序。
fn table_runs<T: Ord>(values: &mut [T], tag: impl Fn(&T) -> String) {
    if values.iter().any(|e| tag(e) == "GameStateInfo") {
        let prefix = values
            .iter()
            .take_while(|e| matches!(tag(e).as_str(), "Tick" | "TickReply" | "NewConnection"))
            .count();
        let tail = &mut values[prefix..];
        let group = |v: &T| match tag(v).as_str() {
            "GameStateInfo" | "GameNameInfo" => 0,
            "AxisModeInfo" | "FunctionModeInfo" | "TimeModeInfo" => 1,
            "TeamInfo" => 2,
            "SoldierInfo" => 3,
            "EntityEffectInfo" => 4,
            "PlayerInfo" => 5,
            "ColorInfo" => 6,
            "TurnModeInfo" => 7,
            t => panic!("unexpected snapshot event {t}"),
        };
        let mut seen = std::collections::HashSet::new();
        for block in tail.chunk_by(|a, b| group(a) == group(b)) {
            assert!(
                seen.insert(group(&block[0])),
                "interleaved snapshot callbacks"
            );
        }
        tail.sort_by_key(group);
    }
    for run in values.chunk_by_mut(|a, b| tag(a) == tag(b)) {
        if run.len() > 1
            && matches!(
                tag(&run[0]).as_str(),
                "TeamInfo" | "SoldierInfo" | "EntityEffectInfo"
            )
        {
            run.sort_unstable();
        }
    }
}

fn variant(v: &Value) -> String {
    v.as_object().unwrap().keys().next().unwrap().clone()
}

fn compare_frames(mut ours: Vec<Vec<u8>>, mut linux: Vec<Vec<u8>>, with_tables: bool, step: &str) {
    if with_tables {
        let tag = |frame: &Vec<u8>| variant(&serde_json::from_slice(&frame[2..]).unwrap());
        table_runs(&mut ours, tag);
        table_runs(&mut linux, tag);
    }
    if ours != linux {
        let show = |v: &[Vec<u8>]| {
            v.iter()
                .map(|x| String::from_utf8_lossy(&x[2..]).to_string())
                .collect::<Vec<_>>()
        };
        assert_eq!(show(&ours), show(&linux), "{step}");
        panic!("{step}: length prefix differs")
    }
}

fn compare_step(
    server: &mut GameServerData,
    listener: &Listener,
    ids: &IdProbe,
    row: &Value,
    label: &str,
) {
    with_input(listener, row);
    if !row["now"].is_null() {
        let current_tick = number(&row["now"]);
        module::<GraphwarTickHandler>(server)
            .borrow_mut()
            .set_tick(current_tick);
        server
            .event_queue
            .borrow_mut()
            .add_event(QueuedEvent::TickEvent { current_tick });
    }
    if !row["local"].is_null() {
        let ev = local(&row["local"]);
        assert_eq!(payload(&ev), row["local"], "{label} input");
        server.event_queue.borrow_mut().add_event(ev);
    }
    let mut stream = vec![];
    while let Some((event, _)) = server.event_handler.process_next_event() {
        stream.push(payload(&event));
        assert!(stream.len() < 128);
    }
    let want = row["stream"].as_array().unwrap();
    let snapshot = want.iter().any(|e| e.get("NewConnection").is_some());
    let change =
        label.starts_with("palette") && !want.iter().any(|e| e.get("PlayerInfo").is_some());
    let with_tables = snapshot || change;
    let normalize = |events: &[Value]| {
        let mut tagged = events
            .iter()
            .map(|e| (variant(e), e.to_string()))
            .collect::<Vec<_>>();
        if with_tables {
            table_runs(&mut tagged, |p| p.0.clone());
        }
        tagged
    };
    assert_eq!(normalize(&stream), normalize(want), "{label} events");
    assert_eq!(ids.cursor(), row["ids"], "{label} cursor");

    let h = module::<Handler>(server);
    let h = h.borrow();
    let mut sockets = h
        .connections
        .iter()
        .map(|(&id, info)| [id, info.stream.fd])
        .collect::<Vec<_>>();
    let mut received = h
        .last_received
        .iter()
        .map(|(&id, &last)| [id, last])
        .collect::<Vec<_>>();
    let bl = module::<GraphwarBanList>(server);
    let bl = bl.borrow();
    let mut ips = bl
        .by_connection
        .iter()
        .map(|(&id, ip)| (id, ip.to_string()))
        .collect::<Vec<_>>();
    let mut bans = bl
        .banned
        .iter()
        .map(|ip| ip.to_string())
        .collect::<Vec<_>>();
    sockets.sort_unstable();
    received.sort_unstable();
    ips.sort_unstable();
    bans.sort_unstable();
    assert_eq!(json!(sockets), row["connections"], "{label} streams");
    assert_eq!(json!(received), row["last"], "{label} ticks");
    assert_eq!(json!(ips), row["ips"], "{label} lookup");
    assert_eq!(json!(bans), row["bans"], "{label} bans");
    let io = listener.0.borrow();
    assert!(io.accept.is_empty());
    assert_eq!(json!(io.closed), row["closed"], "{label} shutdown");
    let mut failures = vec![];
    for &fd in &io.fail {
        if let Some(attempts) = row["attempts"][fd.to_string()].as_array() {
            failures.extend(std::iter::repeat_n(fd, attempts.len()));
        }
    }
    assert_eq!(io.errors, failures, "{label} write errors");
    assert_eq!(
        io.output.len(),
        row["writes"].as_object().unwrap().len(),
        "{label} recipients"
    );
    for (&fd, buf) in &io.output {
        let ours = frames(buf);
        if with_tables {
            let forwarded = stream
                .iter()
                .filter(|e| {
                    let keys = e.as_object().unwrap();
                    !keys.contains_key("Tick") && !keys.contains_key("NewConnection")
                })
                .collect::<Vec<_>>();
            let actual = ours
                .iter()
                .map(|frame| serde_json::from_slice::<Value>(&frame[2..]).unwrap())
                .filter(|e| e.get("TickReply").is_none() && e.get("NewConnection").is_none())
                .collect::<Vec<_>>();
            assert_eq!(
                json!(actual),
                json!(forwarded),
                "{label} recipient {fd} order"
            );
        }
        compare_frames(
            ours,
            frames(&bytes(&row["writes"][fd.to_string()])),
            with_tables,
            label,
        );
    }
}

#[test]
fn linux_socket_reads_writes_and_table_lifetimes() {
    let mut n = 0;
    for case in rows().filter(|r| r["op"] == "run") {
        let name = case["case"].as_str().unwrap();
        let mut client = (name == "joining").then(|| {
            let _client_ids = IdProbe::install(1);
            let mut client = GraphwarGameClient::new(None, None);
            client.event_handler.process_events();
            client
        });
        let ids = IdProbe::install(1);
        let listener = Listener::default();
        let mut server = room(listener.clone(), case["single"].as_bool().unwrap());
        let rng = ChaCha12::from_seed(&std::array::from_fn(|i| i as u8));
        let scope = ServerScope::new(&server.event_queue, Rc::new(RefCell::new(rng)));
        assert_eq!(ids.cursor(), 89);
        let mut total = 0;
        for (i, row) in case["steps"].as_array().unwrap().iter().enumerate() {
            let label = format!("{name} step {}", i + 1);
            scope.during(|| compare_step(&mut server, &listener, &ids, row, &label));
            total += row["accept"].as_array().unwrap().len() as u32;
            assert_eq!(scope.accepted(), total);
            if let Some(c) = &mut client {
                let io = listener.0.borrow();
                let data = io.output.get(&8).map(Vec::as_slice).unwrap_or_default();
                assert_eq!(feed(c, data), row["host_ids"], "{label} local ids");
            }
            n += 1;
        }
    }
    assert_eq!(n, 103);
}

#[test]
fn server_palette_draw_widths() {
    let mut rng = ChaCha12::from_seed(&std::array::from_fn(|i| i as u8));
    let row = rows().find(|r| r["case"] == "palette").unwrap();
    let mut counts = (0, 0);
    for s in row["steps"].as_array().unwrap() {
        for (i, num) in s["draws"].as_array().unwrap().iter().enumerate() {
            if i == 0 {
                assert_eq!(rng.next_u64(), num.as_u64().unwrap());
                counts.0 += 1;
            } else {
                assert_eq!(rng.next_u32() as u8, *num);
                counts.1 += 1;
            }
        }
    }
    assert_eq!(counts, (15, 12));
}

#[test]
fn connection_time_is_sampled_before_peek_but_direct_replies_read_the_fresh_clock() {
    let _ids = IdProbe::install(1);
    let listener = Listener::default();
    let mut server = room(listener.clone(), false);
    let clock = module::<GraphwarTickHandler>(&server);
    let handler = module::<Handler>(&server);
    let mut request = Vec::new();
    gw2_rebuild::graphwar_stream_buffer::GraphwarStreamBuffer::new(&mut request)
        .write_frame(br#"{"TickRequest":{}}"#).unwrap();
    let addresses: [SocketAddr; 2] = ["[2001:db8::2]:1023".parse().unwrap(), "192.0.2.1:1024".parse().unwrap()];

    for line in include_str!("../fixtures/server_tick.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let case = row["case"].as_str().unwrap();
        if case == "logs" {
            continue;
        }
        let current_tick = number(&row["tick"]);
        clock.borrow_mut().set_tick(current_tick);
        let mut io = listener.0.borrow_mut();
        io.closed.clear();
        io.output.clear();
        if case == "race" {
            io.accept.extend([(23, addresses[0].ip()), (24, addresses[1].ip())]);
        }
        if matches!(case, "race" | "timeout") {
            for fd in [23, 24] {
                io.input.insert(fd, Some(request.repeat(2).into()));
            }
        } else if matches!(case, "partial" | "eof") {
            let fd = handler.borrow().connections.values().next().unwrap().stream.fd;
            io.input.insert(fd, (case == "partial").then(|| [request[0]].into()));
        }
        let order = Rc::new(RefCell::new(Vec::<(u32, u32)>::new()));
        let advances: Vec<_> = row["advances"].as_array().unwrap().iter().map(number).collect();
        let mut steps = advances.clone().into_iter();
        let seen = Rc::new(RefCell::new(0));
        io.before_header = Some(Box::new({
            let clock = Rc::downgrade(&clock);
            let order = order.clone();
            let seen = seen.clone();
            move |fd| {
                // Registry, test and current connection hold one strong handle each.
                assert_eq!(clock.strong_count(), 3);
                let clock = clock.upgrade().unwrap();
                let mut tick = clock.borrow_mut();
                let mut rows = order.borrow_mut();
                if rows.last().map(|p| p.0) != Some(fd) {
                    rows.push((fd, tick.current_tick()));
                }
                tick.current_tick += steps.next().unwrap();
                *seen.borrow_mut() += 1;
            }
        }));
        drop(io);
        server.event_queue.borrow_mut().add_event(QueuedEvent::TickEvent { current_tick });
        server.event_handler.process_events();
        assert_eq!(Rc::strong_count(&clock), 2);
        assert_eq!(*seen.borrow(), advances.len());
        let visits = order.borrow();
        let mut times: Vec<_> = visits.iter().map(|p| p.1).collect();
        times.push(clock.borrow().current_tick());
        assert_eq!(json!(times), row["clocks"], "{case}");

        let io = listener.0.borrow();
        let h = handler.borrow();
        let mut replies = Vec::new();
        let mut received = Vec::new();
        let mut closed = Vec::new();
        for (index, &(fd, _)) in visits.iter().enumerate() {
            let key = 89 + fd - 23;
            if io.closed.contains(&fd) {
                closed.push(index);
                assert!(!h.connections.contains_key(&key));
            } else {
                assert_eq!(h.connections[&key].address, addresses[(fd-23) as usize]);
            }
            received.push(h.last_received.get(&key).copied());
            let mut ticks = Vec::new();
            for f in frames(io.output.get(&fd).map(Vec::as_slice).unwrap_or_default()) {
                let event: Value = serde_json::from_slice(&f[2..]).unwrap();
                if let Some(reply) = event.get("TickReply") {
                    ticks.push(number(&reply["current_tick"]));
                }
            }
            replies.push(ticks);
        }
        assert_eq!(json!(received), row["last"], "{case}");
        assert_eq!(json!(closed), row["closed"], "{case}");
        assert_eq!(json!(replies), row["replies"], "{case}");
    }
}

#[test]
fn uplink_diagnostics_match_the_formatted_linux_bytes_after_the_timestamp() {
    use gw2_rebuild::graphwar_remote_event_handler::ClientRemoteLog::*;
    let row: Value = serde_json::from_str(
        include_str!("../fixtures/server_tick.jsonl").lines().last().unwrap()
    ).unwrap();
    assert_eq!(row["case"], "logs");
    let lines = [
        IncorrectPlayerId { event: Event::NameRequest, connection_id: 90, player_id: 91 },
        IncorrectId { event: Event::ChatMessageRequest, connection_id: 90, requested_id: 89 },
        UnhandledEvent { event: Event::TickEvent },
        UnhandledEvent { event: Event::GameStateInfo },
        IncompatibleVersion,
    ].map(|log| format!("{}\n", &log.format_line("utc")["[utc".len()..]));
    assert_eq!(json!(lines), row["lines"]);
}

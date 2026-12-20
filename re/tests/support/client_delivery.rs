//! Real Linux server manager calls, queue effects and IO for C2S requests.

use super::*;
use gw2_rebuild::_scaffold::{id_probe::IdProbe, rng::ChaCha12, server_scope::ServerScope};
use gw2_rebuild::events::Event;
use gw2_rebuild::graphwar_game_server::GameServerData;
use gw2_rebuild::graphwar_soldier_manager::GraphwarSoldierManager;
use gw2_rebuild::graphwar_stream_buffer::GraphwarStreamBuffer;
use std::io::{self, Write};
use std::panic::{catch_unwind, AssertUnwindSafe};

#[path = "server_io.rs"]
mod server_io;

fn cases() -> Vec<(Value, Value)> {
    let mut originals = BTreeMap::new();
    for line in include_str!("../../fixtures/client_remote_dispatch_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        if row["tag"]
            .as_u64()
            .is_some_and(|t| EXPLICIT_CLIENT_TAGS.contains(&(t as u16)))
        {
            assert!(originals
                .insert(row["label"].as_str().unwrap().to_owned(), row)
                .is_none());
        }
    }
    assert_eq!(originals.len(), 109);
    let rows: Vec<_> = include_str!("../../fixtures/client_delivery_truth.jsonl")
        .lines()
        .map(|line| {
            let row: Value = serde_json::from_str(line).unwrap();
            let request = match row.get("input") {
                Some(extra) => extra.clone(),
                None => originals.remove(row["label"].as_str().unwrap()).unwrap(),
            };
            (request, row)
        })
        .collect();
    assert_eq!(rows.len(), 113);
    assert!(originals.is_empty());
    rows
}

fn number(v: &Value) -> u32 {
    u32::try_from(v.as_u64().unwrap()).unwrap()
}

fn module<M: 'static>(server: &GameServerData) -> Rc<RefCell<M>> {
    server.modules.borrow().get_module().unwrap()
}

fn prepare(req: &Value) -> GameServerData {
    let ids = IdProbe::install(1);
    let mut server =
        GameServerData::new(Default::default(), Default::default(), Default::default());
    server.assemble(server_io::Listener::default(), false);
    assert_eq!(ids.cursor(), 89);
    assert_eq!(
        server.event_handler.process_observed(),
        [Event::GameStateInfo]
    );
    let setup = &req["setup"];
    if setup["is_banned"].as_bool() == Some(true) {
        let list = module::<GraphwarBanList>(&server);
        let addr: BanTarget = "2001:db8::2".parse().unwrap();
        list.borrow_mut()
            .by_connection
            .insert(number(&req["connection_id"]), addr);
        list.borrow_mut().banned.insert(addr);
    }
    let seed = |event| {
        GraphwarRemoteEventHandler::handle_server_remote_event(
            event,
            &server.event_queue,
            &Rc::downgrade(&server.modules),
        )
    };
    let mut players: Vec<[u32; 2]> = setup
        .get("players")
        .map(|p| serde_json::from_value(p.clone()).unwrap())
        .unwrap_or_default();
    if setup.get("new_player_id") == Some(&Value::Null) {
        while players.len() < 10 {
            players.push([700 + players.len() as u32, 500]);
        }
    }
    for [player_id, connection_id] in players {
        seed(GraphwarEvent::PlayerInfo(PlayerInfoEvent {
            player_id,
            connection_id,
        }));
    }
    if let Some(soldiers) = setup["owned_soldiers"].as_array() {
        for sid in soldiers {
            seed(GraphwarEvent::SoldierInfo(SoldierInfoEvent {
                soldier_id: number(sid),
                player_id: number(&req["payload"]["entity_id"]),
            }));
        }
    }
    if let Some(turn) = setup["turn"].as_array() {
        for ids in turn {
            let [player_id, soldier_id] = serde_json::from_value(ids.clone()).unwrap();
            seed(GraphwarEvent::SoldierInfo(SoldierInfoEvent {
                soldier_id,
                player_id,
            }));
            module::<GraphwarTurnManager>(&server)
                .borrow_mut()
                .set_turn(player_id, soldier_id);
        }
    }
    server.event_handler.process_events();
    assert!(server.event_queue.borrow().is_empty());
    let ids = |field: &str| {
        setup
            .get(field)
            .map(|s| serde_json::from_value(s.clone()).unwrap())
            .unwrap_or_default()
    };
    {
        let manager = module::<GraphwarGameStateManager>(&server);
        let mut gsm = manager.borrow_mut();
        gsm.state = GameState::VARIANTS[setup["game_state"].as_u64().unwrap_or(1) as usize];
        gsm.pending_fire = ids("pending_fire");
        gsm.sync_waiting = ids("sync_waiting");
    }
    module::<GraphwarTickHandler>(&server)
        .borrow_mut()
        .set_tick(setup["current_tick"].as_u64().unwrap_or(100) as u32);
    server
        .event_queue
        .borrow_mut()
        .set_buffering(setup["queue_buffering"] == 1);
    server
}

#[derive(Default)]
struct Reply {
    fail: bool,
    calls: usize,
    bytes: Vec<u8>,
}
impl Write for Reply {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        self.calls += 1;
        if self.fail {
            return Err(io::ErrorKind::WouldBlock.into());
        }
        let n = buf.len().min(17);
        self.bytes.extend_from_slice(&buf[..n]);
        Ok(n)
    }
    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

fn dispatch(
    req: &Value,
    server: &GameServerData,
    modules: &Rc<RefCell<GraphwarModuleContainer>>,
    reply: &mut Reply,
) {
    let raw = json!({(req["event"].as_str().unwrap()):req["payload"]});
    let event = GraphwarEvent::deserialize(&serde_json::to_vec(&raw).unwrap()).unwrap();
    assert_eq!(u32::from(event.wire_tag()), number(&req["tag"]));
    GraphwarRemoteEventHandler::handle_client_remote_event(
        number(&req["connection_id"]),
        event,
        &mut GraphwarStreamBuffer::new(reply),
        &server.event_queue,
        &Rc::downgrade(modules),
    );
}

fn drain(server: &GameServerData) -> Value {
    Value::Array(
        server
            .event_queue
            .borrow_mut()
            .drain_entries()
            .iter()
            .map(|e| serde_json::from_slice(&e.serialize().unwrap()).unwrap())
            .collect(),
    )
}

// Check owner-first and each process's actual HashMap order. Match entire
// payloads by ID, without sorting away duplicate or misplaced deliveries.
fn expected_queue(req: &Value, row: &Value, server: &GameServerData) -> Value {
    let order = row["order"].as_array().unwrap();
    let ready = &row["ready"];
    if order.is_empty() || ready.as_array().unwrap().is_empty() {
        return ready.clone();
    }
    let owner = number(&req["payload"]["entity_id"]);
    let ours = module::<GraphwarSoldierManager>(server)
        .borrow()
        .get_soldiers_from_owner(owner);
    assert_eq!(ours.len(), order.len());
    let events = ready.as_array().unwrap();
    assert_eq!(events.len(), 1 + order.len());
    let tag = events[0].as_object().unwrap().keys().next().unwrap();
    assert_eq!(number(&events[0][tag]["entity_id"]), owner);
    let mut by_id = BTreeMap::new();
    for (event, id) in events[1..].iter().zip(order) {
        assert_eq!(event[tag]["entity_id"], *id);
        assert!(by_id.insert(number(id), event.clone()).is_none());
    }
    let mut expected = vec![events[0].clone()];
    for id in ours {
        expected.push(by_id.remove(&id).unwrap());
    }
    assert!(by_id.is_empty());
    Value::Array(expected)
}

#[test]
fn complete_server_receives_each_explicit_client_request() {
    for (req, row) in cases() {
        let label = row["label"].as_str().unwrap();
        let server = prepare(&req);
        let expected_ready = expected_queue(&req, &row, &server);
        let id = req["setup"]["new_player_id"].as_u64().unwrap_or(89) as u32;
        let ids = IdProbe::install(id);
        let mut reply = Reply {
            fail: req["setup"]["stream_write_err"].as_u64().is_some(),
            ..Default::default()
        };
        let seed = std::array::from_fn(|i| i as u8);
        let rng = Rc::new(RefCell::new(ChaCha12::from_seed(&seed)));
        let scope = ServerScope::new(&server.event_queue, rng.clone());
        let (lookups, logs) = gw2_rebuild::_scaffold::remote::observe_requests(|| {
            scope.during(|| dispatch(&req, &server, &server.modules, &mut reply));
        });
        assert_eq!(logs.len(), number(&row["logs"]) as usize, "{label}");
        if req.get("modules_queried").is_some() {
            assert_eq!(json!(lookups), req["modules_queried"], "{label}");
            assert_eq!(
                Value::Array(logs.into_iter().map(diagnostic).collect()),
                req["logs"],
                "{label}"
            );
        }
        let expected = &row["replies"];
        assert_eq!(
            reply.calls > 0,
            !expected.as_array().unwrap().is_empty(),
            "{label}"
        );
        if reply.fail {
            assert_eq!(reply.calls, 1, "{label}");
        }
        let bytes: String = reply.bytes.iter().map(|b| format!("{b:02x}")).collect();
        assert_eq!(bytes, row["sent"], "{label}");
        assert_eq!(ids.cursor(), number(&row["cursor"]), "{label}");
        let mut control = ChaCha12::from_seed(&seed);
        for word in row["draws"].as_array().unwrap() {
            assert_eq!(control.next_u64(), word.as_u64().unwrap(), "{label}");
        }
        assert_eq!(rng.borrow_mut().next_u64(), control.next_u64(), "{label}");
        let manager = module::<GraphwarGameStateManager>(&server);
        let gsm = manager.borrow();
        assert_eq!(
            gsm.state,
            GameState::VARIANTS[number(&row["state"]) as usize],
            "{label}"
        );
        assert_eq!(json!(gsm.pending_fire), row["pending"], "{label}");
        assert_eq!(json!(gsm.sync_waiting), row["sync"], "{label}");
        assert_eq!(drain(&server), expected_ready, "{label}");
        server.event_queue.borrow_mut().send_buffer();
        assert_eq!(drain(&server), row["staged"], "{label}");
    }
}

// Restrict the top-level lookup table only. Nested operations still use
// the server's full registry, matching the original dispatch guard probe.
fn guard(req: &Value, server: &GameServerData, name: &str, held: usize) {
    let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    macro_rules! bind {
        ($($kind:ident),+ $(,)?) => {{
            $(
                if name != stringify!($kind) || held != 0 {
                    modules.borrow_mut().add_module(module::<$kind>(server));
                }
            )+
            match name {
                $(stringify!($kind) => {
                    let manager=module::<$kind>(server);
                    let _read=(held==1).then(||manager.borrow());
                    let _write=(held==2).then(||manager.borrow_mut());
                    dispatch(req,server,&modules,&mut Reply::default());
                })+
                _ => panic!("unknown manager {name}"),
            }
        }};
    }
    bind!(
        GraphwarBanList,
        GraphwarGameStateManager,
        GraphwarGraphicsManager,
        GraphwarNameManager,
        GraphwarPlayerManager,
        GraphwarRankManager,
        GraphwarSoldierManager,
        GraphwarTickHandler
    );
}

#[test]
fn incoming_request_observes_the_original_manager_borrows() {
    let mut failures = Vec::new();
    let mut trials = 0;
    for (req, row) in cases() {
        let label = row["label"].as_str().unwrap();
        for (name, expected) in row["guards"].as_object().unwrap() {
            for (held, want) in expected.as_array().unwrap().iter().enumerate() {
                let server = prepare(&req);
                let _ids = IdProbe::install(89);
                let outcome = catch_unwind(AssertUnwindSafe(|| guard(&req, &server, name, held)));
                let actual = match outcome {
                    Ok(()) => "ok",
                    Err(payload) => {
                        let msg = payload
                            .downcast_ref::<String>()
                            .map(String::as_str)
                            .or_else(|| payload.downcast_ref::<&str>().copied())
                            .unwrap_or("non-string panic");
                        if msg.contains("already mutably borrowed") {
                            "read"
                        } else if msg.contains("already borrowed") {
                            "write"
                        } else if msg.contains("Option::unwrap()") {
                            "missing"
                        } else {
                            panic!("{label} {name} {held}: {msg}");
                        }
                    }
                };
                if actual != want.as_str().unwrap() {
                    failures.push(format!("{label} {name} {held} got {actual}, want {want}"));
                }
                trials += 1;
            }
        }
    }
    assert_eq!(trials, 447);
    assert!(
        failures.is_empty(),
        "{} mismatches: {failures:?}",
        failures.len()
    );
}

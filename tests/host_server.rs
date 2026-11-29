//! Actual IPv6/IPv4 TCP clients against the production Rust host scaffold.
//! Integration regression, not evidence that unknown original server policies match.
use std::io::{Read, Write};
use std::net::{Shutdown, TcpStream};
use std::time::{Duration, Instant};
use serde_json::{json, Value};
use gw2_rebuild::_scaffold::host_server::{HostConfig, HostServer};

struct Client { stream: TcpStream, input: Vec<u8>, messages: Vec<Value>, closed: bool }
impl Client {
    fn connect(address: &str) -> Self {
        let stream = TcpStream::connect(address).unwrap();
        stream.set_nonblocking(true).unwrap(); stream.set_nodelay(true).unwrap();
        Self { stream, input: Vec::new(), messages: Vec::new(), closed: false }
    }
    fn bytes(value: Value) -> Vec<u8> {
        let body = serde_json::to_vec(&value).unwrap();
        let mut bytes = (body.len() as u16).to_be_bytes().to_vec(); bytes.extend(body); bytes
    }
    fn send(&mut self, value: Value) { self.stream.write_all(&Self::bytes(value)).unwrap(); }
    fn receive(&mut self) {
        let mut bytes = [0u8; 16384];
        loop {
            match self.stream.read(&mut bytes) {
                Ok(0) => { self.closed = true; break; }
                Ok(n) => self.input.extend_from_slice(&bytes[..n]),
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => break,
                Err(e) => panic!("client read: {e}"),
            }
        }
        while self.input.len() >= 2 {
            let len = u16::from_be_bytes([self.input[0], self.input[1]]) as usize;
            if self.input.len() < len + 2 { break; }
            self.messages.push(serde_json::from_slice(&self.input[2..len + 2]).unwrap());
            self.input.drain(..len + 2);
        }
    }
    fn last(&self, kind: &str) -> Option<&Value> { self.messages.iter().rev().find_map(|value| value.get(kind)) }
    fn state_seen(&self, state: &str) -> bool {
        self.messages.iter().any(|value| value.get("GameStateInfo").is_some_and(|body| body["game_state"] == state))
    }
    fn connection(&self) -> i64 { self.last("NewConnection").unwrap()["connection_id"].as_i64().unwrap() }
    fn player(&self) -> i64 {
        self.messages.iter().filter_map(|value| value.get("PlayerInfo"))
            .find(|body| body["connection_id"] == self.connection()).unwrap()["player_id"].as_i64().unwrap()
    }
    fn clear(&mut self) { self.messages.clear(); }
}
fn pump(host: &mut HostServer, clients: &mut [Client], delta: f64) {
    host.process(delta).unwrap();
    for client in clients { client.receive(); }
    std::thread::sleep(Duration::from_millis(1));
}
fn until(host: &mut HostServer, clients: &mut [Client], condition: impl Fn(&[Client]) -> bool) {
    let limit = Instant::now() + Duration::from_secs(10);
    while !condition(clients) {
        assert!(Instant::now() < limit, "timed out; room={} recent={:?}", host.room_info_json(),
            clients.iter().map(|client| client.messages.iter().rev().take(4).collect::<Vec<_>>()).collect::<Vec<_>>());
        pump(host, clients, 0.001);
    }
}
fn join(host: &mut HostServer, clients: &mut [Client], index: usize, name: &str) {
    clients[index].send(json!({"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}));
    until(host, clients, |clients| clients[index].last("NewConnection").is_some());
    let connection = clients[index].connection();
    let names: Vec<_> = clients[index].messages.iter().take(7).map(|value| value.as_object().unwrap().keys().next().unwrap().as_str()).collect();
    assert_eq!(names, ["NewConnection", "TurnModeInfo", "GameStateInfo", "GameNameInfo", "AxisModeInfo", "FunctionModeInfo", "TimeModeInfo"]);
    clients[index].send(json!({"NewPlayerRequest":{"connection_id":connection}}));
    until(host, clients, |clients| clients[index].messages.iter().filter_map(|value| value.get("PlayerInfo")).any(|body| body["connection_id"] == connection));
    let player = clients[index].player();
    for value in [json!({"NameRequest":{"entity_id":player,"name":name}}),
        json!({"SkinGraphicsRequest":{"entity_id":player,"graphics_str":"yellow"}}),
        json!({"FaceGraphicsRequest":{"entity_id":player,"graphics_str":"regular_eyes"}}),
        json!({"HatGraphicsRequest":{"entity_id":player,"graphics_str":"soldier_helmet"}}),
        json!({"RankRequest":{"entity_id":player,"rank":7}})] { clients[index].send(value); }
    until(host, clients, |clients| clients[index].messages.iter().any(|value| value.get("NameInfo").is_some_and(|body| body["entity_id"] == player && body["name"] == name)));
}
fn player_count(host: &HostServer) -> u64 {
    serde_json::from_str::<Value>(&host.room_info_json()).unwrap()["current_player_count"].as_u64().unwrap()
}
fn empty_terrain_seed() -> [u8; 32] {
    // Select a real generator seed whose scatter happens to contain zero circles.
    // No positions, shots or results are replaced. Two initial color picks consume two words.
    for seed_value in 0u64..4096 {
        let mut seed = [0; 32]; seed[..8].copy_from_slice(&seed_value.to_le_bytes());
        let mut rng = gw2_rebuild::_scaffold::rng::ChaCha12::from_seed(&seed);
        rng.next_u64(); rng.next_u64();
        if gw2_rebuild::graphwar_level_generator::GraphwarLevelGenerator.generate_terrain(&mut || rng.next_u64(), 0).is_empty() { return seed; }
    }
    panic!("no seed produced an empty scatter");
}

#[test]
fn dual_stack_real_setup_profiles_roles_bots_and_disconnect() {
    let mut host = HostServer::bind("::", 0).unwrap();
    assert!(host.local_addr().is_ipv6());
    let mut clients = [Client::connect(&host.address()), Client::connect(&format!("127.0.0.1:{}", host.local_addr().port()))];
    join(&mut host, &mut clients, 0, "Alice\"\\");
    join(&mut host, &mut clients, 1, "Bob");
    assert_eq!(player_count(&host), 2);
    let alice = clients[0].player(); let bob = clients[1].player();
    assert_ne!(alice, bob); assert_ne!(clients[0].connection(), clients[1].connection());
    clients[1].send(json!({"GameNameRequest":{"game_name":"not leader"}}));
    clients[1].send(json!({"NameRequest":{"entity_id":alice,"name":"wrong owner"}}));
    clients[0].send(json!({"GameNameRequest":{"game_name":"Real host"}}));
    until(&mut host, &mut clients, |clients| clients[1].last("GameNameInfo").is_some_and(|body| body["game_name"] == "Real host"));
    assert!(!clients[0].messages.iter().any(|value| value.get("NameInfo").is_some_and(|body| body["name"] == "wrong owner")));
    clients[0].send(json!({"AddSoldierRequest":{"player_id":alice}}));
    until(&mut host, &mut clients, |clients| clients[1].messages.iter().filter_map(|value| value.get("SoldierInfo")).filter(|body| body["player_id"] == alice).count() >= 3);
    clients[0].send(json!({"RemoveSoldierRequest":{"player_id":alice}}));
    until(&mut host, &mut clients, |clients| clients[1].last("EntityRemoved").is_some());
    clients[0].send(json!({"ChangeTeamRequest":{"player_id":alice}}));
    until(&mut host, &mut clients, |clients| clients[1].messages.iter().rev().filter_map(|value| value.get("TeamInfo")).find(|body| body["entity_id"] == alice).is_some_and(|body| body["team"] == "Team2"));
    let connection = clients[0].connection();
    clients[0].send(json!({"NewBotRequest":{"connection_id":connection,"level":3}}));
    until(&mut host, &mut clients, |clients| clients[1].last("BotAdded").is_some());
    let bot = clients[1].last("BotAdded").unwrap()["player_id"].as_i64().unwrap();
    assert_eq!(clients[1].last("BotAdded").unwrap()["connection_id"], connection);
    assert_eq!(player_count(&host), 3);
    clients[0].send(json!({"RemovePlayerRequest":{"player_id":bot}}));
    until(&mut host, &mut clients, |clients| clients[1].last("EntityRemoved").is_some_and(|body| body["entity_id"] == bot));
    assert_eq!(player_count(&host), 2);
    clients[0].send(json!({"ChatMessageRequest":{"entity_id":alice,"message":"wire chat"}}));
    until(&mut host, &mut clients, |clients| clients[1].last("ChatMessage").is_some_and(|body| body["message"] == "wire chat"));
    clients[1].stream.shutdown(Shutdown::Both).unwrap();
    for _ in 0..10 { host.process(0.01).unwrap(); clients[0].receive(); }
    assert_eq!(player_count(&host), 1);
    assert!(clients[0].messages.iter().any(|value| value.get("EntityRemoved").is_some_and(|body| body["entity_id"] == bob)));
    assert!(clients[0].last("ConnectionRemoved").is_none(), "a different peer leaving must not receive a terminal event on this connection");
    assert!(!clients[0].closed);
    let replies = clients[0].messages.iter().filter(|event| event.get("TickReply").is_some()).count();
    clients[0].send(json!({"TickRequest":{}}));
    until(&mut host, &mut clients[..1], |clients| clients[0].messages.iter().filter(|event| event.get("TickReply").is_some()).count() > replies);
    let address = host.local_addr(); host.stop();
    assert!(HostServer::bind("::", address.port()).is_ok(), "stop must release the listener");
}

fn play_generated_match(differential: bool, simultaneous: bool) {
    let config = HostConfig { seed: empty_terrain_seed(), initial_soldiers: 1, bot_budget_secs: 0.01 };
    let mut host = HostServer::bind_with_config("::", 0, config).unwrap();
    let mut clients = [Client::connect(&host.address()), Client::connect(&format!("127.0.0.1:{}", host.local_addr().port()))];
    join(&mut host, &mut clients, 0, "First"); join(&mut host, &mut clients, 1, "Second");
    let players = [clients[0].player(), clients[1].player()];
    if differential { clients[0].send(json!({"FunctionModeChangeRequest":{}})); }
    if simultaneous { clients[0].send(json!({"TurnModeChangeRequest":{}})); }
    clients[0].send(json!({"GameStartRequest":{}}));
    until(&mut host, &mut clients, |clients| clients.iter().all(|client| client.state_seen("WaitingForFunctions")));
    assert_eq!(serde_json::from_str::<Value>(&host.room_info_json()).unwrap()["function_mode"], if differential { "DiffEqFunction" } else { "NormalFunction" });
    assert!(!clients[0].messages.iter().any(|value| value.get("AddObstacle").is_some()), "selected real scatter must be empty");
    let positions: Vec<_> = clients[0].messages.iter().filter_map(|value| value.get("PosInfo"))
        .map(|body| (body["entity_id"].as_i64().unwrap(), body["pos_x"].as_f64().unwrap(), body["pos_y"].as_f64().unwrap())).collect();
    assert_eq!(positions.len(), 2);
    let turns: Vec<_> = clients[0].messages.iter().filter_map(|value| value.get("TurnInfo"))
        .map(|body| (body["player_id"].as_i64().unwrap(), body["soldier_id"].as_i64().unwrap())).collect();
    assert_eq!(turns.len(), if simultaneous { 2 } else { 1 });
    for (player, soldier) in turns {
        let source = positions.iter().find(|position| position.0 == soldier).unwrap();
        let target = positions.iter().find(|position| position.0 != soldier).unwrap();
        let flip = source.1 > 0.0;
        let slope = (target.2 - source.2) / ((target.1 - source.1) * if flip { -1.0 } else { 1.0 });
        let function = if differential { format!("{slope:.16}") } else { format!("({slope:.16})*x") };
        let index = players.iter().position(|id| *id == player).unwrap();
        clients[index].send(json!({"FunctionUpdateRequest":{"player_id":player,"function":function}}));
        clients[index].send(json!({"FunctionFireRequest":{"player_id":player}}));
    }
    until(&mut host, &mut clients, |clients| clients.iter().all(|client| client.state_seen("SynchronizingResults")));
    for _ in 0..10 { pump(&mut host, &mut clients, 0.005); }
    assert!(!clients[0].state_seen("ExecutingResults"), "real ACK barrier must not execute eagerly");
    clients[0].send(json!({"FunctionsCalculated":{}}));
    for _ in 0..5 { pump(&mut host, &mut clients, 0.001); }
    assert!(!clients[0].state_seen("ExecutingResults"), "one of two connections is still calculating");
    clients[1].send(json!({"FunctionsCalculated":{}}));
    until(&mut host, &mut clients, |clients| clients.iter().all(|client| client.state_seen("ExecutingResults")));
    assert!(clients[0].last("LifeQueuedDeath").is_some(), "real Match geometry must hit a soldier");
    let queued_deaths: Vec<(i64, i64)> = clients[0].messages.iter().filter_map(|event| event.get("LifeQueuedDeath"))
        .map(|body| (body["entity_id"].as_i64().unwrap(), body["tick"].as_i64().unwrap())).collect();
    for &(entity, _) in &queued_deaths {
        assert_eq!(host.life_commit_tick(entity), -1, "an announced future death has not actually committed");
    }
    assert!(!clients[0].messages.iter().any(|event| event.get("LifeInfo").is_some_and(|body| body["alive"] == false)),
        "future soldier deaths must not be committed immediately on ExecutingResults");
    for _ in 0..100 {
        pump(&mut host, &mut clients, 0.25);
        if clients[0].state_seen("EndingGame") { break; }
    }
    assert!(clients.iter().all(|client| client.state_seen("EndingGame")), "real elimination must end the match");
    for &(entity, announced) in &queued_deaths {
        assert_eq!(host.life_commit_tick(entity), announced,
            "actual LifeInfo enqueue must match its announced deadline despite the later TCP receipt");
    }
    for client in &clients {
        let death = client.messages.iter().position(|event| event.get("LifeInfo").is_some_and(|body| body["alive"] == false))
            .expect("queued soldier deaths must really commit through TCP before elimination");
        let counted = client.messages.iter().position(|event| event.get("TurnCountInfo").is_some()).unwrap();
        assert!(death < counted, "commit every skipped integer Life bucket before counting the round");
    }
    for _ in 0..10 { pump(&mut host, &mut clients, 0.25); }
    assert_eq!(serde_json::from_str::<Value>(&host.room_info_json()).unwrap()["game_state"], "Setup");
    clients[0].clear(); clients[1].clear();
    clients[0].send(json!({"GameStartRequest":{}}));
    until(&mut host, &mut clients, |clients| clients.iter().all(|client| client.state_seen("WaitingForFunctions")));
    assert_eq!(clients[0].messages.iter().filter(|value| value.get("LifeInfo").is_some_and(|body| body["alive"] == true)).count(), 2,
        "rematch reconstructs both soldiers rather than reusing the depleted Match");
    for &(entity, _) in &queued_deaths {
        assert_eq!(host.life_commit_tick(entity), -1, "a fresh match clears previous commit observations");
    }
    host.stop();
}

#[test] fn normal_sequential_reaches_real_elimination_and_rematch() { play_generated_match(false, false); }
#[test] fn normal_simultaneous_waits_for_both_shots_and_both_acks() { play_generated_match(false, true); }
#[test] fn differential_sequential_uses_real_rk4_and_rematches() { play_generated_match(true, false); }
#[test] fn differential_simultaneous_reaches_real_elimination() { play_generated_match(true, true); }

#[test]
fn windows_active_join_rejects_without_ack_membership_and_setup_rejoin_gets_fresh_identity() {
    let config = HostConfig { seed: empty_terrain_seed(), initial_soldiers: 1, bot_budget_secs: 0.01 };
    let mut host = HostServer::bind_with_config("::", 0, config).unwrap();
    let mut clients = vec![Client::connect(&host.address()), Client::connect(&host.address())];
    join(&mut host, &mut clients, 0, "First"); join(&mut host, &mut clients, 1, "Second");
    let first = clients[0].player();
    let old_player = clients[1].player(); let old_connection = clients[1].connection();
    clients[0].send(json!({"GameStartRequest":{}}));
    until(&mut host, &mut clients, |clients| clients[0].state_seen("WaitingForFunctions"));
    let positions: Vec<_> = clients[0].messages.iter().filter_map(|event| event.get("PosInfo")).collect();
    let a = positions[0]; let b = positions[1];
    let slope = (b["pos_y"].as_f64().unwrap() - a["pos_y"].as_f64().unwrap())
        / (b["pos_x"].as_f64().unwrap() - a["pos_x"].as_f64().unwrap());
    clients[0].send(json!({"FunctionUpdateRequest":{"player_id":first,"function":format!("({slope:.16})*x")}}));
    clients[0].send(json!({"FunctionFireRequest":{"player_id":first}}));
    until(&mut host, &mut clients, |clients| clients[0].state_seen("SynchronizingResults"));
    clients.push(Client::connect(&host.address()));
    clients[2].send(json!({"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}));
    until(&mut host, &mut clients, |clients| clients[2].closed);
    assert!(clients[2].last("ConnectionRemoved").unwrap()["reason"].is_null(),
        "Windows non-Setup rejection has no fabricated reason");
    assert_eq!(player_count(&host), 2);
    clients[0].send(json!({"FunctionsCalculated":{}})); clients[1].send(json!({"FunctionsCalculated":{}}));
    until(&mut host, &mut clients, |clients| clients[0].state_seen("ExecutingResults"));
    // A rejected third connection cannot join or hold the real ACK barrier.
    for _ in 0..100 {
        pump(&mut host, &mut clients, 0.25);
        if clients[0].state_seen("EndingGame") { break; }
    }
    assert!(clients[0].state_seen("EndingGame"));
    for _ in 0..10 { pump(&mut host, &mut clients, 0.25); }
    assert_eq!(serde_json::from_str::<Value>(&host.room_info_json()).unwrap()["game_state"], "Setup");
    clients[1].stream.shutdown(Shutdown::Both).unwrap();
    for _ in 0..10 { host.process(0.01).unwrap(); clients[0].receive(); }
    assert_eq!(player_count(&host), 1);
    clients[2] = Client::connect(&host.address());
    // Join only polls live clients; old client 1 was explicitly shut down.
    let mut live = vec![clients.remove(0), clients.remove(1)];
    join(&mut host, &mut live, 1, "Rejoined in Setup");
    assert_ne!(live[1].connection(), old_connection); assert_ne!(live[1].player(), old_player);
    assert_eq!(player_count(&host), 2);
    assert!(!live[1].messages.iter().any(|event| event.get("PlayerInfo").is_some_and(|body| body["player_id"] == old_player)),
        "reconnection snapshot must not include the departed player");
}

#[test]
fn bot_worker_sends_real_evolution_and_high_difficulty_stop_is_nonblocking() {
    for (level, await_result) in [(3, true), (1000, false)] {
        let mut config = HostConfig::default(); config.initial_soldiers = 1; config.bot_budget_secs = 0.05;
        let mut host = HostServer::bind_with_config("::", 0, config).unwrap();
        let mut clients = [Client::connect(&host.address())];
        join(&mut host, &mut clients, 0, "Human");
        let connection = clients[0].connection();
        clients[0].send(json!({"NewBotRequest":{"connection_id":connection,"level":level}}));
        until(&mut host, &mut clients, |clients| clients[0].last("BotAdded").is_some());
        let bot = clients[0].last("BotAdded").unwrap()["player_id"].as_i64().unwrap();
        let soldier = clients[0].messages.iter().filter_map(|event| event.get("SoldierInfo"))
            .find(|body| body["player_id"] == bot).unwrap()["soldier_id"].as_i64().unwrap();
        clients[0].send(json!({"TurnModeChangeRequest":{}})); clients[0].send(json!({"GameStartRequest":{}}));
        until(&mut host, &mut clients, |clients| clients[0].state_seen("WaitingForFunctions"));
        let replies = clients[0].messages.iter().filter(|event| event.get("TickReply").is_some()).count();
        clients[0].send(json!({"TickRequest":{}}));
        until(&mut host, &mut clients, |clients| clients[0].messages.iter().filter(|event| event.get("TickReply").is_some()).count() > replies);
        if await_result {
            until(&mut host, &mut clients, |clients| clients[0].messages.iter().any(|event| event.get("FunctionFire").is_some_and(|body| body["soldier_id"] == soldier)));
            assert!(clients[0].messages.iter().any(|event| event.get("FunctionInfo").is_some_and(|body| body["owner_id"] == soldier && body["function"].as_str().is_some_and(|text| !text.is_empty()))));
        }
        let address = host.local_addr(); let stopped = Instant::now(); host.stop();
        assert!(stopped.elapsed() < Duration::from_millis(500), "stop must not join a long evolution on the caller thread");
        assert!(HostServer::bind("::", address.port()).is_ok());
    }
}

#[test]
fn windows_major_only_gate_accepts_other_minor_and_lock_rejects_with_null_reason() {
    let mut host = HostServer::bind("::", 0).unwrap();
    let mut clients = vec![Client::connect(&host.address())];
    clients[0].send(json!({"NewConnectionRequest":{"major_version":"2.0","minor_version":"different-minor"}}));
    until(&mut host, &mut clients, |clients| clients[0].last("NewConnection").is_some());
    assert!(clients[0].last("ConnectionRemoved").is_none());
    let connection = clients[0].connection();
    clients[0].send(json!({"NewPlayerRequest":{"connection_id":connection}}));
    until(&mut host, &mut clients, |clients| clients[0].last("PlayerInfo").is_some());
    clients[0].send(json!({"LockRequest":{"lock":true}}));
    until(&mut host, &mut clients, |clients| clients[0].last("LockInfo").is_some_and(|body| body["lock"] == true));
    clients.push(Client::connect(&host.address()));
    clients[1].send(json!({"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}));
    until(&mut host, &mut clients, |clients| clients[1].closed);
    assert!(clients[1].last("ConnectionRemoved").unwrap()["reason"].is_null());
    assert!(clients[1].last("VersionInfo").is_none());
    assert_eq!(player_count(&host), 1);
    clients[0].send(json!({"TickRequest":{}}));
    until(&mut host, &mut clients, |clients| clients[0].last("TickReply").is_some());
}

#[test]
fn windows_ten_player_creation_limit_keeps_other_subscribers_and_existing_tick_traffic() {
    let config = HostConfig { seed: [67; 32], initial_soldiers: 1, bot_budget_secs: 0.01 };
    let mut host = HostServer::bind_with_config("::", 0, config).unwrap();
    let mut clients = Vec::new();
    for index in 0..10 {
        clients.push(Client::connect(&host.address()));
        join(&mut host, &mut clients, index, &format!("Player {index}"));
    }
    assert_eq!(player_count(&host), 10);
    clients.push(Client::connect(&host.address()));
    clients[10].send(json!({"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}));
    until(&mut host, &mut clients, |clients| clients[10].last("NewConnection").is_some()
        && clients[10].last("PlayerInfo").is_some() && clients[10].last("TimeModeInfo").is_some());
    assert!(clients[10].last("GameStateInfo").is_none(), "full-room GSM must not send its state reply");
    assert!(clients[10].last("GameNameInfo").is_none(), "full-room GSM must not send its name reply");
    assert!(clients[10].last("VersionInfo").is_none());
    assert!(clients[10].last("ConnectionRemoved").is_none(), "full creation limit has no invented rejection reason");
    let connection = clients[10].connection();
    clients[10].send(json!({"NewPlayerRequest":{"connection_id":connection}}));
    let before = clients[0].messages.iter().filter(|event| event.get("TickReply").is_some()).count();
    clients[0].send(json!({"TickRequest":{}}));
    until(&mut host, &mut clients, |clients| clients[0].messages.iter().filter(|event| event.get("TickReply").is_some()).count() > before);
    assert_eq!(player_count(&host), 10);
    assert!(!clients[10].messages.iter().filter_map(|event| event.get("PlayerInfo"))
        .any(|body| body["connection_id"] == connection), "eleventh request cannot allocate a player");
    assert!(!clients[10].closed);
    // The full-room peer was accepted by the remote transport but not booked by
    // GSM. It must not hold the ten admitted connections' actual result barrier.
    let player = clients[0].player();
    clients[0].send(json!({"GameStartRequest":{}}));
    until(&mut host, &mut clients, |clients| clients[0].state_seen("WaitingForFunctions"));
    clients[0].send(json!({"FunctionUpdateRequest":{"player_id":player,"function":"sqrt(-1)"}}));
    clients[0].send(json!({"FunctionFireRequest":{"player_id":player}}));
    until(&mut host, &mut clients, |clients| clients[0].state_seen("SynchronizingResults"));
    for client in &mut clients[..10] { client.send(json!({"FunctionsCalculated":{}})); }
    until(&mut host, &mut clients, |clients| clients[0].state_seen("ExecutingResults"));
    assert!(!clients[10].closed, "full observer is not disconnected just to bypass its missing ACK");
}

#[test]
fn admitted_setup_observer_without_a_player_still_participates_in_ack_barrier() {
    let config = HostConfig { seed: [68; 32], initial_soldiers: 1, bot_budget_secs: 0.01 };
    let mut host = HostServer::bind_with_config("::", 0, config).unwrap();
    let mut clients = vec![Client::connect(&host.address()), Client::connect(&host.address())];
    join(&mut host, &mut clients, 0, "First"); join(&mut host, &mut clients, 1, "Second");
    clients.push(Client::connect(&host.address()));
    clients[2].send(json!({"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}));
    until(&mut host, &mut clients, |clients| clients[2].last("GameStateInfo").is_some());
    assert_eq!(player_count(&host), 2);
    let player = clients[0].player();
    clients[0].send(json!({"GameStartRequest":{}}));
    until(&mut host, &mut clients, |clients| clients[0].state_seen("WaitingForFunctions"));
    clients[0].send(json!({"FunctionUpdateRequest":{"player_id":player,"function":"sqrt(-1)"}}));
    clients[0].send(json!({"FunctionFireRequest":{"player_id":player}}));
    until(&mut host, &mut clients, |clients| clients[0].state_seen("SynchronizingResults"));
    clients[0].send(json!({"FunctionsCalculated":{}})); clients[1].send(json!({"FunctionsCalculated":{}}));
    for _ in 0..5 { pump(&mut host, &mut clients, 0.01); }
    assert!(!clients[0].state_seen("ExecutingResults"), "ownership-only filtering would wrongly skip the admitted observer");
    clients[2].send(json!({"FunctionsCalculated":{}}));
    until(&mut host, &mut clients, |clients| clients[0].state_seen("ExecutingResults"));
}

#[test]
fn split_handshake_invalid_version_and_bad_peer_do_not_break_other_connections() {
    let mut host = HostServer::bind("::", 0).unwrap();
    let mut clients = [Client::connect(&host.address()), Client::connect(&host.address())];
    let handshake = Client::bytes(json!({"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}));
    clients[0].stream.write_all(&handshake[..1]).unwrap();
    pump(&mut host, &mut clients, 0.01);
    assert!(clients[0].messages.is_empty());
    clients[0].stream.write_all(&handshake[1..]).unwrap();
    clients[1].send(json!({"NewConnectionRequest":{"major_version":"wrong","minor_version":"60"}}));
    until(&mut host, &mut clients, |clients| clients[0].last("NewConnection").is_some() && clients[1].closed);
    assert!(clients[1].last("NewConnection").is_none());
    assert_eq!(clients[1].last("ConnectionRemoved").unwrap()["reason"], "Incompatible version.");
    assert!(clients[1].last("VersionInfo").is_none(), "game version rejection is not a broker VersionInfo");
    clients[0].send(json!({"TickRequest":{}}));
    // Do not read the already closed client's stream again.
    until(&mut host, &mut clients[..1], |clients| clients[0].last("TickReply").is_some());
}

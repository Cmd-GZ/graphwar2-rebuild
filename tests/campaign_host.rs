//! Real TCP campaign authority: original 21-row initialization and live results.
//! These regressions do not prove unknown original layout acceptance predicates.
use std::io::{Read, Write};
use std::net::TcpStream;
use std::time::{Duration, Instant};
use serde_json::{json, Value};
use gw2_rebuild::_scaffold::host_server::{HostConfig, HostServer};
use gw2_rebuild::graphwar_campaign_control::LEVEL_INFO;
use gw2_rebuild::graphwar_level_manager::{level_setup, ObstaclePreset};

struct Client { stream: TcpStream, input: Vec<u8>, messages: Vec<Value> }
impl Client {
    fn new(host: &HostServer) -> Self {
        let stream = TcpStream::connect(host.address()).unwrap();
        stream.set_nonblocking(true).unwrap(); stream.set_nodelay(true).unwrap();
        Self { stream, input: Vec::new(), messages: Vec::new() }
    }
    fn send(&mut self, event: Value) {
        let body = serde_json::to_vec(&event).unwrap();
        let mut frame = (body.len() as u16).to_be_bytes().to_vec(); frame.extend(body);
        self.stream.write_all(&frame).unwrap();
    }
    fn receive(&mut self) {
        let mut buffer = [0; 16384];
        loop {
            match self.stream.read(&mut buffer) {
                Ok(0) => break,
                Ok(n) => self.input.extend_from_slice(&buffer[..n]),
                Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => break,
                Err(error) => panic!("campaign client read: {error}"),
            }
        }
        while self.input.len() >= 2 {
            let len = u16::from_be_bytes([self.input[0], self.input[1]]) as usize;
            if self.input.len() < len + 2 { break; }
            self.messages.push(serde_json::from_slice(&self.input[2..len + 2]).unwrap());
            self.input.drain(..len + 2);
        }
    }
    fn last(&self, kind: &str) -> Option<&Value> { self.messages.iter().rev().find_map(|message| message.get(kind)) }
    fn has_state(&self, state: &str) -> bool {
        self.messages.iter().any(|message| message.get("GameStateInfo").is_some_and(|body| body["game_state"] == state))
    }
    fn player(&self) -> i64 {
        let connection = &self.last("NewConnection").unwrap()["connection_id"];
        self.messages.iter().filter_map(|message| message.get("PlayerInfo"))
            .find(|body| &body["connection_id"] == connection).unwrap()["player_id"].as_i64().unwrap()
    }
    fn positions(&self) -> Vec<(i64, f64, f64, f64)> {
        self.messages.iter().filter_map(|message| message.get("PosInfo"))
            .map(|body| (body["entity_id"].as_i64().unwrap(), body["pos_x"].as_f64().unwrap(), body["pos_y"].as_f64().unwrap(), body["radius"].as_f64().unwrap())).collect()
    }
}
fn pump(host: &mut HostServer, client: &mut Client, delta: f64) {
    host.process(delta).unwrap(); client.receive(); std::thread::sleep(Duration::from_millis(1));
}
fn until(host: &mut HostServer, client: &mut Client, condition: impl Fn(&Client) -> bool) {
    let deadline = Instant::now() + Duration::from_secs(10);
    while !condition(client) {
        assert!(Instant::now() < deadline, "campaign timeout: {}", host.room_info_json());
        pump(host, client, 0.001);
    }
}
fn make(level: usize, seed: u8) -> (HostServer, Client) {
    let config = HostConfig { seed: [seed; 32], initial_soldiers: 4, bot_budget_secs: 0.01 };
    let mut host = HostServer::bind_campaign_with_config("::1", 0, level, config).unwrap();
    let mut client = Client::new(&host);
    client.send(json!({"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}));
    until(&mut host, &mut client, |client| client.last("NewConnection").is_some());
    let connection = client.last("NewConnection").unwrap()["connection_id"].clone();
    client.send(json!({"NewPlayerRequest":{"connection_id":connection}}));
    until(&mut host, &mut client, |client| client.last("SoldierInfo").is_some());
    let player = client.player();
    client.send(json!({"NameRequest":{"entity_id":player,"name":"Campaign human"}}));
    client.send(json!({"SkinGraphicsRequest":{"entity_id":player,"graphics_str":"yellow"}}));
    client.send(json!({"FaceGraphicsRequest":{"entity_id":player,"graphics_str":"regular_eyes"}}));
    client.send(json!({"HatGraphicsRequest":{"entity_id":player,"graphics_str":"soldier_helmet"}}));
    client.send(json!({"RankRequest":{"entity_id":player,"rank":level}}));
    client.send(json!({"GameStartRequest":{}}));
    until(&mut host, &mut client, |client| client.has_state("WaitingForFunctions"));
    (host, client)
}
fn status(host: &HostServer) -> Value { serde_json::from_str(&host.campaign_status_json()).unwrap() }
fn shoot(host: &mut HostServer, client: &mut Client, expression: &str) {
    let player = client.player(); let before = client.messages.len();
    client.send(json!({"FunctionUpdateRequest":{"player_id":player,"function":expression}}));
    client.send(json!({"FunctionFireRequest":{"player_id":player}}));
    until(host, client, |client| client.messages[before..].iter().any(|message|
        message.get("GameStateInfo").is_some_and(|body| body["game_state"] == "SynchronizingResults")));
    assert!(!client.messages[before..].iter().any(|message|
        message.get("GameStateInfo").is_some_and(|body| body["game_state"] == "ExecutingResults")),
        "campaign also waits for the actual client calculation ACK");
    client.send(json!({"FunctionsCalculated":{}}));
    until(host, client, |client| client.messages[before..].iter().any(|message|
        message.get("GameStateInfo").is_some_and(|body| body["game_state"] == "ExecutingResults")));
}
fn current_tick(host: &mut HostServer, client: &mut Client) -> u32 {
    let before = client.messages.len();
    client.send(json!({"TickRequest":{}}));
    for _ in 0..1000 {
        pump(host, client, 0.0);
        if let Some(reply) = client.messages[before..].iter().find_map(|message| message.get("TickReply")) {
            return reply["current_tick"].as_u64().unwrap() as u32;
        }
    }
    panic!("actual campaign TickRequest did not reply");
}
fn wait_for_death(host: &mut HostServer, client: &mut Client, entity: i64, after: usize) {
    let death_tick = client.messages[after..].iter().find_map(|message| message.get("LifeQueuedDeath")
        .filter(|body| body["entity_id"] == entity))
        .expect("the actual target death must first be queued")["tick"].as_u64().unwrap() as u32;
    assert!(!client.messages[after..].iter().any(|message| message.get("LifeInfo")
        .is_some_and(|body| body["entity_id"] == entity && body["alive"] == false)),
        "ExecutingResults must not commit a future target death immediately");
    assert_eq!(host.life_commit_tick(entity), -1, "a queued deadline alone is not an observed LifeInfo commit");
    assert_eq!(host.life_commit_tick(-1), -1, "unknown entities have no observed commit");
    let mut previous = current_tick(host, client);
    assert!(previous < death_tick, "the queued LifeInfo must still lie in the future");
    for _ in 0..1200 {
        // Deliberately skip several integer ticks in each socket poll. The host
        // must deliver the exact Life bucket rather than testing only the final tick.
        pump(host, client, 0.25);
        let now = current_tick(host, client);
        let dead = client.messages[after..].iter().any(|message| message.get("LifeInfo")
            .is_some_and(|body| body["entity_id"] == entity && body["alive"] == false));
        if dead {
            assert!(previous < death_tick && now >= death_tick,
                "actual death was early or skipped its first crossing: {previous} -> {now}, due {death_tick}");
            assert_eq!(host.life_commit_tick(entity), i64::from(death_tick),
                "observe actual LifeInfo enqueue, not this later TCP receipt/current_tick {now}");
            return;
        }
        assert!(now < death_tick, "catch-up skipped the exact Life bucket {death_tick} through {now}");
        previous = now;
    }
    panic!("queued campaign target death never committed: {}", host.campaign_status_json());
}
fn settle(host: &mut HostServer, client: &mut Client) {
    for _ in 0..1200 {
        pump(host, client, 0.25);
        if client.has_state("EndingGame") { return; }
    }
    panic!("campaign failed to finish: {}", host.campaign_status_json());
}

#[test]
fn all_twenty_one_campaigns_publish_real_recovered_rosters_modes_presets_and_limits() {
    for level in &LEVEL_INFO {
        let (mut host, client) = make(level.index as usize, level.index + 1);
        let info: Value = serde_json::from_str(&host.room_info_json()).unwrap();
        let setup = level_setup(level.index as usize).unwrap();
        assert_eq!(info["room_name"], level.title);
        assert_eq!(info["time_mode"], "TimerInf");
        assert_eq!(info["function_mode"], if level.modes.function() == 0 { "NormalFunction" } else { "DiffEqFunction" });
        assert_eq!(info["turn_mode"], if level.modes.turn() == 0 { "SequentialTurns" } else { "SimultaneousTurns" });
        assert_eq!(info["axis_mode"], ["NoAxis", "OnlyMain", "EveryFive", "EveryUnit"][level.modes.axis() as usize]);
        assert_eq!(info["current_player_count"], if level.bot.is_some() { 2 } else { 1 });
        let human = client.player();
        let soldiers: Vec<_> = client.messages.iter().filter_map(|message| message.get("SoldierInfo")).collect();
        assert_eq!(soldiers.iter().filter(|body| body["player_id"] == human).count(), level.soldiers as usize);
        assert_eq!(soldiers.len(), level.soldiers as usize * if level.bot.is_some() { 2 } else { 1 });
        let targets: Vec<i64> = client.messages.iter().filter_map(|message| message.get("TargetInfo"))
            .map(|body| body["target_id"].as_i64().unwrap()).collect();
        assert_eq!(targets.len(), level.targets as usize);
        assert!(targets.iter().all(|id| !soldiers.iter().any(|body| body["soldier_id"] == *id)), "targets must not masquerade as soldiers");
        let positions = client.positions();
        assert_eq!(positions.len(), soldiers.len() + targets.len());
        for &target in &targets {
            assert!(positions.iter().any(|position| position.0 == target && position.3 == 0.5));
            assert!(client.messages.iter().any(|message| message.get("EntityEffectInfo").is_some_and(|body| body["entity_id"] == target && body["effect_type"] == "SparkEffect")));
        }
        let obstacles: Vec<_> = client.messages.iter().filter_map(|message| message.get("AddObstacle")).collect();
        match setup.preset {
            ObstaclePreset::None => assert!(obstacles.is_empty()),
            ObstaclePreset::CentreSingle => {
                assert_eq!(obstacles.len(), 1);
                assert_eq!(obstacles[0]["pos_x"], 0.0); assert_eq!(obstacles[0]["pos_y"], 0.0);
                assert!((3.0..8.0).contains(&obstacles[0]["radius"].as_f64().unwrap()));
            }
            ObstaclePreset::Scatter { min_count } => assert!(obstacles.len() >= min_count as usize),
        }
        match level.turn_limit {
            Some(limit) => assert_eq!(client.last("TurnLimitInfo").unwrap()["turn_limit"], limit),
            None => assert!(client.last("TurnLimitInfo").is_none(), "unlimited must not emit a fake zero limit"),
        }
        match level.bot {
            Some(bot) => {
                assert_eq!(client.last("BotAdded").unwrap()["level"], bot.difficulty);
                let bot_id = client.last("BotAdded").unwrap()["player_id"].clone();
                assert!(client.messages.iter().any(|message| message.get("SkinGraphicsInfo").is_some_and(|body| body["entity_id"] == bot_id && body["graphics_str"] == format!("bot_{}", bot.tier))));
            }
            None => assert!(client.last("BotAdded").is_none()),
        }
        assert_eq!(status(&host)["level"], level.index);
        assert_eq!(status(&host)["ended"], false); assert_eq!(status(&host)["completed"], false);
        host.stop();
    }
}

#[test]
fn real_target_hit_finishes_normal_campaign_and_keeps_authoritative_result() {
    let (mut host, mut client) = make(0, 41);
    let shooter = client.last("TurnInfo").unwrap()["soldier_id"].as_i64().unwrap();
    let target = client.last("TargetInfo").unwrap()["target_id"].as_i64().unwrap();
    let positions = client.positions();
    let a = positions.iter().find(|p| p.0 == shooter).unwrap();
    let b = positions.iter().find(|p| p.0 == target).unwrap();
    let expression = format!("({:.16})*x", (b.2 - a.2) / (b.1 - a.1));
    let before = client.messages.len();
    shoot(&mut host, &mut client, &expression);
    wait_for_death(&mut host, &mut client, target, before);
    assert!(client.messages.iter().any(|message| message.get("LifeInfo").is_some_and(|body| body["entity_id"] == target && body["alive"] == false)));
    assert!(client.messages.iter().any(|message| message.get("EffectInfo").is_some_and(|body| body["effect_type"] == "SparkEffect")));
    settle(&mut host, &mut client);
    let result = status(&host);
    assert_eq!(result["completed"], true); assert_eq!(result["winner"], 0); assert_eq!(result["turns"], 1);
    for _ in 0..20 { pump(&mut host, &mut client, 0.25); }
    assert_eq!(serde_json::from_str::<Value>(&host.room_info_json()).unwrap()["game_state"], "EndingGame");
    assert_eq!(status(&host), result, "recording/completion must retain the actual authoritative result");
    client.stream.shutdown(std::net::Shutdown::Both).unwrap();
    for _ in 0..5 { host.process(0.1).unwrap(); }
    assert_eq!(status(&host), result, "client EOF is not stop(): the completed result and real turn count remain available");
    assert_eq!(serde_json::from_str::<Value>(&host.room_info_json()).unwrap()["game_state"], "EndingGame");
}

#[test]
fn real_ode_target_hit_finishes_campaign_without_normal_function_correction() {
    let (mut host, mut client) = make(16, 42);
    let shooter = client.last("TurnInfo").unwrap()["soldier_id"].as_i64().unwrap();
    let target = client.last("TargetInfo").unwrap()["target_id"].as_i64().unwrap();
    let positions = client.positions();
    let a = positions.iter().find(|p| p.0 == shooter).unwrap();
    let b = positions.iter().find(|p| p.0 == target).unwrap();
    let expression = format!("{:.16}", (b.2 - a.2) / (b.1 - a.1));
    let before = client.messages.len();
    shoot(&mut host, &mut client, &expression);
    let function = client.last("FunctionInfo").unwrap();
    assert_eq!(function["function"], expression); assert_eq!(function["corrected_function"], expression);
    wait_for_death(&mut host, &mut client, target, before);
    settle(&mut host, &mut client);
    assert_eq!(status(&host)["completed"], true); assert_eq!(status(&host)["winner"], 0);
}

#[test]
fn campaign_turn_limit_loss_is_actual_and_does_not_mark_completion() {
    let (mut host, mut client) = make(7, 43);
    assert_eq!(client.last("TurnLimitInfo").unwrap()["turn_limit"], 1);
    shoot(&mut host, &mut client, "sqrt(-1)");
    settle(&mut host, &mut client);
    assert_eq!(status(&host)["ended"], true); assert_eq!(status(&host)["completed"], false);
    assert_eq!(status(&host)["winner"], 1); assert_eq!(status(&host)["turns"], 1);
}

/// Construct a legal candidate from actual received positions, then require the
/// production sampler and rasterized resolver to predict exactly one target hit
/// followed by a real wall impact. No server state is mutated during selection.
fn partial_target_candidate(client: &Client) -> Option<String> {
    use gw2_rebuild::graphwar_path_calculator::Mode;
    use gw2_rebuild::graphwar_shot_calculator::{corrected_text, shot_points};
    use gw2_rebuild::graphwar_shot_calculator::settle::{Target, resolve_points_owned};
    let shooter = client.last("TurnInfo")?["soldier_id"].as_i64()?;
    let targets: Vec<i64> = client.messages.iter().filter_map(|message| message.get("TargetInfo"))
        .map(|body| body["target_id"].as_i64().unwrap()).collect();
    let positions: Vec<Target> = client.positions().into_iter().map(|(id, x, y, radius)| Target { id, x, y, radius }).collect();
    let source = positions.iter().find(|position| position.id == shooter)?;
    let mut mask = gw2_rebuild::plane::empty_mask();
    for obstacle in client.messages.iter().filter_map(|message| message.get("AddObstacle")) {
        gw2_rebuild::plane::rasterize(&mut mask, obstacle["pos_x"].as_f64().unwrap(),
            obstacle["pos_y"].as_f64().unwrap(), obstacle["radius"].as_f64().unwrap(), 0);
    }
    for target in positions.iter().filter(|position| targets.contains(&position.id)) {
        let span = target.x - source.x;
        if span <= 0.1 { continue; }
        let slope = (target.y - source.y) / span;
        for frequency in [1.0, 2.0] {
            for amplitude in [0.0, 2.0, -2.0, 5.0, -5.0, 9.0, -9.0] {
                let expression = format!("({slope:.16})*x+({amplitude:.16})*sin(({:.16})*(x-({:.16})))",
                    frequency * std::f64::consts::PI / span, source.x);
                let corrected = corrected_text(&expression, source.x, source.y, false);
                let points = shot_points(&corrected, source.x, source.y, gw2_rebuild::SERVER_STEP, false, Mode::Normal, false);
                let outcome = resolve_points_owned(&mask, &positions, &points, Some(shooter));
                // is_occupied also reports the board edge as blocked. This
                // hole-persistence test needs an actual interior circle impact,
                // with enough room for the unchanged >0.1 second-shot proof.
                let interior_circle = outcome.stop.0.abs() < 24.0 && outcome.stop.1.abs() < 14.0
                    && client.messages.iter().filter_map(|message| message.get("AddObstacle")).any(|circle| {
                        let dx = outcome.stop.0 - circle["pos_x"].as_f64().unwrap();
                        let dy = outcome.stop.1 - circle["pos_y"].as_f64().unwrap();
                        dx * dx + dy * dy <= (circle["radius"].as_f64().unwrap() + 0.1).powi(2)
                    });
                if outcome.blocked && interior_circle && outcome.killed.len() == 1 && targets.contains(&outcome.killed[0]) {
                    return Some(expression);
                }
            }
        }
    }
    None
}

#[test]
fn actual_tcp_partial_target_hit_restores_whole_group_same_ids_and_keeps_carved_hole() {
    let mut selected = None;
    for seed in 1..=16 {
        let (host, client) = make(6, seed);
        if let Some(expression) = partial_target_candidate(&client) {
            selected = Some((host, client, expression, seed)); break;
        }
    }
    let (mut host, mut client, expression, seed) = selected
        .expect("bounded deterministic generated layouts must offer an actual one-target wall-impact shot");
    eprintln!("campaign partial-reset actual TCP seed=[{seed};32], expression={expression}");
    let targets: Vec<i64> = client.messages.iter().filter_map(|message| message.get("TargetInfo"))
        .map(|body| body["target_id"].as_i64().unwrap()).collect();
    assert_eq!(targets.len(), 2);
    let before = client.messages.len();
    shoot(&mut host, &mut client, &expression);
    let queued = client.messages[before..].iter().find_map(|message| message.get("LifeQueuedDeath"))
        .expect("selected partial-hit candidate must queue a real future death")["entity_id"].as_i64().unwrap();
    assert!(!client.messages[before..].iter().any(|message| message.get("DestroyObstacle").is_some()),
        "future obstacle impact must not be committed at execute_results time");
    wait_for_death(&mut host, &mut client, queued, before);
    let deaths: Vec<i64> = client.messages[before..].iter().filter_map(|message| message.get("LifeInfo"))
        .filter(|body| body["alive"] == false).map(|body| body["entity_id"].as_i64().unwrap()).collect();
    assert_eq!(deaths.len(), 1); assert!(targets.contains(&deaths[0]));
    let first_stop = client.last("FunctionPoints").unwrap()["end_x"].as_f64().unwrap();
    let impact = client.messages[before..].iter().find_map(|message| message.get("QueueDestroyObstacle"))
        .expect("selected real collision must actually carve an obstacle in the authoritative Match");
    assert!(impact["pos_x"].as_f64().unwrap().abs() < 24.0
        && impact["pos_y"].as_f64().unwrap().abs() < 14.0,
        "actual TCP hole must be an interior obstacle impact, not the board boundary");
    for _ in 0..1200 {
        pump(&mut host, &mut client, 0.1);
        if client.last("TurnCountInfo").is_some_and(|body| body["turn_count"] == 1)
            && client.last("GameStateInfo").is_some_and(|body| body["game_state"] == "WaitingForFunctions") { break; }
    }
    assert_eq!(client.last("TurnCountInfo").unwrap()["turn_count"], 1);
    assert_eq!(client.last("GameStateInfo").unwrap()["game_state"], "WaitingForFunctions");
    assert!(!client.has_state("EndingGame"));
    let destroyed = client.messages.iter().enumerate().skip(before)
        .find(|(_, message)| message.get("DestroyObstacle").is_some())
        .expect("queued internal obstacle impact must commit on its actual future tick").0;
    let counted = client.messages.iter().enumerate().skip(before)
        .find(|(_, message)| message.get("TurnCountInfo").is_some()).unwrap().0;
    assert!(destroyed < counted, "all exact-tick side effects must commit before the round is counted/reset");
    let death_index = client.messages.iter().enumerate().skip(before).find(|(_, message)|
        message.get("LifeInfo").is_some_and(|body| body["alive"] == false)).unwrap().0;
    for &target in &targets {
        assert!(client.messages[death_index + 1..].iter().any(|message| message.get("LifeInfo")
            .is_some_and(|body| body["entity_id"] == target && body["alive"] == true)),
            "both the killed target and surviving target must be rebroadcast alive with their existing IDs");
    }
    assert!(!client.messages[before..].iter().any(|message| message.get("TargetInfo").is_some()), "target reset must not allocate new IDs");
    assert!(!client.messages[before..].iter().any(|message| message.get("ClearObstacles").is_some()
        || message.get("AddObstacle").is_some()), "reset must not regenerate or refill the terrain");
    // Send the same legal formula through TCP again. With the original impact
    // hole retained, the actual server trajectory must pass its old stop point.
    shoot(&mut host, &mut client, &expression);
    let second_stop = client.last("FunctionPoints").unwrap()["end_x"].as_f64().unwrap();
    eprintln!("campaign partial-reset actual TCP interior stop {first_stop} -> {second_stop}");
    assert!(second_stop > first_stop + 0.1, "the actual second shot stopped at the old wall: {first_stop} -> {second_stop}");
}

#[test]
fn interrupted_private_campaign_rejoin_recreates_bot_or_target_roster_without_old_ids() {
    for level in [5, 6] {
        let config = HostConfig { seed: [71; 32], initial_soldiers: 1, bot_budget_secs: 0.01 };
        let mut host = HostServer::bind_campaign_with_config("::1", 0, level, config).unwrap();
        let connect = |host: &mut HostServer| {
            let mut client = Client::new(host);
            client.send(json!({"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}));
            until(host, &mut client, |client| client.last("NewConnection").is_some());
            let connection = client.last("NewConnection").unwrap()["connection_id"].clone();
            client.send(json!({"NewPlayerRequest":{"connection_id":connection}}));
            until(host, &mut client, |client| if level == 5 { client.last("BotAdded").is_some() }
                else { client.messages.iter().filter(|message| message.get("TargetInfo").is_some()).count() == 2 });
            client
        };
        let mut first = connect(&mut host);
        let old_ids: Vec<i64> = first.messages.iter().filter_map(|message| {
            message.get("PlayerInfo").map(|body| body["player_id"].as_i64().unwrap())
                .or_else(|| message.get("TargetInfo").map(|body| body["target_id"].as_i64().unwrap()))
        }).collect();
        first.stream.shutdown(std::net::Shutdown::Both).unwrap();
        for _ in 0..5 { host.process(0.01).unwrap(); }
        assert_eq!(serde_json::from_str::<Value>(&host.room_info_json()).unwrap()["current_player_count"], 0);
        let mut second = connect(&mut host);
        let new_ids: Vec<i64> = second.messages.iter().filter_map(|message| {
            message.get("PlayerInfo").map(|body| body["player_id"].as_i64().unwrap())
                .or_else(|| message.get("TargetInfo").map(|body| body["target_id"].as_i64().unwrap()))
        }).collect();
        assert!(new_ids.iter().all(|id| !old_ids.contains(id)), "old campaign roster leaked into a replacement connection");
        assert_eq!(second.messages.iter().filter(|message| message.get("BotAdded").is_some()).count(), if level == 5 { 1 } else { 0 });
        assert_eq!(second.messages.iter().filter(|message| message.get("TargetInfo").is_some()).count(), if level == 6 { 2 } else { 0 });
        second.send(json!({"GameStartRequest":{}}));
        until(&mut host, &mut second, |client| client.has_state("WaitingForFunctions"));
        assert!(!status(&host)["ended"].as_bool().unwrap());
        // Reentry policy is deliberately local scaffold behavior, not an
        // assertion about the original public server's session policy.
        host.stop();
    }
}

#[test]
fn actual_campaign_turn_count_does_not_reset_while_worker_owns_the_match() {
    let (mut host, mut client) = make(1, 72);
    shoot(&mut host, &mut client, "sqrt(-1)");
    for _ in 0..200 {
        pump(&mut host, &mut client, 0.1);
        if status(&host)["turns"] == 1 && client.last("GameStateInfo")
            .is_some_and(|body| body["game_state"] == "WaitingForFunctions") { break; }
    }
    assert_eq!(status(&host)["turns"], 1);
    let extra_work = std::iter::repeat_n("sin(x)", 150).collect::<Vec<_>>().join("+");
    let expression = format!("0+0*({extra_work})");
    let player = client.player(); let before = client.messages.len();
    client.send(json!({"FunctionUpdateRequest":{"player_id":player,"function":expression}}));
    client.send(json!({"FunctionFireRequest":{"player_id":player}}));
    let mut saw_calculation = false;
    for _ in 0..1000 {
        host.process(0.001).unwrap(); client.receive();
        let state: Value = serde_json::from_str(&host.room_info_json()).unwrap();
        if state["game_state"] == "CalculatingResults" {
            saw_calculation = true;
            assert_eq!(status(&host)["turns"], 1, "worker ownership transfer must retain the actual previous Match count");
        }
        if client.messages[before..].iter().any(|message| message.get("GameStateInfo")
            .is_some_and(|body| body["game_state"] == "SynchronizingResults")) { break; }
        std::thread::sleep(Duration::from_millis(1));
    }
    assert!(saw_calculation, "the real nontrivial sampler job must exercise the worker-owned interval");
    assert_eq!(status(&host)["turns"], 1);
}

#[test]
fn campaign_rejects_invalid_level_and_nonprivate_bind_and_preserves_fixed_options() {
    assert!(HostServer::bind_campaign("::1", 0, 21).is_err());
    assert!(HostServer::bind_campaign("::", 0, 0).is_err());
    let (mut host, mut client) = make(16, 44);
    let before = host.room_info_json();
    let player = client.player();
    for event in [json!({"FunctionModeChangeRequest":{}}), json!({"TimeModeChangeRequest":{}}),
        json!({"AddSoldierRequest":{"player_id":player}}), json!({"RemovePlayerRequest":{"player_id":player}})] { client.send(event); }
    for _ in 0..5 { pump(&mut host, &mut client, 0.001); }
    assert_eq!(host.room_info_json(), before);
}

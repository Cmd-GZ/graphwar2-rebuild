//! Wave 4 Slice 3A 实时 60 Hz 运行时端到端真值测试与仿制层退役验收。
//!
//! 覆盖：
//! 1. 战役模式（`level_0` 命中通关与打空不通关、`level_6` C-04 目标部分命中复原）；
//! 2. 房主建房 + 远端对等客户端 TCP 联机（Setup 同步、改名、加锁、加 Bot、聊天、开局与开火）；
//! 3. 实时回放（冻结语料 `1793897298` Normal 与 `1783255495` DiffEq）；
//! 4. 已退役 `_scaffold` 桥接类（`net_events_class` / `flow_clock_class`）对应核心规则回归；
//! 5. 仿制 GDScript 与闲置脚手架退役不变量。

use gw2_rebuild::graphwar_event as ge;
use std::net::{IpAddr, Ipv4Addr, SocketAddr};
use std::path::Path;
use std::time::{Duration, Instant};

use gw2_rebuild::function_history_recorder::{FunctionData, FunctionHistoryRecorder};
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_game_client::live_runtime::{
    LiveClientMode, LiveEntityRecord, LiveGameClient,
};
use gw2_rebuild::_scaffold::server_clock::ServerThreadConfig;
use gw2_rebuild::graphwar_game_server::{GraphwarGameServer, SERVER_DEFAULT_BIND_ADDR};
use gw2_rebuild::graphwar_local_player_manager::LocalPlayerProfile;
use gw2_rebuild::graphwar_mode_manager::FunctionMode;
use gw2_rebuild::graphwar_game_recorder::EventInfo;
use gw2_rebuild::graphwar_replay_reader::{load_game_at, ReplayReadError};
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::turnstate::GameState;

fn start_server(config: ServerThreadConfig) -> GraphwarGameServer {
    let mut server = GraphwarGameServer::new(None, false);
    server.start_with_config(config);
    server
}

fn ipv4_endpoint(server: &mut GraphwarGameServer) -> SocketAddr {
    (Ipv4Addr::LOCALHOST, server.get_server_port().unwrap()).into()
}

fn make_seed(v: u64) -> [u8; 32] {
    let mut seed = [0u8; 32];
    seed[..8].copy_from_slice(&v.to_le_bytes());
    seed[8..16].copy_from_slice(&v.wrapping_mul(0x9e37_79b9_7f4a_7c15).to_le_bytes());
    seed
}

fn test_profile(name: &str) -> LocalPlayerProfile {
    LocalPlayerProfile {
        name: name.to_string(),
        skin: "skins/yellow".to_string(),
        face: "faces/regular_eyes".to_string(),
        hat: "hats/soldier_helmet".to_string(),
    }
}

fn pump_until(
    clients: &mut [&mut LiveGameClient],
    timeout_ms: u64,
    mut pred: impl FnMut(&[&mut LiveGameClient]) -> bool,
) -> bool {
    let deadline = Instant::now() + Duration::from_millis(timeout_ms);
    while Instant::now() < deadline {
        for c in clients.iter_mut() {
            let _ = c.process();
        }
        if pred(clients) {
            return true;
        }
        std::thread::sleep(Duration::from_millis(2));
    }
    pred(clients)
}

fn load_replay_events(path: &Path) -> Vec<EventInfo> {
    let raw = std::fs::read(path).expect("snapshot replay readable");
    parse_replay_events(path, &raw)
}

fn parse_replay_events(path: &Path, raw: &[u8]) -> Vec<EventInfo> {
    load_game_at(&path.to_string_lossy(), raw)
        .unwrap_or_else(|err| panic!("snapshot {path:?} failed to parse: {err:?}"))
}

#[test]
fn live_campaign_level0_miss_then_hit_and_level6_partial_reset() {
    // 1) Level 0: miss does not end match, direct hit clears target and ends with Team1 winner
    let cfg = ServerThreadConfig {
        bind_addr: "127.0.0.1:0".to_string(),
        room_name: "Level 0".to_string(),
        seed: Some(make_seed(0x0102_0304)),
        virtual_clock: false,
        max_sleep_ms: 0,
        ..ServerThreadConfig::default()
    };
    let mut srv = start_server(cfg);
    let port = srv.get_server_port().expect("embedded server port");

    let addr = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), port);
    let mut client = LiveGameClient::connect_network(
        LiveClientMode::Campaign {
            level_key: "level_0".to_string(),
        },
        addr,
        test_profile("CampaignTester"),
        true,
        Some(0),
    );
    assert!(client.wait_for_players());
    assert!(srv.setup_level("level_0"));

    assert!(
        pump_until(&mut [&mut client], 3000, |cs| {
            cs[0].game_state() == GameState::WaitingForFunctions
                && cs[0].entities_snapshot().len() >= 2
                && cs[0].active_local_human_turn().is_some()
        }),
        "campaign level_0 should reach WaitingForFunctions with local human turn"
    );

    let ents = client.entities_snapshot();
    let shooter = ents
        .iter()
        .find(|e| !e.is_target && e.alive)
        .expect("human soldier present");
    let target = ents
        .iter()
        .find(|e| e.is_target && e.alive)
        .expect("target present");

    // Deliberate miss (steep slope exits +/-15 quickly without hitting target)
    assert!(client.send_function_fire("25*x"));
    assert!(
        pump_until(&mut [&mut client], 5000, |cs| {
            cs[0].turn_count() >= 1 && cs[0].game_state() == GameState::WaitingForFunctions
        }),
        "miss shot should complete execution and return to WaitingForFunctions"
    );
    assert!(
        client
            .entities_snapshot()
            .iter()
            .any(|e| e.is_target && e.alive),
        "target should remain alive after miss"
    );

    // Direct linear hit onto live target coordinates
    let dx = target.pos_x - shooter.pos_x;
    let slope = (target.pos_y - shooter.pos_y) / dx;
    let hit_expr = format!("{slope:.6}*x");
    assert!(client.send_function_fire(&hit_expr));
    assert!(
        pump_until(&mut [&mut client], 10_000, |cs| {
            cs[0].game_state() == GameState::EndingGame
        }),
        "direct hit should finish level_0 in EndingGame (state={:?} turns={})",
        client.game_state(),
        client.turn_count()
    );
    assert_eq!(client.winner_byte(), 0, "Team1 human victory => winner_byte 0");
    assert!(
        client
            .entities_snapshot()
            .iter()
            .filter(|e| e.is_target && e.alive)
            .count()
            == 0
    );

    client.disconnect();
    srv.stop();

    // 2) Level 6 (C-04 target reset): hitting only one of two targets resets both alive
    let cfg6 = ServerThreadConfig {
        bind_addr: "127.0.0.1:0".to_string(),
        room_name: "Level 6".to_string(),
        seed: Some(make_seed(0x0607_0809)),
        virtual_clock: false,
        max_sleep_ms: 0,
        ..ServerThreadConfig::default()
    };
    let mut srv6 = start_server(cfg6);
    let port6 = srv6.get_server_port().expect("embedded server port for level 6");
    let addr6 = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), port6);
    let mut client6 = LiveGameClient::connect_network(
        LiveClientMode::Campaign {
            level_key: "level_6".to_string(),
        },
        addr6,
        test_profile("CampaignTester"),
        true,
        Some(5),
    );
    assert!(client6.wait_for_players());
    assert!(srv6.setup_level("level_6"));
    assert!(
        pump_until(&mut [&mut client6], 3000, |cs| {
            cs[0].game_state() == GameState::WaitingForFunctions
                && cs[0]
                    .entities_snapshot()
                    .iter()
                    .filter(|e| e.is_target)
                    .count()
                    == 2
        }),
        "level_6 should spawn 2 targets"
    );
    let ents6 = client6.entities_snapshot();
    let s6 = ents6
        .iter()
        .find(|e| !e.is_target && e.alive)
        .expect("level_6 soldier");
    let t6 = ents6
        .iter()
        .find(|e| e.is_target && e.alive)
        .expect("level_6 first target");
    let slope6 = (t6.pos_y - s6.pos_y) / (t6.pos_x - s6.pos_x);
    assert!(client6.send_function_fire(&format!("{slope6:.6}*x")));
    assert!(
        pump_until(&mut [&mut client6], 10_000, |cs| {
            cs[0].turn_count() >= 1 && cs[0].game_state() == GameState::WaitingForFunctions
        }),
        "partial hit on level_6 should keep match running in WaitingForFunctions"
    );
    assert_eq!(
        client6
            .entities_snapshot()
            .iter()
            .filter(|e| e.is_target && e.alive)
            .count(),
        2,
        "C-04 target reset must revive partially hit target"
    );

    client6.disconnect();
    srv6.stop();
}

/// 一台真实的回环服务器，客户端同时控制两名电脑玩家和一名真人。
/// 只为真人发一条指令，两条电脑玩家请求须由 TurnInfo → Tick 产生。
#[test]
fn live_bot_turns_use_the_queue_and_independent_receivers() {
    use gw2_rebuild::graphwar_computer_player_manager::ComputerPlayers;
    use gw2_rebuild::graphwar_turn_manager::TurnMode;

    for mode in [FunctionMode::NormalFunction, FunctionMode::DiffEqFunction] {
        let cfg = ServerThreadConfig {
            bind_addr: "127.0.0.1:0".into(),
            seed: Some(make_seed(0x4785f0)),
            max_sleep_ms: 0,
            ..ServerThreadConfig::default()
        };
        let mut server = start_server(cfg);
        let mut host = LiveGameClient::connect_network(
            LiveClientMode::MultiplayerHost,
            ipv4_endpoint(&mut server),
            test_profile("BotHost"),
            true,
            Some(0),
        );
        assert!(pump_until(&mut [&mut host], 3000, |cs| {
            cs[0].game_state() == GameState::Setup && !cs[0].local_player_ids().is_empty()
        }));
        let bots = host.module::<ComputerPlayers>();
        assert!(host.send_turn_mode_change());
        if host.function_mode() != mode {
            assert!(host.send_function_mode_change());
        }
        assert!(host.send_add_bot(1));
        assert!(host.send_add_bot(1));
        assert!(pump_until(&mut [&mut host], 4000, |cs| {
            cs[0].turn_mode() == TurnMode::SimultaneousTurns && cs[0].function_mode() == mode
                && bots.borrow().len() == 2 && cs[0].player_names_map().len() >= 3
        }), "missing BotAdded or identity messages, {:?}", host.event_counts());
        assert!(host.send_start_game());
        assert!(pump_until(&mut [&mut host], 4000, |cs| {
            cs[0].game_state() == GameState::WaitingForFunctions
                && cs[0].active_local_human_turn().is_some()
                && cs[0].current_turn_soldiers().len() == 3
        }), "missing turns, {:?}", host.event_counts());
        let soldiers = host.module::<SoldierTable>();
        let owners: Vec<_> = host.current_turn_soldiers().into_iter()
            .map(|s| (soldiers.borrow().get_soldier_owner(s).unwrap(), s)).collect();
        assert!(pump_until(&mut [&mut host], 8000, |_| {
            bots.borrow().iter().all(|(_, bot)| bot.can_think() && bot.soldiers.len() == 1)
        }), "computer players did not finish in {mode:?}");
        assert_eq!(bots.borrow().len(), 2);
        for (player, soldier) in &owners {
            if let Some(bot) = bots.borrow().get(*player) {
                let slot = &bot.soldiers[soldier];
                // 开局 set_function(sid, "", None)。Linux 0x51d080 在
                // Some([]) 取胜时确实发送空串，普通模式的优胜个体须有表达式。
                if slot.winner.function.is_empty() {
                    assert_eq!(mode, FunctionMode::DiffEqFunction);
                }
                assert!(slot.population.is_empty());
            }
        }
        assert!(host.send_function_fire("0"));
        let history = host.module::<FunctionHistoryRecorder>();
        assert!(pump_until(&mut [&mut host], 5000, |cs| {
            cs[0].event_count("FunctionPoints") >= 3
                && history.borrow().entries().len() >= 3
        }), "missing grouped results in {mode:?}, {:?}", host.event_counts());
        for (player, soldier) in owners {
            assert!(history.borrow().entries().iter().any(|row| {
                row.player_id == player && row.soldier_id == soldier
            }));
        }
        host.disconnect();
        server.stop();
    }
}

/// Linux 0x4509d1 / 0x450a2c。先连接的房主不重绑，新建电脑的参数只给房主。
#[test]
fn connection_id_and_bot_worker_belong_to_the_target_peer() {
    use gw2_rebuild::graphwar_computer_player_manager::ComputerPlayers;
    let mut server = start_server(ServerThreadConfig {
        bind_addr: "127.0.0.1:0".into(),
        seed: Some(make_seed(0x45aab0)),
        max_sleep_ms: 0,
        ..ServerThreadConfig::default()
    });
    let addr = ipv4_endpoint(&mut server);
    let mut owner = LiveGameClient::connect_network(
        LiveClientMode::MultiplayerHost, addr, test_profile("Owner"), true, None,
    );
    assert!(pump_until(&mut [&mut owner], 3000, |cs| !cs[0].local_player_ids().is_empty()));
    let first_id = owner.local_connection_id().unwrap();
    let mut peer = LiveGameClient::connect_network(
        LiveClientMode::MultiplayerJoin, addr, test_profile("Peer"), true, None,
    );
    assert!(pump_until(&mut [&mut owner, &mut peer], 3000, |cs| {
        cs.iter().all(|c| c.players_snapshot().len() == 2)
    }));
    assert_eq!(owner.local_connection_id(), Some(first_id));
    assert!(owner.send_add_bot(1));
    assert!(pump_until(&mut [&mut owner, &mut peer], 3000, |cs| {
        cs.iter().all(|c| c.players_snapshot().len() == 3)
            && cs[0].players_snapshot().iter().any(|p| p.is_bot)
    }));
    let bot = owner.players_snapshot().into_iter().find(|p| p.is_bot).unwrap();
    assert_eq!(bot.connection_id, first_id);
    // 发送后续消息并等有序流越过 BotAdded，排除另一端尚未收齐的假阴性。
    assert!(owner.send_chat("after bot"));
    assert!(pump_until(&mut [&mut owner, &mut peer], 3000, |cs| {
        cs[1].pending_chat_messages().iter().any(|(_, text)| text == "after bot")
    }));
    assert!(peer.players_snapshot().iter().any(|p| p.player_id == bot.player_id));
    assert!(!peer.module::<ComputerPlayers>().borrow().is_computer_player(bot.player_id));
    assert_eq!(owner.event_counts().get("BotAdded"), Some(&1));
    assert_eq!(peer.event_counts().get("BotAdded"), None);
    assert_eq!(owner.event_counts().get("NewConnection"), Some(&1));
    assert_eq!(peer.event_counts().get("NewConnection"), Some(&1));
    peer.disconnect();
    owner.disconnect();
    server.stop();
}

fn multiplayer_terrain(seed: Option<[u8; 32]>) -> [Vec<[u64; 3]>; 2] {
    use gw2_rebuild::graphwar_event::GraphwarEvent;

    let mut server = start_server(ServerThreadConfig {
        seed,
        bind_addr: "127.0.0.1:0".to_owned(),
        ..Default::default()
    });
    let addr = ipv4_endpoint(&mut server);
    let mut host = LiveGameClient::connect_network(
        LiveClientMode::MultiplayerHost, addr, test_profile("First"), true, None,
    );
    assert!(pump_until(&mut [&mut host], 3000, |c| {
        c[0].game_state() == GameState::Setup && !c[0].local_player_ids().is_empty()
    }));
    let mut peer = LiveGameClient::connect_network(
        LiveClientMode::MultiplayerJoin, addr, test_profile("Second"), true, None,
    );
    assert!(pump_until(&mut [&mut host, &mut peer], 3000, |cs| {
        cs.iter().all(|c| c.players_snapshot().len() == 2 && !c.local_player_ids().is_empty())
    }));

    let mut terrains = [Vec::new(), Vec::new()];
    let starts = |c: &LiveGameClient| c.event_count("GameNameInfo");
    for (round, obstacles) in terrains.iter_mut().enumerate() {
        let before = [starts(&host), starts(&peer)];
        let mut received = [Vec::new(), Vec::new()];
        host.take_plane_events();
        peer.take_plane_events();
        if round == 0 {
            assert!(host.send_start_game());
        } else {
            assert!(host.send_chat("-skip"));
            assert!(peer.send_chat("-skip"));
        }
        // WaitingForFunctions can already be true before the restart reaches either peer.
        // GameNameInfo is queued after the new terrain. Drain both clients on every poll.
        assert!(pump_until(&mut [&mut host, &mut peer], 4000, |cs| {
            for (client, terrain) in cs.iter().zip(&mut received) {
                for e in client.take_plane_events() {
                    match e {
                        GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}) => terrain.clear(),
                        GraphwarEvent::AddObstacle(ge::AddObstacleEvent { pos_x, pos_y, radius }) => {
                            terrain.push([pos_x.to_bits(), pos_y.to_bits(), radius.to_bits()]);
                        }
                        _ => {}
                    }
                }
            }
            cs.iter().enumerate().all(|(i, c)| {
                starts(c) > before[i] && c.game_state() == GameState::WaitingForFunctions
                    && c.entities_snapshot().len() >= 2 && !received[i].is_empty()
            })
        }), "round {round}, host {:?}, peer {:?}", host.event_counts(), peer.event_counts());
        let [local, remote] = received;
        assert_eq!(local, remote, "host and guest disagree on round {round}");
        *obstacles = local;
    }
    peer.disconnect();
    host.disconnect();
    server.stop();
    terrains
}

#[test]
fn live_server_default_and_explicit_zero_seed_have_distinct_lifetimes() {
    let default = ServerThreadConfig::default().seed;
    assert!(default.is_none());
    let pinned = multiplayer_terrain(Some([0; 32]));
    assert_ne!(pinned[0], pinned[1], "skip must advance the room stream");
    assert_eq!(pinned, multiplayer_terrain(Some([0; 32])));
    let first = multiplayer_terrain(default);
    let second = multiplayer_terrain(default);
    assert_ne!(first[0], second[0], "independent service threads use fresh entropy");
    assert_ne!(first[1], second[1]);
}

#[test]
fn live_multiplayer_host_and_remote_peer_full_roundtrip() {
    let cfg = ServerThreadConfig {
        bind_addr: SERVER_DEFAULT_BIND_ADDR.to_string(),
        room_name: "Graphwar Game".to_string(),
        seed: Some(make_seed(0x0000_0008)),
        virtual_clock: false,
        max_sleep_ms: 0,
        ..ServerThreadConfig::default()
    };
    let mut srv = start_server(cfg);
    let host_addr = SocketAddr::from((std::net::Ipv6Addr::LOCALHOST, srv.get_server_port().unwrap()));
    let port = host_addr.port();
    let v4_addr = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), port);

    let mut host = LiveGameClient::connect_network(
        LiveClientMode::MultiplayerHost,
        host_addr,
        test_profile("HostPlayer"),
        true,
        Some(3),
    );
    assert!(
        pump_until(&mut [&mut host], 3000, |cs| {
            cs[0].game_state() == GameState::Setup && !cs[0].local_player_ids().is_empty()
        }),
        "host must join Setup room over dual-stack bind addr ({host_addr})"
    );

    let host_id = host.local_connection_id().unwrap();
    let host_players = host.local_player_ids().to_vec();
    let mut peer = LiveGameClient::connect_network(
        LiveClientMode::MultiplayerJoin,
        v4_addr,
        test_profile("RemotePeer"),
        true,
        Some(1),
    );
    assert!(
        pump_until(&mut [&mut host, &mut peer], 3000, |cs| {
            cs[0].players_snapshot().len() == 2
                && cs[1].players_snapshot().len() == 2
                && !cs[1].local_player_ids().is_empty()
        }),
        "both host ({host_addr}) and IPv4 peer ({v4_addr}) should observe 2 players in Setup"
    );

    // Host mutates room name (truncated to 12 chars per original binary), lock, and sends chat
    assert_eq!(host.local_connection_id(), Some(host_id));
    // Linux server 0x45a560 redistributes the host's PlayerInfo when another
    // peer joins. Feeding those bytes into 0x3e2830 → 0x519f40 appends it again
    // (server_connection_truth.jsonl, joining). The table remains keyed by ID.
    assert_eq!(host_players.len(), 1);
    assert_eq!(&*host.local_player_ids(), &host_players.repeat(2));
    assert_ne!(peer.local_connection_id(), Some(host_id));
    assert!(host.send_game_name("Slice3A Live Room"));
    assert!(host.send_lock(true));
    assert!(host.send_chat("hello peer"));
    assert!(
        pump_until(&mut [&mut host, &mut peer], 3000, |cs| {
            cs[1].room_name() == "Slice3A Live"
                && cs[1].is_locked()
                && !cs[1].pending_chat_messages().is_empty()
        }),
        "remote peer must receive room name (12-char truncated), lock, and chat updates"
    );

    // Host starts match -> both enter WaitingForFunctions with obstacles & soldiers
    assert!(host.send_start_game());
    assert!(
        pump_until(&mut [&mut host, &mut peer], 4000, |cs| {
            cs[0].game_state() == GameState::WaitingForFunctions
                && cs[1].game_state() == GameState::WaitingForFunctions
                && cs[0].entities_snapshot().len() >= 2
                && cs[1].entities_snapshot().len() >= 2
        }),
        "both host and peer should enter WaitingForFunctions with live entities"
    );

    // Active human client sees is_local_human=true while opponent sees is_local_human=false
    let (_, host_is_local, _) = host.function_input_turn_info();
    let (_, peer_is_local, _) = peer.function_input_turn_info();
    assert_ne!(
        host_is_local, peer_is_local,
        "in SequentialTurns exactly one side owns the active human turn"
    );
    assert!(
        host.end_of_turn_tick().is_some(),
        "Timer1m match must report Some(end_of_turn_tick) via GraphwarTurnManager::get_end_of_turn_tick"
    );

    // Whichever client holds the active human turn fires -> both receive FunctionPoints
    let fired = if host.active_local_human_turn().is_some() {
        host.send_function_fire("0")
    } else {
        peer.send_function_fire("0")
    };
    assert!(fired, "active client should fire successfully");
    assert!(
        pump_until(&mut [&mut host, &mut peer], 4000, |cs| {
            cs[0].event_count("FunctionPoints") >= 1
                && cs[1].event_count("FunctionPoints") >= 1
        }),
        "both clients must receive FunctionPoints from live embedded server"
    );

    for client in [&host, &peer] {
        let history = client.module::<FunctionHistoryRecorder>();
        let history = history.borrow();
        assert_eq!(history.entries().len(), 1, "one correction, not one row per edit");
        let entry = &history.entries()[0];
        assert_eq!(entry.text, client.last_corrected_function());
        assert_eq!(Some(entry.soldier_id), client.last_fired_soldier());
        assert_eq!(client.last_fired_expression(), "0");
        assert_eq!(client.module::<SoldierTable>()
            .borrow().get_soldier_owner(entry.soldier_id), Some(entry.player_id));
    }

    peer.disconnect();
    host.disconnect();
    srv.stop();
}

#[test]
fn replay_life_events_respect_pending_deaths_and_id_reuse() {
    use gw2_rebuild::graphwar_event::{
        EntityRemovedEvent, GraphwarEvent, LifeInfoEvent, LifeQueuedDeathEvent, TeamInfoEvent,
    };
    use gw2_rebuild::graphwar_life_manager::GraphwarLifeManager;
    use gw2_rebuild::graphwar_team_manager::GraphwarTeamManager;

    let mut client = LiveGameClient::from_replay(Vec::new(), None, test_profile("Viewer"));
    let life = client.module::<GraphwarLifeManager>();
    let teams = client.module::<GraphwarTeamManager>();
    let due = client.current_tick().wrapping_add(2);
    for id in [17, 33] {
        client.dispatch_inbound_event(GraphwarEvent::TeamInfo(TeamInfoEvent {
            entity_id: id, team: gw2_rebuild::graphwar_team_manager::GraphwarTeam::Team2,
        }));
        client.dispatch_inbound_event(GraphwarEvent::LifeInfo(LifeInfoEvent {
            entity_id: id, alive: true,
        }));
        for _ in 0..2 {
            client.dispatch_inbound_event(GraphwarEvent::LifeQueuedDeath(LifeQueuedDeathEvent {
                entity_id: id, tick: due,
            }));
        }
        // An early update is suppressed even for the rendering clock.
        client.dispatch_inbound_event(GraphwarEvent::LifeInfo(LifeInfoEvent {
            entity_id: id, alive: false,
        }));
    }
    client.drain_client_events();
    assert!(client.dead_since_tick().is_empty());
    assert_eq!(life.borrow().pending_count(), 4);
    client.dispatch_inbound_event(GraphwarEvent::EntityRemoved(EntityRemovedEvent { entity_id: 17 }));
    client.drain_client_events();
    assert!(teams.borrow().get_team(17).is_none());
    assert_eq!(life.borrow().pending_deaths[&due], [33, 33]);
    client.dispatch_inbound_event(GraphwarEvent::LifeInfo(LifeInfoEvent { entity_id: 17, alive: true }));
    client.drain_client_events();
    assert_eq!(client.replay_advance_ticks(1), 1);
    assert!(client.dead_since_tick().is_empty());
    assert_eq!(client.replay_advance_ticks(2), 2);
    assert_eq!(life.borrow().get_alive(17), Some(true));
    assert_eq!(life.borrow().get_death_tick(33), Some(due));
    let dead_ticks = client.dead_since_tick();
    assert_eq!(dead_ticks.get(&33), Some(&due));
    assert_eq!(dead_ticks.len(), 1);
}

#[test]
fn replay_tick_consumes_the_queued_radius_once() {
    use gw2_rebuild::graphwar_event::{
        AddObstacleEvent, DestroyObstacleEvent, GraphwarEvent, QueueDestroyObstacleEvent,
    };
    use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;

    let mut client = LiveGameClient::from_replay(Vec::new(), None, test_profile("Viewer"));
    let manager = client.module::<GraphwarObstacleManager>();
    let tick = client.current_tick().wrapping_add(2);
    client.dispatch_inbound_event(GraphwarEvent::AddObstacle(AddObstacleEvent {
        pos_x: 0.0, pos_y: 0.0, radius: 2.0,
    }));
    client.dispatch_inbound_event(GraphwarEvent::QueueDestroyObstacle(QueueDestroyObstacleEvent {
        pos_x: 0.0, pos_y: 0.0, radius: 0.875, tick,
    }));
    client.dispatch_inbound_event(GraphwarEvent::DestroyObstacle(DestroyObstacleEvent {
        pos_x: -0.0, pos_y: 0.0, radius: 0.875,
    }));
    client.drain_client_events();
    assert_eq!(client.take_plane_events(), [
        GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}),
        GraphwarEvent::AddObstacle(ge::AddObstacleEvent { pos_x: 0.0, pos_y: 0.0, radius: 2.0 }),
    ]);
    assert_eq!(client.replay_advance_ticks(1), 1);
    assert!(manager.borrow().is_obstacle(&[0.75, 0.0].into()));
    assert!(client.take_plane_events().is_empty());
    assert_eq!(client.replay_advance_ticks(2), 2);
    assert!(!manager.borrow().is_obstacle(&[0.75, 0.0].into()));
    assert!(manager.borrow().is_obstacle(&[1.0, 0.0].into()));
    assert!(manager.borrow().pending_destroy.is_empty());
    assert_eq!(client.take_plane_events(), [
        GraphwarEvent::DestroyObstacle(ge::DestroyObstacleEvent { pos_x: 0.0, pos_y: 0.0, radius: 0.875 }),
    ]);
}

#[test]
#[cfg_attr(not(gw2_snapshot), ignore = "requires the private frozen replay snapshot")]
fn live_replay_history_keeps_correction_across_seek_and_rewind() {
    let repo = gw2_re::repo_root();
    let path = repo.join(".reference/replays/gw2-replays-snapshot/replays/1782641987");
    let path = path.as_path();
    let mut client = LiveGameClient::from_replay(load_replay_events(path), None, test_profile("Viewer"));
    for _ in 0..2 {
        let old = std::rc::Rc::downgrade(&client.module::<FunctionHistoryRecorder>());
        let rewinding = client.current_tick() > 38876;
        client.replay_seek_tick(38876);
        if rewinding {
            assert!(old.upgrade().is_none(), "a stale callback must not retain the old recorder");
        }
        let history = client.module::<FunctionHistoryRecorder>();
        let before = history.borrow().entries().to_vec();
        client.replay_seek_tick(38878);
        client.drain_client_events();
        let history = history.borrow();
        assert_eq!(&history.entries()[..before.len()], before);
        assert_eq!(
            &history.entries()[before.len()..],
            [FunctionData::new("sin(x) - 6.101", 367950, 367951)]
        );
        assert_eq!(client.last_fired_expression(), "sin(x)");
        assert_eq!(client.module::<GraphwarFunctionManager>().borrow()
            .get_function_text(367951).as_deref(), Some("sin(x)"));
    }
}

#[test]
#[cfg_attr(not(gw2_snapshot), ignore = "requires the private frozen replay snapshot")]
fn live_replay_history_frozen_corpus() {
    use std::collections::HashMap;
    use gw2_rebuild::_scaffold::replay_inflate::gunzip;

    let dir_buf = gw2_re::repo_root().join(".reference/replays/gw2-replays-snapshot/replays");
    let dir = dir_buf.as_path();
    let manifest = std::fs::read_to_string(dir.join("SHA256SUMS")).unwrap();
    let mut replays = 0;
    let mut infos = 0;
    let mut corrected = 0;
    let mut changed = 0;
    let mut affected_replays = 0;
    let mut empty_raw = 0;
    let mut empty_corrected = 0;
    let mut empty_replays = Vec::new();
    for line in manifest.lines() {
        let name = line.split_whitespace().nth(1).unwrap();
        let path = dir.join(name);
        // Reference side reads the wire fields, independently of the replay player and its state.
        let raw = gunzip(&std::fs::read(&path).unwrap()).unwrap();
        let mut owners = HashMap::new();
        let mut expected = Vec::new();
        let before = changed;
        for line in std::str::from_utf8(&raw).unwrap().lines() {
            let row: serde_json::Value = serde_json::from_str(line).unwrap();
            let e = &row["event"];
            if let Some(s) = e.get("SoldierInfo") {
                owners.insert(s["soldier_id"].as_u64().unwrap(), s["player_id"].as_u64().unwrap());
            } else if let Some(r) = e.get("EntityRemoved") {
                owners.remove(&r["entity_id"].as_u64().unwrap());
            } else if let Some(f) = e.get("FunctionInfo") {
                infos += 1;
                if let Some(text) = f["corrected_function"].as_str() {
                    let sid = f["owner_id"].as_u64().unwrap();
                    let pid = owners[&sid];
                    expected.push(FunctionData::new(text, pid as u32, sid as u32));
                    corrected += 1;
                    changed += usize::from(f["function"] != text);
                    empty_raw += usize::from(f["function"] == "");
                    empty_corrected += usize::from(text.is_empty());
                }
            }
        }
        // Two frozen files are valid gzip streams with zero decompressed bytes.
        let events = if raw.is_empty() {
            empty_replays.push(name);
            assert!(matches!(load_game_at(name, &raw), Err(ReplayReadError::Empty)));
            Vec::new()
        } else {
            parse_replay_events(&path, &raw)
        };
        let mut client = LiveGameClient::from_replay(events, None, test_profile("Viewer"));
        client.replay_seek_tick(client.replay_end_tick());
        let history = client.module::<FunctionHistoryRecorder>();
        assert_eq!(history.borrow().entries(), expected, "replay {name}");
        replays += 1;
        affected_replays += usize::from(before != changed);
    }
    // Read-only snapshot identified by fixtures/guardrails.json.
    empty_replays.sort_unstable();
    assert_eq!(empty_replays, ["1782674520", "1782761998"]);
    assert_eq!(replays, 401);
    assert_eq!(infos, 29_091);
    assert_eq!(corrected, 1_291);
    assert_eq!(changed, 741);
    assert_eq!(affected_replays, 144);
    assert_eq!(empty_raw, 6);
    assert_eq!(empty_corrected, 2);
    eprintln!(
        "{replays} replays, {infos} FunctionInfo, {corrected} history entries, \
         {changed} changed in {affected_replays} replays, {empty_raw} empty inputs, \
         {empty_corrected} empty corrections"
    );
}

#[test]
#[cfg_attr(not(gw2_snapshot), ignore = "requires the private frozen replay snapshot")]
fn live_replay_player_normal_and_diffeq_snapshot_replays() {
    let dir_buf = gw2_re::repo_root().join(".reference/replays/gw2-replays-snapshot/replays");
    let dir = dir_buf.as_path();
    let normal_path = dir.join("1793897298");
    let diffeq_path = dir.join("1783255495");

    // Normal replay 1793897298
    let events = load_replay_events(&normal_path);
    assert_eq!(events.len(), 104);
    let mut client = LiveGameClient::from_replay(events, None, test_profile("ReplayViewer"));
    assert!(client.is_replay());
    assert!(client.is_paused(), "replay starts paused at first checkpoint");
    assert_eq!(client.last_fired_expression(), "x+2sin(20x)");

    client.replay_seek_tick(2168);
    assert!(
        client
            .entities_snapshot()
            .iter()
            .any(|e| e.entity_id == 232 && e.alive),
        "target 232 alive at tick 2168"
    );
    client.replay_seek_tick(2169);
    assert!(
        client
            .entities_snapshot()
            .iter()
            .any(|e| e.entity_id == 232 && !e.alive),
        "target 232 dead at tick 2169"
    );

    client.replay_seek_tick(700);
    assert!(
        !client.all_scheduled_functions().is_empty(),
        "recomputed shot points present at tick 700"
    );
    let t_before = client.current_tick();
    assert_eq!(client.replay_advance_ticks(15), 15);
    assert_eq!(client.current_tick(), t_before + 15);

    // DiffEq replay 1783255495
    let dq_events = load_replay_events(&diffeq_path);
    assert_eq!(dq_events.len(), 131);
    let mut dq = LiveGameClient::from_replay(dq_events, None, test_profile("ReplayViewer"));
    assert_eq!(dq.function_mode(), FunctionMode::DiffEqFunction);
    dq.replay_seek_tick(1290);
    assert!(dq
        .entities_snapshot()
        .iter()
        .any(|e| e.entity_id == 3683 && e.alive));
    dq.replay_seek_tick(1291);
    assert!(dq
        .entities_snapshot()
        .iter()
        .any(|e| e.entity_id == 3683 && !e.alive));
}

#[test]
fn slice3a_retired_gdscript_and_unused_scaffolds_absent() {
    let repo = gw2_re::repo_root();
    for path in [
        "client/src/screens/play_screen.gd",
        "client/src/screens/play_screen.gd.uid",
        "client/src/screens/screen.gd",
        "client/src/screens/screen.gd.uid",
        "client/src/play/replay_file.gd",
        "client/src/net/session.gd",
        "client/src/net/link.gd",
        "client/src/net/net.gd",
        "client/src/net/frame.gd",
        "client/src/net/wire_samples.gd",
        "src/_scaffold/net_events_class.rs",
        "src/_scaffold/color_manager_class.rs",
        "src/_scaffold/flow_clock_class.rs",
        "src/_scaffold/replay_meta_class.rs",
    ] {
        assert!(!repo.join(path).exists(), "retired file must not exist: {path}");
    }

    for dir in [
        "client/src/screens",
        "client/src/play",
        "client/src/game",
        "client/src/net",
    ] {
        let dir_path = repo.join(dir);
        if dir_path.exists() {
            let gd_count = std::fs::read_dir(&dir_path)
                .unwrap()
                .filter_map(Result::ok)
                .filter(|e| e.path().extension().and_then(|s| s.to_str()) == Some("gd"))
                .count();
            assert_eq!(gd_count, 0, "retired directory {dir} must contain zero .gd files");
        }
    }

    // Wave 4 Slice 3B retired app.gd completely.
    assert!(
        !Path::new("client/src/app/app.gd").exists(),
        "retired Wave 4 Slice 3B shell script must not exist: client/src/app/app.gd"
    );
}

fn departing_soldiers(client: &LiveGameClient, sid: u32) -> Vec<LiveEntityRecord> {
    let entities = client.entities_snapshot();
    let owner = entities
        .iter()
        .find(|e| e.entity_id == sid && e.alive)
        .and_then(|e| e.owner_player_id)
        .expect("active soldier with an owner");
    let soldiers: Vec<_> = entities
        .into_iter()
        .filter(|e| e.owner_player_id == Some(owner) && e.alive)
        .collect();
    assert_eq!(
        soldiers.len(),
        gw2_rebuild::graphwar_remote_event_handler::INITIAL_PLAYER_SOLDIERS
    );
    soldiers
}

fn check_departure(client: &LiveGameClient, departed: &[LiveEntityRecord]) {
    use gw2_rebuild::graphwar_effect_manager::EffectType;
    let active = client.entities_snapshot();
    let mut counts = Vec::new();
    let pending_effects = client.pending_effect_spawns();
    for soldier in departed {
        assert!(!active.iter().any(|e| e.entity_id == soldier.entity_id));
        let at_position = pending_effects
            .iter()
            .filter(|effect| {
                effect.effect_type == EffectType::Death
                    && (effect.pos_x - soldier.pos_x).abs() < 1e-6
                    && (effect.pos_y - soldier.pos_y).abs() < 1e-6
            })
            .count();
        counts.push(at_position);
    }
    // Server and client each run tag 14. Each may see the whole owner group or
    // an already cleared group depending on whether #7 runs before #5.
    assert!(
        counts.iter().all(|&n| n == counts[0] && n <= 2),
        "{counts:?}"
    );
    assert_eq!(
        counts.iter().sum::<usize>(),
        pending_effects
            .iter()
            .filter(|effect| effect.effect_type == EffectType::Death)
            .count()
    );
}

#[test]
fn live_server_entity_removed_auto_fires_sequential() {
    let cfg = ServerThreadConfig {
        bind_addr: "127.0.0.1:0".to_string(),
        room_name: "EntityRemSeq".to_string(),
        seed: Some(make_seed(0x0047_6a20)),
        virtual_clock: false,
        max_sleep_ms: 0,
        ..ServerThreadConfig::default()
    };
    let mut srv = start_server(cfg);
    let addr = ipv4_endpoint(&mut srv);

    let mut host = LiveGameClient::connect_network(
        LiveClientMode::MultiplayerHost,
        addr,
        test_profile("HostSeq"),
        true,
        Some(0),
    );
    assert!(pump_until(&mut [&mut host], 3000, |cs| {
        cs[0].game_state() == GameState::Setup && !cs[0].local_player_ids().is_empty()
    }));

    let mut peer = LiveGameClient::connect_network(
        LiveClientMode::MultiplayerJoin,
        addr,
        test_profile("PeerSeq"),
        true,
        Some(0),
    );
    assert!(pump_until(&mut [&mut host, &mut peer], 3000, |cs| {
        cs[0].players_snapshot().len() == 2 && cs[1].players_snapshot().len() == 2
    }));

    assert!(host.send_start_game());
    assert!(pump_until(&mut [&mut host, &mut peer], 4000, |cs| {
        cs[0].game_state() == GameState::WaitingForFunctions
            && cs[1].game_state() == GameState::WaitingForFunctions
            && cs[0].entities_snapshot().len() >= 2
            && cs[1].entities_snapshot().len() >= 2
    }));

    // 找出当前轮到开火的一方（SequentialTurns 下严格只有一方），记录其士兵精确坐标后直接断线。
    let host_active = host.active_local_human_turn();
    let peer_active = peer.active_local_human_turn();
    assert!(host_active.is_some() ^ peer_active.is_some());

    let (departing_sid, surviving_is_host) = if let Some((_, sid)) = host_active {
        (sid, false)
    } else {
        (peer_active.unwrap().1, true)
    };

    let (survivor, departing) = if surviving_is_host {
        (&mut host, &mut peer)
    } else {
        (&mut peer, &mut host)
    };

    let departed = departing_soldiers(survivor, departing_sid);
    survivor.clear_pending_effect_spawns();
    departing.disconnect();

    // 0x4759f0 会在默认 60 s 截止前结算。死亡特效依赖同一 tag 14
    // 内第 7 槽与第 5 槽的迭代顺序，见 manager_sync_truth.jsonl 的四条移除记录。
    assert!(
        pump_until(&mut [survivor], 4000, |cs| {
            cs[0].game_state() == GameState::EndingGame
                && cs[0].turn_count() >= 1
                && !cs[0]
                    .entities_snapshot()
                    .iter()
                    .any(|e| e.entity_id == departing_sid)
        }),
        "surviving peer must observe immediate auto_fire -> EndingGame (state={:?}, turns={}, effects={:?})",
        survivor.game_state(),
        survivor.turn_count(),
        survivor.pending_effect_spawns(),
    );

    check_departure(survivor, &departed);
    survivor.disconnect();
    srv.stop();
}

#[test]
fn live_server_entity_removed_simultaneous_auto_fires_remaining_shot() {
    use gw2_rebuild::graphwar_turn_manager::TurnMode;

    let cfg = ServerThreadConfig {
        bind_addr: "127.0.0.1:0".to_string(),
        room_name: "EntityRemSim".to_string(),
        seed: Some(make_seed(0x0047_6a21)),
        virtual_clock: false,
        max_sleep_ms: 0,
        ..ServerThreadConfig::default()
    };
    let mut srv = start_server(cfg);
    let addr = ipv4_endpoint(&mut srv);

    let mut host = LiveGameClient::connect_network(
        LiveClientMode::MultiplayerHost,
        addr,
        test_profile("HostSim"),
        true,
        Some(0),
    );
    assert!(pump_until(&mut [&mut host], 3000, |cs| {
        cs[0].game_state() == GameState::Setup && !cs[0].local_player_ids().is_empty()
    }));

    // 切到 SimultaneousTurns（双方同一回合都在 pending_fire 中）。
    assert!(host.send_turn_mode_change());
    assert!(pump_until(&mut [&mut host], 3000, |cs| {
        cs[0].turn_mode() == TurnMode::SimultaneousTurns
    }));

    let mut peer = LiveGameClient::connect_network(
        LiveClientMode::MultiplayerJoin,
        addr,
        test_profile("PeerSim"),
        true,
        Some(0),
    );
    assert!(pump_until(&mut [&mut host, &mut peer], 3000, |cs| {
        cs[0].players_snapshot().len() == 2 && cs[1].players_snapshot().len() == 2
    }));

    assert!(host.send_start_game());
    assert!(pump_until(&mut [&mut host, &mut peer], 4000, |cs| {
        cs[0].game_state() == GameState::WaitingForFunctions
            && cs[1].game_state() == GameState::WaitingForFunctions
            && cs[0].entities_snapshot().len() >= 2
            && cs[1].entities_snapshot().len() >= 2
    }));

    let (_, peer_sid) = peer
        .active_local_human_turn()
        .expect("peer should have active soldier in SimultaneousTurns");
    let departed = departing_soldiers(&host, peer_sid);

    // 房主先交函数，此时仍需等待 peer（处于 WaitingForFunctions）。
    assert!(host.send_function_fire("20*x"));
    assert!(pump_until(&mut [&mut host, &mut peer], 1500, |cs| {
        cs[0].game_state() == GameState::WaitingForFunctions
    }));

    host.clear_pending_effect_spawns();
    peer.disconnect();

    // peer 断线后，GSM 移除处理器摘空 pending_fire 触发 auto_fire，
    // 房主已提交的 "20*x" 立即计算并执行（产出轨迹点），随后结算至 EndingGame。
    let mut saw_shot_points = false;
    assert!(
        pump_until(&mut [&mut host], 5000, |cs| {
            if !cs[0].all_scheduled_functions().is_empty() {
                saw_shot_points = true;
            }
            saw_shot_points
                && !cs[0]
                    .entities_snapshot()
                    .iter()
                    .any(|e| e.entity_id == peer_sid)
                && cs[0].game_state() == GameState::EndingGame
                && cs[0].turn_count() >= 1
        }),
        "simultaneous disconnect must auto-fire host's queued shot and end match (saw_shot={saw_shot_points}, state={:?}, turns={})",
        host.game_state(),
        host.turn_count(),
    );

    check_departure(&host, &departed);
    host.disconnect();
    srv.stop();
}

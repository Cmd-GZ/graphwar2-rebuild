//! Wave 4 Slice 3A 实时 60 Hz 运行时端到端真值测试与仿制层退役验收。
//!
//! 覆盖：
//! 1. 战役模式（`level_0` 命中通关与打空不通关、`level_6` C-04 目标部分命中复原）；
//! 2. 房主建房 + 远端对等客户端 TCP 联机（Setup 同步、改名、加锁、加 Bot、聊天、开局与开火）；
//! 3. 实时回放（冻结语料 `1793897298` Normal 与 `1783255495` DiffEq）；
//! 4. 已退役 `_scaffold` 桥接类（`net_events_class` / `flow_clock_class`）对应核心规则回归；
//! 5. 仿制 GDScript 与闲置脚手架退役不变量。

use std::net::{IpAddr, Ipv4Addr, SocketAddr};
use std::path::Path;
use std::time::{Duration, Instant};

use gw2_rebuild::graphwar_game_client::live_runtime::{LiveClientMode, LiveGameClient};
use gw2_rebuild::graphwar_game_server::{
    GraphwarGameServer, ServerThreadConfig, SERVER_DEFAULT_BIND_ADDR,
};
use gw2_rebuild::graphwar_local_player_manager::LocalPlayerProfile;
use gw2_rebuild::graphwar_mode_manager::FunctionMode;
use gw2_rebuild::graphwar_replay_player::ReplayEvent;
use gw2_rebuild::graphwar_replay_reader::load_game_at;
use gw2_rebuild::turnstate::GameState;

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

fn load_replay_events(path: &Path) -> Vec<ReplayEvent> {
    let raw = std::fs::read(path).expect("snapshot replay readable");
    let loaded = load_game_at(&path.to_string_lossy(), &raw).expect("snapshot replay parses");
    loaded
        .into_iter()
        .map(|info| {
            let trimmed = info.event.body.trim();
            let body = if trimmed.starts_with('{') && trimmed.ends_with('}') && trimmed.len() >= 2 {
                trimmed[1..trimmed.len() - 1].to_owned()
            } else {
                trimmed.to_owned()
            };
            ReplayEvent {
                tick: i64::from(info.tick),
                kind: info.event.name,
                body,
            }
        })
        .collect()
}

#[test]
fn live_campaign_level0_miss_then_hit_and_level6_partial_reset() {
    // 1) Level 0: miss does not end match, direct hit clears target and ends with Team1 winner
    let cfg = ServerThreadConfig {
        bind_addr: "127.0.0.1:0".to_string(),
        fallback_ipv4: true,
        room_name: "Level 0".to_string(),
        seed: make_seed(0x0102_0304),
        virtual_clock: false,
        max_sleep_ms: 1,
        ..ServerThreadConfig::default()
    };
    let mut srv = GraphwarGameServer::spawn_embedded(None, cfg);
    let port = srv.get_server_port().expect("embedded server port");
    assert!(srv.setup_level("level_0"));

    let addr = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), port);
    let mut client = LiveGameClient::connect_network(
        LiveClientMode::Campaign {
            level_key: "level_0".to_string(),
        },
        addr,
        test_profile("CampaignTester"),
        false,
        Some(0),
    );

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
    let _ = srv.stop();

    // 2) Level 6 (C-04 target reset): hitting only one of two targets resets both alive
    let cfg6 = ServerThreadConfig {
        bind_addr: "127.0.0.1:0".to_string(),
        fallback_ipv4: true,
        room_name: "Level 6".to_string(),
        seed: make_seed(0x0607_0809),
        virtual_clock: false,
        max_sleep_ms: 1,
        ..ServerThreadConfig::default()
    };
    let mut srv6 = GraphwarGameServer::spawn_embedded(None, cfg6);
    let port6 = srv6.get_server_port().expect("embedded server port for level 6");
    assert!(srv6.setup_level("level_6"));
    let addr6 = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), port6);
    let mut client6 = LiveGameClient::connect_network(
        LiveClientMode::Campaign {
            level_key: "level_6".to_string(),
        },
        addr6,
        test_profile("CampaignTester"),
        false,
        Some(5),
    );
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
    let _ = srv6.stop();
}

#[test]
fn live_multiplayer_host_and_remote_peer_full_roundtrip() {
    let cfg = ServerThreadConfig {
        bind_addr: SERVER_DEFAULT_BIND_ADDR.to_string(),
        fallback_ipv4: true,
        room_name: "Graphwar Game".to_string(),
        seed: make_seed(0x0000_0008),
        virtual_clock: false,
        max_sleep_ms: 1,
        ..ServerThreadConfig::default()
    };
    let mut srv = GraphwarGameServer::spawn_embedded(None, cfg);
    let host_addr = srv.local_connect_addr().expect("host dual-stack connect addr");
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
    assert!(host.send_game_name("Slice3A Live Room"));
    assert!(host.send_lock(true));
    assert!(host.send_chat("hello peer"));
    assert!(
        pump_until(&mut [&mut host, &mut peer], 3000, |cs| {
            cs[1].room_name() == "Slice3A Live"
                && cs[1].is_locked()
                && !cs[1].pending_chat_messages.is_empty()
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
            cs[0].event_counts.get("FunctionPoints").copied().unwrap_or(0) >= 1
                && cs[1].event_counts.get("FunctionPoints").copied().unwrap_or(0) >= 1
        }),
        "both clients must receive FunctionPoints from live embedded server"
    );

    peer.disconnect();
    host.disconnect();
    let _ = srv.stop();
}

#[test]
fn live_replay_player_normal_and_diffeq_snapshot_replays() {
    let dir = Path::new(".reference/replays/gw2-replays-snapshot/replays");
    let normal_path = dir.join("1793897298");
    let diffeq_path = dir.join("1783255495");
    if !normal_path.exists() || !diffeq_path.exists() {
        return;
    }

    // Normal replay 1793897298
    let events = load_replay_events(&normal_path);
    assert_eq!(events.len(), 104);
    let mut client = LiveGameClient::from_replay(events, None, test_profile("ReplayViewer"));
    assert!(client.is_replay());
    assert!(client.is_paused(), "replay starts paused at first checkpoint");
    assert_eq!(client.last_fired_expression, "x+2sin(20x)");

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
        assert!(!Path::new(path).exists(), "retired file must not exist: {path}");
    }

    for dir in [
        "client/src/screens",
        "client/src/play",
        "client/src/game",
        "client/src/net",
    ] {
        if Path::new(dir).exists() {
            let gd_count = std::fs::read_dir(dir)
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

#[test]
fn live_server_entity_removed_emits_death_effect_and_auto_fires_sequential() {
    use gw2_rebuild::graphwar_effect_manager::EffectType;

    let cfg = ServerThreadConfig {
        bind_addr: "127.0.0.1:0".to_string(),
        fallback_ipv4: true,
        room_name: "EntityRemSeq".to_string(),
        seed: make_seed(0x0047_6a20),
        virtual_clock: false,
        max_sleep_ms: 1,
        ..ServerThreadConfig::default()
    };
    let mut srv = GraphwarGameServer::spawn_embedded(None, cfg);
    let addr = srv.local_connect_addr().expect("embedded server addr");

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

    let departed_ent = survivor
        .entities_snapshot()
        .into_iter()
        .find(|e| e.entity_id == departing_sid && e.alive)
        .expect("departing active soldier must be alive and positioned");

    survivor.pending_effect_spawns.clear();
    departing.disconnect();

    // 默认 Timer1m 为 60 s；在 4 s 内收到 tag 44 DeathEffect 且自动触发开火→EndingGame，
    // 证明由 GSM::handle_entity_removed_event 的 auto_fire 驱动而非回合超时。
    assert!(
        pump_until(&mut [survivor], 4000, |cs| {
            let has_death = cs[0].pending_effect_spawns.iter().any(|ef| {
                ef.effect_type == EffectType::Death
                    && (ef.pos_x - departed_ent.pos_x).abs() < 1e-6
                    && (ef.pos_y - departed_ent.pos_y).abs() < 1e-6
            });
            has_death
                && cs[0].game_state() == GameState::EndingGame
                && cs[0].turn_count() >= 1
                && !cs[0]
                    .entities_snapshot()
                    .iter()
                    .any(|e| e.entity_id == departing_sid)
        }),
        "surviving peer must observe DeathEffect at departing soldier pos and immediate auto_fire -> EndingGame (state={:?}, turns={}, effects={:?})",
        survivor.game_state(),
        survivor.turn_count(),
        survivor.pending_effect_spawns,
    );

    survivor.disconnect();
    let _ = srv.stop();
}

#[test]
fn live_server_entity_removed_simultaneous_auto_fires_remaining_shot() {
    use gw2_rebuild::graphwar_effect_manager::EffectType;
    use gw2_rebuild::graphwar_turn_manager::TurnMode;

    let cfg = ServerThreadConfig {
        bind_addr: "127.0.0.1:0".to_string(),
        fallback_ipv4: true,
        room_name: "EntityRemSim".to_string(),
        seed: make_seed(0x0047_6a21),
        virtual_clock: false,
        max_sleep_ms: 1,
        ..ServerThreadConfig::default()
    };
    let mut srv = GraphwarGameServer::spawn_embedded(None, cfg);
    let addr = srv.local_connect_addr().expect("embedded server addr");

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
    let peer_ent = host
        .entities_snapshot()
        .into_iter()
        .find(|e| e.entity_id == peer_sid && e.alive)
        .expect("host sees peer soldier alive and positioned");

    // 房主先交函数，此时仍需等待 peer（处于 WaitingForFunctions）。
    assert!(host.send_function_fire("20*x"));
    assert!(pump_until(&mut [&mut host, &mut peer], 1500, |cs| {
        cs[0].game_state() == GameState::WaitingForFunctions
    }));

    host.pending_effect_spawns.clear();
    peer.disconnect();

    // peer 断线后，GSM 移除处理器发 DeathEffect 且摘空 pending_fire 触发 auto_fire，
    // 房主已提交的 "20*x" 立即计算并执行（产出轨迹点），随后结算至 EndingGame。
    let mut saw_shot_points = false;
    let mut saw_death_effect = false;
    assert!(
        pump_until(&mut [&mut host], 5000, |cs| {
            if !cs[0].all_scheduled_functions().is_empty() {
                saw_shot_points = true;
            }
            if cs[0].pending_effect_spawns.iter().any(|ef| {
                ef.effect_type == EffectType::Death
                    && (ef.pos_x - peer_ent.pos_x).abs() < 1e-6
                    && (ef.pos_y - peer_ent.pos_y).abs() < 1e-6
            }) {
                saw_death_effect = true;
            }
            saw_death_effect
                && saw_shot_points
                && cs[0].game_state() == GameState::EndingGame
                && cs[0].turn_count() >= 1
        }),
        "simultaneous disconnect must emit DeathEffect, auto-fire host's queued shot, and end match (saw_death={saw_death_effect}, saw_shot={saw_shot_points}, state={:?}, turns={})",
        host.game_state(),
        host.turn_count(),
    );

    host.disconnect();
    let _ = srv.stop();
}

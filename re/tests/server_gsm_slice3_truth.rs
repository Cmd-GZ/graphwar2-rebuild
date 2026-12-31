//! Wave 4 Slice 3 & P2 Server/GSM/Backend 核心 + C-04 三平台裁决外部真值验收测试。
//!
//! 所有断言均来自三平台真二进制反汇编结论与独立真值夹具（如
//! `fixtures/windows_campaign_target_reset.json`），不以实现自洽充当证据。

use gw2_rebuild::graphwar_game_state_manager::GraphwarGameResult;
use std::cell::RefCell;
use std::net::{SocketAddr, TcpStream};
use std::rc::Rc;
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};

use gw2_rebuild::_scaffold::events::Event;
use gw2_rebuild::_scaffold::offline_match::GraphwarGameStateManager;
use gw2_rebuild::_scaffold::function_probe::{button_requests, ButtonRequest};
use gw2_rebuild::_scaffold::re_meta::graphwar_backend::LOCAL_SERVER_IP;
use gw2_rebuild::graphwar_backend::{GraphwarBackend, DEFAULT_ROOM_NAME};
use gw2_rebuild::_scaffold::re_meta::graphwar_client_connection_handler::GAME_STATE_ON_CONNECT_FAILED;
use gw2_rebuild::graphwar_client_connection_handler::{
    ConnectionState, GraphwarClientConnectionHandler, EVENT_CONNECTED_TO_SERVER_NAME, EVENT_TICK,
    FORWARDED_REQUEST_EVENTS, SUBSCRIBED_EVENT_COUNT,
};
use gw2_rebuild::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_game_info::GameInfo;
use gw2_rebuild::_scaffold::server_clock::{run_configured, ServerThreadConfig};
use gw2_rebuild::graphwar_game_server::{
    GraphwarGameServer, ServerThreadChannels, ROOM_INFO_UPDATE_EVENTS, SERVER_JOIN_FAILED_MSG,
    SERVER_MANAGER_COUNT, SERVER_MANAGER_NAMES, SERVER_PERIODIC_TICK_MODULO,
    SERVER_RESET_MODES_CMD, SERVER_STOP_CMD, SERVER_STOP_LOG_MSG,
};
use gw2_rebuild::graphwar_game_state_manager::{
    ENDING_TO_SETUP_DELAY_TICKS,
};
use gw2_rebuild::_scaffold::level_catalog::{
    runtime_config, runtime_config_by_name, setup_level_by_name, LEVELS, SETUPS,
};
use gw2_rebuild::_scaffold::re_meta::graphwar_level_manager::{
    C04_TARGET_RESET_FLAGS, C04_TARGET_RESET_LEVELS,
};
use gw2_rebuild::graphwar_level_manager::LEVEL_COUNT;
use gw2_rebuild::graphwar_life_manager::LifeState;
use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer;
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, TeamTable};
use gw2_rebuild::graphwar_turn_manager::{TurnManager, TurnMode};
use gw2_rebuild::_scaffold::id_probe::IdProbe;
use gw2_rebuild::_scaffold::turnstate::GameState;

fn new_gsm(name: &str, state: &str) -> GraphwarGameStateManager {
    let mut gsm = GraphwarGameStateManager::default();
    gsm.game_name = name.into();
    gsm.state = GameState::from_str(state).unwrap();
    gsm
}

// ===========================================================================
// 1. C-04 裁决 & 21 关 setup_level 真值验收
// ===========================================================================

#[test]
fn c04_target_reset_flags_match_windows_fixture_and_three_platform_truth() {
    let raw = std::fs::read_to_string("fixtures/windows_campaign_target_reset.json")
        .expect("fixtures/windows_campaign_target_reset.json must exist");
    let json: serde_json::Value =
        serde_json::from_str(&raw).expect("valid windows_campaign_target_reset.json");
    let all_flags = json["reset_flag"]["all_level_flags"]
        .as_array()
        .expect("reset_flag.all_level_flags array");

    assert_eq!(all_flags.len(), LEVEL_COUNT);
    let mut enabled_indices = Vec::new();
    for (i, flag_val) in all_flags.iter().enumerate() {
        let expected = flag_val
            .as_u64()
            .unwrap_or_else(|| panic!("expected 0/1 integer at index {i}"))
            != 0;
        assert_eq!(SETUPS[i].target_reset, expected, "SETUPS[{i}] mismatch");
        assert_eq!(
            C04_TARGET_RESET_FLAGS[i], expected,
            "C04_TARGET_RESET_FLAGS[{i}] mismatch"
        );
        let cfg = runtime_config(i).expect("runtime_config");
        assert_eq!(cfg.target_reset, expected, "runtime_config({i}) mismatch");
        if expected {
            enabled_indices.push(i);
        }
    }
    assert_eq!(enabled_indices, C04_TARGET_RESET_LEVELS);
    assert_eq!(enabled_indices, vec![6, 8, 10, 13, 17]);

    let setters = json["reset_flag"]["enabled_setters"]
        .as_array()
        .expect("reset_flag.enabled_setters array");
    let setter_indices: Vec<usize> = setters
        .iter()
        .map(|item| item["level_index"].as_u64().unwrap() as usize)
        .collect();
    assert_eq!(setter_indices, C04_TARGET_RESET_LEVELS);
}

#[test]
fn all_21_level_keys_and_campaign_settings() {
    assert!(setup_level_by_name("level_21").is_none());
    assert!(setup_level_by_name("level_0\n").is_none());
    assert!(setup_level_by_name("").is_none());

    let bot_levels = [5usize, 9, 11, 14, 15, 18, 19, 20];
    let expected_bot_soldiers = [(5, 2), (9, 3), (11, 3), (14, 4), (15, 5), (18, 3), (19, 4), (20, 5)];

    for i in 0..LEVEL_COUNT {
        let key = format!("level_{i}");
        let (idx, setup) = setup_level_by_name(&key).expect("valid level key");
        assert_eq!(idx, i);
        let cfg = runtime_config_by_name(&key).expect("runtime_config");
        assert_eq!(cfg.title, LEVELS[i].title);
        assert_eq!(cfg.modes, LEVELS[i].modes);

        if bot_levels.contains(&i) {
            assert!(cfg.bot_difficulty.is_some());
            assert_eq!(cfg.targets, 0);
            assert_eq!(cfg.bot_soldiers, cfg.human_soldiers);
            let want_soldiers = expected_bot_soldiers
                .iter()
                .find(|&&(lvl, _)| lvl == i)
                .unwrap()
                .1;
            assert_eq!(cfg.bot_soldiers, want_soldiers, "level {i} bot soldier parity");
        } else {
            assert!(cfg.bot_difficulty.is_none());
            assert_eq!(cfg.bot_soldiers, 0);
            assert!(cfg.targets > 0);
        }

        // Level 11 & 14 = SimultaneousTurns; Level 15 = SequentialTurns (verified in Linux & ARM64)
        match i {
            11 | 14 => assert_eq!(cfg.modes.turns, TurnMode::SimultaneousTurns),
            15 => assert_eq!(cfg.modes.turns, TurnMode::SequentialTurns),
            _ => assert_eq!(cfg.modes.turns, TurnMode::SequentialTurns),
        }

        // 在真实 20 槽上执行所有开场函数和事件断言，见 campaign_open_truth.rs。
        assert_eq!(cfg.target_reset, C04_TARGET_RESET_FLAGS[i]);
        assert_eq!(cfg.turn_limit, setup.turn_limit);
    }
}

// ===========================================================================
// 2. GSM 缺口：Tag 56 / Tag 44 / handle_tick ①②③ / queue_end_turn_trigger
// ===========================================================================

#[test]
fn gsm_handle_graphics_info_emits_tag56_ash_only_for_bot_prefix_and_owned_soldiers() {
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let state = client.get_module::<GraphwarGameStateManager>();
    let soldiers = client.get_module::<SoldierTable>();
    for (id, owner) in [(101, 10), (102, 10), (201, 20)] {
        soldiers.borrow_mut().add_soldier(id, owner);
    }
    let effects = client.get_module::<GraphwarEntityEffectManager>();
    client.event_queue.borrow_mut().drain_entries();
    let mut gsm = state.borrow_mut();
    let skin = |name: &str| GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
        entity_id: 10, graphics_str: name.to_owned(),
    });
    for name in ["", "bot", "human_0", "target", "BOT_0"] {
        // Neither module is borrowed until the prefix matches.
        let _soldiers = soldiers.borrow_mut();
        let _effects = effects.borrow_mut();
        gsm.handle_graphics_info(&skin(name));
        assert!(client.event_queue.borrow().is_empty());
    }
    gsm.handle_graphics_info(&skin("bot_0"));
    let ids = soldiers.borrow().get_soldiers_from_owner(10);
    let expected: Vec<_> = ids.into_iter().map(|entity_id| GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent {
        entity_id, effect_type: EffectType::Ash,
    })).collect();
    assert_eq!(expected.len(), 2);
    assert_eq!(client.event_queue.borrow_mut().drain_entries(), expected);
    assert_eq!(Event::EntityEffectInfo.wire_tag(), 56);
    assert_eq!(effects.borrow().get_entity_effect(101), Some(EffectType::Ash));
    assert_eq!(effects.borrow().get_entity_effect(102), Some(EffectType::Ash));
    assert_eq!(effects.borrow().get_entity_effect(201), None);
}

#[test]
fn gsm_handle_entity_removed_event_emits_tag44_for_alive_positioned_soldiers_and_cleans_vecs() {
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
    use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;

    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let state = client.get_module::<GraphwarGameStateManager>();
    let mut gsm = state.borrow_mut();
    gsm.state = GameState::WaitingForFunctions;
    gsm.is_server = true;
    gsm.removed_entities = vec![10, 99, 10];
    gsm.pending_fire = vec![10, 10];
    let soldiers = client.get_module::<SoldierTable>();
    for (id, owner) in [(101, 10), (102, 10), (103, 10), (104, 10), (201, 20)] {
        soldiers.borrow_mut().add_soldier(id, owner);
    }
    let life = client.get_module::<LifeState>();
    for (id, alive) in [(101, true), (102, false), (104, true), (201, true)] {
        life.borrow_mut().set_alive(id, alive, None);
    }
    let positions = client.get_module::<GraphwarPlanePosManager>();
    positions.borrow().set_position(101, [-5.5, 2.25, 0.5].into());
    positions.borrow().set_position(102, [1.0, 1.0, 0.5].into());
    positions.borrow().set_position(103, [2.0, 2.0, 0.5].into());
    positions.borrow().set_position(201, [9.0, -3.0, 0.5].into());
    client.get_module::<GraphwarTickHandler>().borrow_mut().set_tick(777);
    let effects = client.get_module::<GraphwarEffectManager>();
    client.event_queue.borrow_mut().drain_entries();
    let ids = IdProbe::install(500);
    gsm.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 10 }));
    assert_eq!(gsm.removed_entities, [99]);
    assert!(gsm.pending_fire.is_empty());
    let posted = client.event_queue.borrow_mut().drain_entries();
    assert_eq!(posted.first(), Some(&GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
        effect_id: 500, pos_x: -5.5, pos_y: 2.25, start_tick: 777, effect_type: EffectType::Death,
    })));
    // The actual auto-fire branch runs after releasing the per-soldier borrows.
    assert!(posted.iter().skip(1).any(|e| e.event() == Event::GameStateInfo), "{posted:?}");
    assert_ne!(gsm.state, GameState::WaitingForFunctions);
    assert_eq!(Event::EffectInfo.wire_tag(), 44);
    assert_eq!(effects.borrow().len(), 1);
    assert_eq!(effects.borrow().get_effect(500).unwrap().start_tick, 777);
    #[cfg(not(feature = "player-build"))]
    assert_eq!(effects.borrow().last_effect_info(500).unwrap().start_tick, 777);
    assert_eq!(ids.cursor(), 501);

}

#[test]
fn gsm_tick_runs_end_turn_in_the_live_container_before_deadlines() {
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
    use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;

    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let modules = client.modules.borrow();
    let state = modules.get_module::<GraphwarGameStateManager>().unwrap();
    let turns = modules.get_module::<TurnManager>().unwrap();
    let clock = modules.get_module::<GraphwarTickHandler>().unwrap();
    let life = modules.get_module::<LifeState>().unwrap();
    let teams = modules.get_module::<TeamTable>().unwrap();
    let targets = modules.get_module::<GraphwarTargetManager>().unwrap();
    let mut gsm = state.borrow_mut();
    gsm.is_server = true;
    gsm.state = GameState::ExecutingResults;
    gsm.set_turn_limit(Some(6));
    gsm.reset_targets_on_partial_hit = true;
    clock.borrow_mut().set_tick(500);
    turns.borrow_mut().set_turn(1, 101);
    teams.borrow_mut().add_to_team(101, GraphwarTeam::Team1);
    life.borrow_mut().set_alive(101, true, None);
    for id in [301, 302] {
        targets.borrow_mut().add_target(id);
        teams.borrow_mut().add_to_team(id, GraphwarTeam::Team2);
        life.borrow_mut().set_alive(id, id == 302, None);
    }
    let drain = || client.event_queue.borrow_mut().drain_tags();
    drain();
    gsm.queue_end_turn_trigger(500);
    gsm.handle_tick(&GraphwarEvent::Tick(ge::TickEvent { current_tick: 499 }));
    assert!(drain().is_empty());
    assert_eq!(gsm.pending_tick_triggers[&500].len(), 1);
    gsm.handle_tick(&GraphwarEvent::Tick(ge::TickEvent { current_tick: 500 }));
    assert!(gsm.pending_tick_triggers.is_empty());
    assert_eq!(gsm.turn_count, 1);
    assert_eq!(gsm.state, GameState::WaitingForFunctions);
    assert_eq!(life.borrow().get_alive(301), Some(true));
    assert_eq!(life.borrow().get_alive(302), Some(true));
    assert_eq!(gsm.pending_fire, vec![101]);
    assert_eq!(
        drain(),
        [
            Event::TurnCountInfo,
            Event::LifeInfo,
            Event::LifeInfo,
            Event::TurnInfo,
            Event::EndOfTurnInfo,
            Event::GameStateInfo
        ]
    );

    turns.borrow_mut().set_end_of_turn_tick(Some(1000).into());
    drain();
    gsm.handle_tick(&GraphwarEvent::Tick(ge::TickEvent { current_tick: 999 }));
    gsm.is_server = false;
    gsm.handle_tick(&GraphwarEvent::Tick(ge::TickEvent { current_tick: 1000 }));
    assert!(drain().is_empty());
    gsm.is_server = true;
    gsm.handle_tick(&GraphwarEvent::Tick(ge::TickEvent { current_tick: 1000 }));
    assert!(drain().contains(&Event::FunctionFire));

    for id in [301, 302] {
        life.borrow_mut().set_alive(id, false, None);
    }
    clock.borrow_mut().set_tick(1200);
    drain();
    gsm.queue_end_turn_trigger(1201);
    gsm.handle_tick(&GraphwarEvent::Tick(ge::TickEvent { current_tick: 1201 }));
    assert_eq!(gsm.turn_count, 2);
    assert_eq!(gsm.winner, Some(GraphwarGameResult::Team1));
    assert_eq!(
        gsm.return_to_setup_tick,
        Some(1200 + ENDING_TO_SETUP_DELAY_TICKS)
    );
    assert_eq!(life.borrow().get_alive(301), Some(false));
    assert_eq!(drain(), [Event::TurnCountInfo, Event::GameStateInfo]);

    gsm.handle_tick(&GraphwarEvent::Tick(ge::TickEvent { current_tick: 1500 }));
    assert_eq!(gsm.state, GameState::EndingGame);
    gsm.is_server = false;
    gsm.handle_tick(&GraphwarEvent::Tick(ge::TickEvent { current_tick: 1501 }));
    assert_eq!(gsm.return_to_setup_tick, Some(1500));
    assert!(drain().is_empty());
    gsm.is_server = true;
    gsm.handle_tick(&GraphwarEvent::Tick(ge::TickEvent { current_tick: 1501 }));
    assert_eq!(drain(), [Event::GameStateInfo]);
    assert_eq!(gsm.state, GameState::Setup);
    assert_eq!(gsm.return_to_setup_tick, None);
}

// ===========================================================================
// 3. game_server_thread 20-manager 装配、60 Hz 循环与实机 TCP 环回握手
// ===========================================================================

#[test]
fn game_server_thread_assembles_20_managers_runs_60hz_and_handles_all_control_commands() {
    assert_eq!(SERVER_MANAGER_COUNT, 20);
    assert_eq!(SERVER_MANAGER_NAMES.len(), 20);
    assert_eq!(SERVER_PERIODIC_TICK_MODULO, 300);
    assert_eq!(SERVER_STOP_LOG_MSG.len(), 65);
    assert_eq!(SERVER_JOIN_FAILED_MSG.len(), 29);

    let (cmd_tx, cmd_rx) = mpsc::channel();
    let (out_tx, out_rx) = mpsc::channel();
    let (port_tx, port_rx) = mpsc::channel();
    let room_info = Arc::new(Mutex::new(GameInfo::default()));
    let room_state = Arc::new(Mutex::new(false));

    // 预注入 4 类原版控制命令（不含 stop，让 605 tick 完整跑完两次 300-tick 周期检查）
    cmd_tx
        .send("name_MyRoom".into())
        .expect("send name");
    cmd_tx
        .send("level_6".into())
        .expect("send level");

    let cfg = ServerThreadConfig {
        bind_addr: "127.0.0.1:0".into(),
        room_name: "Graphwar Game".into(),
        seed: Some([7u8; 32]),
        virtual_clock: true,
        max_ticks: Some(605),
        max_sleep_ms: 0,
    };
    let channels = ServerThreadChannels {
        inbound: cmd_rx,
        outbound: out_tx,
        port_tx,
        room_info: Arc::clone(&room_info),
        room_state: Arc::clone(&room_state),
        requested_port: None,
        check_single_connection: false,
    };

    let summary = run_configured(cfg, channels);
    let reported_port = port_rx.recv().expect("port message").expect("bind ok");
    assert_eq!(summary.bound_port, Some(reported_port));
    assert!(reported_port > 0);
    assert_eq!(summary.assembled_managers, SERVER_MANAGER_COUNT);
    assert_eq!(summary.room_info_subscriptions, ROOM_INFO_UPDATE_EVENTS.len());
    assert_eq!(summary.ticks_executed, 605);
    assert_eq!(summary.periodic_checks, 2, "ticks 300 and 600");
    assert_eq!(summary.commands_handled, vec!["name_MyRoom", "level_6"]);
    // 0x452379..0x45242a。原始控制通道在连接表为空时跳过 level_6。
    // 有实际连接的战役加载由 wave4_slice3a_truth 走真实 TCP 验收。
    assert_eq!(summary.last_level, None);
    assert_eq!(summary.stop_log, SERVER_STOP_LOG_MSG);
    assert_eq!(summary.removed_players_on_shutdown, 0);
    assert_eq!(summary.final_room_info.room_name, "MyRoom");
    assert_eq!(summary.final_room_info.time_mode, TimeMode::Timer1m);
    assert!(*room_state.lock().unwrap());
    assert!(out_rx.try_iter().next().is_none());
}

#[test]
fn game_server_thread_reset_modes_and_stop_command_restore_defaults() {
    let (cmd_tx, cmd_rx) = mpsc::channel();
    let (out_tx, _out_rx) = mpsc::channel();
    let (port_tx, port_rx) = mpsc::channel();
    let room_info = Arc::new(Mutex::new(GameInfo::default()));
    let room_state = Arc::new(Mutex::new(false));

    cmd_tx.send("name_HostAlpha".into()).unwrap();
    cmd_tx.send("level_17".into()).unwrap();
    cmd_tx
        .send(SERVER_RESET_MODES_CMD.into())
        .unwrap();
    cmd_tx
        .send(SERVER_STOP_CMD.into())
        .unwrap();

    let cfg = ServerThreadConfig {
        bind_addr: "127.0.0.1:0".into(),
        room_name: "Graphwar Game".into(),
        seed: Some([3u8; 32]),
        virtual_clock: true,
        max_ticks: Some(100),
        max_sleep_ms: 0,
    };
    let summary = run_configured(
        cfg,
        ServerThreadChannels {
            inbound: cmd_rx,
            outbound: out_tx,
            port_tx,
            room_info: Arc::clone(&room_info),
            room_state: Arc::clone(&room_state),
            requested_port: None,
            check_single_connection: false,
        },
    );
    assert!(port_rx.recv().unwrap().is_ok());
    assert_eq!(summary.ticks_executed, 1, "stopped right after command drain");
    assert_eq!(summary.final_room_info.room_name, "HostAlpha");
    assert_eq!(summary.final_room_info.time_mode, TimeMode::Timer1m);
    assert_eq!(summary.final_room_info.axis_mode, AxisMode::EveryUnit);
    assert_eq!(
        summary.final_room_info.function_mode,
        FunctionMode::NormalFunction
    );
    assert_eq!(summary.final_room_info.turn_mode, TurnMode::SequentialTurns);
    assert_eq!(summary.final_room_info.game_state, GameState::Setup);
    assert!(!summary.final_room_info.locked);
    assert!(*room_state.lock().unwrap());
}

#[test]
fn embedded_game_server_and_client_connection_handler_complete_loopback_tcp_handshake() {
    let mut handle = GraphwarGameServer::new(None, false);
    let (tx, rx) = std::sync::mpsc::channel();
    handle.start_on(move |channels| {
        let config = ServerThreadConfig {
            bind_addr: "127.0.0.1:0".into(),
            room_name: "Slice3 Loopback".into(),
            seed: Some([9u8; 32]),
            ..Default::default()
        };
        tx.send(run_configured(config, channels)).unwrap();
    });
    assert_eq!(handle.thread.as_ref().unwrap().thread().name(), Some("room-auto"));
    let port = handle.get_server_port().expect("embedded server port");
    assert_eq!(handle.get_server_port().expect("cached port"), port);

    use gw2_rebuild::graphwar_event::GraphwarEvent;
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;

    let addr: SocketAddr = format!("127.0.0.1:{port}").parse().unwrap();
    let mut client = GraphwarGameClient::new(addr, None);
    let client_rc = client
        .modules
        .borrow()
        .get_module::<GraphwarClientConnectionHandler<TcpStream>>()
        .unwrap();
    let gsm = client
        .modules
        .borrow()
        .get_module::<GraphwarGameStateManager>()
        .unwrap();
    assert_eq!(FORWARDED_REQUEST_EVENTS.len() + 2, SUBSCRIBED_EVENT_COUNT);
    for name in [EVENT_CONNECTED_TO_SERVER_NAME, EVENT_TICK]
        .into_iter()
        .chain(FORWARDED_REQUEST_EVENTS)
    {
        assert!(
            client.event_handler.subscriber_count(name) > 0,
            "missing {name}"
        );
    }
    // 从真实连接模块和事件泵走完两向握手，保留服务端实际分配的 ID。
    client.connect();
    let deadline = Instant::now() + Duration::from_secs(3);
    let mut requests = 0;
    let mut ids = Vec::new();
    while ids.is_empty() || gsm.borrow().game_state() != GameState::Setup {
        assert!(
            Instant::now() < deadline,
            "timed out waiting for handshake and Setup"
        );
        client.tick();
        while let Some((event, _)) = client.event_handler.process_next_event() {
            match event {
                GraphwarEvent::NewConnectionRequest(_) => requests += 1,
                GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id }) => ids.push(connection_id),
                _ => {}
            }
        }
        std::thread::sleep(Duration::from_millis(2));
    }
    assert_eq!(requests, 1);
    // 0x451a99 上报端口时 Setup 尚在队列，第一次 0x451bdf 才更新房间信息。
    assert_eq!(handle.room_info.lock().unwrap().room_name, "Slice3 Loopback");
    assert_eq!(ids, [client_rc.borrow().connection_id.unwrap()]);
    assert!(client_rc.borrow().connection_id.is_some());
    assert!(client_rc.borrow().latched);
    client.disconnect();
    assert_eq!(
        client_rc.borrow().get_connection_state(),
        ConnectionState::Disconnected
    );

    handle.stop();
    let summary = rx.recv().unwrap();
    assert_eq!(summary.accepted_connections, 1);
    assert_eq!(summary.stop_log, SERVER_STOP_LOG_MSG);
}

// ===========================================================================
// 4. GraphwarBackend 60 Hz runtime core & ClientConnectionHandler Failed 路径
// ===========================================================================

#[test]
fn backend_keeps_last_room_until_the_next_setup_publication() {
    let mut backend = GraphwarBackend::default();
    let set_state = |b: &GraphwarBackend, state| {
        b.client.as_ref().unwrap().modules.borrow()
            .get_module::<GraphwarGameStateManager>().unwrap().borrow_mut().state = state;
    };

    // ① 客户端槽为空（[backend+0x1e0] == 0），即使 回放播放器存在 且 server+lan 均存在，
    //    也不运行 ReplayPlayer / GameClient / LanRoomInfo，仅运行 LanBroadcaster + Broker。
    backend.replay = Some(GraphwarReplayPlayer::default());
    let mut server = GraphwarGameServer::new(None, false);
    server.cached_port = Some(35245);
    backend.server = Some(server);
    backend.start_lan_broadcaster(0).unwrap();
    backend.broker = Some(Default::default());
    backend.process(|_, _| unreachable!(), |_, _| unreachable!());
    assert!(!backend.live_lan_has_room_info());

    // ② 显式结束旧回放，随后以离线接线检查本地客户端的安装、订阅和房名请求。
    backend.stop_client();
    assert!(backend.connect_local_server());
    let core = backend.client.as_ref().unwrap();
    assert!(core.modules.borrow().get_module::<
        gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder
    >().is_some());
    let messages = core.event_queue.borrow_mut().drain_entries();
    assert!(matches!(messages.as_slice(), [
        GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GameState::Connecting }),
        GraphwarEvent::GameNameRequest(ge::GameNameRequestEvent { game_name }),
    ] if game_name == DEFAULT_ROOM_NAME));
    let conn = backend
        .client
        .as_ref()
        .expect("local client installed")
        .get_module::<GraphwarClientConnectionHandler<TcpStream>>();
    assert_eq!(
        conn.borrow().addr,
        SocketAddr::from((std::net::Ipv6Addr::from(LOCAL_SERVER_IP), 35245))
    );
    assert_eq!(backend.local_server_port(), Some(35245));
    assert_eq!(DEFAULT_ROOM_NAME, "Graphwar Game");
    assert!(backend.has_client());
    assert!(!backend.is_replay_active());
    assert!(backend.replay.is_none());

    set_state(&backend, GameState::Setup);
    backend.process(|_, _| unreachable!(), |_, replay| assert!(!replay));
    let info = backend.lan_broadcaster.as_ref().unwrap().room_info().unwrap();
    assert_eq!(info.address.port(), 35245);
    assert_eq!(info.room_name, DEFAULT_ROOM_NAME);

    // ③ 对局中保留上次房间，不能发布新值。
    set_state(&backend, GameState::WaitingForFunctions);
    backend.server.as_mut().unwrap().cached_port = Some(35246);
    backend.process(|_, _| unreachable!(), |_, replay| assert!(!replay));
    let info = backend.lan_broadcaster.as_ref().unwrap().room_info().unwrap();
    assert_eq!(info.address.port(), 35245);

    // ④ 有回放播放器和客户端时，仍按客户端帧结束后的 Setup 刷新。
    backend.start_client_to_replay(
        Vec::new(),
        #[cfg(not(feature = "player-build"))]
        |_| (),
    );
    assert!(backend.is_replay_active());
    set_state(&backend, GameState::WaitingForFunctions);
    let saw_replay = std::cell::Cell::new(false);
    backend.process(
        |_, _| saw_replay.set(true),
        |client, replay| {
            assert!(saw_replay.get() && replay);
            client.get_module::<GraphwarGameStateManager>().borrow_mut().state = GameState::Setup;
        },
    );
    let info = backend.lan_broadcaster.as_ref().unwrap().room_info().unwrap();
    assert_eq!(info.address.port(), 35246);
}

#[test]
fn backend_remote_client_and_button_pressed_dispatch_follow_binary_guards() {
    let mut backend = GraphwarBackend::default();
    backend.subscribe_to_event("game_state_info_event", Box::new(|_| {}));

    // 无 server 或无 port 时均不安装客户端。
    assert!(!backend.connect_local_server());
    backend.server = Some(GraphwarGameServer::new(None, false));
    assert!(!backend.connect_local_server());

    // 无 client 时 button_pressed 全部忽略
    assert!(button_requests(&mut backend, "start_game").is_empty());
    backend.function_text_update("sin(x)");
    assert!(button_requests(&mut backend, "fire").is_empty());

    // 直连远端已解析 SocketAddr
    let remote: SocketAddr = "[::1]:45000".parse().unwrap();
    backend.connect_remote_server(&remote);
    let core = backend.client.as_ref().unwrap();
    assert!(matches!(core.event_queue.borrow_mut().drain_entries().as_slice(), [
        GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GameState::Connecting }),
    ]));
    let conn = backend
        .client
        .as_ref()
        .expect("remote client installed")
        .get_module::<GraphwarClientConnectionHandler<TcpStream>>();
    assert_eq!(conn.borrow().addr, remote);
    assert_eq!(
        backend.client.as_ref().unwrap().event_handler.subscribers().iter()
            .map(|(_, count)| count).sum::<usize>(),
        69 + 32 + 1,
        "resubscribe restored pre-registered event"
    );

    assert_eq!(
        button_requests(&mut backend, "start_game"),
        [ButtonRequest::StartGame]
    );
    backend.function_text_update("x^2");
    assert_eq!(
        button_requests(&mut backend, "fire"),
        [ButtonRequest::Fire("x^2".into())]
    );
    assert!(button_requests(&mut backend, "unknown").is_empty());
}

#[test]
fn client_connection_handler_failed_tick_sets_real_gsm_to_disconnected() {
    let mut ev_handler = GraphwarEventHandler::default();
    let ev_queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    let gsm = Rc::new(RefCell::new(new_gsm("Remote", "Connecting")));
    modules.borrow_mut().add_module(Rc::clone(&gsm));

    let addr: SocketAddr = "[::1]:44444".parse().unwrap();
    let handler_rc = GraphwarClientConnectionHandler::<TcpStream>::new(
        &mut ev_handler,
        Rc::clone(&ev_queue),
        Rc::downgrade(&modules),
        addr,
    );
    *handler_rc.borrow().connection_state.lock().unwrap() = ConnectionState::Failed;
    handler_rc.borrow_mut().tick();

    assert!(handler_rc.borrow().latched);
    assert_eq!(GAME_STATE_ON_CONNECT_FAILED, 7);
    assert_eq!(gsm.borrow().game_state(), GameState::Disconnected);
    assert_eq!(gsm.borrow_mut().take_outbox(), vec![Event::GameStateInfo]);
}

//! Wave 4 Slice 3 & P2 Server/GSM/Backend 核心 + C-04 三平台裁决外部真值验收测试。
//!
//! 所有断言均来自三平台真二进制反汇编结论与独立真值夹具（如
//! `fixtures/windows_campaign_target_reset.json`），不以实现自洽充当证据。

use std::cell::RefCell;
use std::net::{SocketAddr, TcpStream};
use std::rc::Rc;
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};

use gw2_rebuild::events::Event;
use gw2_rebuild::game::GraphwarGameStateManager;
use gw2_rebuild::graphwar_backend::{
    BackendButtonAction, GraphwarBackend, LocalClientStartStep, ProcessStep, RecordingBackendHost,
    RemoteClientStartStep, DEFAULT_ROOM_NAME, LOCAL_SERVER_IP, PLAYER_SLOT_EMPTY,
};
use gw2_rebuild::graphwar_client_connection_handler::{
    ConnectionState, GraphwarClientConnectionHandler, EVENT_CONNECTED_TO_SERVER_NAME, EVENT_TICK,
    FORWARDED_REQUEST_EVENTS, GAME_STATE_ON_CONNECT_FAILED, SUBSCRIBED_EVENT_COUNT,
};
use gw2_rebuild::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_game_info::GameInfo;
use gw2_rebuild::graphwar_game_server::{
    game_server_thread, GraphwarGameServer, RoomInfoState, RxTxData, ServerThreadChannels,
    ServerThreadConfig, ROOM_INFO_UPDATE_EVENTS, SERVER_JOIN_FAILED_MSG, SERVER_MANAGER_COUNT,
    SERVER_MANAGER_NAMES, SERVER_PERIODIC_TICK_MODULO, SERVER_RESET_MODES_CMD, SERVER_STOP_CMD,
    SERVER_STOP_LOG_MSG,
};
use gw2_rebuild::graphwar_game_state_manager::{
    ManagerBytes, TickTrigger, ENDING_TO_SETUP_DELAY_TICKS,
};
use gw2_rebuild::graphwar_level_manager::{
    GraphwarLevelManager, C04_TARGET_RESET_FLAGS, C04_TARGET_RESET_LEVELS, LEVELS, LEVEL_COUNT,
    SETUPS,
};
use gw2_rebuild::graphwar_life_manager::{LifeState, Status};
use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer;
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, TeamTable};
use gw2_rebuild::graphwar_turn_manager::{TurnManager, TurnMode};
use gw2_rebuild::server::RoomState;
use gw2_rebuild::turnstate::GameState;

fn default_room(name: &str, state: &str) -> RoomState {
    RoomState {
        room_name: name.into(),
        game_state: state.into(),
        axis_mode: "EveryUnit".into(),
        function_mode: "NormalFunction".into(),
        turn_mode: "SequentialTurns".into(),
        time_mode: "Timer1m".into(),
    }
}

fn new_gsm(name: &str, state: &str) -> GraphwarGameStateManager {
    GraphwarGameStateManager::new(default_room(name, state), Vec::new(), Vec::new(), (0, 0))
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
        let cfg = GraphwarLevelManager::runtime_config(i).expect("runtime_config");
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
fn all_21_levels_setup_by_name_and_execute_against_live_managers() {
    assert!(GraphwarLevelManager::setup_level_by_name("level_21").is_none());
    assert!(GraphwarLevelManager::setup_level_by_name("level_0\n").is_none());
    assert!(GraphwarLevelManager::setup_level_by_name("").is_none());

    let bot_levels = [5usize, 9, 11, 14, 15, 18, 19, 20];
    let expected_bot_soldiers = [(5, 2), (9, 3), (11, 3), (14, 4), (15, 5), (18, 3), (19, 4), (20, 5)];

    for i in 0..LEVEL_COUNT {
        let key = format!("level_{i}");
        let (idx, setup) =
            GraphwarLevelManager::setup_level_by_name(&key).expect("valid level key");
        assert_eq!(idx, i);
        let cfg = GraphwarLevelManager::runtime_config_by_name(&key).expect("runtime_config");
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

        // Run full execute_setup_level against fresh managers
        let mut gsm = new_gsm("Graphwar Game", "Setup");
        let mut bits = ManagerBytes {
            is_server: true,
            ..ManagerBytes::default()
        };
        let mut players = GraphwarPlayerManager::new();
        let mut teams = TeamTable::default();
        let mut soldiers = SoldierTable::new();
        let mut targets = GraphwarTargetManager::default();
        let mut life = LifeState::default();
        let mut entity_effects = GraphwarEntityEffectManager::default();
        let mut modes = GraphwarModeManager::with_modes(
            AxisMode::EveryUnit,
            FunctionMode::NormalFunction,
            TimeMode::Timer1m,
        );
        let mut turns = TurnManager::default();
        let mut graphics =
            gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager::default();
        let mut seed_state = 0x1234_5678_9abc_def1u64 ^ (i as u64);
        let mut rng_next = || {
            seed_state ^= seed_state << 13;
            seed_state ^= seed_state >> 7;
            seed_state ^= seed_state << 17;
            seed_state
        };

        let exec = GraphwarLevelManager::execute_setup_level(
            &key,
            1,
            &mut gsm,
            &mut bits,
            &mut players,
            &mut teams,
            &mut soldiers,
            &mut targets,
            &mut graphics,
            &mut entity_effects,
            &mut modes,
            &mut turns,
            &mut rng_next,
        )
        .expect("execute_setup_level must succeed");

        assert_eq!(gsm.room.room_name, format!("Level {i}"));
        assert_eq!(exec.human_soldier_ids.len(), setup.soldiers as usize);
        assert_eq!(exec.target_ids.len(), setup.targets as usize);
        assert_eq!(targets.len(), setup.targets as usize);
        assert_eq!(
            bits.reset_targets_on_partial_hit,
            C04_TARGET_RESET_FLAGS[i],
            "level_{i} C-04 flag"
        );
        assert_eq!(gsm.turn_limit_opt(), setup.turn_limit);
        assert_eq!(modes.time_mode, TimeMode::TimerInf);
        assert_eq!(modes.axis_mode, LEVELS[i].modes.axis);
        assert_eq!(modes.function_mode, LEVELS[i].modes.function);
        assert_eq!(turns.get_turn_mode(), LEVELS[i].modes.turns);

        assert!(
            !exec
                .emitted_events
                .contains(&gw2_rebuild::events::Event::LifeInfo)
        );
        for &tid in &exec.target_ids {
            assert_eq!(graphics.graphics_of(tid)[0].as_deref(), Some("target"));
            assert_eq!(life.status(tid), None);
        }
        gsm.set_all_alive_on_container(&soldiers, &targets, &mut life);
        for &sid in &exec.human_soldier_ids {
            assert_eq!(teams.get_team(sid), Some(GraphwarTeam::Team1));
            assert_eq!(life.status(sid), Some(Status::Alive));
            assert_eq!(entity_effects.get_entity_effect(sid), Some(EffectType::Death));
        }
        for &tid in &exec.target_ids {
            assert_eq!(teams.get_team(tid), Some(GraphwarTeam::Team2));
            assert_eq!(life.status(tid), Some(Status::Alive));
            assert_eq!(entity_effects.get_entity_effect(tid), Some(EffectType::Spark));
        }
        for &bsid in &exec.bot_soldier_ids {
            assert_eq!(teams.get_team(bsid), Some(GraphwarTeam::Team2));
            assert_eq!(life.status(bsid), Some(Status::Alive));
            assert_eq!(entity_effects.get_entity_effect(bsid), Some(EffectType::Ash));
        }
    }
}

// ===========================================================================
// 2. GSM 缺口：Tag 56 / Tag 44 / handle_tick ①②③ / queue_end_turn_trigger
// ===========================================================================

#[test]
fn gsm_handle_graphics_info_emits_tag56_ash_only_for_bot_prefix_and_owned_soldiers() {
    let mut gsm = new_gsm("Lobby", "Setup");
    let mut soldiers = SoldierTable::new();
    soldiers.add_soldier(101, 10);
    soldiers.add_soldier(102, 10);
    soldiers.add_soldier(201, 20);

    // 非 bot_ 前缀或长度 < 4：零事件、不写表
    for skin in ["", "bot", "human_0", "target", "BOT_0"] {
        let out = gsm.handle_graphics_info(&soldiers, 10, skin);
        assert!(out.is_empty(), "skin={skin:?} must not emit");
        assert!(gsm.take_outbox().is_empty());
    }

    // bot_ 前缀：对玩家 10 名下全部 2 名士兵写 AshEffect 并发 2 条 tag 56 EntityEffectInfo
    let out = gsm.handle_graphics_info(&soldiers, 10, "bot_0");
    assert_eq!(out.len(), 2);
    assert_eq!(out.iter().map(|e| e.entity_id).collect::<Vec<_>>(), soldiers.get_soldiers_from_owner(10));
    assert_eq!(out[0].effect_type, EffectType::Ash);
    assert_eq!(out[1].effect_type, EffectType::Ash);
    assert_eq!(
        gsm.take_outbox(),
        vec![Event::EntityEffectInfo, Event::EntityEffectInfo]
    );
    assert_eq!(Event::EntityEffectInfo.wire_tag(), 56);
    assert_eq!(gsm.entity_effects.get_entity_effect(101), Some(EffectType::Ash));
    assert_eq!(gsm.entity_effects.get_entity_effect(102), Some(EffectType::Ash));
    assert_eq!(gsm.entity_effects.get_entity_effect(201), None);
}

#[test]
fn gsm_handle_entity_removed_event_emits_tag44_for_alive_positioned_soldiers_and_cleans_vecs() {
    let mut gsm = new_gsm("Lobby", "WaitingForFunctions");
    let mut bits = ManagerBytes {
        is_server: true,
        removed_entities: vec![10, 99],
        pending_fire: vec![10],
        id_cursor: Some(500),
        ..ManagerBytes::default()
    };
    let mut soldiers = SoldierTable::new();
    soldiers.add_soldier(101, 10); // Alive + positioned -> emits EffectInfo (tag 44)
    soldiers.add_soldier(102, 10); // Dead + positioned -> skipped
    soldiers.add_soldier(103, 10); // Missing life + positioned -> skipped
    soldiers.add_soldier(104, 10); // Alive + unpositioned -> skipped
    soldiers.add_soldier(201, 20); // Other owner -> untouched

    let mut life = LifeState::default();
    life.set_alive(101, true, None);
    life.set_alive(102, false, None);
    life.set_alive(104, true, None);
    life.set_alive(201, true, None);

    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let positions = GraphwarPlanePosManager::with_queue(Rc::clone(&queue));
    positions.borrow().set_position(101, [-5.5, 2.25, 0.5]);
    positions.borrow().set_position(102, [1.0, 1.0, 0.5]);
    positions.borrow().set_position(103, [2.0, 2.0, 0.5]);
    positions.borrow().set_position(201, [9.0, -3.0, 0.5]);

    let mut effects = GraphwarEffectManager::default();

    let plan = gsm.handle_entity_removed_event(
        &mut bits,
        GameState::WaitingForFunctions,
        &soldiers,
        &life,
        &positions.borrow(),
        &mut effects,
        777,
        10,
    );

    assert_eq!(plan.removed_id, 10);
    assert_eq!(bits.removed_entities, vec![99], "entity 10 retained out");
    assert!(bits.pending_fire.is_empty());
    assert!(plan.auto_fire, "pending_fire empty + server + WaitingForFunctions => auto_fire");
    assert_eq!(plan.events, vec![Event::EffectInfo]);
    assert_eq!(Event::EffectInfo.wire_tag(), 44);
    assert_eq!(gsm.take_outbox(), vec![Event::EffectInfo]);
    assert_eq!(plan.death_effects.len(), 1);
    let eff = plan.death_effects[0];
    assert_eq!(eff.effect_id, 500);
    assert_eq!(eff.pos_x, -5.5);
    assert_eq!(eff.pos_y, 2.25);
    assert_eq!(eff.start_tick, 777);
    assert_eq!(eff.effect_type, EffectType::Death);
    assert_eq!(effects.len(), 1);
    assert_eq!(bits.id_cursor, Some(501));
}

#[test]
fn gsm_handle_tick_segments_and_end_turn_trigger_cover_all_three_segments_and_c04_reset() {
    let mut gsm = new_gsm("Level 6", "ExecutingResults");
    gsm.set_turn_limit_opt(Some(6));
    let _ = gsm.take_outbox();

    let mut bits = ManagerBytes {
        is_server: true,
        reset_targets_on_partial_hit: true,
        ..ManagerBytes::default()
    };
    let mut targets = GraphwarTargetManager::default();
    targets.add_target(301);
    targets.add_target(302);
    let mut life = LifeState::default();
    life.set_alive(301, false, None); // Hit 1 of 2 targets
    life.set_alive(302, true, None); // 1 target still alive!
    let _ = life.take_outbox();

    // 段 ①：排入回合结束触发器，在精确 tick 500 才出队
    gsm.queue_end_turn_trigger(&mut bits, 500);
    let s499 = gsm.handle_tick_segments(&mut bits, 499, None);
    assert!(s499.fired_triggers.is_empty());
    let s500 = gsm.handle_tick_segments(&mut bits, 500, None);
    assert_eq!(s500.fired_triggers, vec![TickTrigger::EndTurn]);
    assert!(bits.pending_tick_triggers.is_empty());

    // 执行回合结束闭包：C-04 为 true 且仍有活靶子 -> 全部靶子复原为 Alive！
    let out1 = gsm.execute_end_turn_trigger(&mut bits, &targets, &mut life, (true, true), 500, &[101]);
    assert!(!out1.ended);
    assert_eq!(out1.turn_count, 1);
    assert_eq!(out1.next_state, GameState::WaitingForFunctions);
    assert_eq!(out1.reset_targets, vec![301, 302]);
    assert_eq!(life.status(301), Some(Status::Alive), "dead target restored on partial hit");
    assert_eq!(life.status(302), Some(Status::Alive));
    assert_eq!(bits.pending_fire, vec![101]);

    // 段 ②：WaitingForFunctions 下的自动开火阈值检查
    assert!(!gsm.handle_tick_segments(&mut bits, 999, Some(1000)).auto_fire);
    assert!(gsm.handle_tick_segments(&mut bits, 1000, Some(1000)).auto_fire);
    bits.is_server = false;
    assert!(!gsm.handle_tick_segments(&mut bits, 1000, Some(1000)).auto_fire);
    bits.is_server = true;

    // 当两靶全灭（team2_alive = false）：进入 EndingGame、winner = 0、不复原靶子、排定 +300 tick 回 Setup
    life.set_alive(301, false, None);
    life.set_alive(302, false, None);
    let _ = life.take_outbox();
    let _ = gsm.take_outbox();
    let out_end =
        gsm.execute_end_turn_trigger(&mut bits, &targets, &mut life, (true, false), 1200, &[]);
    assert!(out_end.ended);
    assert_eq!(out_end.winner, Some(0));
    assert_eq!(
        out_end.return_to_setup_tick,
        Some(1200 + ENDING_TO_SETUP_DELAY_TICKS)
    );
    assert!(out_end.reset_targets.is_empty());
    assert_eq!(life.status(301), Some(Status::Dead));
    assert_eq!(gsm.game_state(), GameState::EndingGame);

    // 段 ③：严格大于（now_tick > target）才回 Setup！在 target (1500) 当刻不动，1501 才回 Setup 并发 tag 30
    let _ = gsm.take_outbox();
    let at_1500 = gsm.handle_tick_segments(&mut bits, 1500, None);
    assert!(!at_1500.returned_to_setup, "strict > check: tick 1500 must NOT return yet");
    assert_eq!(gsm.game_state(), GameState::EndingGame);
    assert_eq!(bits.return_to_setup_tick, Some(1500));

    // 非服务端也不触发回 Setup
    bits.is_server = false;
    let client_1501 = gsm.handle_tick_segments(&mut bits, 1501, None);
    assert!(!client_1501.returned_to_setup);
    bits.is_server = true;

    let srv_1501 = gsm.handle_tick_segments(&mut bits, 1501, None);
    assert!(srv_1501.returned_to_setup);
    assert_eq!(srv_1501.emitted_events, vec![Event::GameStateInfo]);
    assert_eq!(gsm.take_outbox(), vec![Event::GameStateInfo]);
    assert_eq!(gsm.game_state(), GameState::Setup);
    assert_eq!(bits.return_to_setup_tick, None);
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
    let room_state = Arc::new(Mutex::new(RoomInfoState::default()));

    // 预注入 4 类原版控制命令（不含 stop，让 605 tick 完整跑完两次 300-tick 周期检查）
    cmd_tx
        .send(RxTxData::Text("name_MyRoom".into()))
        .expect("send name");
    cmd_tx
        .send(RxTxData::Text("level_6".into()))
        .expect("send level");

    let cfg = ServerThreadConfig {
        bind_addr: "127.0.0.1:0".into(),
        fallback_ipv4: false,
        room_name: "Graphwar Game".into(),
        seed: [7u8; 32],
        virtual_clock: true,
        max_ticks: Some(605),
        max_sleep_ms: 1,
    };
    let channels = ServerThreadChannels {
        inbound: cmd_rx,
        outbound: out_tx,
        port_tx,
        room_info: Arc::clone(&room_info),
        room_state: Arc::clone(&room_state),
    };

    let summary = game_server_thread(cfg, channels);
    let reported_port = port_rx.recv().expect("port message").expect("bind ok");
    assert_eq!(summary.bound_port, Some(reported_port));
    assert!(reported_port > 0);
    assert_eq!(summary.assembled_managers, SERVER_MANAGER_COUNT);
    assert_eq!(summary.room_info_subscriptions, ROOM_INFO_UPDATE_EVENTS.len());
    assert_eq!(summary.ticks_executed, 605);
    assert_eq!(summary.periodic_checks, 2, "ticks 300 and 600");
    assert_eq!(summary.commands_handled, vec!["name_MyRoom", "level_6"]);
    assert_eq!(summary.last_level.as_deref(), Some("level_6"));
    assert_eq!(summary.stop_log, SERVER_STOP_LOG_MSG);
    assert_eq!(summary.removed_players_on_shutdown, 1, "human player removed on shutdown");
    assert_eq!(summary.final_room_info.room_name, "Level 6");
    assert_eq!(summary.final_room_info.time_mode, TimeMode::TimerInf);
    assert!(
        room_state
            .lock()
            .unwrap()
            .manager_bytes
            .reset_targets_on_partial_hit,
        "level_6 must enable C-04 target reset in server RoomInfoState"
    );

    let out_msgs: Vec<RxTxData> = out_rx.try_iter().collect();
    assert!(out_msgs.contains(&RxTxData::Text("level_ready:level_6".into())));
    assert!(out_msgs.contains(&RxTxData::Text(SERVER_STOP_LOG_MSG.into())));
}

#[test]
fn game_server_thread_reset_modes_and_stop_command_restore_defaults() {
    let (cmd_tx, cmd_rx) = mpsc::channel();
    let (out_tx, _out_rx) = mpsc::channel();
    let (port_tx, port_rx) = mpsc::channel();
    let room_info = Arc::new(Mutex::new(GameInfo::default()));
    let room_state = Arc::new(Mutex::new(RoomInfoState::default()));

    cmd_tx.send(RxTxData::Text("name_HostAlpha".into())).unwrap();
    cmd_tx.send(RxTxData::Text("level_17".into())).unwrap();
    cmd_tx
        .send(RxTxData::Text(SERVER_RESET_MODES_CMD.into()))
        .unwrap();
    cmd_tx
        .send(RxTxData::Text(SERVER_STOP_CMD.into()))
        .unwrap();

    let cfg = ServerThreadConfig {
        bind_addr: "127.0.0.1:0".into(),
        fallback_ipv4: false,
        room_name: "Graphwar Game".into(),
        seed: [3u8; 32],
        virtual_clock: true,
        max_ticks: Some(100),
        max_sleep_ms: 1,
    };
    let summary = game_server_thread(
        cfg,
        ServerThreadChannels {
            inbound: cmd_rx,
            outbound: out_tx,
            port_tx,
            room_info: Arc::clone(&room_info),
            room_state: Arc::clone(&room_state),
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
    assert!(
        !room_state
            .lock()
            .unwrap()
            .manager_bytes
            .reset_targets_on_partial_hit
    );
}

#[test]
fn embedded_game_server_and_client_connection_handler_complete_loopback_tcp_handshake() {
    let mut handle = GraphwarGameServer::spawn_embedded(
        None,
        ServerThreadConfig {
            bind_addr: "127.0.0.1:0".into(),
            fallback_ipv4: false,
            room_name: "Slice3 Loopback".into(),
            seed: [9u8; 32],
            virtual_clock: false,
            max_ticks: None,
            max_sleep_ms: 2,
        },
    );
    assert_eq!(handle.server.thread_name, "room-auto");
    let port = handle.get_server_port().expect("embedded server port");
    assert_eq!(handle.get_server_port().expect("cached port"), port);
    assert_eq!(handle.room_info_snapshot().room_name, "Slice3 Loopback");

    // 构造真实 GraphwarClientConnectionHandler<TcpStream> 并注册 26 条订阅
    let mut ev_handler = GraphwarEventHandler::new();
    let ev_queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    let addr: SocketAddr = format!("127.0.0.1:{port}").parse().unwrap();
    let client_rc = GraphwarClientConnectionHandler::<TcpStream>::new(
        &mut ev_handler,
        addr,
        Rc::clone(&ev_queue),
        Rc::downgrade(&modules),
    );
    assert_eq!(ev_handler.subscribers().len(), SUBSCRIBED_EVENT_COUNT);
    assert_eq!(ev_handler.subscriber_count(EVENT_CONNECTED_TO_SERVER_NAME), 1);
    assert_eq!(ev_handler.subscriber_count(EVENT_TICK), 1);
    for name in FORWARDED_REQUEST_EVENTS {
        assert_eq!(ev_handler.subscriber_count(name), 1, "missing {name}");
    }

    // 发起真实异步 TCP 连接，轮询 tick 直到进入 Connected 并入队 NewConnectionRequest
    client_rc.borrow_mut().connect();
    let deadline = Instant::now() + Duration::from_secs(3);
    loop {
        client_rc.borrow_mut().tick();
        if client_rc.borrow().get_connection_state() == ConnectionState::Connected
            && client_rc.borrow().latched
        {
            break;
        }
        assert!(Instant::now() < deadline, "timed out waiting for loopback TCP connect");
        std::thread::sleep(Duration::from_millis(2));
    }
    assert_eq!(
        ev_queue.borrow_mut().drain_tags(),
        vec![Event::NewConnectionRequest]
    );

    // 发送 NewConnectionRequest 线帧，通过 try_receive_events 收到服务端回发的同步帧
    let handshake_payload =
        br#"{"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}"#;
    client_rc.borrow_mut().forward_event(handshake_payload);

    let mut received = Vec::new();
    let recv_deadline = Instant::now() + Duration::from_secs(3);
    while received.is_empty() && Instant::now() < recv_deadline {
        received.extend(client_rc.borrow_mut().try_receive_events());
        if received.is_empty() {
            std::thread::sleep(Duration::from_millis(2));
        }
    }
    assert!(
        !received.is_empty(),
        "expected NewConnection + room state sync frames from embedded server"
    );
    let first = String::from_utf8_lossy(&received[0]);
    assert!(
        first.contains("NewConnection"),
        "first frame should be NewConnection, got {first}"
    );

    // 确认握手完成 + 主动断开 + 停机收尾
    client_rc
        .borrow_mut()
        .handle_connected_to_server(&Event::ConnectedToServer, 1);
    assert_eq!(client_rc.borrow().connected, 1);
    client_rc.borrow_mut().disconnect();
    assert_eq!(
        client_rc.borrow().get_connection_state(),
        ConnectionState::Disconnected
    );

    let summary = handle.stop().expect("server thread summary");
    assert_eq!(summary.accepted_connections, 1);
    assert_eq!(summary.stop_log, SERVER_STOP_LOG_MSG);
}

// ===========================================================================
// 4. GraphwarBackend 60 Hz runtime core & ClientConnectionHandler Failed 路径
// ===========================================================================

#[test]
fn backend_process_enforces_client_gate_replay_gate_lan_setup_gate_and_broker_tailcall() {
    let mut backend = GraphwarBackend::new();
    let mut host = RecordingBackendHost {
        game_state: GameState::Setup,
        server_port: Some(35245),
        ..RecordingBackendHost::default()
    };

    // ① 客户端槽为空（[backend+0x1e0] == 0），即使 replay_slot_tag != 2 且 server+lan 均存在，
    //    也不运行 ReplayPlayer / GameClient / LanRoomInfo，仅运行 LanBroadcaster + Broker。
    backend.replay_slot_tag = 0;
    backend.start_server(0, 0);
    backend.start_lan_broadcaster(35245);
    backend.start_server_broker_handler(35245);
    let steps = backend.process(&mut host);
    assert_eq!(steps, vec![ProcessStep::LanBroadcaster, ProcessStep::Broker]);
    assert_eq!(host.calls, steps);
    assert_eq!(host.last_lan_port, None);

    // ② 装入本地客户端（非回放模式：replay_slot_tag == PLAYER_SLOT_EMPTY），在 Setup 下刷新 LanRoomInfo
    host.calls.clear();
    let local_steps = backend.connect_local_server(Some(35245));
    assert_eq!(
        local_steps,
        vec![
            LocalClientStartStep::NewClient,
            LocalClientStartStep::AttachRecorder,
            LocalClientStartStep::Connect,
            LocalClientStartStep::InstallClient,
            LocalClientStartStep::Resubscribe,
            LocalClientStartStep::QueueGameNameRequest,
        ]
    );
    assert_eq!(backend.client_addr, Some((LOCAL_SERVER_IP, 35245)));
    assert_eq!(DEFAULT_ROOM_NAME, "Graphwar Game");
    assert!(backend.has_client());
    assert!(!backend.is_replay_active());
    assert_eq!(backend.replay_slot_tag, PLAYER_SLOT_EMPTY);

    let steps2 = backend.process(&mut host);
    assert_eq!(
        steps2,
        vec![
            ProcessStep::GameClient,
            ProcessStep::LanRoomInfo,
            ProcessStep::LanBroadcaster,
            ProcessStep::Broker,
        ]
    );
    assert_eq!(host.last_lan_port, Some(35245));

    // ③ 对局进入 WaitingForFunctions 后，LanRoomInfo 必须跳过（仅 Setup 刷新）
    host.calls.clear();
    host.game_state = GameState::WaitingForFunctions;
    let steps3 = backend.process(&mut host);
    assert_eq!(
        steps3,
        vec![
            ProcessStep::GameClient,
            ProcessStep::LanBroadcaster,
            ProcessStep::Broker,
        ]
    );

    // ④ 进入回放模式 + Setup：全部 5 步按精确二进制顺序执行
    host.calls.clear();
    host.game_state = GameState::Setup;
    backend.start_client_to_replay(GraphwarReplayPlayer::new());
    assert!(backend.is_replay_active());
    let steps4 = backend.process(&mut host);
    assert_eq!(
        steps4,
        vec![
            ProcessStep::ReplayPlayer,
            ProcessStep::GameClient,
            ProcessStep::LanRoomInfo,
            ProcessStep::LanBroadcaster,
            ProcessStep::Broker,
        ]
    );
}

#[test]
fn backend_remote_client_and_button_pressed_dispatch_follow_binary_guards() {
    let mut backend = GraphwarBackend::new();
    backend.subscribe_to_event("game_state_info_event");

    // 无 server 或无 port 时 connect_local_server 必须空返回
    assert!(backend.connect_local_server(Some(35245)).is_empty());
    backend.start_server(0, 0);
    assert!(backend.connect_local_server(None).is_empty());

    // 无 client 时 dispatch_button_pressed 全部忽略
    assert_eq!(
        backend.dispatch_button_pressed("start_game", ""),
        BackendButtonAction::Ignored
    );
    assert_eq!(
        backend.dispatch_button_pressed("fire", "sin(x)"),
        BackendButtonAction::Ignored
    );

    // 直连远端已解析 SocketAddr
    let remote: SocketAddr = "[::1]:45000".parse().unwrap();
    let rsteps = backend.connect_remote_server(&remote);
    assert_eq!(
        rsteps,
        vec![
            RemoteClientStartStep::NewClient,
            RemoteClientStartStep::AttachRecorder,
            RemoteClientStartStep::Connect,
            RemoteClientStartStep::InstallClient,
            RemoteClientStartStep::Resubscribe,
        ]
    );
    assert_eq!(backend.client_addr, Some((LOCAL_SERVER_IP, 45000)));
    assert_eq!(
        backend.client.as_ref().unwrap().registered.len(),
        1,
        "resubscribe restored pre-registered event"
    );

    assert_eq!(
        backend.dispatch_button_pressed("start_game", ""),
        BackendButtonAction::GameStartRequest
    );
    assert_eq!(
        backend.dispatch_button_pressed("fire", "x^2"),
        BackendButtonAction::FireFunction("x^2".into())
    );
    assert_eq!(
        backend.dispatch_button_pressed("unknown", ""),
        BackendButtonAction::Ignored
    );
}

#[test]
fn client_connection_handler_failed_tick_sets_real_gsm_to_disconnected() {
    let mut ev_handler = GraphwarEventHandler::new();
    let ev_queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    let gsm = Rc::new(RefCell::new(new_gsm("Remote", "Connecting")));
    modules.borrow_mut().add_module(Rc::clone(&gsm));

    let addr: SocketAddr = "[::1]:44444".parse().unwrap();
    let handler_rc = GraphwarClientConnectionHandler::<TcpStream>::new(
        &mut ev_handler,
        addr,
        Rc::clone(&ev_queue),
        Rc::downgrade(&modules),
    );
    *handler_rc.borrow().state.lock().unwrap() = ConnectionState::Failed;
    handler_rc.borrow_mut().tick();

    assert!(handler_rc.borrow().latched);
    assert_eq!(
        handler_rc.borrow_mut().take_requested_game_state(),
        Some(GAME_STATE_ON_CONNECT_FAILED)
    );
    assert_eq!(gsm.borrow().game_state(), GameState::Disconnected);
    assert_eq!(gsm.borrow_mut().take_outbox(), vec![Event::GameStateInfo]);
}

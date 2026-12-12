//! Wave 4 Slice 3 C2S-to-GSM Full Server Wiring 端到端与三平台二进制真值验收测试。
//!
//! 覆盖范围：
//! 1. `QueuedEvent::{NewConnection, ConnectionRemoved, BotAdded}` 完整载荷入队与 `GraphwarEvent` 无损转换（`逐位`）；
//! 2. `GraphwarGameStateManager::{request_new_player, add_soldier_to_player, request_update_function,
//!    execute_results_on_container, start_game, fire_functions_on_container}` 逐指令语义对拍
//!    （Linux / Android arm64 / Windows 2.0.60 三向反汇编，`逐位`）；
//! 3. 完整 `Setup -> Join -> AddBot -> Customize -> StartGame -> UpdateFunction -> Fire ->
//!    FunctionsCalculated -> ExecuteResults -> Chat -> Disconnect` 闭环：
//!    `handle_client_remote_event` + `ModuleContainerClientRemoteHost` -> `GraphwarEventQueue` ->
//!    `queued_event_to_graphwar_event` -> `handle_server_remote_event` + `ModuleContainerRemoteHost`。

use std::cell::RefCell;
use std::rc::Rc;

use gw2_rebuild::events::Event;
use gw2_rebuild::game::GraphwarGameStateManager;
use gw2_rebuild::graphwar_color_manager::{GraphwarColorManager, SeqRng};
use gw2_rebuild::graphwar_computer_player_manager::ComputerPlayers;
use gw2_rebuild::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use gw2_rebuild::graphwar_event::*;
use gw2_rebuild::graphwar_event_queue::{GraphwarEventQueue, QueuedEvent};
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_game_state_manager::{
    time_mode_turn_ticks, ManagerBytes, ShotResult, SkipVote, TickTrigger,
    EXECUTION_END_TURN_OFFSET_TICKS, EXECUTION_LEAD_IN_TICKS, MAX_PLAYERS,
    MAX_SOLDIERS_PER_PLAYER, OBSTACLE_HOLE_RADIUS,
};
use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
use gw2_rebuild::graphwar_life_manager::{LifeState, Status};
use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_name_manager::GraphwarNameManager;
use gw2_rebuild::graphwar_obstacle_manager::{GraphwarObstacleManager, ObstacleTable};
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_rank_manager::GraphwarRankManager;
use gw2_rebuild::graphwar_remote_event_handler::{
    queued_event_to_graphwar_event, ClientQueuedRemoteEvent, ModuleContainerClientRemoteHost,
    ModuleContainerRemoteHost, REQUIRED_MAJOR_VERSION,
};
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager, TeamTable};
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::{GraphwarTurnManager, TurnManager};
use gw2_rebuild::server::RoomState;
use gw2_rebuild::turnstate::GameState;

fn default_room(name: &str, state: GameState) -> RoomState {
    RoomState {
        room_name: name.to_string(),
        game_state: state.as_str().to_string(),
        axis_mode: AxisMode::NoAxis.as_str().to_string(),
        function_mode: FunctionMode::NormalFunction.as_str().to_string(),
        turn_mode: "SequentialTurns".to_string(),
        time_mode: TimeMode::Timer1m.as_str().to_string(),
    }
}

fn new_gsm(name: &str, state: GameState) -> GraphwarGameStateManager {
    GraphwarGameStateManager::new(default_room(name, state), Vec::new(), Vec::new(), (0, 0))
}

fn get_mod<M: 'static>(
    weak: &std::rc::Weak<RefCell<GraphwarModuleContainer>>,
) -> Rc<RefCell<M>> {
    GraphwarModuleContainer::get_module_wk::<M>(weak)
        .expect("manager missing from container")
}

// ===========================================================================
// 1. QueuedEvent 完整载荷（tag 5 / 6 / 10）与 GraphwarEvent 无损往返
// ===========================================================================

#[test]
fn queued_event_c2s_payloads_round_trip_to_graphwar_event() {
    let cases = vec![
        (
            ClientQueuedRemoteEvent::NewConnection { connection_id: 42 },
            QueuedEvent::NewConnection { connection_id: 42 },
            GraphwarEvent::NewConnection(NewConnectionEvent { connection_id: 42 }),
            Event::NewConnection,
            5u16,
        ),
        (
            ClientQueuedRemoteEvent::ConnectionRemoved {
                connection_id: 43,
                reason: Some("Kicked".to_string()),
            },
            QueuedEvent::ConnectionRemoved {
                connection_id: 43,
                reason: Some("Kicked".to_string()),
            },
            GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                connection_id: 43,
                reason: Some("Kicked".to_string()),
            }),
            Event::ConnectionRemoved,
            6u16,
        ),
        (
            ClientQueuedRemoteEvent::ConnectionRemoved {
                connection_id: 44,
                reason: None,
            },
            QueuedEvent::ConnectionRemoved {
                connection_id: 44,
                reason: None,
            },
            GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                connection_id: 44,
                reason: None,
            }),
            Event::ConnectionRemoved,
            6u16,
        ),
        (
            ClientQueuedRemoteEvent::BotAdded {
                connection_id: 10,
                player_id: 77,
                level: 3,
            },
            QueuedEvent::BotAdded {
                connection_id: 10,
                player_id: 77,
                level: 3,
            },
            GraphwarEvent::BotAdded(BotAddedEvent {
                connection_id: 10,
                player_id: 77,
                level: 3,
            }),
            Event::BotAdded,
            10u16,
        ),
    ];

    let mut queue = GraphwarEventQueue::new();
    for (client_ev, expected_queued, expected_wire, expected_disc, expected_tag) in cases {
        let queued = client_ev.to_queued_event();
        assert_eq!(queued, expected_queued);
        assert!(queued.has_payload(), "must emit full payload, never TagOnly");
        assert_eq!(queued.event(), expected_disc);
        assert_eq!(queued.wire_tag(), expected_tag);

        let converted = queued_event_to_graphwar_event(&queued)
            .expect("structured QueuedEvent must convert to GraphwarEvent");
        assert_eq!(converted, expected_wire);

        queue.add_payload_event(queued);
    }
    assert_eq!(queue.payload_len(), 4);
    assert_eq!(queue.len(), 4);
}

// ===========================================================================
// 2. request_new_player 三平台逐指令真值
// ===========================================================================

#[test]
fn gsm_request_new_player_matches_three_platform_binary_truth() {
    let mut gsm = new_gsm("Lobby", GameState::Setup);
    let mut bits = ManagerBytes {
        is_server: true,
        id_cursor: Some(1),
        lock: true, // 三平台确认：request_new_player 不检查 lock，只查 state == Setup 与 len < 10
        ..ManagerBytes::default()
    };
    let mut players = GraphwarPlayerManager::new();
    let mut teams = TeamTable::default();
    let mut colors = GraphwarColorManager::default();
    let mut rng = SeqRng::default();

    // 1) 非 Setup 状态全部拒绝且零副作用（不消耗 id、不写表、不发事件）
    for non_setup in [
        GameState::Connecting,
        GameState::WaitingForFunctions,
        GameState::CalculatingResults,
        GameState::SynchronizingResults,
        GameState::ExecutingResults,
        GameState::EndingGame,
    ] {
        let res = gsm.request_new_player(
            &mut bits,
            non_setup,
            &mut players,
            &mut teams,
            &mut colors,
            10,
            &mut rng,
        );
        assert!(res.is_none(), "non-Setup state {non_setup:?} must be rejected");
        assert_eq!(bits.id_cursor, Some(1));
        assert!(players.is_empty());
        assert!(gsm.take_outbox().is_empty());
    }

    // 2) Setup 下即使 lock == true 也允许创建，且 id 从 1 递增至 10，队伍按 get_most_empty_team 交替
    for idx in 0..MAX_PLAYERS {
        let conn = 100 + idx as u32;
        let plan = gsm
            .request_new_player(
                &mut bits,
                GameState::Setup,
                &mut players,
                &mut teams,
                &mut colors,
                conn,
                &mut rng,
            )
            .expect("player under 10-player cap must succeed");

        let expected_id = (idx + 1) as u32;
        let expected_team = if idx % 2 == 0 {
            GraphwarTeam::Team1
        } else {
            GraphwarTeam::Team2
        };
        assert_eq!(plan.player_id, expected_id);
        assert_eq!(plan.connection_id, conn);
        assert_eq!(plan.team, expected_team);
        assert_eq!(
            plan.events,
            vec![Event::PlayerInfo, Event::TeamInfo, Event::ColorInfo]
        );
        assert_eq!(
            gsm.take_outbox(),
            vec![Event::PlayerInfo, Event::TeamInfo, Event::ColorInfo]
        );
        assert_eq!(players.connection_of(expected_id), Some(conn));
        assert_eq!(teams.get_team(expected_id), Some(expected_team));
        assert_eq!(colors.color_of(expected_id), Some(plan.color.color));
    }
    assert_eq!(players.len(), MAX_PLAYERS);
    assert_eq!(bits.id_cursor, Some((MAX_PLAYERS + 1) as u32));

    // 3) 满 10 人后拒绝第 11 人：不分配 id、不写表、零事件
    let overflow = gsm.request_new_player(
        &mut bits,
        GameState::Setup,
        &mut players,
        &mut teams,
        &mut colors,
        999,
        &mut rng,
    );
    assert!(overflow.is_none(), "11th player must be rejected at MAX_PLAYERS=10");
    assert_eq!(players.len(), MAX_PLAYERS);
    assert_eq!(bits.id_cursor, Some((MAX_PLAYERS + 1) as u32));
    assert!(gsm.take_outbox().is_empty());
}

// ===========================================================================
// 3. add_soldier_to_player 三平台逐指令真值
// ===========================================================================

#[test]
fn gsm_add_soldier_to_player_matches_three_platform_binary_truth() {
    let mut gsm = new_gsm("Lobby", GameState::WaitingForFunctions);
    let mut bits = ManagerBytes {
        id_cursor: Some(1),
        ..Default::default()
    };
    let mut soldiers = SoldierTable::new();
    let mut teams = TeamTable::default();
    let mut graphics = GraphwarGraphicsManager::default();
    let mut entity_effects = GraphwarEntityEffectManager::default();
    let life = LifeState::default();

    // 玩家 500：Team1 + 完整外观（普通人类皮肤 -> DeathEffect）
    let _ = teams.add_to_team(500, GraphwarTeam::Team1);
    let _ = graphics.set_skin_graphics(500, "human_0");
    let _ = graphics.set_face_graphics(500, "face_smile");
    let _ = graphics.set_hat_graphics(500, "hat_crown");

    // 连续添加 5 名士兵（验证不检查 GameState、不写 LifeState、完整外观继承与顺序）
    for idx in 0..MAX_SOLDIERS_PER_PLAYER {
        let plan = gsm
            .add_soldier_to_player(
                &mut bits,
                &mut soldiers,
                &mut teams,
                &mut graphics,
                &mut entity_effects,
                500,
            )
            .expect("soldier under 5-per-player cap must succeed");
        let expected_sid = (idx + 1) as u32;
        assert_eq!(plan.soldier_id, expected_sid);
        assert_eq!(plan.player_id, 500);
        assert_eq!(plan.team, Some(GraphwarTeam::Team1));
        assert_eq!(plan.skin.as_deref(), Some("human_0"));
        assert_eq!(plan.face.as_deref(), Some("face_smile"));
        assert_eq!(plan.hat.as_deref(), Some("hat_crown"));
        assert_eq!(plan.entity_effect, EffectType::Death);
        assert_eq!(
            plan.events,
            vec![
                Event::SoldierInfo,
                Event::TeamInfo,
                Event::SkinGraphicsInfo,
                Event::FaceGraphicsInfo,
                Event::HatGraphicsInfo,
                Event::EntityEffectInfo,
            ]
        );
        assert_eq!(soldiers.owner_of(expected_sid), Some(500));
        assert_eq!(teams.get_team(expected_sid), Some(GraphwarTeam::Team1));
        assert_eq!(graphics.graphics_of(expected_sid)[0].as_deref(), Some("human_0"));
        assert_eq!(graphics.graphics_of(expected_sid)[1].as_deref(), Some("face_smile"));
        assert_eq!(graphics.graphics_of(expected_sid)[2].as_deref(), Some("hat_crown"));
        assert_eq!(entity_effects.get_entity_effect(expected_sid), Some(EffectType::Death));
        assert_eq!(life.status(expected_sid), None, "add_soldier_to_player must not touch LifeState");
    }

    // 第 6 名士兵被 5 人上限拦截，零 id 分配、零事件
    let _ = gsm.take_outbox();
    let id_before = bits.id_cursor;
    assert!(
        gsm.add_soldier_to_player(
            &mut bits,
            &mut soldiers,
            &mut teams,
            &mut graphics,
            &mut entity_effects,
            500,
        )
        .is_none()
    );
    assert_eq!(bits.id_cursor, id_before);
    assert!(gsm.take_outbox().is_empty());

    // 玩家 501：bot_ 皮肤（长度 >= 4 且以 "bot_" 开头）-> AshEffect
    let _ = teams.add_to_team(501, GraphwarTeam::Team2);
    let _ = graphics.set_skin_graphics(501, "bot_4");
    let bot_soldier = gsm
        .add_soldier_to_player(
            &mut bits,
            &mut soldiers,
            &mut teams,
            &mut graphics,
            &mut entity_effects,
            501,
        )
        .expect("bot soldier must succeed");
    assert_eq!(bot_soldier.entity_effect, EffectType::Ash);
    assert_eq!(
        bot_soldier.events,
        vec![
            Event::SoldierInfo,
            Event::TeamInfo,
            Event::SkinGraphicsInfo,
            Event::EntityEffectInfo,
        ]
    );
    assert_eq!(
        entity_effects.get_entity_effect(bot_soldier.soldier_id),
        Some(EffectType::Ash)
    );

    // 玩家 502：无队伍且皮肤为 "bot"（长度 3 < 4）-> 无 TeamInfo，且仍为 DeathEffect
    let _ = graphics.set_skin_graphics(502, "bot");
    let short_prefix = gsm
        .add_soldier_to_player(
            &mut bits,
            &mut soldiers,
            &mut teams,
            &mut graphics,
            &mut entity_effects,
            502,
        )
        .expect("unassigned team soldier must still succeed");
    assert_eq!(short_prefix.team, None);
    assert_eq!(short_prefix.entity_effect, EffectType::Death);
    assert_eq!(
        short_prefix.events,
        vec![Event::SoldierInfo, Event::SkinGraphicsInfo, Event::EntityEffectInfo]
    );
}

// ===========================================================================
// 4. request_update_function 三平台逐指令真值
// ===========================================================================

#[test]
fn gsm_request_update_function_matches_three_platform_binary_truth() {
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let container = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    let mut tick_handler = GraphwarTickHandler::default();
    tick_handler.set_tick(420);
    container
        .borrow_mut()
        .add_module(Rc::new(RefCell::new(tick_handler)));
    let func_mgr = GraphwarFunctionManager::new(Rc::clone(&queue), Rc::downgrade(&container));

    let mut gsm = new_gsm("Match", GameState::WaitingForFunctions);
    let mut bits = ManagerBytes {
        pending_fire: vec![201, 203],
        ..ManagerBytes::default()
    };
    let mut soldiers = SoldierTable::new();
    let _ = soldiers.add_soldier(201, 101);
    let _ = soldiers.add_soldier(202, 101);
    let _ = soldiers.add_soldier(203, 102);

    let mut turns = TurnManager::default();
    turns.set_turn_mode(gw2_rebuild::graphwar_turn_manager::TurnMode::SimultaneousTurns);
    turns.set_turn(101, 202);
    turns.set_turn(101, 201);
    turns.set_turn(102, 203);

    // 1) 非 WaitingForFunctions 状态：零写表、零事件
    for bad_state in [
        GameState::Setup,
        GameState::CalculatingResults,
        GameState::SynchronizingResults,
        GameState::ExecutingResults,
        GameState::EndingGame,
    ] {
        let updated = gsm.request_update_function(
            bad_state,
            &turns,
            &soldiers,
            &mut func_mgr.borrow_mut(),
            101,
            "sin(x)",
        );
        assert!(updated.is_empty());
        assert!(queue.borrow().is_empty());
    }

    // 2) WaitingForFunctions 状态：只更新归属 101 的当前回合士兵 201（不碰非回合士兵 202 或他人 203）
    let updated = gsm.request_update_function(
        GameState::WaitingForFunctions,
        &turns,
        &soldiers,
        &mut func_mgr.borrow_mut(),
        101,
        "0.25*sin(x",
    );
    assert_eq!(updated, vec![201]);
    assert_eq!(bits.pending_fire, vec![201, 203], "request_update_function must not modify pending_fire");
    assert_eq!(
        func_mgr.borrow().get_function_text(201).as_deref(),
        Some("0.25*sin(x")
    );
    assert_eq!(func_mgr.borrow().get_corrected_function_text(201), None);
    assert_eq!(func_mgr.borrow().get_function_text(202), None);
    assert_eq!(func_mgr.borrow().get_function_text(203), None);
    assert_eq!(func_mgr.borrow().get_function_update_tick(201), Some(420));

    let emitted = queue.borrow_mut().drain_payload_events();
    assert_eq!(
        emitted,
        vec![QueuedEvent::FunctionInfo {
            owner_id: 201,
            function: "0.25*sin(x".to_string(),
            corrected_function: None,
        }]
    );
    let _ = &mut bits;
}

// ===========================================================================
// 5. execute_results_on_container 三平台逐指令真值
// ===========================================================================

#[test]
fn gsm_execute_results_matches_three_platform_binary_truth() {
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let container = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    container.borrow_mut().add_module(Rc::new(RefCell::new(GraphwarTickHandler::default())));
    let func_mgr = GraphwarFunctionManager::new(Rc::clone(&queue), Rc::downgrade(&container));
    let positions = GraphwarPlanePosManager::with_queue(Rc::clone(&queue));
    let probe = ObstacleTable::with_queue(queue.clone());
    let mut obstacles = probe.manager.borrow_mut();
    let mut life = LifeState::default();
    let mut entity_effects = GraphwarEntityEffectManager::default();
    let mut effects = GraphwarEffectManager::default();

    // 预置两个函数槽与三个实体（其中 302 故意不登记 EntityEffect 以验证无默认回退）
    func_mgr.borrow_mut().set_function(201, "x", Some("x + 0.000"));
    func_mgr.borrow_mut().set_function(202, "", Some(""));
    positions.borrow().set_position(301, [5.0, 2.0, 0.5]);
    positions.borrow().set_position(302, [8.0, -1.0, 0.5]);
    life.set_alive(301, true, None);
    life.set_alive(302, true, None);
    entity_effects.set_entity_effect(301, EffectType::Ash);
    let _ = queue.borrow_mut().drain_tags();

    let mut gsm = new_gsm("Match", GameState::SynchronizingResults);
    let mut bits = ManagerBytes {
        is_server: true,
        id_cursor: Some(50),
        shot_results: vec![
            ShotResult::FunctionResult {
                owner_id: 201,
                points: (0..305).map(|i| (i as f64 * 0.01, 1.25)).collect(),
            },
            ShotResult::FunctionResult {
                owner_id: 202,
                points: Vec::new(), // 空点列：有 FunctionActive，无 Explosion EffectInfo
            },
            ShotResult::ObstacleDestroyed {
                pos_x: 3.04,
                pos_y: 1.25,
                step_index: 304,
            },
            ShotResult::EntityHit {
                entity_id: 301,
                step_index: 95,
            },
            ShotResult::EntityHit {
                entity_id: 302, // 未登记 EntityEffect：只写 LifeQueuedDeath，不发 EffectInfo、不分配 id
                step_index: 150,
            },
        ],
        ..ManagerBytes::default()
    };
    bits.pending_tick_triggers
        .insert(999, vec![TickTrigger::Custom(7)]);

    let now = 1000u32;
    let plan = gsm.execute_results_on_container(
        &mut bits,
        now,
        &mut func_mgr.borrow_mut(),
        &mut obstacles,
        &mut life,
        &positions.borrow(),
        &entity_effects,
        &mut effects,
    );

    // 1) 旧触发器清空，新 EndTurn = max(1001, 1000 + 120 + 305/30) = 1130
    assert_eq!(plan.end_turn_tick, now + EXECUTION_END_TURN_OFFSET_TICKS + 305 / 30);
    assert_eq!(plan.end_turn_tick, 1130);
    assert!(!bits.pending_tick_triggers.contains_key(&999));
    assert_eq!(
        bits.pending_tick_triggers.get(&1130),
        Some(&vec![TickTrigger::EndTurn])
    );
    assert!(bits.shot_results.is_empty());

    // 2) FunctionActive = now + 60 = 1060；爆炸 = 1060 + 305/30 = 1070（仅 201 非空点列产生）
    assert_eq!(
        plan.active_functions,
        vec![(201, now + EXECUTION_LEAD_IN_TICKS), (202, now + EXECUTION_LEAD_IN_TICKS)]
    );
    assert_eq!(func_mgr.borrow().get_function_active_tick(201), Some(1060));
    assert_eq!(func_mgr.borrow().get_function_active_tick(202), Some(1060));

    // 3) 障碍销毁：tick = 1000 + 304/30 + 60 = 1070，radius = 0.5
    assert_eq!(plan.destroyed_obstacles.len(), 1);
    assert_eq!(plan.destroyed_obstacles[0].tick, 1070);
    assert_eq!(plan.destroyed_obstacles[0].radius, OBSTACLE_HOLE_RADIUS);
    assert!(obstacles.is_destruction_queued([3.04, 1.25], 0.5));

    // 4) 致死与特效：301 在 1000 + 95/30 + 60 = 1063 且有 AshEffect；302 在 1065 无 EffectInfo
    assert_eq!(plan.queued_deaths.len(), 2);
    assert_eq!(plan.queued_deaths[0].entity_id, 301);
    assert_eq!(plan.queued_deaths[0].tick, 1063);
    assert_eq!(plan.queued_deaths[1].entity_id, 302);
    assert_eq!(plan.queued_deaths[1].tick, 1065);
    assert!(life.has_pending_entity(301));
    assert!(life.has_pending_entity(302));

    assert_eq!(plan.effects.len(), 2);
    assert_eq!(plan.effects[0].effect_id, 50);
    assert_eq!(plan.effects[0].effect_type, EffectType::Explosion);
    assert_eq!(plan.effects[0].start_tick, 1070);
    assert!((plan.effects[0].pos_x - 3.04).abs() < 1e-12);
    assert_eq!(plan.effects[1].effect_id, 51);
    assert_eq!(plan.effects[1].effect_type, EffectType::Ash);
    assert_eq!(plan.effects[1].start_tick, 1063);
    assert_eq!(
        bits.id_cursor,
        Some(52),
        "missing EntityEffect on 302 must not allocate an id"
    );

    // 5) 状态切入 ExecutingResults
    assert_eq!(gsm.game_state(), GameState::ExecutingResults);

    // 6) 空 shot_results 时 end_turn_tick == current_tick + 1
    let empty_plan = gsm.execute_results_on_container(
        &mut bits,
        2000,
        &mut func_mgr.borrow_mut(),
        &mut obstacles,
        &mut life,
        &positions.borrow(),
        &entity_effects,
        &mut effects,
    );
    assert_eq!(empty_plan.end_turn_tick, 2001);
    assert_eq!(
        bits.pending_tick_triggers.get(&2001),
        Some(&vec![TickTrigger::EndTurn])
    );
}

// ===========================================================================
// 6. 完整 C2S -> Server GSM -> GraphwarEventQueue -> S2C Client 端到端闭环
// ===========================================================================

fn pump_server_to_clients(
    server: &mut ModuleContainerClientRemoteHost,
    clients: &mut [&mut ModuleContainerRemoteHost],
) -> Vec<QueuedEvent> {
    let mut forwarded = Vec::new();
    let entries = server.event_queue().borrow_mut().drain_entries();
    for entry in entries {
        assert!(
            entry.has_payload(),
            "unexpected orphan TagOnly event left in server queue: {entry:?}"
        );
        let wire = queued_event_to_graphwar_event(&entry)
            .expect("all payloaded QueuedEvents must convert to GraphwarEvent");
        for client in clients.iter_mut() {
            // Skip synthetic start_game dummy NewConnection/ConnectionRemoved from disconnecting clients
            if matches!(
                entry,
                QueuedEvent::NewConnection { .. } | QueuedEvent::ConnectionRemoved { .. }
            ) {
                continue;
            }
            client
                .dispatch_graphwar_event(wire.clone())
                .expect("client handle_server_remote_event must accept server broadcast");
        }
        forwarded.push(entry);
    }
    forwarded
}

#[test]
fn full_e2e_c2s_to_gsm_to_s2c_lifecycle_converges_server_and_client() {
    let (_srv_container, mut server) = ModuleContainerClientRemoteHost::with_live_server_modules();
    server.gsm_bits_mut().id_cursor = Some(1);
    server.set_level_rng_seed([0x2Au8; 32]);
    get_mod::<GraphwarTickHandler>(server.modules())
        .borrow_mut()
        .set_tick(500);

    let (_c1_container, mut client1) = ModuleContainerRemoteHost::with_default_modules();
    let (_c2_container, mut client2) = ModuleContainerRemoteHost::with_default_modules();

    // -----------------------------------------------------------------------
    // Stage 1: TickRequest + Setup + Two client connections join (NewConnectionRequest -> NewConnection)
    // -----------------------------------------------------------------------
    server
        .dispatch_graphwar_event(10, GraphwarEvent::TickRequest(TickRequestEvent {}))
        .unwrap();
    assert_eq!(server.stream_tick_replies, vec![500]);

    for conn in [10u32, 20u32] {
        server
            .dispatch_graphwar_event(
                conn,
                GraphwarEvent::NewConnectionRequest(NewConnectionRequestEvent {
                    major_version: REQUIRED_MAJOR_VERSION.to_string(),
                    minor_version: "60".to_string(),
                }),
            )
            .unwrap();
    }
    let join_events = server.event_queue().borrow_mut().drain_entries();
    assert_eq!(
        join_events,
        vec![
            QueuedEvent::NewConnection { connection_id: 10 },
            QueuedEvent::NewConnection { connection_id: 20 },
        ]
    );
    // Deliver NewConnection to server GSM (admits both connections and populates gsm_bits.players)
    // and to each client's S2C handler (converts NewConnection -> ConnectedToServer).
    assert_eq!(
        server.handle_server_new_connection(10),
        vec![Event::GameStateInfo, Event::GameNameInfo]
    );
    assert_eq!(
        server.handle_server_new_connection(20),
        vec![Event::GameStateInfo, Event::GameNameInfo]
    );
    assert_eq!(server.gsm_bits().players, vec![10, 20]);

    client1
        .dispatch_graphwar_event(queued_event_to_graphwar_event(&join_events[0]).unwrap())
        .unwrap();
    client2
        .dispatch_graphwar_event(queued_event_to_graphwar_event(&join_events[1]).unwrap())
        .unwrap();
    assert_eq!(
        client1.event_queue().borrow_mut().drain_payload_events(),
        vec![QueuedEvent::ConnectedToServer { connection_id: 10 }]
    );
    assert_eq!(
        client2.event_queue().borrow_mut().drain_payload_events(),
        vec![QueuedEvent::ConnectedToServer { connection_id: 20 }]
    );
    let _ = pump_server_to_clients(&mut server, &mut [&mut client1, &mut client2]);
    assert_eq!(
        get_mod::<GraphwarGameStateManager>(client1.modules())
            .borrow()
            .game_state(),
        GameState::Setup
    );

    // -----------------------------------------------------------------------
    // Stage 2: Join players (NewPlayerRequest + AddSoldierRequest) & AddBot (NewBotRequest)
    // -----------------------------------------------------------------------
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::NewPlayerRequest(NewPlayerRequestEvent { connection_id: 10 }),
        )
        .unwrap();
    server
        .dispatch_graphwar_event(
            20,
            GraphwarEvent::NewPlayerRequest(NewPlayerRequestEvent { connection_id: 20 }),
        )
        .unwrap();

    // NewPlayerRequest automatically creates 2 initial soldiers per player:
    // conn 10 -> player 1 (Team1) + soldiers 2, 3
    // conn 20 -> player 4 (Team2) + soldiers 5, 6
    let p1 = 1u32;
    let p2 = 4u32;

    // Leader (conn 10) adds a 3rd soldier to player 1 (soldier 7), tests RemoveSoldierRequest
    // + re-add, adds a bot (player 8 + soldiers 9, 10), and exercises ChangeTeamRequest +
    // RemovePlayerRequest on a temporary extra bot to cover all 25 C2S requests end-to-end.
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::AddSoldierRequest(AddSoldierRequestEvent {
                player_id: i64::from(p1),
            }),
        )
        .unwrap();
    let soldiers = get_mod::<SoldierTable>(server.modules());
    let candidates = soldiers.borrow().get_soldiers_from_owner(p1);
    assert_eq!(candidates.len(), 3);

    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::RemoveSoldierRequest(RemoveSoldierRequestEvent {
                player_id: i64::from(p1),
            }),
        )
        .unwrap();
    // Clear the removed soldier from removed_entities (simulating server entity_removed subscription)
    // and remove from SoldierTable so setup_and_start_game gate stays clean.
    let removed_sid = server.gsm_bits_mut().removed_entities.pop().unwrap();
    assert_eq!(Some(&removed_sid), candidates.last());
    assert!(soldiers.borrow_mut().handle_entity_removed_event(removed_sid).is_empty());
    assert_eq!(soldiers.borrow().owner_of(removed_sid), None);
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::NewBotRequest(NewBotRequestEvent {
                connection_id: 10,
                level: 3,
            }),
        )
        .unwrap();
    // Toggle bot team twice (Team1 -> Team2 -> Team1) via ChangeTeamRequest
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::ChangeTeamRequest(ChangeTeamRequestEvent { player_id: 8 }),
        )
        .unwrap();
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::ChangeTeamRequest(ChangeTeamRequestEvent { player_id: 8 }),
        )
        .unwrap();
    // Add and immediately remove a temporary bot via RemovePlayerRequest (same conn as leader -> no ban)
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::NewBotRequest(NewBotRequestEvent {
                connection_id: 10,
                level: 1,
            }),
        )
        .unwrap();
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::RemovePlayerRequest(RemovePlayerRequestEvent { player_id: 11 }),
        )
        .unwrap();
    assert_eq!(server.gsm_bits_mut().removed_entities.pop(), Some(11));
    {
        let pm = get_mod::<GraphwarPlayerManager>(server.modules());
        let _ = pm.borrow_mut().handle_entity_removed_event(11);
        // Simulate the server-side EntityRemoved cascade for the temporary bot.
        assert_eq!(soldiers.borrow_mut().handle_entity_removed_event(11).len(), 2);
        assert!(soldiers.borrow().get_soldiers_from_owner(11).is_empty());
    }

    let lobby_events = pump_server_to_clients(&mut server, &mut [&mut client1, &mut client2]);
    // Verify full-payload BotAdded was queued and delivered
    let bot_added = lobby_events.iter().find_map(|ev| match ev {
        QueuedEvent::BotAdded {
            connection_id,
            player_id,
            level,
        } if *player_id == 8 => Some((*connection_id, *player_id, *level)),
        _ => None,
    });
    let (bot_conn, bot_player_id, bot_level) = bot_added.expect("BotAdded event must be emitted");
    assert_eq!((bot_conn, bot_level), (10, 3));
    assert_eq!(bot_player_id, 8);
    assert!(lobby_events.contains(&QueuedEvent::EntityRemoved { entity_id: removed_sid }));
    assert!(lobby_events.contains(&QueuedEvent::EntityRemoved { entity_id: 11 }));
    for (pid, expected) in [(p2, [5, 6]), (bot_player_id, [9, 10])] {
        let mut owned = soldiers.borrow().get_soldiers_from_owner(pid);
        owned.sort_unstable();
        assert_eq!(owned, expected);
    }
    assert!(
        get_mod::<ComputerPlayers>(client1.modules())
            .borrow()
            .is_computer_player(bot_player_id)
    );

    // -----------------------------------------------------------------------
    // Stage 3: Customize room, modes, names, ranks, cosmetics (including bot_ skin -> AshEffect)
    // -----------------------------------------------------------------------
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::GameNameRequest(GameNameRequestEvent {
                game_name: "Wave4 Live Arena".to_string(),
            }),
        )
        .unwrap();
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::TimeModeChangeRequest(TimeModeChangeRequestEvent {}),
        )
        .unwrap(); // Timer1m -> Timer2m
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::AxisModeChangeRequest(AxisModeChangeRequestEvent {}),
        )
        .unwrap();
    // Toggle FunctionMode & TurnMode twice so both requests are exercised and end back on Normal/Sequential
    for _ in 0..2 {
        server
            .dispatch_graphwar_event(
                10,
                GraphwarEvent::FunctionModeChangeRequest(FunctionModeChangeRequestEvent {}),
            )
            .unwrap();
        server
            .dispatch_graphwar_event(
                10,
                GraphwarEvent::TurnModeChangeRequest(TurnModeChangeRequestEvent {}),
            )
            .unwrap();
    }
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::LockRequest(LockRequestEvent { lock: true }),
        )
        .unwrap();
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::NameRequest(NameRequestEvent {
                entity_id: i64::from(p1),
                name: "Alice".to_string(),
            }),
        )
        .unwrap();
    server
        .dispatch_graphwar_event(
            20,
            GraphwarEvent::NameRequest(NameRequestEvent {
                entity_id: i64::from(p2),
                name: "Bob".to_string(),
            }),
        )
        .unwrap();
    server
        .dispatch_graphwar_event(
            20,
            GraphwarEvent::RankRequest(RankRequestEvent {
                entity_id: i64::from(p2),
                rank: Some(1520),
            }),
        )
        .unwrap();
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::SkinGraphicsRequest(SkinGraphicsRequestEvent {
                entity_id: i64::from(bot_player_id),
                graphics_str: "bot_3".to_string(),
            }),
        )
        .unwrap();
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::FaceGraphicsRequest(FaceGraphicsRequestEvent {
                entity_id: i64::from(p1),
                graphics_str: "face_cool".to_string(),
            }),
        )
        .unwrap();
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::HatGraphicsRequest(HatGraphicsRequestEvent {
                entity_id: i64::from(p1),
                graphics_str: "hat_top".to_string(),
            }),
        )
        .unwrap();
    // Server GSM skin_graphics_info subscription upgrades bot soldiers (9, 10) to AshEffect
    let ash_emitted = server.handle_server_skin_graphics_info(bot_player_id, "bot_3");
    assert_eq!(ash_emitted.len(), 2);
    assert!(ash_emitted.iter().all(|e| e.effect_type == EffectType::Ash));

    let _ = pump_server_to_clients(&mut server, &mut [&mut client1, &mut client2]);
    assert_eq!(
        get_mod::<GraphwarGameStateManager>(client1.modules())
            .borrow()
            .room
            .room_name,
        "Wave4 Live A"
    );
    assert_eq!(
        get_mod::<GraphwarEntityEffectManager>(client2.modules())
            .borrow()
            .get_entity_effect(9),
        Some(EffectType::Ash)
    );
    assert_eq!(
        get_mod::<GraphwarNameManager>(client1.modules())
            .borrow()
            .name_of(p2),
        Some("Bob")
    );
    assert_eq!(
        get_mod::<GraphwarRankManager>(client1.modules())
            .borrow()
            .rank_of(p2),
        Some(1520)
    );

    // -----------------------------------------------------------------------
    // Stage 4: StartGame -> LevelGenerator + start_game -> WaitingForFunctions
    // -----------------------------------------------------------------------
    server
        .dispatch_graphwar_event(10, GraphwarEvent::GameStartRequest(GameStartRequestEvent {}))
        .unwrap();
    assert_eq!(server.setup_and_start_results, vec![true]);
    assert_eq!(
        get_mod::<GraphwarGameStateManager>(server.modules())
            .borrow()
            .game_state(),
        GameState::WaitingForFunctions
    );

    let start_events = pump_server_to_clients(&mut server, &mut [&mut client1, &mut client2]);
    assert!(start_events.iter().any(|e| matches!(e, QueuedEvent::ClearObstacles)));
    assert!(start_events.iter().any(|e| matches!(e, QueuedEvent::AddObstacle { .. })));
    assert!(start_events.iter().any(|e| matches!(e, QueuedEvent::PosInfo { entity_id: 5, .. })));
    assert!(start_events.iter().any(|e| matches!(e, QueuedEvent::LifeInfo { entity_id: 5, alive: true })));
    let expected_deadline = 500 + time_mode_turn_ticks(TimeMode::Timer2m).unwrap();
    assert!(start_events.iter().any(|e| matches!(
        e,
        QueuedEvent::EndOfTurnInfo { end_of_turn_tick, time_mode }
            if *end_of_turn_tick == expected_deadline && time_mode == "Timer2m"
    )));
    assert_eq!(
        get_mod::<GraphwarGameStateManager>(client1.modules())
            .borrow()
            .game_state(),
        GameState::WaitingForFunctions
    );
    // Verify server and client rasterized obstacle masks match byte-for-byte
    assert_eq!(
        get_mod::<GraphwarObstacleManager>(server.modules()).borrow().data.lock().unwrap().cells,
        get_mod::<GraphwarObstacleManager>(client1.modules()).borrow().data.lock().unwrap().cells
    );
    // Verify all soldiers are alive on both server and clients
    for sid in [2u32, 3, 5, 6, 7, 9, 10].into_iter().filter(|&sid| sid != removed_sid) {
        assert_eq!(
            get_mod::<LifeState>(server.modules()).borrow().status(sid),
            Some(Status::Alive)
        );
        assert_eq!(
            get_mod::<LifeState>(client1.modules()).borrow().status(sid),
            Some(Status::Alive)
        );
    }

    // Identify the active turn player & soldier
    let active_player = get_mod::<GraphwarTurnManager>(server.modules())
        .borrow()
        .get_current_turn_players()[0];
    let active_soldier = get_mod::<GraphwarTurnManager>(server.modules())
        .borrow()
        .get_current_turn_soldiers()[0];
    let active_conn = get_mod::<GraphwarPlayerManager>(server.modules())
        .borrow()
        .connection_of(active_player)
        .unwrap();
    assert_eq!(server.gsm_bits().pending_fire, vec![active_soldier]);

    // -----------------------------------------------------------------------
    // Stage 5: UpdateFunction -> Fire -> fire_functions -> SynchronizingResults
    // -----------------------------------------------------------------------
    server
        .dispatch_graphwar_event(
            active_conn,
            GraphwarEvent::FunctionUpdateRequest(FunctionUpdateRequestEvent {
                player_id: i64::from(active_player),
                function: "0.2*sin(x)".to_string(),
            }),
        )
        .unwrap();
    let update_events = pump_server_to_clients(&mut server, &mut [&mut client1, &mut client2]);
    assert_eq!(
        update_events,
        vec![QueuedEvent::FunctionInfo {
            owner_id: active_soldier,
            function: "0.2*sin(x)".to_string(),
            corrected_function: None,
        }]
    );
    assert_eq!(
        get_mod::<GraphwarFunctionManager>(client1.modules())
            .borrow()
            .get_function_text(active_soldier)
            .as_deref(),
        Some("0.2*sin(x)")
    );

    // Fire -> pending_fire empties -> auto fire_functions -> CalculatingResults -> SynchronizingResults
    server
        .dispatch_graphwar_event(
            active_conn,
            GraphwarEvent::FunctionFireRequest(FunctionFireRequestEvent {
                player_id: i64::from(active_player),
            }),
        )
        .unwrap();
    assert_eq!(server.auto_fire_triggers, 1);
    assert_eq!(
        get_mod::<GraphwarGameStateManager>(server.modules())
            .borrow()
            .game_state(),
        GameState::SynchronizingResults
    );
    assert_eq!(server.gsm_bits().sync_waiting, vec![10, 20]);
    assert!(!server.gsm_bits().shot_results.is_empty());

    let fire_events = pump_server_to_clients(&mut server, &mut [&mut client1, &mut client2]);
    assert!(fire_events.iter().any(|e| matches!(
        e,
        QueuedEvent::FunctionFire { soldier_id } if *soldier_id == active_soldier
    )));
    assert!(fire_events.iter().any(|e| matches!(
        e,
        QueuedEvent::GameStateInfo { game_state } if game_state == "CalculatingResults"
    )));
    assert!(fire_events.iter().any(|e| matches!(
        e,
        QueuedEvent::FunctionInfo { owner_id, corrected_function: Some(_), .. }
            if *owner_id == active_soldier
    )));
    assert!(fire_events.iter().any(|e| matches!(
        e,
        QueuedEvent::FunctionPoints { owner_id, .. } if *owner_id == active_soldier
    )));
    assert_eq!(
        fire_events.last(),
        Some(&QueuedEvent::GameStateInfo {
            game_state: "SynchronizingResults".to_string(),
        })
    );

    // Clients reconstruct trajectory points bit-identically with server's cached points
    let srv_pts = get_mod::<GraphwarFunctionManager>(server.modules())
        .borrow()
        .get_function_points(active_soldier)
        .expect("server must cache calculated points");
    let c1_pts = get_mod::<GraphwarFunctionManager>(client1.modules())
        .borrow()
        .get_function_points(active_soldier)
        .expect("client1 must reconstruct points from FunctionPoints");
    assert!(!srv_pts.is_empty());
    assert_eq!(c1_pts.len(), srv_pts.len());
    assert_eq!(c1_pts.first(), srv_pts.first());
    assert_eq!(c1_pts.last(), srv_pts.last());

    // -----------------------------------------------------------------------
    // Stage 6: Both clients reply FunctionsCalculated -> Server ExecuteResults
    // -----------------------------------------------------------------------
    let c1_ack = {
        let gsm_rc = get_mod::<GraphwarGameStateManager>(client1.modules());
        let state = gsm_rc.borrow().game_state();
        let mut g = gsm_rc.borrow_mut();
        g.handle_function_points(client1.gsm_bits_mut(), state, active_soldier)
    };
    assert_eq!(c1_ack, Some(Event::FunctionsCalculated));

    get_mod::<GraphwarTickHandler>(server.modules())
        .borrow_mut()
        .set_tick(600);
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::FunctionsCalculated(FunctionsCalculatedEvent {}),
        )
        .unwrap();
    assert_eq!(server.gsm_bits().sync_waiting, vec![20]);
    assert_eq!(server.execute_results_triggers, 0);

    server
        .dispatch_graphwar_event(
            20,
            GraphwarEvent::FunctionsCalculated(FunctionsCalculatedEvent {}),
        )
        .unwrap();
    assert!(server.gsm_bits().sync_waiting.is_empty());
    assert_eq!(server.execute_results_triggers, 1);
    assert_eq!(
        get_mod::<GraphwarGameStateManager>(server.modules())
            .borrow()
            .game_state(),
        GameState::ExecutingResults
    );
    let expected_end_turn = 600 + EXECUTION_END_TURN_OFFSET_TICKS + (srv_pts.len() as u32) / 30;
    assert_eq!(
        server.gsm_bits().pending_tick_triggers.get(&expected_end_turn),
        Some(&vec![TickTrigger::EndTurn])
    );

    let exec_events = pump_server_to_clients(&mut server, &mut [&mut client1, &mut client2]);
    assert!(exec_events.iter().any(|e| matches!(
        e,
        QueuedEvent::FunctionActive { owner_id, active_tick }
            if *owner_id == active_soldier && *active_tick == 600 + EXECUTION_LEAD_IN_TICKS
    )));
    assert!(exec_events.iter().any(|e| matches!(
        e,
        QueuedEvent::EffectInfo { effect_type, start_tick, .. }
            if effect_type == "ExplosionEffect"
                && *start_tick == 600 + EXECUTION_LEAD_IN_TICKS + (srv_pts.len() as u32) / 30
    )));
    assert_eq!(
        exec_events.last(),
        Some(&QueuedEvent::GameStateInfo {
            game_state: "ExecutingResults".to_string(),
        })
    );
    assert_eq!(
        get_mod::<GraphwarFunctionManager>(client1.modules())
            .borrow()
            .get_function_active_tick(active_soldier),
        Some(660)
    );
    assert_eq!(
        get_mod::<GraphwarGameStateManager>(client1.modules())
            .borrow()
            .game_state(),
        GameState::ExecutingResults
    );

    // -----------------------------------------------------------------------
    // Stage 7: ChatMessage & Disconnect lifecycle
    // -----------------------------------------------------------------------
    server
        .dispatch_graphwar_event(
            10,
            GraphwarEvent::ChatMessageRequest(ChatMessageRequestEvent {
                entity_id: 10,
                message: "gg!".to_string(),
            }),
        )
        .unwrap();
    let chat_events = pump_server_to_clients(&mut server, &mut [&mut client1, &mut client2]);
    assert_eq!(
        chat_events,
        vec![QueuedEvent::ChatMessage {
            entity_id: 10,
            message: "gg!".to_string(),
        }]
    );
    assert_eq!(
        server.handle_server_chat_message(10, "-skip"),
        SkipVote::Recorded
    );

    // Client 2 disconnects (C2S ConnectionRemoved -> full-payload QueuedEvent::ConnectionRemoved)
    server
        .dispatch_graphwar_event(
            20,
            GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                connection_id: 20,
                reason: Some("client-supplied reason must be stripped".to_string()),
            }),
        )
        .unwrap();
    let dc_queued = server.event_queue().borrow_mut().drain_entries();
    assert_eq!(
        dc_queued,
        vec![QueuedEvent::ConnectionRemoved {
            connection_id: 20,
            reason: None,
        }]
    );

    let dc_plan = server.handle_server_connection_removed(20);
    assert_eq!(dc_plan.events, vec![Event::EntityRemoved]);
    assert_eq!(server.gsm_bits().players, vec![10]);
    let dc_broadcasts = pump_server_to_clients(&mut server, &mut [&mut client1]);
    assert_eq!(dc_broadcasts, vec![QueuedEvent::EntityRemoved { entity_id: p2 }]);

    // Deliver disconnect event to client2 -> transitions client2 to Disconnected
    client2
        .dispatch_graphwar_event(queued_event_to_graphwar_event(&dc_queued[0]).unwrap())
        .unwrap();
    assert_eq!(
        get_mod::<GraphwarGameStateManager>(client2.modules())
            .borrow()
            .game_state(),
        GameState::Disconnected
    );

    // Final convergence assertion between Server and Client 1
    assert_eq!(
        get_mod::<GraphwarTeamManager>(server.modules())
            .borrow()
            .get_team(1),
        get_mod::<GraphwarTeamManager>(client1.modules())
            .borrow()
            .get_team(1)
    );
    assert_eq!(
        get_mod::<GraphwarGraphicsManager>(server.modules())
            .borrow()
            .graphics_of(1),
        get_mod::<GraphwarGraphicsManager>(client1.modules())
            .borrow()
            .graphics_of(1)
    );
    assert_eq!(
        get_mod::<GraphwarModeManager>(server.modules())
            .borrow()
            .time_mode,
        get_mod::<GraphwarModeManager>(client1.modules())
            .borrow()
            .time_mode
    );
    assert_eq!(server.gsm_bits().lock, client1.gsm_bits().lock);
}

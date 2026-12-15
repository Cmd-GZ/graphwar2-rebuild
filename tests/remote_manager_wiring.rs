//! 端到端集成测试：通过真实 `GraphwarModuleContainer` + 19 个真实 Rust 管理器 + 共享
//! `GraphwarEventQueue`（[`ModuleContainerRemoteHost`]）驱动
//! `GraphwarRemoteEventHandler::handle_server_remote_event`，覆盖全部 41 个显式下行判别值、
//! 全部守卫边界、真实线格式 JSON 解码与全部 33 个默认未处理判别值。

use gw2_rebuild::graphwar_game_state_manager::GraphwarGameResult;
use std::collections::BTreeSet;

#[path = "support/event_sample.rs"]
mod event_sample;
use event_sample::event_sample;

use gw2_rebuild::events::{ALL_VARIANTS, Event};
use gw2_rebuild::game::GraphwarGameStateManager;
use gw2_rebuild::graphwar_color_manager::{GraphwarColor, GraphwarColorManager};
use gw2_rebuild::graphwar_computer_player_manager::{
    BOT_NAMES, BOT_STATE_READY, ComputerPlayers,
};
use gw2_rebuild::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_graphics_manager::{GraphwarGraphicsManager, GraphicsKind};
use gw2_rebuild::graphwar_life_manager::LifeState;
use gw2_rebuild::graphwar_mode_manager::{
    AxisMode, FunctionMode, GraphwarModeManager, TimeMode,
};
use gw2_rebuild::graphwar_name_manager::GraphwarNameManager;
use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_rank_manager::GraphwarRankManager;
use gw2_rebuild::graphwar_remote_event_handler::{
    EXPLICIT_SERVER_TAGS, GraphwarRemoteEventHandler, ModuleContainerRemoteHost,
};
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::{GraphwarTurnManager, TurnMode};
use gw2_rebuild::turnstate::GameState;

fn dispatch(host: &mut ModuleContainerRemoteHost, ev: GraphwarEvent, covered: &mut BTreeSet<u16>) {
    covered.insert(ev.wire_tag());
    GraphwarRemoteEventHandler::dispatch_server_response(ev, host);
}

#[test]
fn all_41_explicit_server_tags_wire_end_to_end_into_real_managers_and_queue() {
    let (container, mut host) = ModuleContainerRemoteHost::with_default_modules();
    host.set_bot_name_index(4); // "Multivac"
    let mut covered = BTreeSet::new();

    assert!(!host.game_state_manager().borrow().is_server);
    assert_eq!(
        host.game_state_manager().borrow().state,
        gw2_rebuild::turnstate::GameState::Connecting
    );

    // 1) tag 5 NewConnection -> remaps to tag 7 ConnectedToServer on GraphwarEventQueue
    dispatch(
        &mut host,
        GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 228 }),
        &mut covered,
    );
    let ev_conn = host.event_queue().borrow_mut().get_event();
    assert_eq!(
        ev_conn,
        Some(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 228 }))
    );
    // Verify the queued event retains its full body.
    assert!(matches!(
        ev_conn,
        Some(GraphwarEvent::ConnectedToServer(e)) if e.connection_id == 228
    ));

    // 2) tag 29 GameNameInfo + tag 30 GameStateInfo + tag 69 LockInfo
    dispatch(
        &mut host,
        GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent { game_name: "gw2-live".into() }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GameState::Setup }),
        &mut covered,
    );
    dispatch(&mut host, GraphwarEvent::LockInfo(ge::LockInfoEvent { lock: true }), &mut covered);
    {
        let gsm = container.borrow().get_module::<GraphwarGameStateManager>().unwrap();
        assert_eq!(gsm.borrow().game_name, "gw2-live");
        assert_eq!(gsm.borrow().game_state(), GameState::Setup);
    }
    assert!(host.game_state_manager().borrow().lock);
    assert_eq!(
        host.event_queue().borrow_mut().drain_entries(),
        vec![
            GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent { game_name: "gw2-live".into() }),
            GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GameState::Setup }),
            GraphwarEvent::LockInfo(ge::LockInfoEvent { lock: true }),
        ]
    );

    // 3) tag 2 TickReply in Setup updates TickHandler::current_tick
    dispatch(&mut host, GraphwarEvent::TickReply(ge::TickReplyEvent { current_tick: 1200 }), &mut covered);
    {
        let th = container.borrow().get_module::<GraphwarTickHandler>().unwrap();
        assert_eq!(th.borrow().current_tick(), 1200);
    }
    assert!(host.event_queue().borrow().is_empty());

    // 4) tag 10 BotAdded -> ComputerPlayers keyed by player_id (NOT connection_id) + 5 requests
    dispatch(
        &mut host,
        GraphwarEvent::BotAdded(ge::BotAddedEvent { connection_id: 228, player_id: 232, level: 26 }),
        &mut covered,
    );
    {
        let bots = container.borrow().get_module::<ComputerPlayers>().unwrap();
        let bots = bots.borrow();
        assert!(bots.is_computer_player(232));
        assert!(!bots.is_computer_player(228));
        let data = bots.get(232).expect("bot registered under player_id");
        assert_eq!(data.state(), BOT_STATE_READY);
        assert_eq!(data.params.level, 26);
        assert_eq!(data.params.elite_count, 40);
        assert_eq!(data.params.per_slot_individuals, 5);
        assert_eq!(data.params.limit, 15);
    }
    let bot_events = host.event_queue().borrow_mut().drain_entries();
    assert_eq!(bot_events.len(), 5);
    assert_eq!(
        bot_events[0],
        GraphwarEvent::NameRequest(ge::NameRequestEvent { entity_id: 232, name: BOT_NAMES[4].into() })
    );
    assert_eq!(
        bot_events[1],
        GraphwarEvent::SkinGraphicsRequest(ge::SkinGraphicsRequestEvent {
            entity_id: 232,
            graphics_str: "bot_3".into(),
        })
    );
    assert_eq!(
        bot_events[4],
        GraphwarEvent::RankRequest(ge::RankRequestEvent { entity_id: 232, rank: None })
    );

    // 5) tag 13 PlayerInfo + tag 15 SoldierInfo + tag 23 TargetInfo + tag 24 TeamInfo + tag 25 RemoveTeam
    dispatch(
        &mut host,
        GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent { player_id: 229, connection_id: 228 }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent { soldier_id: 230, player_id: 229 }),
        &mut covered,
    );
    dispatch(&mut host, GraphwarEvent::TargetInfo(ge::TargetInfoEvent { target_id: 235 }), &mut covered);
    dispatch(
        &mut host,
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent { entity_id: 230, team: GraphwarTeam::Team1 }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent { entity_id: 231, team: GraphwarTeam::Team2 }),
        &mut covered,
    );
    dispatch(&mut host, GraphwarEvent::RemoveTeam(ge::RemoveTeamEvent { entity_id: 231 }), &mut covered);
    {
        let pm = container.borrow().get_module::<GraphwarPlayerManager>().unwrap();
        assert_eq!(pm.borrow().get_player_connection_id(229), Some(228));
        assert!(GraphwarRemoteEventHandler::is_leader(host.modules(), 228));

        let sm = container.borrow().get_module::<SoldierTable>().unwrap();
        assert_eq!(sm.borrow().get_soldier_owner(230), Some(229));

        let tgt = container.borrow().get_module::<GraphwarTargetManager>().unwrap();
        assert!(tgt.borrow().contains(235));

        let tm = container.borrow().get_module::<GraphwarTeamManager>().unwrap();
        assert_eq!(tm.borrow().get_team(230), Some(GraphwarTeam::Team1));
        assert_eq!(tm.borrow().get_team(231), None);
    }
    let _ = host.event_queue().borrow_mut().drain_entries();

    // 6) tag 26 PosInfo -> GraphwarPlanePosManager + queued GraphwarEvent::PosInfo
    dispatch(
        &mut host,
        GraphwarEvent::PosInfo(ge::PosInfoEvent { entity_id: 230, pos_x: -5.25, pos_y: -2.5, radius: 0.5 }),
        &mut covered,
    );
    {
        let pos = container.borrow().get_module::<GraphwarPlanePosManager>().unwrap();
        assert_eq!(pos.borrow().get_position(230), Some([-5.25, -2.5, 0.5].into()));
    }
    let pos_events = host.event_queue().borrow_mut().drain_entries();
    assert_eq!(
        pos_events,
        vec![GraphwarEvent::PosInfo(ge::PosInfoEvent {
            entity_id: 230,
            pos_x: -5.25,
            pos_y: -2.5,
            radius: 0.5,
        })]
    );
    assert!(
        host.event_queue().borrow().is_empty(),
        "exactly one PosInfo per update"
    );
    assert!(matches!(
        &pos_events[0],
        GraphwarEvent::PosInfo(e)
            if e.entity_id == 230 && e.pos_x == -5.25 && e.pos_y == -2.5 && e.radius == 0.5
    ));

    // 7) tag 27 LifeInfo + tag 28 LifeQueuedDeath
    dispatch(
        &mut host,
        GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id: 230, alive: true }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id: 231, alive: false }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::LifeQueuedDeath(ge::LifeQueuedDeathEvent { entity_id: 230, tick: 1500 }),
        &mut covered,
    );
    {
        let life = container.borrow().get_module::<LifeState>().unwrap();
        let life = life.borrow();
        assert_eq!(life.get_alive(230), Some(true));
        assert_eq!(life.get_death_tick(230), None);
        assert!(life.is_death_queued(230));
        assert_eq!(life.get_alive(231), Some(false));
        assert_eq!(life.get_death_tick(231), Some(1200));
    }
    let _ = host.event_queue().borrow_mut().drain_entries();

    // 8) tag 45 AxisModeInfo, tag 46 FunctionModeInfo, tag 47 TurnModeInfo, tag 48 TimeModeInfo,
    //    tag 43 TurnInfo, tag 49 EndOfTurnInfo
    dispatch(
        &mut host,
        GraphwarEvent::AxisModeInfo(ge::AxisModeInfoEvent { axis_mode: AxisMode::EveryUnit }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent {
            function_mode: FunctionMode::NormalFunction,
        }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent { turn_mode: TurnMode::SimultaneousTurns }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::TimeModeInfo(ge::TimeModeInfoEvent { time_mode: TimeMode::Timer2m }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::TurnInfo(ge::TurnInfoEvent { player_id: 229, soldier_id: 230 }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::EndOfTurnInfo(ge::EndOfTurnInfoEvent {
            end_of_turn_tick: 8400,
            time_mode: TimeMode::Timer2m,
        }),
        &mut covered,
    );
    {
        let mm = container.borrow().get_module::<GraphwarModeManager>().unwrap();
        assert_eq!(mm.borrow().get_axis_mode(), AxisMode::EveryUnit);
        assert_eq!(mm.borrow().get_function_mode(), FunctionMode::NormalFunction);
        assert_eq!(mm.borrow().get_time_mode(), TimeMode::Timer2m);

        let tm = container.borrow().get_module::<GraphwarTurnManager>().unwrap();
        assert_eq!(tm.borrow().get_turn_mode(), TurnMode::SimultaneousTurns);
        assert_eq!(tm.borrow().get_current_turn_players(), [229]);
        assert_eq!(tm.borrow().end_of_turn_payload(), (8400, 1));
    }
    let _ = host.event_queue().borrow_mut().drain_entries();

    // 9) tag 33 FunctionFire, tag 35 FunctionInfo, tag 37 FunctionPoints, tag 36 FunctionActive
    host.game_state_manager().borrow_mut().pending_fire = vec![230, 231, 230];
    dispatch(&mut host, GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: 230 }), &mut covered);
    assert_eq!(host.game_state_manager().borrow().pending_fire, vec![231]);
    assert_eq!(
        host.event_queue().borrow_mut().drain_entries(),
        vec![GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: 230 })]
    );

    dispatch(
        &mut host,
        GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 230,
            function: "0".into(),
            corrected_function: Some("0".into()),
        }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
            owner_id: 230,
            start_x: -5.0,
            start_y: 0.0,
            end_x: 1.0,
        }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::FunctionActive(ge::FunctionActiveEvent { owner_id: 230, active_tick: 1210 }),
        &mut covered,
    );
    {
        let fm = container.borrow().get_module::<GraphwarFunctionManager>().unwrap();
        let fm = fm.borrow();
        assert_eq!(fm.get_function_text(230).as_deref(), Some("0"));
        assert_eq!(fm.get_corrected_function_text(230).as_deref(), Some("0"));
        assert_eq!(fm.get_function_update_tick(230), Some(1200));
        assert_eq!(fm.get_function_active_tick(230), Some(1210));
        let pts = fm.get_function_points(230).expect("clipped points stored");
        assert!(pts.len() >= 500, "expected ~601 samples along [-5, 1], got {}", pts.len());
        assert!(pts.iter().all(|&(x, _)| (-5.0..=1.0).contains(&x)));
        assert_eq!(fm.get_active_functions_on_tick(1211), vec![230]);
        assert_eq!(fm.get_active_functions_on_tick_no_fade(1211), vec![230]);
        assert_eq!(fm.get_function_fade_on_tick(230, 1211), 1.0);
    }
    let fn_events = host.event_queue().borrow_mut().drain_entries();
    assert_eq!(fn_events.len(), 3);
    assert_eq!(
        fn_events[0],
        GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 230,
            function: "0".into(),
            corrected_function: Some("0".into()),
        })
    );
    assert!(matches!(
        fn_events[1],
        GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent { owner_id: 230, .. })
    ));
    assert_eq!(
        fn_events[2],
        GraphwarEvent::FunctionActive(ge::FunctionActiveEvent { owner_id: 230, active_tick: 1210 })
    );

    // 10) tag 39 ClearObstacles, tag 40 AddObstacle, tag 41 DestroyObstacle, tag 42 QueueDestroyObstacle
    dispatch(&mut host, GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}), &mut covered);
    dispatch(
        &mut host,
        GraphwarEvent::AddObstacle(ge::AddObstacleEvent { pos_x: 2.0, pos_y: 1.0, radius: 3.0 }),
        &mut covered,
    );
    {
        let om = container.borrow().get_module::<GraphwarObstacleManager>().unwrap();
        assert!(om.borrow().is_obstacle([2.0, 1.0]));
    }
    dispatch(
        &mut host,
        GraphwarEvent::DestroyObstacle(ge::DestroyObstacleEvent { pos_x: 2.0, pos_y: 1.0, radius: 1.0 }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::QueueDestroyObstacle(ge::QueueDestroyObstacleEvent {
            pos_x: 2.0,
            pos_y: 2.5,
            radius: 0.5,
            tick: 1400,
        }),
        &mut covered,
    );
    {
        let om = container.borrow().get_module::<GraphwarObstacleManager>().unwrap();
        assert!(!om.borrow().is_obstacle([2.0, 1.0]));
        assert!(om.borrow().is_destruction_queued([2.0, 2.5], 0.5));
    }
    let _ = host.event_queue().borrow_mut().drain_entries();

    // 11) tag 44 EffectInfo
    dispatch(
        &mut host,
        GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
            effect_id: 400,
            pos_x: 2.0,
            pos_y: 1.0,
            effect_type: EffectType::Explosion,
            start_tick: 1250,
        }),
        &mut covered,
    );
    {
        let em = container.borrow().get_module::<GraphwarEffectManager>().unwrap();
        let d = em.borrow().get_effect(400).copied().expect("effect stored");
        assert_eq!(d.effect_type, EffectType::Explosion);
        assert_eq!(d.start_tick, 1250);
    }

    // 12) tag 51/53/55 Skin/Face/HatGraphicsInfo + tag 56 EntityEffectInfo
    //     Note: SkinGraphicsInfo("bot_0") writes ONLY GraphicsManager, NOT EntityEffectManager!
    dispatch(
        &mut host,
        GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
            entity_id: 230,
            graphics_str: "bot_0".into(),
        }),
        &mut covered,
    );
    {
        let eem = container.borrow().get_module::<GraphwarEntityEffectManager>().unwrap();
        assert_eq!(eem.borrow().get_entity_effect(230), None);
    }
    dispatch(
        &mut host,
        GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent {
            entity_id: 230,
            graphics_str: "asian".into(),
        }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent {
            entity_id: 230,
            graphics_str: "asian_hat".into(),
        }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent {
            entity_id: 230,
            effect_type: EffectType::Ash,
        }),
        &mut covered,
    );
    {
        let gm = container.borrow().get_module::<GraphwarGraphicsManager>().unwrap();
        assert_eq!(gm.borrow().table(GraphicsKind::Skin).get(&230).map(String::as_str), Some("bot_0"));
        assert_eq!(gm.borrow().table(GraphicsKind::Face).get(&230).map(String::as_str), Some("asian"));
        assert_eq!(gm.borrow().table(GraphicsKind::Hat).get(&230).map(String::as_str), Some("asian_hat"));

        let eem = container.borrow().get_module::<GraphwarEntityEffectManager>().unwrap();
        assert_eq!(eem.borrow().get_entity_effect(230), Some(EffectType::Ash));
    }

    // 13) tag 57 TurnLimitInfo + tag 58 TurnCountInfo
    let _ = host.event_queue().borrow_mut().drain_entries();
    dispatch(
        &mut host,
        GraphwarEvent::TurnLimitInfo(ge::TurnLimitInfoEvent { turn_limit: Some(10) }),
        &mut covered,
    );
    dispatch(&mut host, GraphwarEvent::TurnCountInfo(ge::TurnCountInfoEvent { turn_count: 3 }), &mut covered);
    {
        let gsm = container.borrow().get_module::<GraphwarGameStateManager>().unwrap();
        assert_eq!(gsm.borrow().turn_limit_opt(), Some(10));
        assert_eq!(gsm.borrow().turn_count_u32(), 3);
    }
    assert_eq!(
        host.event_queue().borrow_mut().drain_entries(),
        vec![
            GraphwarEvent::TurnLimitInfo(ge::TurnLimitInfoEvent { turn_limit: Some(10) }),
            GraphwarEvent::TurnCountInfo(ge::TurnCountInfoEvent { turn_count: 3 }),
        ]
    );

    // 14) tag 60 NameInfo + tag 61 ColorInfo + tag 67 RankInfo
    dispatch(
        &mut host,
        GraphwarEvent::NameInfo(ge::NameInfoEvent { entity_id: 229, name: "cmdgz".into() }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::ColorInfo(ge::ColorInfoEvent {
            entity_id: 229,
            color: GraphwarColor::new(125, 104, 0),
        }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::RankInfo(ge::RankInfoEvent { entity_id: 229, rank: Some(1500) }),
        &mut covered,
    );
    {
        let nm = container.borrow().get_module::<GraphwarNameManager>().unwrap();
        assert_eq!(nm.borrow().get_name(229).as_deref(), Some("cmdgz"));

        let cm = container.borrow().get_module::<GraphwarColorManager>().unwrap();
        assert_eq!(cm.borrow().get_color(229).copied(), Some(GraphwarColor::new(125, 104, 0)));

        let rm = container.borrow().get_module::<GraphwarRankManager>().unwrap();
        assert_eq!(rm.borrow().get_rank(229), Some(1500));
    }
    let _ = host.event_queue().borrow_mut().drain_entries();

    // 15) tag 14 EntityRemoved + tag 71 ChatMessage -> direct payload push to GraphwarEventQueue
    dispatch(
        &mut host,
        GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 235 }),
        &mut covered,
    );
    dispatch(
        &mut host,
        GraphwarEvent::ChatMessage(ge::ChatMessageEvent { entity_id: 229, message: "-skip".into() }),
        &mut covered,
    );
    assert_eq!(
        host.event_queue().borrow_mut().drain_entries(),
        vec![
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 235 }),
            GraphwarEvent::ChatMessage(ge::ChatMessageEvent { entity_id: 229, message: "-skip".into() }),
        ]
    );
    // EntityRemoved is NOT fanned out directly inside handle_server_remote_event
    assert!(container.borrow().get_module::<GraphwarTargetManager>().unwrap().borrow().contains(235));

    // 16) tag 6 ConnectionRemoved -> GSM::set_state(Disconnected) + log + disconnection_reason
    dispatch(
        &mut host,
        GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id: 228,
            reason: Some("You have been kicked.".into()),
        }),
        &mut covered,
    );
    {
        let gsm = container.borrow().get_module::<GraphwarGameStateManager>().unwrap();
        assert_eq!(gsm.borrow().game_state(), GameState::Disconnected);
        assert_eq!(
            gsm.borrow().get_disconnect_reason(),
            Some("You have been kicked.")
        );
    }
    assert_eq!(host.connection_removed_logs, vec![Some("You have been kicked.".into())]);

    // Verify every single one of the 41 explicit S2C tags was exercised end-to-end!
    let expected: BTreeSet<u16> = EXPLICIT_SERVER_TAGS.iter().copied().collect();
    assert_eq!(covered, expected, "all 41 explicit S2C tags must be covered");
}

#[test]
fn guarded_arms_and_edge_cases_match_binary_semantics() {
    let (container, mut host) = ModuleContainerRemoteHost::with_default_modules();

    // 1) TickReply guard across all 8 GameStates: skips ONLY SynchronizingResults(4) and ExecutingResults(5)
    for (idx, state) in GameState::VARIANTS.iter().copied().enumerate() {
        GraphwarRemoteEventHandler::dispatch_server_response(
            GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: state }),
            &mut host,
        );
        let before = container
            .borrow()
            .get_module::<GraphwarTickHandler>()
            .unwrap()
            .borrow()
            .current_tick();
        let next = 500 + idx as u32 * 10;
        GraphwarRemoteEventHandler::dispatch_server_response(
            GraphwarEvent::TickReply(ge::TickReplyEvent { current_tick: next }),
            &mut host,
        );
        let after = container
            .borrow()
            .get_module::<GraphwarTickHandler>()
            .unwrap()
            .borrow()
            .current_tick();
        let should_update = !matches!(
            state,
            GameState::SynchronizingResults | GameState::ExecutingResults
        );
        assert_eq!(after, if should_update { next } else { before }, "state={state:?}");
    }
    let _ = host.event_queue().borrow_mut().drain_entries();

    // 2) LifeInfo guard: queued entity skips set_alive completely
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::LifeQueuedDeath(ge::LifeQueuedDeathEvent { entity_id: 50, tick: 999 }),
        &mut host,
    );
    let _ = host.event_queue().borrow_mut().drain_entries();
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id: 50, alive: false }),
        &mut host,
    );
    {
        let life = container.borrow().get_module::<LifeState>().unwrap();
        assert_eq!(life.borrow().get_alive(50), None);
        assert_eq!(life.borrow().get_death_tick(50), None);
    }
    assert!(host.event_queue().borrow().is_empty(), "guarded LifeInfo must emit nothing");

    // 3) DestroyObstacle guard: exact IEEE-754 `==` match skips (-0.0 == 0.0, NaN != NaN)
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::AddObstacle(ge::AddObstacleEvent { pos_x: 0.0, pos_y: 0.0, radius: 2.0 }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::QueueDestroyObstacle(ge::QueueDestroyObstacleEvent {
            pos_x: 0.0,
            pos_y: 0.0,
            radius: 1.0,
            tick: 700,
        }),
        &mut host,
    );
    let _ = host.event_queue().borrow_mut().drain_entries();
    // -0.0 == +0.0 -> guarded skip!
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::DestroyObstacle(ge::DestroyObstacleEvent { pos_x: -0.0, pos_y: 0.0, radius: 1.0 }),
        &mut host,
    );
    assert!(host.event_queue().borrow().is_empty(), "-0.0 == 0.0 must be skipped by guard");
    assert!(
        container.borrow().get_module::<GraphwarObstacleManager>().unwrap().borrow().is_obstacle([0.0, 0.0]),
        "obstacle must remain intact when destruction is queued"
    );
    // Different radius -> not guarded, destroys!
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::DestroyObstacle(ge::DestroyObstacleEvent { pos_x: 0.0, pos_y: 0.0, radius: 1.5 }),
        &mut host,
    );
    assert!(
        !container.borrow().get_module::<GraphwarObstacleManager>().unwrap().borrow().is_obstacle([0.0, 0.0])
    );
    let _ = host.event_queue().borrow_mut().drain_entries();

    // 4) EndOfTurnInfo with TimerInf -> None (payload_tick = 0, mode = TimerInf)
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::EndOfTurnInfo(ge::EndOfTurnInfoEvent {
            end_of_turn_tick: 12345,
            time_mode: TimeMode::TimerInf,
        }),
        &mut host,
    );
    {
        let tm = container.borrow().get_module::<GraphwarTurnManager>().unwrap();
        assert_eq!(tm.borrow().end_of_turn_payload(), (0, TimeMode::TimerInf as u8));
    }

    // 5) FunctionPoints with Team2 (reversed direction) and DiffEq mode + missing function/team no-op
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent {
            function_mode: FunctionMode::DiffEqFunction,
        }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent { entity_id: 77, team: GraphwarTeam::Team2 }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 77,
            function: "0".into(),
            corrected_function: Some("0".into()),
        }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
            owner_id: 77,
            start_x: 4.0,
            start_y: 1.0,
            end_x: -1.0,
        }),
        &mut host,
    );
    {
        let fm = container.borrow().get_module::<GraphwarFunctionManager>().unwrap();
        let pts = fm.borrow().get_function_points(77).expect("Team2 ODE points computed");
        assert!(pts.len() >= 400);
        assert!(pts.iter().all(|&(x, _)| (-1.0..=4.0).contains(&x)));
    }
    // Missing team for owner 88 -> FunctionPoints does not store points
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 88,
            function: "0".into(),
            corrected_function: Some("0".into()),
        }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
            owner_id: 88,
            start_x: 0.0,
            start_y: 0.0,
            end_x: 1.0,
        }),
        &mut host,
    );
    assert_eq!(
        container
            .borrow()
            .get_module::<GraphwarFunctionManager>()
            .unwrap()
            .borrow()
            .get_function_points(88),
        None
    );

    // 6) RankInfo(None) removes previously set rank; TurnLimitInfo(None) clears limit
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::RankInfo(ge::RankInfoEvent { entity_id: 9, rank: Some(2000) }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::RankInfo(ge::RankInfoEvent { entity_id: 9, rank: None }),
        &mut host,
    );
    assert_eq!(container.borrow().get_module::<GraphwarRankManager>().unwrap().borrow().get_rank(9), None);
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::TurnLimitInfo(ge::TurnLimitInfoEvent { turn_limit: Some(5) }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::TurnLimitInfo(ge::TurnLimitInfoEvent { turn_limit: None }),
        &mut host,
    );
    assert_eq!(
        container
            .borrow()
            .get_module::<GraphwarGameStateManager>()
            .unwrap()
            .borrow()
            .turn_limit_opt(),
        None
    );

    // 7) BotAdded covers all 6 difficulty tiers cleanly
    let expected_tiers = [
        (301, 0, 10, 5),
        (302, 4, 20, 5),
        (303, 11, 30, 10),
        (304, 26, 40, 15),
        (305, 101, 50, 25),
        (306, 251, 50, 200),
    ];
    for (pid, lvl, elite, limit) in expected_tiers {
        GraphwarRemoteEventHandler::dispatch_server_response(
            GraphwarEvent::BotAdded(ge::BotAddedEvent { connection_id: 999, player_id: pid, level: lvl }),
            &mut host,
        );
        let bots = container.borrow().get_module::<ComputerPlayers>().unwrap();
        let data = bots.borrow();
        let entry = data.get(pid).expect("bot added");
        assert_eq!(
            (entry.params.elite_count, entry.params.per_slot_individuals, entry.params.limit),
            (elite, 5, limit)
        );
    }

    // 8) Verify GraphwarGameStateManager::set_state side effects (WaitingForFunctions / SynchronizingResults / EndingGame)
    {
        use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
        use gw2_rebuild::graphwar_turn_manager::{TurnManager, TurnMode};
        let client = GraphwarGameClient::new(None, None);
        let modules = client.modules.borrow();
        let turns = modules.get_module::<TurnManager>().unwrap();
        let gsm = modules.get_module::<GraphwarGameStateManager>().unwrap();
        let mut m = gsm.borrow_mut();
        turns
            .borrow_mut()
            .set_turn_mode(TurnMode::SimultaneousTurns);
        turns.borrow_mut().set_turn(1, 11);
        turns.borrow_mut().set_turn(2, 12);
        client.event_queue.borrow_mut().drain_tags();
        m.set_state(GameState::WaitingForFunctions);
        assert_eq!(client.event_queue.borrow_mut().drain_tags(), [Event::GameStateInfo]);
        assert_eq!(m.pending_fire, turns.borrow().get_current_turn_soldiers());
        assert_eq!(m.pending_fire.len(), 2);
        turns.borrow_mut().set_turn(1, 0);
        client.event_queue.borrow_mut().drain_tags();
        m.set_state(GameState::SynchronizingResults);
        assert_eq!(client.event_queue.borrow_mut().drain_tags(), [Event::GameStateInfo]);
        assert_eq!(m.pending_fire, vec![12]);
        client.event_queue.borrow_mut().drain_tags();
        m.set_state(GameState::EndingGame);
        assert_eq!(client.event_queue.borrow_mut().drain_tags(), [Event::GameStateInfo]);
        assert_eq!(m.winner, Some(GraphwarGameResult::Draw));
    }
}

#[test]
fn wire_json_round_trip_and_all_33_unhandled_tags() {
    let (container, mut host) = ModuleContainerRemoteHost::with_default_modules();

    // Real JSON wire frames -> GraphwarEvent::deserialize -> ModuleContainerRemoteHost
    let wire_frames = [
        br#"{"NewConnection":{"connection_id":42}}"#.as_slice(),
        br#"{"GameStateInfo":{"game_state":"Setup"}}"#.as_slice(),
        br#"{"TickReply":{"current_tick":333}}"#.as_slice(),
        br#"{"ChatMessage":{"entity_id":42,"message":"hello"}}"#.as_slice(),
    ];
    for raw in wire_frames {
        let ev = GraphwarEvent::deserialize(raw).expect("valid wire json");
        host.dispatch_graphwar_event(ev);
    }
    assert_eq!(
        container.borrow().get_module::<GraphwarTickHandler>().unwrap().borrow().current_tick(),
        333
    );
    assert_eq!(
        host.event_queue().borrow_mut().drain_entries(),
        vec![
            GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 42 }),
            GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GameState::Setup }),
            GraphwarEvent::ChatMessage(ge::ChatMessageEvent { entity_id: 42, message: "hello".into() }),
        ]
    );

    // All 33 non-S2C discriminants must go to unhandled_events with zero queue writes
    let explicit: BTreeSet<u16> = EXPLICIT_SERVER_TAGS.iter().copied().collect();
    let mut unhandled_count = 0usize;
    for ev in ALL_VARIANTS {
        if !explicit.contains(&ev.wire_tag()) {
            GraphwarRemoteEventHandler::dispatch_server_response(event_sample(ev.wire_tag()), &mut host);
            unhandled_count += 1;
        }
    }
    assert_eq!(unhandled_count, 33);
    assert_eq!(host.unhandled_events.len(), 33);
    assert_eq!(
        host.unhandled_events,
        ALL_VARIANTS.into_iter().filter(|ev| !explicit.contains(&ev.wire_tag())).collect::<Vec<_>>()
    );
    assert!(host.event_queue().borrow().is_empty());
}

#[test]
fn ending_game_winner_reads_live_container_life_and_team_managers() {
    let (_container, mut host) = ModuleContainerRemoteHost::with_default_modules();

    // Register Team1 entity 101 and Team2 entity 201 via live S2C events
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent { entity_id: 101, team: GraphwarTeam::Team1 }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent { entity_id: 201, team: GraphwarTeam::Team2 }),
        &mut host,
    );

    // 1) Team1 alive, Team2 dead -> winner = 0 (Team1)
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id: 101, alive: true }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id: 201, alive: false }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GameState::EndingGame }),
        &mut host,
    );
    assert_eq!(
        host.game_state_manager().borrow().winner,
        Some(GraphwarGameResult::Team1),
        "Team1 alive only -> Team1 wins (0)"
    );

    // 2) Both teams alive, no turn_limit -> winner = 2 (tie/none)
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id: 201, alive: true }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::TurnLimitInfo(ge::TurnLimitInfoEvent { turn_limit: None }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GameState::EndingGame }),
        &mut host,
    );
    assert_eq!(
        host.game_state_manager().borrow().winner,
        Some(GraphwarGameResult::Draw),
        "both alive without turn_limit -> draw (2)"
    );

    // 3) Both teams alive, turn_limit = Some(10) -> winner = 1 (Team2 wins on turn limit)
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::TurnLimitInfo(ge::TurnLimitInfoEvent { turn_limit: Some(10) }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GameState::EndingGame }),
        &mut host,
    );
    assert_eq!(
        host.game_state_manager().borrow().winner,
        Some(GraphwarGameResult::Team2),
        "both alive with turn_limit -> Team2 wins (1)"
    );

    // 4) Team1 dead, Team2 alive -> winner = 1 (Team2)
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id: 101, alive: false }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::TurnLimitInfo(ge::TurnLimitInfoEvent { turn_limit: None }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GameState::EndingGame }),
        &mut host,
    );
    assert_eq!(
        host.game_state_manager().borrow().winner,
        Some(GraphwarGameResult::Team2),
        "Team2 alive only -> Team2 wins (1)"
    );

    // 5) Mutual wipe (both dead) -> winner = 2 (draw)
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id: 201, alive: false }),
        &mut host,
    );
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GameState::EndingGame }),
        &mut host,
    );
    assert_eq!(
        host.game_state_manager().borrow().winner,
        Some(GraphwarGameResult::Draw),
        "mutual wipe -> draw (2)"
    );
}

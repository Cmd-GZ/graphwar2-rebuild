//! 外部真值验收：`GraphwarRemoteEventHandler::handle_client_remote_event`（全 25 显式臂 + 49 默认臂）
//! 与 `GraphwarRemoteEventHandler::is_leader`。
//!
//! 真值来源：
//! 1. `fixtures/client_remote_dispatch_truth.jsonl` — 由 `tools/client_remote_dispatch_oracle.py` 直接在
//!    Unicorn 中执行原版 Linux x86-64 机器码产生（177 例：16 例 `is_leader` + 109 例 25 显式 C2S 臂
//!    权限/归属/状态/截断/扇出边界 + 49 例诊断默认臂 + 3 例 `GameInfo` niche 编码）；
//! 2. `fixtures/remote_dispatch_entries.tsv` — 由 `tools/remote_dispatch_audit.py` 解码原版跳表并执行
//!    入口前缀产生（验证 25 显式 / 49 默认集合）。
//! 3. `client_delivery_truth.jsonl` — 完整 20 个管理器，含全部显式请求、
//!    四个激活回合与独立的冲突试验，详见 `support/client_delivery.rs`。

use std::cell::RefCell;
use std::collections::BTreeMap;
use std::rc::Rc;

#[path = "support/client_delivery.rs"]
mod client_delivery;
#[path = "support/event_sample.rs"]
mod event_sample;
use event_sample::event_sample;

use gw2_rebuild::_scaffold::offline_match::GraphwarGameStateManager;
use gw2_rebuild::graphwar_ban_list::{BanTarget, GraphwarBanList};
use gw2_rebuild::graphwar_event::*;
use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_name_manager::GraphwarNameManager;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_rank_manager::GraphwarRankManager;
use gw2_rebuild::_scaffold::re_meta::graphwar_remote_event_handler::EXPLICIT_CLIENT_TAGS;
use gw2_rebuild::_scaffold::remote::{ClientRemoteLog, ModuleContainerClientRemoteHost};
use gw2_rebuild::graphwar_remote_event_handler::{
    truncate_game_name, GraphwarRemoteEventHandler, REASON_INCOMPATIBLE_VERSION, REASON_KICKED,
    REQUIRED_MAJOR_VERSION,
};
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::{GraphwarTurnManager, TurnMode};
use gw2_rebuild::_scaffold::turnstate::GameState;
use serde::Deserialize;
use serde_json::{json, Value};

#[derive(Debug, Deserialize)]
struct OracleIsLeaderCase {
    label: String,
    connection_id: u32,
    players: Vec<[u32; 2]>,
    is_leader: bool,
}

fn diagnostic(log: ClientRemoteLog) -> Value {
    let loc = format!("line_{}", log.source_line());
    let kind = match log {
        ClientRemoteLog::UnhandledEvent { event } => {
            format!("default_unhandled:{}", event.wire_tag())
        }
        ClientRemoteLog::IncompatibleVersion => "incompatible_version_log".into(),
        ClientRemoteLog::IncorrectId {
            connection_id,
            requested_id,
            ..
        } => format!("incorrect_id:{connection_id}:{requested_id}"),
        ClientRemoteLog::IncorrectPlayerId {
            connection_id,
            player_id,
            ..
        } => format!("incorrect_player_id:{connection_id}:{player_id}"),
    };
    json!({"kind":kind,"loc":loc})
}

#[test]
fn native_leader_scans_and_default_diagnostics() {
    let text = include_str!("../fixtures/client_remote_dispatch_truth.jsonl");
    let mut is_leader_count = 0usize;
    let mut dispatch_count = 0usize;

    for (idx, line) in text.lines().enumerate() {
        let raw: Value = serde_json::from_str(line)
            .unwrap_or_else(|e| panic!("failed to parse fixture line {}: {e}", idx + 1));
        match raw["kind"].as_str().unwrap() {
            "is_leader" => {
                let case: OracleIsLeaderCase = serde_json::from_value(raw).unwrap();
                is_leader_count += 1;
                // No GSM or stream data is available to the non-leader LockRequest.
                // Match tools/remote_platforms.py by going through both real dispatchers.
                let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
                let weak = Rc::downgrade(&modules);
                let queue = Rc::new(RefCell::new(
                    gw2_rebuild::graphwar_event_queue::GraphwarEventQueue::new(),
                ));
                let mut handler = gw2_rebuild::graphwar_event_handler::GraphwarEventHandler::new(
                    Rc::clone(&queue),
                );
                let players = GraphwarPlayerManager::new(&mut handler, queue.clone(), weak.clone());
                modules.borrow_mut().add_module(players.clone());
                for &[player_id, connection_id] in &case.players {
                    GraphwarRemoteEventHandler::handle_server_remote_event(
                        GraphwarEvent::PlayerInfo(PlayerInfoEvent {
                            player_id,
                            connection_id,
                        }),
                        &queue,
                        &weak,
                    );
                }
                for shared in [false, true] {
                    let _held = shared.then(|| players.borrow());
                    let got = GraphwarRemoteEventHandler::is_leader(&weak, case.connection_id);
                    assert_eq!(got, case.is_leader, "is_leader mismatch on {}", case.label);
                }
                assert!(players.try_borrow_mut().is_ok());
                if !case.is_leader {
                    let mut written = Vec::new();
                    GraphwarRemoteEventHandler::handle_client_remote_event(
                        case.connection_id,
                        GraphwarEvent::LockRequest(LockRequestEvent { lock: true }),
                        &mut written,
                        &queue,
                        &weak,
                    );
                    assert!(written.is_empty());
                }
                assert_eq!(queue.borrow_mut().drain_entries().len(), case.players.len());
            }
            "handle_client_remote_event" => {
                let tag = u16::try_from(raw["tag"].as_u64().unwrap()).unwrap();
                if EXPLICIT_CLIENT_TAGS.contains(&tag) {
                    // All explicit inputs run through the complete server in client_delivery.
                    continue;
                }
                let (_room, mut host) = ModuleContainerClientRemoteHost::with_default_modules();
                host.dispatch_graphwar_event(
                    raw["connection_id"].as_u64().unwrap() as u32,
                    event_sample(tag),
                );
                assert!(host.lookups.is_empty() && host.reply_bytes.is_empty());
                assert!(host.event_queue().borrow().is_empty());
                assert_eq!(
                    Value::Array(host.diagnostics.into_iter().map(diagnostic).collect()),
                    raw["logs"]
                );
                dispatch_count += 1;
            }
            other => panic!("unexpected oracle record kind {other}"),
        }
    }

    assert_eq!(
        is_leader_count, 16,
        "expected 16 is_leader machine-code cases"
    );
    assert_eq!(dispatch_count, 52);
}

#[test]
fn routing_ledger_explicit_client_tags_match_const() {
    let tsv = include_str!("../fixtures/remote_dispatch_entries.tsv");
    let mut explicit = Vec::new();
    let mut default_count = 0usize;
    for line in tsv.lines() {
        if line.starts_with('#') || line.starts_with("handler\t") {
            continue;
        }
        let cols: Vec<&str> = line.split('\t').collect();
        if cols[0] != "handle_client_remote_event" {
            continue;
        }
        let tag: u16 = cols[2].parse().unwrap();
        match cols[6] {
            "explicit" => explicit.push(tag),
            "diagnostic-default" => default_count += 1,
            other => panic!("unexpected route kind {other}"),
        }
    }
    assert_eq!(explicit, EXPLICIT_CLIENT_TAGS);
    assert_eq!(default_count, 49);
    assert_eq!(explicit.len() + default_count, 74);
}

#[test]
fn decoded_requests_reach_all_25_explicit_arms_and_49_defaults() {
    let mut explicit = Vec::new();
    for tag in 0..74 {
        let (_room, mut host) = ModuleContainerClientRemoteHost::with_default_modules();
        host.dispatch_graphwar_event(7, event_sample(tag));
        if EXPLICIT_CLIENT_TAGS.contains(&tag) {
            assert!(!host
                .diagnostics
                .iter()
                .any(|l| matches!(l, ClientRemoteLog::UnhandledEvent { .. })));
            explicit.push(tag);
        } else {
            assert_eq!(host.diagnostics.len(), 1);
            assert_eq!(
                diagnostic(host.diagnostics.pop().unwrap())["kind"],
                format!("default_unhandled:{tag}")
            );
            assert!(host.lookups.is_empty() && host.reply_bytes.is_empty());
            assert!(host.event_queue().borrow().is_empty());
        }
    }
    assert_eq!(explicit, EXPLICIT_CLIENT_TAGS);

    // Out-of-range IDs are rejected before dispatch by the wire decoder.
    assert!(GraphwarEvent::deserialize(br#"{"NewPlayerRequest":{"connection_id":-1}}"#).is_none());

    // Verify truncate_game_name directly
    assert_eq!(truncate_game_name("123456789012345"), "123456789012");
    assert_eq!(
        truncate_game_name("éüñαβγ中文字🚀🎯✨XY"),
        "éüñαβγ中文字🚀🎯✨"
    );
}

#[test]
fn module_container_client_remote_host_wires_real_server_managers() {
    let (_container, mut host) = ModuleContainerClientRemoteHost::with_default_modules();
    assert!(host.game_state_manager().borrow().is_server);
    assert_eq!(host.game_state_manager().borrow().state, GameState::Setup);

    // Seed real managers inside the container
    {
        let th =
            GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(host.modules()).unwrap();
        th.borrow_mut().set_tick(777);

        let bl = GraphwarModuleContainer::get_module_wk::<GraphwarBanList>(host.modules()).unwrap();
        {
            let mut b = bl.borrow_mut();
            b.by_connection.insert(88, BanTarget::from([127, 0, 0, 1]));
            b.banned.insert(BanTarget::from([127, 0, 0, 1]));
        }

        let pm = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(host.modules())
            .unwrap();
        {
            let mut p = pm.borrow_mut();
            let _ = p.add_player(101, 10); // leader
            let _ = p.add_player(102, 20); // non-leader
            assert_eq!(
                host.event_queue().borrow_mut().drain_tags(),
                [gw2_rebuild::_scaffold::events::Event::PlayerInfo; 2]
            );
        }

        let sm = GraphwarModuleContainer::get_module_wk::<SoldierTable>(host.modules()).unwrap();
        {
            let mut s = sm.borrow_mut();
            let _ = s.add_soldier(201, 101);
            let _ = s.add_soldier(202, 101);
            let _ = s.add_soldier(203, 102);
            assert_eq!(
                host.event_queue().borrow_mut().drain_tags(),
                [gw2_rebuild::_scaffold::events::Event::SoldierInfo; 3]
            );
        }

        let tm =
            GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(host.modules()).unwrap();
        {
            let mut t = tm.borrow_mut();
            let _ = t.add_to_team(101, GraphwarTeam::Team1);
            let _ = t.add_to_team(201, GraphwarTeam::Team1);
            let _ = t.add_to_team(202, GraphwarTeam::Team1);
            let _ = t.add_to_team(102, GraphwarTeam::Team2);
            let _ = t.add_to_team(203, GraphwarTeam::Team2);
            // The constructor wired the Team manager directly into this queue.
            assert_eq!(
                host.event_queue().borrow_mut().drain_tags(),
                vec![gw2_rebuild::_scaffold::events::Event::TeamInfo; 5]
            );
        }

        let gsm =
            GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(host.modules())
                .unwrap();
        gsm.borrow_mut().players = vec![10, 20];
        gsm.borrow_mut().set_state(GameState::Setup);
        host.event_queue().borrow_mut().drain_entries();
    }

    // 1. TickRequest -> stream TickReply(777)
    host.dispatch_graphwar_event(10, GraphwarEvent::TickRequest(TickRequestEvent {}));
    assert_eq!(
        GraphwarEvent::deserialize(&host.reply_bytes[2..]),
        Some(GraphwarEvent::TickReply(TickReplyEvent {
            current_tick: 777
        }))
    );

    // 2. NewConnectionRequest: bad version, banned, ok
    host.dispatch_graphwar_event(
        55,
        GraphwarEvent::NewConnectionRequest(NewConnectionRequestEvent {
            major_version: "1.0".into(),
            minor_version: "0".into(),
        }),
    );
    host.dispatch_graphwar_event(
        88,
        GraphwarEvent::NewConnectionRequest(NewConnectionRequestEvent {
            major_version: REQUIRED_MAJOR_VERSION.into(),
            minor_version: "60".into(),
        }),
    );
    host.dispatch_graphwar_event(
        56,
        GraphwarEvent::NewConnectionRequest(NewConnectionRequestEvent {
            major_version: REQUIRED_MAJOR_VERSION.into(),
            minor_version: "60".into(),
        }),
    );
    assert_eq!(
        host.event_queue().borrow_mut().drain_entries(),
        vec![
            GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                connection_id: 55,
                reason: Some(REASON_INCOMPATIBLE_VERSION.into()),
            }),
            GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                connection_id: 88,
                reason: Some(REASON_KICKED.into()),
            }),
            GraphwarEvent::NewConnection(NewConnectionEvent { connection_id: 56 }),
        ]
    );
    assert_eq!(host.diagnostics, vec![ClientRemoteLog::IncompatibleVersion]);

    // 3. GameNameRequest: non-leader ignored, leader truncates to 12 chars
    host.dispatch_graphwar_event(
        20,
        GraphwarEvent::GameNameRequest(GameNameRequestEvent {
            game_name: "NotLeaderName".into(),
        }),
    );
    host.dispatch_graphwar_event(
        10,
        GraphwarEvent::GameNameRequest(GameNameRequestEvent {
            game_name: "Graphwar Arena Deluxe".into(),
        }),
    );
    {
        let gsm =
            GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(host.modules())
                .unwrap();
        assert_eq!(gsm.borrow().game_name, "Graphwar Are");
    }

    // 4. LockRequest + Mode change requests (leader only)
    host.dispatch_graphwar_event(
        10,
        GraphwarEvent::LockRequest(LockRequestEvent { lock: true }),
    );
    assert!(host.game_state_manager().borrow().lock);

    host.dispatch_graphwar_event(
        10,
        GraphwarEvent::AxisModeChangeRequest(AxisModeChangeRequestEvent {}),
    );
    host.dispatch_graphwar_event(
        10,
        GraphwarEvent::FunctionModeChangeRequest(FunctionModeChangeRequestEvent {}),
    );
    host.dispatch_graphwar_event(
        10,
        GraphwarEvent::TimeModeChangeRequest(TimeModeChangeRequestEvent {}),
    );
    host.dispatch_graphwar_event(
        10,
        GraphwarEvent::TurnModeChangeRequest(TurnModeChangeRequestEvent {}),
    );
    {
        let mm =
            GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(host.modules()).unwrap();
        assert_eq!(mm.borrow().axis_mode, AxisMode::EveryFive);
        assert_eq!(mm.borrow().function_mode, FunctionMode::DiffEqFunction);
        assert_eq!(mm.borrow().time_mode, TimeMode::Timer2m);

        let tm =
            GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(host.modules()).unwrap();
        assert_eq!(tm.borrow().get_turn_mode(), TurnMode::SimultaneousTurns);
    }

    // 5. Skin/Face/Hat graphics fanout to player + all owned soldiers; Name & Rank
    host.dispatch_graphwar_event(
        10,
        GraphwarEvent::SkinGraphicsRequest(SkinGraphicsRequestEvent {
            entity_id: 101,
            graphics_str: "bot_3".into(),
        }),
    );
    host.dispatch_graphwar_event(
        20,
        GraphwarEvent::NameRequest(NameRequestEvent {
            entity_id: 102,
            name: "VeryLongPlayerName12345".into(),
        }),
    );
    host.dispatch_graphwar_event(
        20,
        GraphwarEvent::RankRequest(RankRequestEvent {
            entity_id: 102,
            rank: Some(1450),
        }),
    );
    {
        let gm = GraphwarModuleContainer::get_module_wk::<GraphwarGraphicsManager>(host.modules())
            .unwrap();
        assert_eq!(
            gm.borrow().get_skin_graphics(101).map(String::as_str),
            Some("bot_3")
        );
        assert_eq!(
            gm.borrow().get_skin_graphics(201).map(String::as_str),
            Some("bot_3")
        );
        assert_eq!(
            gm.borrow().get_skin_graphics(202).map(String::as_str),
            Some("bot_3")
        );
        assert_eq!(gm.borrow().get_skin_graphics(102).map(String::as_str), None);

        let nm =
            GraphwarModuleContainer::get_module_wk::<GraphwarNameManager>(host.modules()).unwrap();
        assert_eq!(
            nm.borrow().get_name(102).as_deref(),
            Some("VeryLongPlayerName12345")
        );

        let rm =
            GraphwarModuleContainer::get_module_wk::<GraphwarRankManager>(host.modules()).unwrap();
        assert_eq!(rm.borrow().get_rank(102), Some(1450));
    }

    // 6. A bot allocates one player and two soldiers from the same allocator.
    host.event_queue().borrow_mut().drain_entries();
    {
        let ids = gw2_rebuild::_scaffold::id_probe::IdProbe::install(301);
        host.dispatch_graphwar_event(
            10,
            GraphwarEvent::NewBotRequest(NewBotRequestEvent {
                connection_id: 10,
                level: 4,
            }),
        );
        assert_eq!(ids.cursor(), 304);
    }
    let added = host.event_queue().borrow_mut().drain_entries();
    assert!(added.contains(&GraphwarEvent::PlayerInfo(PlayerInfoEvent {
        player_id: 301,
        connection_id: 10
    })));
    for soldier_id in [302, 303] {
        assert!(
            added.contains(&GraphwarEvent::SoldierInfo(SoldierInfoEvent {
                soldier_id,
                player_id: 301
            }))
        );
    }
    assert_eq!(
        added.last(),
        Some(&GraphwarEvent::BotAdded(BotAddedEvent {
            connection_id: 10,
            player_id: 301,
            level: 4
        }))
    );

    // 7. Use the actual start gate, generation and transition.
    host.dispatch_graphwar_event(
        10,
        GraphwarEvent::GameStartRequest(GameStartRequestEvent {}),
    );
    assert_eq!(
        host.game_state_manager().borrow().state,
        GameState::WaitingForFunctions
    );

    // 8. Fire once per current owner. Synchronizing re-populates pending_fire.
    let manager = host.game_state_manager();
    let shooters = manager.borrow().pending_fire.clone();
    assert!(!shooters.is_empty());
    let soldiers = GraphwarModuleContainer::get_module_wk::<SoldierTable>(host.modules()).unwrap();
    let players =
        GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(host.modules()).unwrap();
    let mut owners = BTreeMap::new();
    for &sid in &shooters {
        let player = soldiers.borrow().get_soldier_owner(sid).unwrap();
        let conn = players.borrow().get_player_connection_id(player).unwrap();
        owners.insert(player, conn);
    }
    host.event_queue().borrow_mut().drain_entries();
    for (player_id, conn) in owners {
        assert_eq!(manager.borrow().state, GameState::WaitingForFunctions);
        host.dispatch_graphwar_event(
            conn,
            GraphwarEvent::FunctionUpdateRequest(FunctionUpdateRequestEvent {
                player_id,
                function: "x+1".into(),
            }),
        );
        host.dispatch_graphwar_event(
            conn,
            GraphwarEvent::FunctionFireRequest(FunctionFireRequestEvent { player_id }),
        );
    }
    let mut fired: Vec<_> = host
        .event_queue()
        .borrow_mut()
        .drain_entries()
        .into_iter()
        .filter_map(|ev| match ev {
            GraphwarEvent::FunctionFire(e) => Some(e.soldier_id),
            _ => None,
        })
        .collect();
    assert_eq!(manager.borrow().state, GameState::SynchronizingResults);
    assert_eq!(manager.borrow().pending_fire, shooters);
    let mut waiting = shooters;
    waiting.sort_unstable();
    fired.sort_unstable();
    assert_eq!(fired, waiting);
    assert_eq!(manager.borrow().sync_waiting, [10, 20]);
    host.dispatch_graphwar_event(
        10,
        GraphwarEvent::FunctionsCalculated(FunctionsCalculatedEvent {}),
    );
    assert_eq!(host.game_state_manager().borrow().sync_waiting, vec![20]);
    assert_eq!(
        host.game_state_manager().borrow().state,
        GameState::SynchronizingResults
    );
    host.dispatch_graphwar_event(
        20,
        GraphwarEvent::FunctionsCalculated(FunctionsCalculatedEvent {}),
    );
    assert!(host.game_state_manager().borrow().sync_waiting.is_empty());
    assert_eq!(
        host.game_state_manager().borrow().state,
        GameState::ExecutingResults
    );

    // 9. ChatMessageRequest pushes payloaded GraphwarEvent::ChatMessage directly
    let _ = host.event_queue().borrow_mut().drain_entries();
    host.dispatch_graphwar_event(
        20,
        GraphwarEvent::ChatMessageRequest(ChatMessageRequestEvent {
            entity_id: 20,
            message: "-skip".into(),
        }),
    );
    let drained = host.event_queue().borrow_mut().drain_entries();
    assert_eq!(
        drained,
        vec![GraphwarEvent::ChatMessage(ChatMessageEvent {
            entity_id: 20,
            message: "-skip".into()
        })]
    );
}

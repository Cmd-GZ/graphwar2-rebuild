//! 外部真值验收：`GraphwarRemoteEventHandler::handle_client_remote_event`（全 25 显式臂 + 49 默认臂）
//! 与 `GraphwarRemoteEventHandler::is_leader`。
//!
//! 真值来源：
//! 1. `fixtures/client_remote_dispatch_truth.jsonl` — 由 `tools/client_remote_dispatch_oracle.py` 直接在
//!    Unicorn 中执行原版 Linux x86-64 机器码产生（177 例：16 例 `is_leader` + 109 例 25 显式 C2S 臂
//!    权限/归属/状态/截断/扇出边界 + 49 例诊断默认臂 + 3 例 `GameInfo` niche 编码）；
//! 2. `fixtures/remote_dispatch_entries.tsv` — 由 `tools/remote_dispatch_audit.py` 解码原版跳表并执行
//!    入口前缀产生（验证 25 显式 / 49 默认集合）。

use std::cell::RefCell;
use std::collections::BTreeMap;
use std::rc::Rc;

#[path = "support/event_sample.rs"]
mod event_sample;
use event_sample::event_sample;

use gw2_rebuild::graphwar_event as ge;
use gw2_rebuild::game::GraphwarGameStateManager;
use gw2_rebuild::graphwar_ban_list::{BanTarget, GraphwarBanList};
use gw2_rebuild::graphwar_event::*;
use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_name_manager::GraphwarNameManager;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_rank_manager::GraphwarRankManager;
use gw2_rebuild::graphwar_remote_event_handler::{
    truncate_game_name, ClientRemoteHost,
    ClientRemoteLog, GraphwarRemoteEventHandler, ModuleContainerClientRemoteHost,
    EXPLICIT_CLIENT_TAGS, REASON_INCOMPATIBLE_VERSION, REASON_KICKED, REQUIRED_MAJOR_VERSION,
};
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::{GraphwarTurnManager, TurnMode};
use gw2_rebuild::turnstate::GameState;
use serde::Deserialize;
use serde_json::{json, Value};

#[derive(Debug, Deserialize)]
struct OracleCall {
    method: String,
    args: Value,
}

#[derive(Debug, Deserialize)]
struct OracleLog {
    kind: String,
    loc: String,
}

#[derive(Debug, Deserialize)]
struct OracleQueuedEvent {
    tag: u16,
    event: String,
    payload: Value,
}

#[derive(Debug, Deserialize)]
struct OracleIsLeaderCase {
    label: String,
    connection_id: u32,
    players: Vec<[u32; 2]>,
    is_leader: bool,
}

#[derive(Debug, Deserialize)]
struct OracleDispatchCase {
    label: String,
    connection_id: u32,
    tag: u16,
    event: String,
    payload: Value,
    setup: Value,
    calls: Vec<OracleCall>,
    inline_writes: BTreeMap<String, Value>,
    stream_writes: Vec<OracleQueuedEvent>,
    direct_queue: Vec<OracleQueuedEvent>,
    logs: Vec<OracleLog>,
}

fn game_state_from_u8(v: u8) -> GameState {
    GameState::VARIANTS[v as usize]
}

fn build_client_event(case: &OracleDispatchCase) -> GraphwarEvent {
    let p = &case.payload;
    let u32_of = |k: &str| p[k].as_u64().unwrap() as u32;
    let str_of = |k: &str| p[k].as_str().unwrap().to_string();
    match case.tag {
        1 => GraphwarEvent::TickRequest(ge::TickRequestEvent {}),
        4 => GraphwarEvent::NewConnectionRequest(ge::NewConnectionRequestEvent {
            major_version: str_of("major_version"),
            minor_version: str_of("minor_version"),
        }),
        6 => GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id: u32_of("connection_id"),
            reason: p["reason"].as_str().map(str::to_string),
        }),
        8 => GraphwarEvent::NewPlayerRequest(ge::NewPlayerRequestEvent {
            connection_id: u32_of("connection_id"),
        }),
        9 => GraphwarEvent::NewBotRequest(ge::NewBotRequestEvent {
            connection_id: u32_of("connection_id"),
            level: u32_of("level"),
        }),
        11 => GraphwarEvent::ChangeTeamRequest(ge::ChangeTeamRequestEvent { player_id: u32_of("player_id") }),
        12 => GraphwarEvent::RemovePlayerRequest(ge::RemovePlayerRequestEvent {
            player_id: u32_of("player_id"),
        }),
        16 => GraphwarEvent::AddSoldierRequest(ge::AddSoldierRequestEvent { player_id: u32_of("player_id") }),
        17 => GraphwarEvent::RemoveSoldierRequest(ge::RemoveSoldierRequestEvent {
            player_id: u32_of("player_id"),
        }),
        18 => GraphwarEvent::AxisModeChangeRequest(ge::AxisModeChangeRequestEvent {}),
        19 => GraphwarEvent::FunctionModeChangeRequest(ge::FunctionModeChangeRequestEvent {}),
        20 => GraphwarEvent::TurnModeChangeRequest(ge::TurnModeChangeRequestEvent {}),
        21 => GraphwarEvent::TimeModeChangeRequest(ge::TimeModeChangeRequestEvent {}),
        22 => GraphwarEvent::GameNameRequest(ge::GameNameRequestEvent { game_name: str_of("game_name") }),
        31 => GraphwarEvent::GameStartRequest(ge::GameStartRequestEvent {}),
        32 => GraphwarEvent::FunctionFireRequest(ge::FunctionFireRequestEvent {
            player_id: u32_of("player_id"),
        }),
        34 => GraphwarEvent::FunctionUpdateRequest(ge::FunctionUpdateRequestEvent {
            player_id: u32_of("player_id"),
            function: str_of("function"),
        }),
        38 => GraphwarEvent::FunctionsCalculated(ge::FunctionsCalculatedEvent {}),
        50 => GraphwarEvent::SkinGraphicsRequest(ge::SkinGraphicsRequestEvent {
            entity_id: u32_of("entity_id"),
            graphics_str: str_of("graphics_str"),
        }),
        52 => GraphwarEvent::FaceGraphicsRequest(ge::FaceGraphicsRequestEvent {
            entity_id: u32_of("entity_id"),
            graphics_str: str_of("graphics_str"),
        }),
        54 => GraphwarEvent::HatGraphicsRequest(ge::HatGraphicsRequestEvent {
            entity_id: u32_of("entity_id"),
            graphics_str: str_of("graphics_str"),
        }),
        59 => GraphwarEvent::NameRequest(ge::NameRequestEvent {
            entity_id: u32_of("entity_id"),
            name: str_of("name"),
        }),
        66 => GraphwarEvent::RankRequest(ge::RankRequestEvent {
            entity_id: u32_of("entity_id"),
            rank: p["rank"].as_u64().map(|v| v as u32),
        }),
        68 => GraphwarEvent::LockRequest(ge::LockRequestEvent { lock: p["lock"].as_bool().unwrap() }),
        70 => GraphwarEvent::ChatMessageRequest(ge::ChatMessageRequestEvent {
            entity_id: u32_of("entity_id"),
            message: str_of("message"),
        }),
        other => event_sample(other),
    }
}

struct RecorderClientHost {
    modules: Rc<RefCell<GraphwarModuleContainer>>,
    players: Rc<RefCell<GraphwarPlayerManager>>,
    game_state: GameState,
    current_tick: u32,
    is_banned: bool,
    new_player_id: Option<u32>,
    owned_soldiers: Vec<u32>,
    sync_waiting: Vec<u32>,
    record_sync_waiting: bool,

    // Observed outputs mirroring OracleDispatchCase fields:
    calls: Vec<(String, Value)>,
    inline_writes: BTreeMap<String, Value>,
    stream_writes: Vec<(u16, String, Value)>,
    direct_queue: Vec<(u16, String, Value)>,
    logs: Vec<(String, String)>,
}

impl RecorderClientHost {
    fn from_setup(tag: u16, setup: &Value) -> Self {
        let mut players = GraphwarPlayerManager::default();
        if let Some(arr) = setup["players"].as_array() {
            for row in arr {
                let r = row.as_array().unwrap();
                let _ = players.add_player(r[0].as_u64().unwrap() as u32, r[1].as_u64().unwrap() as u32);
            }
            let _ = players.take_outbox();
        }
        let players = Rc::new(RefCell::new(players));
        let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        modules.borrow_mut().add_module(players.clone());
        let owned_soldiers = setup["owned_soldiers"]
            .as_array()
            .map(|a| a.iter().map(|v| v.as_u64().unwrap() as u32).collect())
            .unwrap_or_default();
        let sync_waiting = setup["sync_waiting"]
            .as_array()
            .map(|a| a.iter().map(|v| v.as_u64().unwrap() as u32).collect())
            .unwrap_or_default();
        Self {
            modules,
            players,
            game_state: game_state_from_u8(setup["game_state"].as_u64().unwrap_or(1) as u8),
            current_tick: setup["current_tick"].as_u64().unwrap_or(100) as u32,
            is_banned: setup["is_banned"].as_bool().unwrap_or(false),
            new_player_id: setup["new_player_id"].as_u64().map(|v| v as u32),
            owned_soldiers,
            sync_waiting,
            record_sync_waiting: tag == 38,
            calls: Vec::new(),
            inline_writes: BTreeMap::new(),
            stream_writes: Vec::new(),
            direct_queue: Vec::new(),
            logs: Vec::new(),
        }
    }

    fn finalize(&mut self) {
        if self.record_sync_waiting {
            self.inline_writes
                .insert("gsm.sync_waiting".into(), json!(self.sync_waiting));
        }
    }
}

impl ClientRemoteHost for RecorderClientHost {
    fn stream_write_tick_reply(&mut self, current_tick: u32) {
        let payload = json!({ "current_tick": current_tick });
        self.stream_writes
            .push((2, "TickReply".into(), payload.clone()));
        self.calls.push((
            "GraphwarStreamBuffer::write_event".into(),
            json!({ "tag": 2, "event": "TickReply", "payload": payload }),
        ));
    }

    fn push_event(&mut self, event: GraphwarEvent) {
        match event {
            GraphwarEvent::NewConnection(NewConnectionEvent { connection_id }) => {
                self.direct_queue.push((
                    5,
                    "NewConnection".into(),
                    json!({ "connection_id": connection_id }),
                ));
            }
            GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent { connection_id, reason }) => {
                self.direct_queue.push((
                    6,
                    "ConnectionRemoved".into(),
                    json!({ "connection_id": connection_id, "reason": reason }),
                ));
            }
            GraphwarEvent::BotAdded(BotAddedEvent { connection_id, player_id, level }) => {
                self.direct_queue.push((
                    10,
                    "BotAdded".into(),
                    json!({
                        "connection_id": connection_id,
                        "player_id": player_id,
                        "level": level,
                    }),
                ));
            }
            GraphwarEvent::ChatMessage(ChatMessageEvent { entity_id, message }) => {
                self.direct_queue.push((
                    71,
                    "ChatMessage".into(),
                    json!({ "entity_id": entity_id, "message": message }),
                ));
            }
            other => panic!("unexpected directly queued event {other:?}"),
        }
    }

    fn log_diagnostic(&mut self, log: ClientRemoteLog) {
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
        self.logs.push((kind, loc));
    }

    fn is_leader(&mut self, connection_id: u32) -> bool {
        GraphwarRemoteEventHandler::is_leader(&Rc::downgrade(&self.modules), connection_id)
    }

    fn tick_handler_get_current_tick(&mut self) -> u32 {
        self.current_tick
    }

    fn ban_list_is_connection_banned(&mut self, connection_id: u32) -> bool {
        self.calls.push((
            "GraphwarBanList::is_connection_banned".into(),
            json!({ "connection_id": connection_id, "returned": self.is_banned }),
        ));
        self.is_banned
    }

    fn player_get_connection(&mut self, player_id: u32) -> Option<u32> {
        self.players.borrow().get_player_connection_id(player_id)
    }

    fn soldier_get_by_owner(&mut self, owner_id: u32) -> Vec<u32> {
        self.calls.push((
            "GraphwarSoldierManager::get_soldiers_from_owner".into(),
            json!({ "owner_id": owner_id, "returned": self.owned_soldiers }),
        ));
        self.owned_soldiers.clone()
    }

    fn gsm_request_new_player(&mut self, connection_id: u32) -> Option<u32> {
        self.calls.push((
            "GraphwarGameStateManager::request_new_player".into(),
            json!({ "connection_id": connection_id, "returned": self.new_player_id }),
        ));
        self.new_player_id
    }

    fn gsm_request_add_soldier(&mut self, player_id: u32) {
        // The Linux trace stops at the target of the inlined state check.
        if self.game_state != GameState::Setup {
            return;
        }
        self.calls.push((
            "GraphwarGameStateManager::add_soldier_to_player".into(),
            json!({ "player_id": player_id }),
        ));
    }

    fn gsm_request_change_team(&mut self, player_id: u32) {
        self.calls.push((
            "GraphwarGameStateManager::request_change_team".into(),
            json!({ "player_id": player_id }),
        ));
    }

    fn gsm_request_remove_player(&mut self, player_id: u32) {
        self.calls.push((
            "GraphwarGameStateManager::request_remove_player".into(),
            json!({ "player_id": player_id }),
        ));
    }

    fn gsm_request_remove_soldier(&mut self, player_id: u32) {
        // The Linux trace stops at the target of the inlined state check.
        if self.game_state != GameState::Setup {
            return;
        }
        self.calls.push((
            "GraphwarGameStateManager::remove_soldier_from_player".into(),
            json!({ "player_id": player_id }),
        ));
    }

    fn gsm_request_axis_mode_change(&mut self) {
        self.calls.push((
            "GraphwarGameStateManager::request_axis_mode_change".into(),
            json!({}),
        ));
    }

    fn gsm_request_function_mode_change(&mut self) {
        self.calls.push((
            "GraphwarGameStateManager::request_function_mode_change".into(),
            json!({}),
        ));
    }

    fn gsm_request_turn_mode_change(&mut self) {
        self.calls.push((
            "GraphwarGameStateManager::request_turn_mode_change".into(),
            json!({}),
        ));
    }

    fn gsm_request_time_mode_change(&mut self) {
        self.calls.push((
            "GraphwarGameStateManager::request_time_mode_change".into(),
            json!({}),
        ));
    }

    fn gsm_set_name(&mut self, game_name: String) {
        self.calls.push((
            "GraphwarGameStateManager::set_name".into(),
            json!({ "game_name": game_name }),
        ));
    }

    fn gsm_request_start_game(&mut self) {
        // The Linux trace stops at the target of the inlined state check.
        if self.game_state != GameState::Setup {
            return;
        }
        self.calls.push((
            "GraphwarGameStateManager::setup_and_start_game".into(),
            json!({}),
        ));
    }

    fn gsm_request_fire_function(&mut self, player_id: u32) {
        self.calls.push((
            "GraphwarGameStateManager::request_fire_function".into(),
            json!({ "player_id": player_id }),
        ));
    }

    fn gsm_request_update_function(&mut self, player_id: u32, function: &str) {
        self.calls.push((
            "GraphwarGameStateManager::request_update_function".into(),
            json!({ "player_id": player_id, "function": function }),
        ));
    }

    fn gsm_set_function_calculated(&mut self, connection_id: u32) {
        // Keep the tag-38 guard, compaction and empty-table trigger under test.
        // The Linux recorder stops at the call to execute_results.
        let (_container, host) = ModuleContainerClientRemoteHost::with_default_modules();
        let manager = host.game_state_manager();
        let mut gsm = manager.borrow_mut();
        gsm.state = self.game_state;
        gsm.sync_waiting = std::mem::take(&mut self.sync_waiting);
        gsm.set_function_calculated(connection_id);
        if self.game_state == GameState::SynchronizingResults && gsm.game_state() == GameState::ExecutingResults {
            self.calls.push((
                "GraphwarGameStateManager::execute_results".into(),
                json!({}),
            ));
        }
        self.sync_waiting = std::mem::take(&mut gsm.sync_waiting);
    }

    fn gsm_set_lock(&mut self, lock: bool) {
        self.calls.push((
            "GraphwarGameStateManager::set_lock".into(),
            json!({ "lock": lock }),
        ));
    }

    fn graphics_set_skin(&mut self, entity_id: u32, graphics_str: String) {
        self.calls.push((
            "GraphwarGraphicsManager::set_skin_graphics".into(),
            json!({ "entity_id": entity_id, "graphics_str": graphics_str }),
        ));
    }

    fn graphics_set_face(&mut self, entity_id: u32, graphics_str: String) {
        self.calls.push((
            "GraphwarGraphicsManager::set_face_graphics".into(),
            json!({ "entity_id": entity_id, "graphics_str": graphics_str }),
        ));
    }

    fn graphics_set_hat(&mut self, entity_id: u32, graphics_str: String) {
        self.calls.push((
            "GraphwarGraphicsManager::set_hat_graphics".into(),
            json!({ "entity_id": entity_id, "graphics_str": graphics_str }),
        ));
    }

    fn name_set(&mut self, entity_id: u32, name: String) {
        self.calls.push((
            "GraphwarNameManager::set_name".into(),
            json!({ "entity_id": entity_id, "name": name }),
        ));
    }

    fn rank_set(&mut self, entity_id: u32, rank: Option<u32>) {
        self.calls.push((
            "GraphwarRankManager::set_rank".into(),
            json!({ "entity_id": entity_id, "rank": rank }),
        ));
    }
}

#[test]
fn all_177_machine_code_oracle_cases_match_is_leader_and_handle_client_remote_event() {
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
                let queue =
                    Rc::new(RefCell::new(gw2_rebuild::graphwar_event_queue::GraphwarEventQueue::new()));
                let mut handler =
                    gw2_rebuild::graphwar_event_handler::GraphwarEventHandler::new(Rc::clone(&queue));
                let players = GraphwarPlayerManager::new(&mut handler, queue.clone(), weak.clone());
                modules.borrow_mut().add_module(players.clone());
                for &[player_id, connection_id] in &case.players {
                    GraphwarRemoteEventHandler::handle_server_remote_event(
                        GraphwarEvent::PlayerInfo(PlayerInfoEvent { player_id, connection_id }),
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
                    use gw2_rebuild::graphwar_stream_buffer::GraphwarStreamBuffer;
                    let mut written = Vec::new();
                    GraphwarRemoteEventHandler::handle_client_remote_event(
                        case.connection_id,
                        GraphwarEvent::LockRequest(LockRequestEvent { lock: true }),
                        &mut GraphwarStreamBuffer::new(&mut written),
                        &queue,
                        &weak,
                    );
                    assert!(written.is_empty());
                }
                assert_eq!(queue.borrow_mut().drain_entries().len(), case.players.len());
            }
            "handle_client_remote_event" => {
                let case: OracleDispatchCase = serde_json::from_value(raw).unwrap();
                dispatch_count += 1;

                let ev = build_client_event(&case);
                assert_eq!(ev.wire_tag(), case.tag, "tag mismatch on {}", case.label);

                let mut host = RecorderClientHost::from_setup(case.tag, &case.setup);
                GraphwarRemoteEventHandler::dispatch_client_request(case.connection_id, ev, &mut host);
                host.finalize();

                // Filter out the synthetic `drop_in_place<io::Error>` hook record from the
                // stream write error drop-safety oracle probe (rust ignores Result::Err identically).
                let expected_calls: Vec<(String, Value)> = case
                    .calls
                    .iter()
                    .filter(|c| c.method != "drop_in_place<io::Error>")
                    .map(|c| (c.method.clone(), c.args.clone()))
                    .collect();
                assert_eq!(
                    host.calls, expected_calls,
                    "calls mismatch on case {} (tag {} {})",
                    case.label, case.tag, case.event
                );
                assert_eq!(
                    host.inline_writes, case.inline_writes,
                    "inline_writes mismatch on case {}",
                    case.label
                );
                let expected_stream: Vec<(u16, String, Value)> = case
                    .stream_writes
                    .iter()
                    .map(|e| (e.tag, e.event.clone(), e.payload.clone()))
                    .collect();
                assert_eq!(
                    host.stream_writes, expected_stream,
                    "stream_writes mismatch on case {}",
                    case.label
                );
                let expected_queue: Vec<(u16, String, Value)> = case
                    .direct_queue
                    .iter()
                    .map(|e| (e.tag, e.event.clone(), e.payload.clone()))
                    .collect();
                assert_eq!(
                    host.direct_queue, expected_queue,
                    "direct_queue mismatch on case {}",
                    case.label
                );
                let expected_logs: Vec<(String, String)> = case
                    .logs
                    .iter()
                    .map(|l| (l.kind.clone(), l.loc.clone()))
                    .collect();
                assert_eq!(
                    host.logs, expected_logs,
                    "logs mismatch on case {}",
                    case.label
                );
            }
            other => panic!("unexpected oracle record kind {other}"),
        }
    }

    assert_eq!(is_leader_count, 16, "expected 16 is_leader machine-code cases");
    assert_eq!(
        dispatch_count, 161,
        "expected 161 handle_client_remote_event machine-code cases"
    );
    assert_eq!(is_leader_count + dispatch_count, 177);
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
        let mut host = RecorderClientHost::from_setup(tag, &Value::Null);
        GraphwarRemoteEventHandler::dispatch_client_request(7, event_sample(tag), &mut host);
        if EXPLICIT_CLIENT_TAGS.contains(&tag) {
            assert!(!host.logs.iter().any(|(kind, _)| kind.starts_with("default_unhandled")));
            explicit.push(tag);
        } else {
            assert_eq!(host.logs.len(), 1);
            assert_eq!(host.logs[0].0, format!("default_unhandled:{tag}"));
            assert!(host.calls.is_empty() && host.inline_writes.is_empty());
            assert!(host.direct_queue.is_empty() && host.stream_writes.is_empty());
        }
    }
    assert_eq!(explicit, EXPLICIT_CLIENT_TAGS);

    // Out-of-range IDs are rejected before dispatch by the wire decoder.
    assert!(GraphwarEvent::deserialize(br#"{"NewPlayerRequest":{"connection_id":-1}}"#).is_none());

    // Verify truncate_game_name directly
    assert_eq!(truncate_game_name("123456789012345"), "123456789012");
    assert_eq!(truncate_game_name("éüñαβγ中文字🚀🎯✨XY"), "éüñαβγ中文字🚀🎯✨");
}

#[test]
fn module_container_client_remote_host_wires_real_server_managers() {
    let (_container, mut host) = ModuleContainerClientRemoteHost::with_default_modules();
    assert!(host.game_state_manager().borrow().is_server);
    assert_eq!(host.game_state_manager().borrow().state, GameState::Setup);

    // Seed real managers inside the container
    {
        let th = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(host.modules())
            .unwrap();
        th.borrow_mut().set_tick(777);

        let bl = GraphwarModuleContainer::get_module_wk::<GraphwarBanList>(host.modules())
            .unwrap();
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
                [gw2_rebuild::events::Event::PlayerInfo; 2]
            );
        }

        let sm = GraphwarModuleContainer::get_module_wk::<SoldierTable>(host.modules())
            .unwrap();
        {
            let mut s = sm.borrow_mut();
            let _ = s.add_soldier(201, 101);
            let _ = s.add_soldier(202, 101);
            let _ = s.add_soldier(203, 102);
            assert_eq!(
                host.event_queue().borrow_mut().drain_tags(),
                [gw2_rebuild::events::Event::SoldierInfo; 3]
            );
        }

        let tm = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(host.modules())
            .unwrap();
        {
            let mut t = tm.borrow_mut();
            let _ = t.add_to_team(101, GraphwarTeam::Team1);
            let _ = t.add_to_team(201, GraphwarTeam::Team1);
            let _ = t.add_to_team(202, GraphwarTeam::Team1);
            let _ = t.add_to_team(102, GraphwarTeam::Team2);
            let _ = t.add_to_team(203, GraphwarTeam::Team2);
            // The constructor wired the Team manager directly into this queue.
            assert_eq!(host.event_queue().borrow_mut().drain_tags(),
                       vec![gw2_rebuild::events::Event::TeamInfo; 5]);
        }

        let gsm = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(host.modules())
            .unwrap();
        let _ = gsm.borrow_mut().set_state(GameState::Setup);
    }

    // 1. TickRequest -> stream TickReply(777)
    host.dispatch_graphwar_event(10, GraphwarEvent::TickRequest(TickRequestEvent {}));
    assert_eq!(host.stream_tick_replies, vec![777]);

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
        host.pushed_client_events,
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
        GraphwarEvent::GameNameRequest(GameNameRequestEvent { game_name: "NotLeaderName".into() }),
    );
    host.dispatch_graphwar_event(
        10,
        GraphwarEvent::GameNameRequest(GameNameRequestEvent { game_name: "Graphwar Arena Deluxe".into() }),
    );
    {
        let gsm = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(host.modules())
            .unwrap();
        assert_eq!(gsm.borrow().game_name, "Graphwar Are");
    }

    // 4. LockRequest + Mode change requests (leader only)
    host.dispatch_graphwar_event(10, GraphwarEvent::LockRequest(LockRequestEvent { lock: true }));
    assert!(host.game_state_manager().borrow().lock);

    host.dispatch_graphwar_event(10, GraphwarEvent::AxisModeChangeRequest(AxisModeChangeRequestEvent {}));
    host.dispatch_graphwar_event(
        10,
        GraphwarEvent::FunctionModeChangeRequest(FunctionModeChangeRequestEvent {}),
    );
    host.dispatch_graphwar_event(10, GraphwarEvent::TimeModeChangeRequest(TimeModeChangeRequestEvent {}));
    host.dispatch_graphwar_event(10, GraphwarEvent::TurnModeChangeRequest(TurnModeChangeRequestEvent {}));
    {
        let mm = GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(host.modules())
            .unwrap();
        assert_eq!(mm.borrow().axis_mode, AxisMode::EveryFive);
        assert_eq!(mm.borrow().function_mode, FunctionMode::DiffEqFunction);
        assert_eq!(mm.borrow().time_mode, TimeMode::Timer2m);

        let tm = GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(host.modules())
            .unwrap();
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
        GraphwarEvent::RankRequest(RankRequestEvent { entity_id: 102, rank: Some(1450) }),
    );
    {
        let gm = GraphwarModuleContainer::get_module_wk::<GraphwarGraphicsManager>(host.modules())
            .unwrap();
        assert_eq!(gm.borrow().get_skin_graphics(101).map(String::as_str), Some("bot_3"));
        assert_eq!(gm.borrow().get_skin_graphics(201).map(String::as_str), Some("bot_3"));
        assert_eq!(gm.borrow().get_skin_graphics(202).map(String::as_str), Some("bot_3"));
        assert_eq!(gm.borrow().get_skin_graphics(102).map(String::as_str), None);

        let nm = GraphwarModuleContainer::get_module_wk::<GraphwarNameManager>(host.modules())
            .unwrap();
        assert_eq!(nm.borrow().get_name(102).as_deref(), Some("VeryLongPlayerName12345"));

        let rm = GraphwarModuleContainer::get_module_wk::<GraphwarRankManager>(host.modules())
            .unwrap();
        assert_eq!(rm.borrow().get_rank(102), Some(1450));
    }

    // 6. GameStartRequest (Setup gate -> both teams present => true)
    host.dispatch_graphwar_event(10, GraphwarEvent::GameStartRequest(GameStartRequestEvent {}));
    assert_eq!(host.setup_and_start_results, vec![true]);

    // 7. NewBotRequest consumes one player and two soldier IDs from the same allocator.
    {
        let ids = gw2_rebuild::_scaffold::id_probe::IdProbe::install(301);
        host.dispatch_graphwar_event(
            10,
            GraphwarEvent::NewBotRequest(NewBotRequestEvent { connection_id: 10, level: 4 }),
        );
        assert_eq!(ids.cursor(), 304);
    }
    assert_eq!(host.pending_new_player_requests, vec![10]);
    assert_eq!(host.pending_add_soldier_requests, vec![301, 301]);
    assert_eq!(
        host.pushed_client_events.last(),
        Some(&GraphwarEvent::BotAdded(BotAddedEvent { connection_id: 10, player_id: 301, level: 4 }))
    );

    // 8. FunctionFireRequest in WaitingForFunctions + FunctionsCalculated in SynchronizingResults
    {
        let gsm = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(host.modules())
            .unwrap();
        let _ = gsm.borrow_mut().set_state(GameState::WaitingForFunctions);
    }
    host.game_state_manager().borrow_mut().pending_fire = vec![203];
    host.dispatch_graphwar_event(
        20,
        GraphwarEvent::FunctionFireRequest(FunctionFireRequestEvent { player_id: 102 }),
    );
    assert!(host.game_state_manager().borrow().pending_fire.is_empty());
    assert_eq!(host.auto_fire_triggers, 1);

    {
        let gsm = GraphwarModuleContainer::get_module_wk::<GraphwarGameStateManager>(host.modules())
            .unwrap();
        let _ = gsm
            .borrow_mut()
            .set_state(GameState::SynchronizingResults);
    }
    host.game_state_manager().borrow_mut().sync_waiting = vec![10, 20];
    host.dispatch_graphwar_event(10, GraphwarEvent::FunctionsCalculated(FunctionsCalculatedEvent {}));
    assert_eq!(host.game_state_manager().borrow().sync_waiting, vec![20]);
    assert_eq!(host.execute_results_triggers, 0);
    host.dispatch_graphwar_event(20, GraphwarEvent::FunctionsCalculated(FunctionsCalculatedEvent {}));
    assert!(host.game_state_manager().borrow().sync_waiting.is_empty());
    assert_eq!(host.execute_results_triggers, 1);

    // 9. ChatMessageRequest pushes payloaded GraphwarEvent::ChatMessage directly
    let _ = host.event_queue().borrow_mut().drain_entries();
    host.dispatch_graphwar_event(
        20,
        GraphwarEvent::ChatMessageRequest(ChatMessageRequestEvent { entity_id: 20, message: "-skip".into() }),
    );
    let drained = host.event_queue().borrow_mut().drain_entries();
    assert_eq!(
        drained,
        vec![GraphwarEvent::ChatMessage(ChatMessageEvent { entity_id: 20, message: "-skip".into() })]
    );
}

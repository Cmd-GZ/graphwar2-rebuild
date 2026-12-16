//! 外部真值验收：`GraphwarRemoteEventHandler::handle_server_remote_event`（全部 41 显式臂 + 33 默认臂）。
//!
//! 真值来源：
//! 1. `fixtures/remote_dispatch_truth.jsonl` — 由 `tools/remote_dispatch_oracle.py` 直接在 Unicorn 中
//!    执行原版 Linux x86-64 机器码产生（133 例，覆盖全 74 判别值、守卫边界与 `GameInfo` niche 编码）；
//! 2. `fixtures/remote_dispatch_entries.tsv` — 由 `tools/remote_dispatch_audit.py` 解码原版跳表并执行
//!    入口前缀产生（验证 41 显式 / 33 默认集合）。

use std::collections::BTreeMap;

#[path = "support/event_sample.rs"]
mod event_sample;
use event_sample::event_sample;

use gw2_rebuild::events::Event;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_color_manager::GraphwarColor;
use gw2_rebuild::graphwar_effect_manager::EffectType;
use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use gw2_rebuild::graphwar_remote_event_handler::{
    GraphwarRemoteEventHandler,
    ServerRemoteHost, EXPLICIT_SERVER_TAGS, FUNCTION_POINTS_STEP,
};
use gw2_rebuild::graphwar_team_manager::GraphwarTeam;
use gw2_rebuild::graphwar_turn_manager::TurnMode;
use gw2_rebuild::turnstate::GameState;
use gw2_rebuild::Token;
use gw2_rebuild::math_function::MathFunction;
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
struct OracleCase {
    label: String,
    tag: u16,
    event: String,
    payload: Value,
    setup: Value,
    calls: Vec<OracleCall>,
    inline_writes: BTreeMap<String, Value>,
    emitted_events: Vec<OracleQueuedEvent>,
    direct_queue: Vec<OracleQueuedEvent>,
    logs: Vec<OracleLog>,
}

fn game_state_from_u8(v: u8) -> GameState {
    GameState::VARIANTS[v as usize]
}

fn team_from_u8(v: u8) -> GraphwarTeam {
    match v {
        0 => GraphwarTeam::Team1,
        1 => GraphwarTeam::Team2,
        other => panic!("unexpected team byte {other}"),
    }
}

fn axis_mode_from_u8(v: u8) -> AxisMode {
    match v {
        0 => AxisMode::NoAxis,
        1 => AxisMode::OnlyMain,
        2 => AxisMode::EveryFive,
        3 => AxisMode::EveryUnit,
        other => panic!("unexpected axis_mode byte {other}"),
    }
}

fn function_mode_from_u8(v: u8) -> FunctionMode {
    match v {
        0 => FunctionMode::NormalFunction,
        1 => FunctionMode::DiffEqFunction,
        other => panic!("unexpected function_mode byte {other}"),
    }
}

fn turn_mode_from_u8(v: u8) -> TurnMode {
    match v {
        0 => TurnMode::SequentialTurns,
        1 => TurnMode::SimultaneousTurns,
        other => panic!("unexpected turn_mode byte {other}"),
    }
}

fn time_mode_from_u8(v: u8) -> TimeMode {
    match v {
        0 => TimeMode::Timer30s,
        1 => TimeMode::Timer1m,
        2 => TimeMode::Timer2m,
        3 => TimeMode::Timer3m,
        4 => TimeMode::Timer5m,
        5 => TimeMode::TimerInf,
        other => panic!("unexpected time_mode byte {other}"),
    }
}

fn effect_type_from_u8(v: u8) -> EffectType {
    match v {
        0 => EffectType::Explosion,
        1 => EffectType::Death,
        2 => EffectType::Spark,
        3 => EffectType::Ash,
        other => panic!("unexpected effect_type byte {other}"),
    }
}

fn axis_mode_u8(m: AxisMode) -> u8 {
    match m {
        AxisMode::NoAxis => 0,
        AxisMode::OnlyMain => 1,
        AxisMode::EveryFive => 2,
        AxisMode::EveryUnit => 3,
    }
}

fn function_mode_u8(m: FunctionMode) -> u8 {
    match m {
        FunctionMode::NormalFunction => 0,
        FunctionMode::DiffEqFunction => 1,
    }
}

fn turn_mode_u8(m: TurnMode) -> u8 {
    match m {
        TurnMode::SequentialTurns => 0,
        TurnMode::SimultaneousTurns => 1,
    }
}

fn time_mode_u8(m: TimeMode) -> u8 {
    match m {
        TimeMode::Timer30s => 0,
        TimeMode::Timer1m => 1,
        TimeMode::Timer2m => 2,
        TimeMode::Timer3m => 3,
        TimeMode::Timer5m => 4,
        TimeMode::TimerInf => 5,
    }
}

fn team_u8(t: GraphwarTeam) -> u8 {
    match t {
        GraphwarTeam::Team1 => 0,
        GraphwarTeam::Team2 => 1,
    }
}

fn build_server_event(case: &OracleCase) -> GraphwarEvent {
    let p = &case.payload;
    let u32_of = |k: &str| p[k].as_u64().unwrap() as u32;
    let u8_of = |k: &str| p[k].as_u64().unwrap() as u8;
    let f64_of = |k: &str| p[k].as_f64().unwrap();
    let str_of = |k: &str| p[k].as_str().unwrap().to_string();
    match case.tag {
        2 => GraphwarEvent::TickReply(ge::TickReplyEvent { current_tick: u32_of("current_tick") }),
        5 => GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: u32_of("connection_id") }),
        6 => GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id: u32_of("connection_id"),
            reason: p["reason"].as_str().map(str::to_string),
        }),
        10 => GraphwarEvent::BotAdded(ge::BotAddedEvent {
            connection_id: u32_of("connection_id"),
            player_id: u32_of("player_id"),
            level: u32_of("level"),
        }),
        13 => GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: u32_of("player_id"),
            connection_id: u32_of("connection_id"),
        }),
        14 => GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: u32_of("entity_id") }),
        15 => GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
            soldier_id: u32_of("soldier_id"),
            player_id: u32_of("player_id"),
        }),
        23 => GraphwarEvent::TargetInfo(ge::TargetInfoEvent { target_id: u32_of("target_id") }),
        24 => GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
            entity_id: u32_of("entity_id"),
            team: team_from_u8(u8_of("team")),
        }),
        25 => GraphwarEvent::RemoveTeam(ge::RemoveTeamEvent { entity_id: u32_of("entity_id") }),
        26 => GraphwarEvent::PosInfo(ge::PosInfoEvent {
            entity_id: u32_of("entity_id"),
            pos_x: f64_of("pos_x"),
            pos_y: f64_of("pos_y"),
            radius: f64_of("radius"),
        }),
        27 => GraphwarEvent::LifeInfo(ge::LifeInfoEvent {
            entity_id: u32_of("entity_id"),
            alive: p["alive"].as_bool().unwrap(),
        }),
        28 => GraphwarEvent::LifeQueuedDeath(ge::LifeQueuedDeathEvent {
            entity_id: u32_of("entity_id"),
            tick: u32_of("tick"),
        }),
        29 => GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent { game_name: str_of("game_name") }),
        30 => GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent {
            game_state: game_state_from_u8(u8_of("game_state")),
        }),
        33 => GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: u32_of("soldier_id") }),
        35 => GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: u32_of("owner_id"),
            function: str_of("function"),
            corrected_function: p["corrected_function"].as_str().map(str::to_string),
        }),
        36 => GraphwarEvent::FunctionActive(ge::FunctionActiveEvent {
            owner_id: u32_of("owner_id"),
            active_tick: u32_of("active_tick"),
        }),
        37 => GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
            owner_id: u32_of("owner_id"),
            start_x: f64_of("start_x"),
            start_y: f64_of("start_y"),
            end_x: f64_of("end_x"),
        }),
        39 => GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}),
        40 => GraphwarEvent::AddObstacle(ge::AddObstacleEvent {
            pos_x: f64_of("pos_x"),
            pos_y: f64_of("pos_y"),
            radius: f64_of("radius"),
        }),
        41 => GraphwarEvent::DestroyObstacle(ge::DestroyObstacleEvent {
            pos_x: f64_of("pos_x"),
            pos_y: f64_of("pos_y"),
            radius: f64_of("radius"),
        }),
        42 => GraphwarEvent::QueueDestroyObstacle(ge::QueueDestroyObstacleEvent {
            pos_x: f64_of("pos_x"),
            pos_y: f64_of("pos_y"),
            radius: f64_of("radius"),
            tick: u32_of("tick"),
        }),
        43 => GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
            player_id: u32_of("player_id"),
            soldier_id: u32_of("soldier_id"),
        }),
        44 => GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
            effect_id: u32_of("effect_id"),
            pos_x: f64_of("pos_x"),
            pos_y: f64_of("pos_y"),
            effect_type: effect_type_from_u8(u8_of("effect_type")),
            start_tick: u32_of("start_tick"),
        }),
        45 => GraphwarEvent::AxisModeInfo(ge::AxisModeInfoEvent {
            axis_mode: axis_mode_from_u8(u8_of("axis_mode")),
        }),
        46 => GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent {
            function_mode: function_mode_from_u8(u8_of("function_mode")),
        }),
        47 => GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent {
            turn_mode: turn_mode_from_u8(u8_of("turn_mode")),
        }),
        48 => GraphwarEvent::TimeModeInfo(ge::TimeModeInfoEvent {
            time_mode: time_mode_from_u8(u8_of("time_mode")),
        }),
        49 => GraphwarEvent::EndOfTurnInfo(ge::EndOfTurnInfoEvent {
            end_of_turn_tick: u32_of("end_of_turn_tick"),
            time_mode: time_mode_from_u8(u8_of("time_mode")),
        }),
        51 => GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
            entity_id: u32_of("entity_id"),
            graphics_str: str_of("graphics_str"),
        }),
        53 => GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent {
            entity_id: u32_of("entity_id"),
            graphics_str: str_of("graphics_str"),
        }),
        55 => GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent {
            entity_id: u32_of("entity_id"),
            graphics_str: str_of("graphics_str"),
        }),
        56 => GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent {
            entity_id: u32_of("entity_id"),
            effect_type: effect_type_from_u8(u8_of("effect_type")),
        }),
        57 => GraphwarEvent::TurnLimitInfo(ge::TurnLimitInfoEvent {
            turn_limit: p["turn_limit"].as_u64().map(|v| v as u32),
        }),
        58 => GraphwarEvent::TurnCountInfo(ge::TurnCountInfoEvent { turn_count: u32_of("turn_count") }),
        60 => GraphwarEvent::NameInfo(ge::NameInfoEvent {
            entity_id: u32_of("entity_id"),
            name: str_of("name"),
        }),
        61 => GraphwarEvent::ColorInfo(ge::ColorInfoEvent {
            entity_id: u32_of("entity_id"),
            color: GraphwarColor::new(u8_of("r"), u8_of("g"), u8_of("b")),
        }),
        67 => GraphwarEvent::RankInfo(ge::RankInfoEvent {
            entity_id: u32_of("entity_id"),
            rank: p["rank"].as_u64().map(|v| v as u32),
        }),
        69 => GraphwarEvent::LockInfo(ge::LockInfoEvent { lock: p["lock"].as_bool().unwrap() }),
        71 => GraphwarEvent::ChatMessage(ge::ChatMessageEvent {
            entity_id: u32_of("entity_id"),
            message: str_of("message"),
        }),
        other => event_sample(other),
    }
}

struct RecorderHost {
    game_state: GameState,
    current_tick: u32,
    function_mode: FunctionMode,
    pending_deaths: Vec<u32>,
    queued_destructions: Vec<[f64; 3]>,
    pending_fire: Vec<u32>,
    has_function: bool,
    team_return: Option<GraphwarTeam>,
    calc_points: Vec<(f64, f64)>,
    saved_bits: Option<Vec<[u64; 2]>>,

    // Observed outputs mirroring OracleCase fields:
    calls: Vec<(String, Value)>,
    inline_writes: BTreeMap<String, Value>,
    emitted_events: Vec<(u16, String, Value)>,
    direct_queue: Vec<(u16, String, Value)>,
    logs: Vec<(String, String)>,
}

impl RecorderHost {
    fn from_setup(setup: &Value) -> Self {
        let pending_deaths = setup["pending_deaths"]
            .as_array()
            .map(|a| a.iter().map(|v| v.as_u64().unwrap() as u32).collect())
            .unwrap_or_default();
        let queued_destructions = setup["queued_destructions"]
            .as_array()
            .map(|a| {
                a.iter()
                    .map(|row| {
                        let r = row.as_array().unwrap();
                        [r[0].as_f64().unwrap(), r[1].as_f64().unwrap(), r[2].as_f64().unwrap()]
                    })
                    .collect()
            })
            .unwrap_or_default();
        let pending_fire = setup["pending_fire"]
            .as_array()
            .map(|a| a.iter().map(|v| v.as_u64().unwrap() as u32).collect())
            .unwrap_or_default();
        let calc_points = setup["calc_points"]
            .as_array()
            .map(|a| {
                a.iter()
                    .map(|row| {
                        let r = row.as_array().unwrap();
                        (r[0].as_f64().unwrap(), r[1].as_f64().unwrap())
                    })
                    .collect()
            })
            .unwrap_or_default();
        let team_return = match setup["get_team_return"].as_u64().unwrap_or(0) {
            0 => Some(GraphwarTeam::Team1),
            1 => Some(GraphwarTeam::Team2),
            2 => None,
            other => panic!("unexpected get_team_return {other}"),
        };
        Self {
            game_state: game_state_from_u8(setup["game_state"].as_u64().unwrap_or(1) as u8),
            current_tick: setup["current_tick"].as_u64().unwrap_or(100) as u32,
            function_mode: function_mode_from_u8(setup["function_mode"].as_u64().unwrap_or(0) as u8),
            pending_deaths,
            queued_destructions,
            pending_fire,
            has_function: setup["has_function"].as_bool().unwrap_or(true),
            team_return,
            calc_points,
            saved_bits: None,
            calls: Vec::new(),
            inline_writes: BTreeMap::new(),
            emitted_events: Vec::new(),
            direct_queue: Vec::new(),
            logs: Vec::new(),
        }
    }
}

impl ServerRemoteHost for RecorderHost {
    fn push_event(&mut self, event: GraphwarEvent) {
        match event {
            GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id }) => {
                self.direct_queue.push((7, "ConnectedToServer".into(), json!({ "u32_0": connection_id })));
            }
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) => {
                self.direct_queue.push((14, "EntityRemoved".into(), json!({ "u32_0": entity_id })));
            }
            GraphwarEvent::ChatMessage(ge::ChatMessageEvent { entity_id, message }) => {
                self.direct_queue.push((
                    71,
                    "ChatMessage".into(),
                    json!({ "entity_id": entity_id, "message": message }),
                ));
            }
            other => panic!("unexpected directly queued event {other:?}"),
        }
    }

    fn log_connection_removed(&mut self, _reason: Option<&str>) {
        self.logs.push(("connection_removed_log".into(), "line_465".into()));
    }

    fn log_unhandled_event(&mut self, _event: Event) {
        self.logs.push(("default_unhandled".into(), "line_129".into()));
    }

    fn tick_handler_get_current_tick(&mut self) -> u32 {
        self.current_tick
    }

    fn tick_handler_set_current_tick(&mut self, tick: u32) {
        self.current_tick = tick;
        self.inline_writes.insert("tick_handler.current_tick".into(), json!(tick));
    }

    fn gsm_get_state(&mut self) -> GameState {
        self.game_state
    }

    fn gsm_set_state(&mut self, state: GameState) {
        self.game_state = state;
        self.calls.push((
            "GraphwarGameStateManager::set_state".into(),
            json!({ "game_state": state.index() }),
        ));
    }

    fn gsm_set_disconnection_reason(&mut self, reason: Option<String>) {
        self.inline_writes.insert("gsm.disconnection_reason".into(), json!(reason));
    }

    fn gsm_set_name(&mut self, name: String) {
        self.inline_writes.insert("gsm.game_name".into(), json!(name));
        self.emitted_events.push((29, "GameNameInfo".into(), json!({ "game_name": name })));
    }

    fn gsm_report_fired_function(&mut self, soldier_id: u32) {
        self.pending_fire.retain(|&id| id != soldier_id);
        self.inline_writes.insert("gsm.pending_fire".into(), json!(self.pending_fire));
        self.emitted_events.push((33, "FunctionFire".into(), json!({ "u32_0": soldier_id })));
    }

    fn gsm_set_turn_limit(&mut self, turn_limit: Option<u32>) {
        self.inline_writes.insert("gsm.turn_limit".into(), json!(turn_limit));
        self.emitted_events.push((57, "TurnLimitInfo".into(), json!({ "turn_limit": turn_limit })));
    }

    fn gsm_set_turn_count(&mut self, turn_count: u32) {
        self.inline_writes.insert("gsm.turn_count".into(), json!(turn_count));
        self.emitted_events.push((58, "TurnCountInfo".into(), json!({ "u32_0": turn_count })));
    }

    fn gsm_set_lock(&mut self, lock: bool) {
        self.inline_writes.insert("gsm.lock".into(), json!(lock));
        self.emitted_events.push((69, "LockInfo".into(), json!({ "u8_0": u8::from(lock) })));
    }

    fn computer_player_add(
        &mut self,
        player_id: u32,
        level: u32,
        elite_count: u32,
        per_slot_individuals: u32,
        limit: u32,
    ) {
        self.calls.push((
            "GraphwarComputerPlayerManager::add_computer_player".into(),
            json!({
                "player_id": player_id,
                "level": level,
                "elite_count": elite_count,
                "per_slot_individuals": per_slot_individuals,
                "limit": limit,
            }),
        ));
    }

    fn player_add(&mut self, player_id: u32, connection_id: u32) {
        self.calls.push((
            "GraphwarPlayerManager::add_player[inlined]".into(),
            json!({ "player_id": player_id, "connection_id": connection_id }),
        ));
        self.emitted_events.push((
            13,
            "PlayerInfo".into(),
            json!({ "u32_0": player_id, "u32_1": connection_id }),
        ));
    }

    fn soldier_add(&mut self, soldier_id: u32, player_id: u32) {
        self.calls.push((
            "GraphwarSoldierManager::add_soldier[inlined]".into(),
            json!({ "soldier_id": soldier_id, "player_id": player_id }),
        ));
        self.emitted_events.push((
            15,
            "SoldierInfo".into(),
            json!({ "u32_0": soldier_id, "u32_1": player_id }),
        ));
    }

    fn target_add(&mut self, target_id: u32) {
        self.calls.push((
            "GraphwarTargetManager::add_target[inlined]".into(),
            json!({ "target_id": target_id }),
        ));
        self.emitted_events.push((23, "TargetInfo".into(), json!({ "u32_0": target_id })));
    }

    fn team_add(&mut self, entity_id: u32, team: GraphwarTeam) {
        self.calls.push((
            "GraphwarTeamManager::add_to_team".into(),
            json!({ "entity_id": entity_id, "team": team_u8(team) }),
        ));
    }

    fn team_remove(&mut self, entity_id: u32) {
        self.calls.push((
            "GraphwarTeamManager::remove_from_team".into(),
            json!({ "entity_id": entity_id }),
        ));
    }

    fn team_get(&mut self, entity_id: u32) -> Option<GraphwarTeam> {
        let ret_byte = match self.team_return {
            Some(GraphwarTeam::Team1) => 0u8,
            Some(GraphwarTeam::Team2) => 1,
            None => 2,
        };
        self.calls.push((
            "GraphwarTeamManager::get_team".into(),
            json!({ "entity_id": entity_id, "returned": ret_byte }),
        ));
        self.team_return
    }

    fn plane_pos_set(&mut self, entity_id: u32, pos: [f64; 3]) {
        self.calls.push((
            "GraphwarPlanePosManager::set_position".into(),
            json!({ "entity_id": entity_id, "pos_x": pos[0], "pos_y": pos[1], "radius": pos[2] }),
        ));
    }

    fn life_has_pending_death(&mut self, entity_id: u32) -> bool {
        self.pending_deaths.contains(&entity_id)
    }

    fn life_set_alive(&mut self, entity_id: u32, alive: bool, death_tick: Option<u32>) {
        self.calls.push((
            "GraphwarLifeManager::set_alive".into(),
            json!({ "entity_id": entity_id, "alive": alive, "death_tick": death_tick }),
        ));
    }

    fn life_set_queued_death(&mut self, entity_id: u32, tick: u32) {
        self.calls.push((
            "GraphwarLifeManager::set_queued_death".into(),
            json!({ "entity_id": entity_id, "tick": tick }),
        ));
    }

    fn function_set(&mut self, owner_id: u32, function: &str, corrected_function: Option<&str>) {
        self.calls.push((
            "GraphwarFunctionManager::set_function".into(),
            json!({
                "owner_id": owner_id,
                "function": function,
                "corrected_function": corrected_function,
            }),
        ));
    }

    fn function_get(&mut self, owner_id: u32) -> Option<MathFunction> {
        self.calls.push((
            "GraphwarFunctionManager::get_function".into(),
            json!({ "owner_id": owner_id, "returned_some": self.has_function }),
        ));
        self.has_function.then(|| MathFunction::from_tokens(vec![Token::constant(0.0)]))
    }

    fn function_set_active_tick(&mut self, owner_id: u32, active_tick: Option<u32>) {
        self.calls.push((
            "GraphwarFunctionManager::set_function_active_tick".into(),
            json!({ "owner_id": owner_id, "active_tick": active_tick }),
        ));
    }

    fn function_set_points(&mut self, owner_id: u32, points: Vec<(f64, f64)>) {
        self.saved_bits = Some(points.iter().map(|(x, y)| [x.to_bits(), y.to_bits()]).collect());
        let pts: Vec<[f64; 2]> = points.into_iter().map(|(x, y)| [x, y]).collect();
        self.calls.push((
            "GraphwarFunctionManager::set_function_points".into(),
            json!({ "owner_id": owner_id, "points": pts }),
        ));
    }

    fn calculate_function(
        &mut self,
        _function: &gw2_rebuild::math_function::MathFunction,
        team: GraphwarTeam,
        mode: FunctionMode,
        start_x: f64,
        start_y: f64,
        step: f64,
    ) -> Vec<(f64, f64)> {
        self.calls.push((
            "GraphwarShotCalculator::calculate_function".into(),
            json!({
                "team": team_u8(team),
                "function_mode": function_mode_u8(mode),
                "start_x": start_x,
                "start_y": start_y,
                "step": step,
            }),
        ));
        self.calc_points.clone()
    }

    fn obstacle_clear(&mut self) {
        self.calls.push(("GraphwarObstacleManager::clear_obstacles".into(), json!({})));
    }

    fn obstacle_add(&mut self, pos_x: f64, pos_y: f64, radius: f64) {
        self.calls.push((
            "GraphwarObstacleManager::add_obstacle".into(),
            json!({ "pos_x": pos_x, "pos_y": pos_y, "radius": radius }),
        ));
    }

    fn obstacle_has_queued_destruction(&mut self, pos_x: f64, pos_y: f64, radius: f64) -> bool {
        self.queued_destructions
            .iter()
            .any(|&[x, y, r]| x == pos_x && y == pos_y && r == radius)
    }

    fn obstacle_destroy(&mut self, pos_x: f64, pos_y: f64, radius: f64) {
        self.calls.push((
            "GraphwarObstacleManager::destroy_obstacle".into(),
            json!({ "pos_x": pos_x, "pos_y": pos_y, "radius": radius }),
        ));
    }

    fn obstacle_queue_destroy(&mut self, pos_x: f64, pos_y: f64, radius: f64, tick: u32) {
        self.calls.push((
            "GraphwarObstacleManager::queue_destroy_obstacle".into(),
            json!({ "pos_x": pos_x, "pos_y": pos_y, "radius": radius, "tick": tick }),
        ));
    }

    fn turn_set(&mut self, player_id: u32, soldier_id: u32) {
        self.calls.push((
            "GraphwarTurnManager::set_turn".into(),
            json!({ "player_id": player_id, "soldier_id": soldier_id }),
        ));
    }

    fn turn_set_mode(&mut self, mode: TurnMode) {
        self.calls.push((
            "GraphwarTurnManager::set_turn_mode".into(),
            json!({ "turn_mode": turn_mode_u8(mode) }),
        ));
    }

    fn turn_set_end_of_turn_tick(&mut self, end_of_turn_tick: Option<u32>) {
        // Mirror binary ABI: (timer_on: 1|0, tick: u32) where TimerInf passes timer_on = 0.
        let (timer_on, tick) = match end_of_turn_tick {
            Some(t) => (1u32, t),
            None => (0u32, 0u32),
        };
        self.calls.push((
            "GraphwarTurnManager::set_end_of_turn_tick".into(),
            json!({ "timer_on": timer_on, "tick": tick }),
        ));
    }

    fn effect_add(
        &mut self,
        effect_id: u32,
        pos: (f64, f64),
        effect_type: EffectType,
        start_tick: u32,
    ) {
        let code = effect_type.code();
        self.calls.push((
            "GraphwarEffectManager::add_effect[inlined]".into(),
            json!({
                "effect_id": effect_id,
                "pos_x": pos.0,
                "pos_y": pos.1,
                "effect_type": code,
                "start_tick": start_tick,
            }),
        ));
        self.emitted_events.push((
            44,
            "EffectInfo".into(),
            json!({
                "effect_id": effect_id,
                "pos_x": pos.0,
                "pos_y": pos.1,
                "effect_type": code,
                "start_tick": start_tick,
            }),
        ));
    }

    fn mode_set_axis(&mut self, mode: AxisMode) {
        let v = axis_mode_u8(mode);
        self.inline_writes.insert("mode_manager.axis_mode".into(), json!(v));
        self.emitted_events.push((45, "AxisModeInfo".into(), json!({ "u8_0": v })));
    }

    fn mode_set_function(&mut self, mode: FunctionMode) {
        let v = function_mode_u8(mode);
        self.function_mode = mode;
        self.inline_writes.insert("mode_manager.function_mode".into(), json!(v));
        self.emitted_events.push((46, "FunctionModeInfo".into(), json!({ "u8_0": v })));
    }

    fn mode_get_function(&mut self) -> FunctionMode {
        self.function_mode
    }

    fn mode_set_time(&mut self, mode: TimeMode) {
        let v = time_mode_u8(mode);
        self.inline_writes.insert("mode_manager.time_mode".into(), json!(v));
        self.emitted_events.push((48, "TimeModeInfo".into(), json!({ "u8_0": v })));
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

    fn entity_effect_set(&mut self, entity_id: u32, effect_type: EffectType) {
        let code = effect_type.code();
        self.calls.push((
            "GraphwarEntityEffectManager::set_entity_effect[inlined]".into(),
            json!({ "entity_id": entity_id, "effect_type": code }),
        ));
        self.emitted_events.push((
            56,
            "EntityEffectInfo".into(),
            json!({ "entity_id": entity_id, "effect_type": code }),
        ));
    }

    fn name_set(&mut self, entity_id: u32, name: String) {
        self.calls.push((
            "GraphwarNameManager::set_name".into(),
            json!({ "entity_id": entity_id, "name": name }),
        ));
    }

    fn color_set(&mut self, entity_id: u32, color: GraphwarColor) {
        self.calls.push((
            "GraphwarColorManager::set_color[inlined]".into(),
            json!({ "entity_id": entity_id, "r": color.r, "g": color.g, "b": color.b }),
        ));
        self.emitted_events.push((
            61,
            "ColorInfo".into(),
            json!({ "entity_id": entity_id, "r": color.r, "g": color.g, "b": color.b }),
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
fn all_133_machine_code_oracle_cases_match_handle_server_remote_event() {
    let text = include_str!("../fixtures/remote_dispatch_truth.jsonl");
    let mut count = 0usize;
    for (idx, line) in text.lines().enumerate() {
        let case: OracleCase = serde_json::from_str(line)
            .unwrap_or_else(|e| panic!("failed to parse fixture line {}: {e}", idx + 1));
        count += 1;

        let ev = build_server_event(&case);
        assert_eq!(ev.wire_tag(), case.tag, "tag mismatch on {}", case.label);

        let mut host = RecorderHost::from_setup(&case.setup);
        GraphwarRemoteEventHandler::dispatch_server_response(ev, &mut host);

        // Compare calls (for EndOfTurnInfo TimerInf, original passes undefined/payload tick in edx
        // while timer_on == 0 ignores tick inside set_end_of_turn_tick).
        let expected_calls: Vec<(String, Value)> = case
            .calls
            .iter()
            .map(|c| {
                let mut args = c.args.clone();
                if c.method == "GraphwarTurnManager::set_end_of_turn_tick"
                    && args["timer_on"].as_u64() == Some(0)
                {
                    args["tick"] = json!(0);
                }
                (c.method.clone(), args)
            })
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
        let expected_emitted: Vec<(u16, String, Value)> = case
            .emitted_events
            .iter()
            .map(|e| (e.tag, e.event.clone(), e.payload.clone()))
            .collect();
        assert_eq!(
            host.emitted_events, expected_emitted,
            "emitted_events mismatch on case {}",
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
        let expected_logs: Vec<(String, String)> =
            case.logs.iter().map(|l| (l.kind.clone(), l.loc.clone())).collect();
        assert_eq!(host.logs, expected_logs, "logs mismatch on case {}", case.label);
    }
    assert_eq!(count, 133, "expected all 133 oracle cases to be verified");
}

#[test]
fn routing_ledger_explicit_tags_match_explicits_const() {
    let tsv = include_str!("../fixtures/remote_dispatch_entries.tsv");
    let mut explicit = Vec::new();
    let mut default_count = 0usize;
    for line in tsv.lines() {
        if line.starts_with('#') || line.starts_with("handler\t") {
            continue;
        }
        let cols: Vec<&str> = line.split('\t').collect();
        if cols[0] != "handle_server_remote_event" {
            continue;
        }
        let tag: u16 = cols[2].parse().unwrap();
        match cols[6] {
            "explicit" => explicit.push(tag),
            "diagnostic-default" => default_count += 1,
            other => panic!("unexpected route kind {other}"),
        }
    }
    assert_eq!(explicit, EXPLICIT_SERVER_TAGS);
    assert_eq!(default_count, 33);
    assert_eq!(explicit.len() + default_count, 74);
}

#[test]
fn function_points_uses_real_shot_calculator_and_directional_clip() {
    struct RealCalcHost {
        tokens: Vec<Token>,
        team: GraphwarTeam,
        saved: Option<(u32, Vec<(f64, f64)>)>,
    }
    impl ServerRemoteHost for RealCalcHost {
        fn push_event(&mut self, _: GraphwarEvent) {}
        fn log_connection_removed(&mut self, _: Option<&str>) {}
        fn log_unhandled_event(&mut self, _: Event) {}
        fn tick_handler_get_current_tick(&mut self) -> u32 { 0 }
        fn tick_handler_set_current_tick(&mut self, _: u32) {}
        fn gsm_get_state(&mut self) -> GameState { GameState::ExecutingResults }
        fn gsm_set_state(&mut self, _: GameState) {}
        fn gsm_set_disconnection_reason(&mut self, _: Option<String>) {}
        fn gsm_set_name(&mut self, _: String) {}
        fn gsm_report_fired_function(&mut self, _: u32) {}
        fn gsm_set_turn_limit(&mut self, _: Option<u32>) {}
        fn gsm_set_turn_count(&mut self, _: u32) {}
        fn gsm_set_lock(&mut self, _: bool) {}
        fn computer_player_add(&mut self, _: u32, _: u32, _: u32, _: u32, _: u32) {}
        fn player_add(&mut self, _: u32, _: u32) {}
        fn soldier_add(&mut self, _: u32, _: u32) {}
        fn target_add(&mut self, _: u32) {}
        fn team_add(&mut self, _: u32, _: GraphwarTeam) {}
        fn team_remove(&mut self, _: u32) {}
        fn team_get(&mut self, _: u32) -> Option<GraphwarTeam> { Some(self.team) }
        fn plane_pos_set(&mut self, _: u32, _: [f64; 3]) {}
        fn life_has_pending_death(&mut self, _: u32) -> bool { false }
        fn life_set_alive(&mut self, _: u32, _: bool, _: Option<u32>) {}
        fn life_set_queued_death(&mut self, _: u32, _: u32) {}
        fn function_set(&mut self, _: u32, _: &str, _: Option<&str>) {}
        fn function_get(&mut self, _: u32) -> Option<MathFunction> { Some(MathFunction::from_tokens(self.tokens.clone())) }
        fn function_set_active_tick(&mut self, _: u32, _: Option<u32>) {}
        fn function_set_points(&mut self, owner_id: u32, points: Vec<(f64, f64)>) {
            self.saved = Some((owner_id, points));
        }
        fn obstacle_clear(&mut self) {}
        fn obstacle_add(&mut self, _: f64, _: f64, _: f64) {}
        fn obstacle_has_queued_destruction(&mut self, _: f64, _: f64, _: f64) -> bool { false }
        fn obstacle_destroy(&mut self, _: f64, _: f64, _: f64) {}
        fn obstacle_queue_destroy(&mut self, _: f64, _: f64, _: f64, _: u32) {}
        fn turn_set(&mut self, _: u32, _: u32) {}
        fn turn_set_mode(&mut self, _: TurnMode) {}
        fn turn_set_end_of_turn_tick(&mut self, _: Option<u32>) {}
        fn effect_add(&mut self, _: u32, _: (f64, f64), _: EffectType, _: u32) {}
        fn mode_set_axis(&mut self, _: AxisMode) {}
        fn mode_set_function(&mut self, _: FunctionMode) {}
        fn mode_get_function(&mut self) -> FunctionMode { FunctionMode::NormalFunction }
        fn mode_set_time(&mut self, _: TimeMode) {}
        fn graphics_set_skin(&mut self, _: u32, _: String) {}
        fn graphics_set_face(&mut self, _: u32, _: String) {}
        fn graphics_set_hat(&mut self, _: u32, _: String) {}
        fn entity_effect_set(&mut self, _: u32, _: EffectType) {}
        fn name_set(&mut self, _: u32, _: String) {}
        fn color_set(&mut self, _: u32, _: GraphwarColor) {}
        fn rank_set(&mut self, _: u32, _: Option<u32>) {}
    }

    assert_eq!(FUNCTION_POINTS_STEP, 0.01);
    // Team1: shoots left -> right from x = -2.0 to x = 1.0 along y = 0
    let mut h1 = RealCalcHost {
        tokens: gw2_rebuild::math_function::parse("0"),
        team: GraphwarTeam::Team1,
        saved: None,
    };
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
            owner_id: 230,
            start_x: -2.0,
            start_y: 0.0,
            end_x: 1.0,
        }),
        &mut h1,
    );
    let (id1, pts1) = h1.saved.expect("Team1 points saved");
    assert_eq!(id1, 230);
    assert!(pts1.len() > 250 && pts1.len() < 350, "expected ~301 points at step 0.01, got {}", pts1.len());
    assert!(pts1.iter().all(|&(x, _)| (-2.0..=1.0).contains(&x)));

    // Team2: shoots right -> left from x = 2.0 to x = -1.0 along y = 0
    let mut h2 = RealCalcHost {
        tokens: gw2_rebuild::math_function::parse("0"),
        team: GraphwarTeam::Team2,
        saved: None,
    };
    GraphwarRemoteEventHandler::dispatch_server_response(
        GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
            owner_id: 231,
            start_x: 2.0,
            start_y: 0.0,
            end_x: -1.0,
        }),
        &mut h2,
    );
    let (id2, pts2) = h2.saved.expect("Team2 points saved");
    assert_eq!(id2, 231);
    assert!(pts2.len() > 250 && pts2.len() < 350, "expected ~301 points at step 0.01, got {}", pts2.len());
    assert!(pts2.iter().all(|&(x, _)| (-1.0..=2.0).contains(&x)));
}

#[test]
fn original_enumerations_decode_in_real_event_bodies() {
    // Exercise the same top-level decoder as the connection handler. For each
    // accepted spelling check the actual enum value, then vary only that field.
    macro_rules! check {
        ($variant:ident, $field:ident, $bad:expr, $( $key:expr => $value:expr ),+ $(,)?) => {{
            let decode = |name: &str| {
                let mut data = json!({stringify!($field): name});
                if matches!(stringify!($variant), "EntityEffectInfo" | "TeamInfo") {
                    data["entity_id"] = json!(42);
                }
                let wire = json!({stringify!($variant): data}).to_string();
                GraphwarEvent::deserialize(wire.as_bytes())
            };
            $(
                let GraphwarEvent::$variant(value) = decode($key).unwrap() else {
                    panic!("wrong variant for {}", $key);
                };
                assert_eq!(value.$field, $value);
            )+
            assert!(decode($bad).is_none(), "accepted {}", $bad);
        }};
    }
    check!(AxisModeInfo, axis_mode, "Every5Units",
        "NoAxis" => AxisMode::NoAxis, "OnlyMain" => AxisMode::OnlyMain,
        "EveryFive" => AxisMode::EveryFive, "EveryUnit" => AxisMode::EveryUnit,
    );
    check!(FunctionModeInfo, function_mode, "ODE",
        "NormalFunction" => FunctionMode::NormalFunction,
        "DiffEqFunction" => FunctionMode::DiffEqFunction,
    );
    check!(TurnModeInfo, turn_mode, "Simultaneous",
        "SequentialTurns" => TurnMode::SequentialTurns,
        "SimultaneousTurns" => TurnMode::SimultaneousTurns,
    );
    check!(TimeModeInfo, time_mode, "Infinite",
        "Timer30s" => TimeMode::Timer30s, "Timer1m" => TimeMode::Timer1m,
        "Timer2m" => TimeMode::Timer2m, "Timer3m" => TimeMode::Timer3m,
        "Timer5m" => TimeMode::Timer5m, "TimerInf" => TimeMode::TimerInf,
    );
    check!(TeamInfo, team, "Team3", "Team1" => GraphwarTeam::Team1, "Team2" => GraphwarTeam::Team2);
    check!(EntityEffectInfo, effect_type, "SmokeEffect",
        "ExplosionEffect" => EffectType::Explosion, "DeathEffect" => EffectType::Death,
        "SparkEffect" => EffectType::Spark, "AshEffect" => EffectType::Ash,
    );
    check!(GameStateInfo, game_state, "Playing",
        "Connecting" => GameState::Connecting,
        "Setup" => GameState::Setup,
        "WaitingForFunctions" => GameState::WaitingForFunctions,
        "CalculatingResults" => GameState::CalculatingResults,
        "SynchronizingResults" => GameState::SynchronizingResults,
        "ExecutingResults" => GameState::ExecutingResults,
        "EndingGame" => GameState::EndingGame,
        "Disconnected" => GameState::Disconnected,
    );
}

#[test]
fn function_points_preserve_original_clip_bits_in_both_directions() {
    #[derive(Deserialize)]
    struct Clip {
        lo: u64,
        hi: u64,
        points: Vec<[u64; 2]>,
        saved: Vec<[u64; 2]>,
    }

    let cases = include_str!("../fixtures/function_sync_truth.jsonl");
    assert_eq!(cases.lines().count(), 10);
    for (i, line) in cases.lines().enumerate() {
        let case: Clip = serde_json::from_str(line).unwrap();
        for (team, start, end) in [(0, case.lo, case.hi), (1, case.hi, case.lo)] {
            let mut host = RecorderHost::from_setup(&json!({"get_team_return": team}));
            host.calc_points =
                case.points.iter().map(|&[x, y]| (f64::from_bits(x), f64::from_bits(y))).collect();
            GraphwarRemoteEventHandler::dispatch_server_response(
                GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
                    owner_id: 107,
                    start_x: f64::from_bits(start),
                    start_y: 0.0,
                    end_x: f64::from_bits(end),
                }),
                &mut host,
            );
            assert_eq!(host.saved_bits.as_ref(), Some(&case.saved), "case {i}, team {team}");
        }
    }
}

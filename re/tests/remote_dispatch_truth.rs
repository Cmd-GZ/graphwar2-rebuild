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
#[path = "support/server_delivery.rs"]
mod server_delivery;
use event_sample::event_sample;

use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_color_manager::GraphwarColor;
use gw2_rebuild::graphwar_effect_manager::EffectType;
use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use gw2_rebuild::_scaffold::re_meta::graphwar_remote_event_handler::EXPLICIT_SERVER_TAGS;
use gw2_rebuild::graphwar_remote_event_handler::{GraphwarRemoteEventHandler, FUNCTION_POINTS_STEP};
use gw2_rebuild::graphwar_team_manager::GraphwarTeam;
use gw2_rebuild::graphwar_turn_manager::TurnMode;
use gw2_rebuild::_scaffold::turnstate::GameState;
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
    modules_queried: Vec<String>,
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

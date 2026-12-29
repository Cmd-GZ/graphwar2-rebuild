//! Real `src/` parity tests against Unicorn machine-code truth fixtures:
//! - `re/fixtures/phase5_guide05_boundary_truth.jsonl` (64 rows: 22 eval, 37 trajectory, 5 settlement)
//! - `re/fixtures/waved_guide_b_truth.jsonl` (37 rows: meta, 13 parse_parens, 2 direct eval panics,
//!   10 campaign unlock, 1 mode/turn manager, 2 AI mode dispatch, 1 AI manager map/writeback,
//!   3 AI obstacles passthrough, 2 AI gen-0 target independence, 2 network broker/server bind).

#[allow(dead_code)]
#[path = "support/server_io.rs"]
mod server_io;

use std::cell::RefCell;
use std::collections::BTreeMap;
use std::io::{self, BufRead, BufReader, Write};
#[cfg(not(feature = "gdext-bindings"))]
use std::io::Read;
use std::mem::{offset_of, size_of};
use std::net::{Shutdown, SocketAddr, TcpListener, TcpStream};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::rc::Rc;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{mpsc, Arc, Mutex, OnceLock};
use std::thread;
use std::time::Duration;

use gw2_rebuild::_scaffold::offline_evolution::ScoringContext;
use gw2_rebuild::_scaffold::rng::ChaCha12;
use gw2_rebuild::graphwar_backend::{GraphwarBackend, GLOBAL_SERVER_URL, MSG_NO_GLOBAL_ADDR};
use gw2_rebuild::_scaffold::campaign_control_harness::{
    CampaignControlHarness, CampaignFileAccess, CampaignFileMode, CampaignLevelNodes,
};
use gw2_rebuild::_scaffold::campaign_model::CampaignSave;
use gw2_rebuild::graphwar_campaign_control::{CAMPAIGN_LEVEL_COUNT, CAMPAIGN_SAVE_PATH};
use gw2_rebuild::_scaffold::offline_evolution::ComputerFunctionThread;
use gw2_rebuild::graphwar_computer_player_manager::{
    BotParams, GraphwarComputerPlayerManager, NewBot,
};
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_function_evolutionator::{
    Evaluation, GraphwarFunctionEvolutionator, FunctionResult, Phase, VarMode,
};
use gw2_rebuild::graphwar_function_manager::{GraphwarFunctionData, GraphwarFunctionManager};
use gw2_rebuild::_scaffold::server_clock::{game_server_thread_with, ServerThreadConfig};
use gw2_rebuild::graphwar_game_server::GraphwarGameServer;
use gw2_rebuild::graphwar_life_manager::{GraphwarLifeData, GraphwarLifeManager, LifeState};
use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_obstacle_manager::{GraphwarObstacleData, GraphwarObstacleManager};
use gw2_rebuild::graphwar_plane_pos_manager::{
    GraphwarPlanePosData, GraphwarPlanePosManager, PosDef,
};
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::_scaffold::remote::assemble_remote_modules;
use gw2_rebuild::graphwar_root_node::Args;
#[cfg(feature = "gdext-bindings")]
use gw2_rebuild::graphwar_server_broker_handler::{
    fetch_and_parse_global_server_address_from_url, resolve_global_server_address_from_url,
};
#[cfg(not(feature = "gdext-bindings"))]
use gw2_rebuild::graphwar_server_broker_handler::resolve_global_server_address_with_transport;
use gw2_rebuild::graphwar_server_broker_handler::{
    BrokerDirectoryStage, DEFAULT_BROKER_PORT, DEFAULT_BROKER_URL,
};
use gw2_rebuild::_scaffold::shot_settle::Target;
use gw2_rebuild::graphwar_shot_calculator::{
    GraphwarShotCalculator, GraphwarShotResult,
};
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamData, GraphwarTeamManager};
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::{
    GraphwarTurnData, GraphwarTurnManager, TurnHolder, TurnMode,
};
use gw2_rebuild::math_function::MathFunction;
use gw2_rebuild::polish_notation_converter::PolishNotationConverter;
use gw2_rebuild::{_scaffold::token::Function, Token};
use serde_json::{json, Value};

const PHASE5_FIXTURE: &str = include_str!("../fixtures/phase5_guide05_boundary_truth.jsonl");
const WAVED_FIXTURE: &str = include_str!("../fixtures/waved_guide_b_truth.jsonl");

fn parse_jsonl(raw: &str) -> Vec<Value> {
    raw.lines()
        .filter(|l| !l.trim().is_empty())
        .enumerate()
        .map(|(idx, line)| {
            serde_json::from_str::<Value>(line)
                .unwrap_or_else(|e| panic!("invalid jsonl at line {}: {e}", idx + 1))
        })
        .collect()
}

fn f64_bits_hex(v: f64) -> String {
    format!("{:016x}", v.to_bits())
}

fn f64_from_hex(hex: &str) -> f64 {
    let bits = u64::from_str_radix(hex, 16)
        .unwrap_or_else(|e| panic!("invalid hex f64 bits {hex:?}: {e}"));
    f64::from_bits(bits)
}

fn classify_f64(v: f64) -> &'static str {
    if v.is_nan() {
        if (v.to_bits() >> 63) != 0 {
            "-qNaN"
        } else {
            "+qNaN"
        }
    } else if v.is_infinite() {
        if v.is_sign_negative() {
            "-inf"
        } else {
            "+inf"
        }
    } else {
        "finite"
    }
}

fn fmt_token(t: &Token) -> String {
    if t.tag() == Function::Const {
        format!("17:{}", f64_bits_hex(t.value()))
    } else {
        (t.tag() as u64).to_string()
    }
}

fn parse_token_str(s: &str) -> Token {
    if let Some(hex) = s.strip_prefix("17:") {
        return Token::CONST(f64_from_hex(hex));
    }
    let tag: u8 = s
        .parse()
        .unwrap_or_else(|e| panic!("invalid token tag {s:?}: {e}"));
    match tag {
        0 => Token::VAR_X,
        1 => Token::VAR_Y,
        2 => Token::VAR_DY,
        3 => Token::ADD,
        4 => Token::SUBTRACT,
        5 => Token::UNARY_MINUS,
        6 => Token::MULTIPLY,
        7 => Token::DIVIDE,
        8 => Token::POW,
        9 => Token::SQRT,
        10 => Token::LOG,
        11 => Token::LN,
        12 => Token::EXP,
        13 => Token::ABS,
        14 => Token::SIN,
        15 => Token::COS,
        16 => Token::TAN,
        18 => Token::LEFT_BRACKET,
        19 => Token::RIGHT_BRACKET,
        _ => panic!("unexpected token tag {tag}"),
    }
}

fn fnv64_points(pts: &[impl Copy + Into<(f64, f64)>]) -> String {
    let mut h: u64 = 0xcbf2_9ce4_8422_2325;
    for &point in pts {
        let (x, y) = point.into();
        for b in x.to_le_bytes().into_iter().chain(y.to_le_bytes()) {
            h = (h ^ u64::from(b)).wrapping_mul(0x0100_0000_01b3);
        }
    }
    format!("{h:016x}")
}

fn round_decimals(v: f64, places: i32) -> f64 {
    let scale = 10_f64.powi(places);
    (v * scale).round() / scale
}

fn encoded_ai_tokens(tokens: &[Token]) -> Value {
    Value::Array(
        tokens
            .iter()
            .map(|t| match t.tag() {
                Function::Const => json!(f64_bits_hex(t.value())),
                _ => json!(t.tag() as u64),
            })
            .collect(),
    )
}

fn encoded_ai_eval(e: Evaluation) -> Value {
    json!([f64_bits_hex(e.score), f64_bits_hex(e.dist), e.hits, e.esi])
}

// ===========================================================================
// Fixture 1: phase5_guide05_boundary_truth.jsonl (64 rows)
// ===========================================================================

#[test]
fn phase5_guide05_eval_22_rows_match_unicorn_bits() {
    let rows = parse_jsonl(PHASE5_FIXTURE);
    assert_eq!(rows.len(), 64, "phase5 fixture must contain 64 rows");

    let mut count = 0usize;
    for row in rows.iter().filter(|r| r["kind"] == "eval") {
        count += 1;
        let case = row["case"].as_str().unwrap();
        let expr = row["expr"].as_str().unwrap();
        let args = row["args_bits"].as_array().unwrap();
        assert_eq!(args.len(), 3, "{case}");
        let x = f64_from_hex(args[0].as_str().unwrap());
        let y = f64_from_hex(args[1].as_str().unwrap());
        let dy = f64_from_hex(args[2].as_str().unwrap());

        let func = MathFunction::from_text(expr);
        let got_prefix = func
            .tokens()
            .iter()
            .map(fmt_token)
            .collect::<Vec<_>>()
            .join(" ");
        assert_eq!(
            got_prefix,
            row["prefix"].as_str().unwrap(),
            "{case}: prefix mismatch for {expr:?}"
        );
        assert_eq!(
            func.len(),
            row["token_count"].as_u64().unwrap() as usize,
            "{case}: token_count"
        );

        let mut cursor = 0usize;
        let val = func.evaluate_recursive(x, y, dy, &mut cursor);
        assert_eq!(
            cursor,
            row["end_cursor"].as_u64().unwrap() as usize,
            "{case}: end_cursor"
        );
        assert_eq!(
            func.evaluate(x, y, dy).to_bits(),
            val.to_bits(),
            "{case}: evaluate() vs evaluate_recursive()"
        );
        assert_eq!(
            classify_f64(val),
            row["result_class"].as_str().unwrap(),
            "{case}: result_class"
        );
        assert_eq!(
            f64_bits_hex(val),
            row["result_bits"].as_str().unwrap(),
            "{case}: result_bits"
        );
        if let Some(expected_val) = row["result_val"].as_f64() {
            assert_eq!(
                round_decimals(val, 12),
                expected_val,
                "{case}: rounded result_val"
            );
        }
    }
    assert_eq!(count, 22, "expected 22 eval rows");
}

#[test]
fn phase5_guide05_trajectory_37_rows_match_unicorn_fnv64() {
    let rows = parse_jsonl(PHASE5_FIXTURE);
    let mut count = 0usize;
    for row in rows.iter().filter(|r| r["kind"] == "trajectory") {
        count += 1;
        let case = row["case"].as_str().unwrap();
        let expr = row["expr"].as_str().unwrap();
        let expected_corrected = row["corrected_expr"].as_str().unwrap();
        let mode_byte = row["mode"].as_u64().unwrap();
        let mode = match mode_byte {
            0 => FunctionMode::NormalFunction,
            1 => FunctionMode::DiffEqFunction,
            other => panic!("{case}: unexpected mode {other}"),
        };
        let flip = match row["flip"].as_u64().unwrap() {
            0 => false,
            1 => true,
            other => panic!("{case}: unexpected flip {other}"),
        };
        let start = row["start"].as_array().unwrap();
        let x0 = start[0].as_f64().unwrap();
        let y0 = start[1].as_f64().unwrap();
        let step = row["step"].as_f64().unwrap();

        let corrected = if mode == FunctionMode::NormalFunction {
            let start = PosDef::from([x0, y0, 0.0]);
            GraphwarShotCalculator::calculate_corrected_function(expr, &start, flip)
        } else {
            expr.to_owned()
        };
        assert_eq!(
            corrected, expected_corrected,
            "{case}: calculate_corrected_function mismatch"
        );

        let func = MathFunction::from_text(&corrected);
        let pts = GraphwarShotCalculator::calculate_function(&func, flip, mode, x0, y0, step);

        assert_eq!(
            pts.len(),
            row["n_points"].as_u64().unwrap() as usize,
            "{case}: n_points"
        );
        assert_eq!(
            fnv64_points(&pts),
            row["points_fnv64"].as_str().unwrap(),
            "{case}: bit-exact points_fnv64"
        );

        let first = pts[0];
        let last = *pts.last().unwrap();
        let last_bits = row["last_point_bits"].as_array().unwrap();
        assert_eq!(
            [f64_bits_hex(last.x), f64_bits_hex(last.y)],
            [
                last_bits[0].as_str().unwrap().to_owned(),
                last_bits[1].as_str().unwrap().to_owned()
            ],
            "{case}: last_point_bits"
        );

        let exp_first = row["first_point"].as_array().unwrap();
        assert_eq!(
            round_decimals(first.x, 6),
            exp_first[0].as_f64().unwrap(),
            "{case}: first_point.x"
        );
        assert_eq!(
            round_decimals(first.y, 6),
            exp_first[1].as_f64().unwrap(),
            "{case}: first_point.y"
        );

        let exp_last = row["last_point"].as_array().unwrap();
        assert_eq!(
            round_decimals(last.x, 6),
            exp_last[0].as_f64().unwrap(),
            "{case}: last_point.x"
        );
        assert_eq!(
            round_decimals(last.y, 6),
            exp_last[1].as_f64().unwrap(),
            "{case}: last_point.y"
        );

        let min_x = pts.iter().map(|p| p.x).fold(f64::INFINITY, f64::min);
        let max_x = pts.iter().map(|p| p.x).fold(f64::NEG_INFINITY, f64::max);
        let min_y = pts.iter().map(|p| p.y).fold(f64::INFINITY, f64::min);
        let max_y = pts.iter().map(|p| p.y).fold(f64::NEG_INFINITY, f64::max);
        let exp_xr = row["x_range"].as_array().unwrap();
        let exp_yr = row["y_range"].as_array().unwrap();
        assert_eq!(
            [round_decimals(min_x, 6), round_decimals(max_x, 6)],
            [exp_xr[0].as_f64().unwrap(), exp_xr[1].as_f64().unwrap()],
            "{case}: x_range"
        );
        assert_eq!(
            [round_decimals(min_y, 6), round_decimals(max_y, 6)],
            [exp_yr[0].as_f64().unwrap(), exp_yr[1].as_f64().unwrap()],
            "{case}: y_range"
        );
    }
    assert_eq!(count, 37, "expected 37 trajectory rows");
}

// Synthetic alias in shot_obstacle_order.py. No claim that a lobby can assign it.
#[test]
fn one_crater_truncates_both_paths_for_the_same_shooter() {
    let mut mask = GraphwarObstacleData { cells: vec![255; 600_000] };
    for pixel in (400..=600).step_by(10) {
        mask.cells[300_000 + pixel] = 0;
    }
    let mut turn = GraphwarTurnData {
        mode: TurnMode::SimultaneousTurns,
        timer_on: 1,
        end_of_turn_tick: 240,
        ..Default::default()
    };
    for player in [7, 8] {
        turn.order.push(player);
        turn.players.insert(player, TurnHolder { soldiers: vec![101], current: 0 });
    }
    let cfg = GraphwarShotCalculator {
        step: 0.5,
        mask: Arc::new(Mutex::new(mask)),
        turn: Arc::new(Mutex::new(turn)),
        rasterize_obstacles: true,
        function_mode: FunctionMode::NormalFunction,
        enabled: true,
        ..Default::default()
    };
    for (id, pos_x, pos_y, radius, team) in [
        (101, -2.0, 0.0, 0.45, GraphwarTeam::Team1),
        (102, 2.0, 0.0, 0.45, GraphwarTeam::Team2),
        (103, 1.0, 0.02, 0.45, GraphwarTeam::Team1),
        (104, 0.0, 2.0, 0.4, GraphwarTeam::Team2),
    ] {
        cfg.positions.lock().unwrap().positions.insert(id, PosDef { pos_x, pos_y, radius });
        cfg.teams.lock().unwrap().teams.insert(id, team);
        cfg.life.lock().unwrap().set(id, true, None);
    }
    for owner in [101, 102] {
        cfg.functions.lock().unwrap().set_function(owner, MathFunction::from_text("0"));
    }
    let results = GraphwarShotCalculator::calculate_shot_results(&cfg);
    use GraphwarShotResult::{Miss, Obstacle, Path};
    let [
        Obstacle { owner: 101, index: 0, x: -2.0, y: 0.0 },
        misses @ ..,
        Path { owner: 101, points: a, flip: false },
        Path { owner: 101, points: b, flip: false },
    ] = results.as_slice() else {
        panic!("unexpected events: {results:?}");
    };
    assert_eq!((a.len(), b.len()), (1, 1));
    assert_eq!(a, b);
    assert_eq!((a[0].x, a[0].y), (-2.0, 0.0));
    assert_eq!(misses.len(), 6);
    for group in misses.chunks_exact(3) {
        let mut targets: Vec<_> = group.iter().map(|e| match e {
            Miss { owner: 101, target, distance } => (*target, distance.to_bits()),
            _ => panic!("unexpected contact: {e:?}"),
        }).collect();
        targets.sort_unstable();
        assert_eq!(targets, [
            (102, 0x4010000000000000),
            (103, 0x40080022f3bfc601),
            (104, 0x4006a09e667f3bcd),
        ]);
    }
}

#[test]
fn phase5_guide05_settlement_5_rows_match_unicorn_hits_misses_paths() {
    let rows = parse_jsonl(PHASE5_FIXTURE);
    let mut count = 0usize;
    for row in rows.iter().filter(|r| r["kind"] == "settlement") {
        count += 1;
        let case = row["case"].as_str().unwrap();
        let expr = match case {
            "settle_self_immunity_and_index0_hit"
            | "settle_multi_penetration_3targets"
            | "settle_simultaneous_mutual_kill" => "0",
            "settle_1pt_nan_dud_overlap" | "settle_1pt_nan_dud_distant" => "sqrt(x)",
            other => panic!("unexpected settlement case {other}"),
        };
        let step = row["step"].as_f64().unwrap();
        let active: Vec<u32> = row["active"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_u64().unwrap() as u32)
            .collect();

        let mut pos_data = GraphwarPlanePosData::default();
        let mut life_data = GraphwarLifeData::default();
        let mut team_data = GraphwarTeamData::default();
        for unit in row["units"].as_array().unwrap() {
            let u = unit.as_array().unwrap();
            let id = u[0].as_u64().unwrap() as u32;
            let x = u[1].as_f64().unwrap();
            let y = u[2].as_f64().unwrap();
            let radius = u[3].as_f64().unwrap();
            let team = match u[4].as_u64().unwrap() {
                0 => GraphwarTeam::Team1,
                1 => GraphwarTeam::Team2,
                other => panic!("{case}: unexpected team {other}"),
            };
            pos_data.positions.insert(
                id,
                PosDef {
                    pos_x: x,
                    pos_y: y,
                    radius,
                },
            );
            life_data.set(id, true, None);
            team_data.teams.insert(id, team);
        }

        let mut turn_data = GraphwarTurnData {
            mode: TurnMode::SimultaneousTurns,
            timer_on: 1,
            end_of_turn_tick: 240,
            ..Default::default()
        };
        let mut func_data = GraphwarFunctionData::default();
        let parsed = MathFunction::from_text(expr);
        for (idx, &shooter_id) in active.iter().enumerate() {
            let pid = 7 + idx as u32;
            turn_data.order.push(pid);
            turn_data.players.insert(
                pid,
                TurnHolder {
                    soldiers: vec![shooter_id],
                    current: 0,
                },
            );
            func_data.set_function(shooter_id, parsed.clone());
        }

        let cfg = GraphwarShotCalculator {
            step,
            mask: Arc::new(Mutex::new(GraphwarObstacleData::new())),
            positions: Arc::new(Mutex::new(pos_data)),
            life: Arc::new(Mutex::new(life_data)),
            turn: Arc::new(Mutex::new(turn_data)),
            functions: Arc::new(Mutex::new(func_data)),
            teams: Arc::new(Mutex::new(team_data)),
            rasterize_obstacles: false,
            function_mode: FunctionMode::NormalFunction,
            enabled: true,
            count_obstacles: false,
        };

        let results = GraphwarShotCalculator::calculate_shot_results(&cfg);

        let mut got_paths = Vec::new();
        let mut got_hits = Vec::new();
        let mut got_misses = Vec::new();
        let mut last_hit_idx = 0u32;
        for ev in results {
            match ev {
                GraphwarShotResult::Path { owner, points, flip } => {
                    let team = cfg.teams.lock().unwrap().get_team(owner).unwrap();
                    assert_eq!(flip, team == GraphwarTeam::Team2, "{case}: direction of {owner}");
                    got_paths.push((owner, points.len(), fnv64_points(&points)));
                }
                GraphwarShotResult::Hit { target, index } => {
                    assert!(
                        index >= last_hit_idx,
                        "{case}: hits must be ordered by non-decreasing point index"
                    );
                    last_hit_idx = index;
                    got_hits.push((index, target));
                }
                GraphwarShotResult::Miss {
                    owner,
                    target,
                    distance,
                } => {
                    got_misses.push((owner, target, f64_bits_hex(distance)));
                }
                GraphwarShotResult::Obstacle { .. } | GraphwarShotResult::Count { .. } => {
                    panic!("{case}: unexpected obstacle/count event in empty-air settlement");
                }
            }
        }

        let mut exp_paths: Vec<(u32, usize, String)> = row["paths"]
            .as_array()
            .unwrap()
            .iter()
            .map(|p| {
                let a = p.as_array().unwrap();
                assert_eq!(a[0].as_str().unwrap(), "path");
                (
                    a[1].as_u64().unwrap() as u32,
                    a[2].as_u64().unwrap() as usize,
                    a[3].as_str().unwrap().to_owned(),
                )
            })
            .collect();
        let mut exp_hits: Vec<(u32, u32)> = row["hits"]
            .as_array()
            .unwrap()
            .iter()
            .map(|h| {
                let a = h.as_array().unwrap();
                assert_eq!(a[0].as_str().unwrap(), "hit");
                (
                    a[2].as_u64().unwrap() as u32,
                    a[1].as_u64().unwrap() as u32,
                )
            })
            .collect();
        let mut exp_misses: Vec<(u32, u32, String)> = row["misses"]
            .as_array()
            .unwrap()
            .iter()
            .map(|m| {
                let a = m.as_array().unwrap();
                assert_eq!(a[0].as_str().unwrap(), "miss");
                (
                    a[1].as_u64().unwrap() as u32,
                    a[2].as_u64().unwrap() as u32,
                    a[3].as_str().unwrap().to_owned(),
                )
            })
            .collect();

        got_paths.sort_unstable();
        exp_paths.sort_unstable();
        got_hits.sort_unstable();
        exp_hits.sort_unstable();
        got_misses.sort_unstable();
        exp_misses.sort_unstable();

        assert_eq!(got_paths, exp_paths, "{case}: paths mismatch");
        assert_eq!(got_hits, exp_hits, "{case}: hits mismatch");
        assert_eq!(got_misses, exp_misses, "{case}: misses mismatch");
    }
    assert_eq!(count, 5, "expected 5 settlement rows");
}

// ===========================================================================
// Fixture 2: waved_guide_b_truth.jsonl (37 rows)
// ===========================================================================

#[test]
fn waved_parse_parens_13_rows_and_2_direct_eval_panics_match_unicorn() {
    let rows = parse_jsonl(WAVED_FIXTURE);
    assert_eq!(rows.len(), 37, "waved fixture must contain 37 rows");

    // Row 1: meta
    let meta_rows: Vec<&Value> = rows.iter().filter(|r| r["suite"] == "meta").collect();
    assert_eq!(meta_rows.len(), 1);
    assert_eq!(
        meta_rows[0]["sha256"].as_str().unwrap(),
        "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
    );
    assert_eq!(
        meta_rows[0]["positive_got_control"].as_str().unwrap(),
        "0x9bac98->0x3c2530"
    );

    // Rows 2..=14: 13 parse_parens rows
    let mut paren_count = 0usize;
    for row in rows.iter().filter(|r| r["suite"] == "parse_parens") {
        paren_count += 1;
        let expr = row["expr"].as_str().unwrap();
        let expected_infix: Vec<String> = row["infix_tokens"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap().to_owned())
            .collect();
        let expected_prefix: Vec<String> = row["prefix_tokens"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap().to_owned())
            .collect();
        let infix_has_paren = row["infix_has_paren"].as_bool().unwrap();
        let prefix_has_paren = row["prefix_has_paren"].as_bool().unwrap();
        assert!(!prefix_has_paren, "{expr:?}: fixture guarantees no parens in prefix");

        // Verify real MathFunction::from_text end-to-end
        let func = MathFunction::from_text(expr);
        assert_eq!(
            func.len(),
            row["prefix_len"].as_u64().unwrap() as usize,
            "{expr:?}: prefix_len"
        );
        let got_prefix_has_paren = func
            .tokens()
            .iter()
            .any(|t| matches!(*t, Token::LEFT_BRACKET | Token::RIGHT_BRACKET));
        assert_eq!(
            got_prefix_has_paren, prefix_has_paren,
            "{expr:?}: prefix_has_paren"
        );
        let got_prefix: Vec<String> = func.tokens().iter().map(fmt_token).collect();
        assert_eq!(got_prefix, expected_prefix, "{expr:?}: prefix_tokens");

        // Verify PolishNotationConverter::to_polish_notation directly from recorded infix tokens
        let infix_tokens: Vec<Token> = expected_infix.iter().map(|s| parse_token_str(s)).collect();
        assert_eq!(
            infix_tokens
                .iter()
                .any(|t| matches!(*t, Token::LEFT_BRACKET | Token::RIGHT_BRACKET)),
            infix_has_paren,
            "{expr:?}: infix_has_paren"
        );
        let converted = PolishNotationConverter::to_polish_notation(infix_tokens);
        let converted_fmt: Vec<String> = converted.iter().map(fmt_token).collect();
        assert_eq!(
            converted_fmt, expected_prefix,
            "{expr:?}: PolishNotationConverter direct parity"
        );

        // Verify MathFunction::evaluate_recursive exact bit parity & cursor
        let eval_x = row["eval_x"].as_f64().unwrap();
        let mut cursor = 0usize;
        let val = func.evaluate_recursive(eval_x, 0.0, 0.0, &mut cursor);
        assert_eq!(
            cursor,
            row["eval_cursor"].as_u64().unwrap() as usize,
            "{expr:?}: eval_cursor"
        );
        assert_eq!(
            f64_bits_hex(val),
            row["eval_bits"].as_str().unwrap(),
            "{expr:?}: eval_bits"
        );
        assert_eq!(
            func.evaluate(eval_x, 0.0, 0.0).to_bits(),
            val.to_bits(),
            "{expr:?}: evaluate() bit parity"
        );
        if let Some(expected_val) = row["eval_val"].as_f64() {
            assert_eq!(round_decimals(val, 12), expected_val, "{expr:?}: eval_val");
        }
    }
    assert_eq!(paren_count, 13, "expected 13 parse_parens rows");

    // Rows 15..=16: 2 parse_parens_direct_eval_panic rows
    let mut panic_count = 0usize;
    for row in rows
        .iter()
        .filter(|r| r["suite"] == "parse_parens_direct_eval_panic")
    {
        panic_count += 1;
        assert!(row["panicked"].as_bool().unwrap());
        let tags: Vec<Token> = row["injected_tags"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| parse_token_str(&v.as_u64().unwrap().to_string()))
            .collect();
        let function = MathFunction::from_tokens(tags);
        let tags = function.tokens();
        let eval_res = catch_unwind(AssertUnwindSafe(|| {
            function.evaluate_recursive(3.0, 0.0, 0.0, &mut 0)
        }));
        assert!(
            eval_res.is_err(),
            "direct evaluation of injected paren tokens {tags:?} must panic"
        );
        let text_res = catch_unwind(AssertUnwindSafe(|| {
            function.to_string()
        }));
        assert!(
            text_res.is_err(),
            "to_string of injected paren tokens {tags:?} must panic"
        );
    }
    assert_eq!(panic_count, 2, "expected 2 direct eval panic rows");
}

struct MockCampaignFs {
    file_text: Option<String>,
    writes: Vec<String>,
    active_mode: Option<CampaignFileMode>,
}

impl MockCampaignFs {
    fn new(file_text: Option<String>) -> Self {
        Self {
            file_text,
            writes: Vec::new(),
            active_mode: None,
        }
    }
}

impl CampaignFileAccess for MockCampaignFs {
    fn open(&mut self, path: &str, mode: CampaignFileMode) -> bool {
        assert_eq!(path, CAMPAIGN_SAVE_PATH);
        assert!(self.active_mode.is_none());
        let ok = match mode {
            CampaignFileMode::Read => self.file_text.is_some(),
            CampaignFileMode::Write => true,
        };
        if ok {
            self.active_mode = Some(mode);
        }
        ok
    }

    fn get_as_text(&mut self) -> String {
        assert_eq!(self.active_mode, Some(CampaignFileMode::Read));
        self.file_text.clone().unwrap()
    }

    fn store_string(&mut self, text: &str) {
        assert_eq!(self.active_mode, Some(CampaignFileMode::Write));
        self.writes.push(text.to_owned());
        self.file_text = Some(text.to_owned());
    }

    fn close(&mut self) {
        assert!(self.active_mode.is_some());
        self.active_mode = None;
    }
}

#[derive(Default)]
struct MockCampaignNodes {
    visibility: Vec<(String, bool)>,
}

impl CampaignLevelNodes for MockCampaignNodes {
    fn set_level_visible(&mut self, node_name: &str, visible: bool) -> Option<()> {
        self.visibility.push((node_name.to_owned(), visible));
        Some(())
    }
}

#[test]
fn waved_campaign_unlock_10_rows_match_unicorn() {
    let rows = parse_jsonl(WAVED_FIXTURE);

    // Row 17: campaign_unlock_elf
    let elf_rows: Vec<&Value> = rows
        .iter()
        .filter(|r| r["suite"] == "campaign_unlock_elf")
        .collect();
    assert_eq!(elf_rows.len(), 1);
    let upper = elf_rows[0]["loop_upper_inclusive"].as_u64().unwrap() as u32;
    assert_eq!(CAMPAIGN_LEVEL_COUNT, upper + 1);
    for limit in [0u32, 1, 20, 21] {
        let mut ctrl = CampaignControlHarness::new(MockCampaignNodes::default());
        ctrl.show_hide_campaign_levels(limit);
        let expected: Vec<(String, bool)> = (0..=upper)
            .map(|i| (format!("level_{i}"), i <= limit))
            .collect();
        assert_eq!(ctrl.root_node.visibility, expected, "show_hide({limit})");
    }

    // Rows 18..=23: 6 campaign_unlock_load rows
    let mut load_count = 0usize;
    for row in rows.iter().filter(|r| r["suite"] == "campaign_unlock_load") {
        load_count += 1;
        let file_text = row["file_text"].as_str().map(str::to_owned);
        let mut fs = MockCampaignFs::new(file_text.clone());
        let mut ctrl = CampaignControlHarness::new(MockCampaignNodes::default());
        ctrl.load_current_level(&mut fs);
        assert!(fs.active_mode.is_none());

        let vis: Vec<&str> = ctrl
            .root_node
            .visibility
            .iter()
            .filter_map(|(n, v)| v.then_some(n.as_str()))
            .collect();
        let hid: Vec<&str> = ctrl
            .root_node
            .visibility
            .iter()
            .filter_map(|(n, v)| (!v).then_some(n.as_str()))
            .collect();

        assert_eq!(
            vis.len(),
            row["visible_count"].as_u64().unwrap() as usize,
            "load({file_text:?}): visible_count"
        );
        assert_eq!(
            hid.len(),
            row["hidden_count"].as_u64().unwrap() as usize,
            "load({file_text:?}): hidden_count"
        );
        let exp_range: Vec<&str> = row["visible_range"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        let got_range = if vis.is_empty() {
            vec![]
        } else {
            vec![vis[0], *vis.last().unwrap()]
        };
        assert_eq!(got_range, exp_range, "load({file_text:?}): visible_range");
        assert_eq!(
            hid.first().copied(),
            row["first_hidden"].as_str(),
            "load({file_text:?}): first_hidden"
        );

        let limits = row["show_hide_limits"].as_array().unwrap();
        assert_eq!(limits.len(), 1);
        let lim = limits[0].as_u64().unwrap() as u32;
        let expected_vis: Vec<(String, bool)> = (0..CAMPAIGN_LEVEL_COUNT)
            .map(|i| (format!("level_{i}"), i <= lim))
            .collect();
        assert_eq!(ctrl.root_node.visibility, expected_vis);

        // Cross-check CampaignSave model agrees on unlocked level set
        let save = CampaignSave::from_text(file_text.as_deref());
        for i in 0..CAMPAIGN_LEVEL_COUNT {
            assert_eq!(
                save.is_level_unlocked(i),
                i <= lim,
                "CampaignSave({file_text:?}) level_{i}"
            );
        }
    }
    assert_eq!(load_count, 6, "expected 6 campaign_unlock_load rows");

    // Rows 24..=26: 3 campaign_unlock_save rows
    let mut save_count = 0usize;
    for row in rows.iter().filter(|r| r["suite"] == "campaign_unlock_save") {
        save_count += 1;
        let existing = row["existing"].as_str().map(str::to_owned);
        let new_text = row["new_text"].as_str().unwrap();
        let mut fs = MockCampaignFs::new(existing.clone());
        let mut ctrl = CampaignControlHarness::new(MockCampaignNodes::default());
        ctrl.save_current_level(new_text, &mut fs);
        assert!(fs.active_mode.is_none());

        let exp_writes: Vec<String> = row["writes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap().to_owned())
            .collect();
        assert_eq!(
            fs.writes, exp_writes,
            "save({existing:?}, {new_text:?}): writes"
        );
        assert_eq!(
            fs.file_text.as_deref(),
            row["final_file"].as_str(),
            "save({existing:?}, {new_text:?}): final_file"
        );

        let vis: Vec<&str> = ctrl
            .root_node
            .visibility
            .iter()
            .filter_map(|(n, v)| v.then_some(n.as_str()))
            .collect();
        assert_eq!(
            vis.len(),
            row["visible_count"].as_u64().unwrap() as usize,
            "save({existing:?}, {new_text:?}): visible_count"
        );
        let exp_range: Vec<&str> = row["visible_range"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        let got_range = if vis.is_empty() {
            vec![]
        } else {
            vec![vis[0], *vis.last().unwrap()]
        };
        assert_eq!(
            got_range, exp_range,
            "save({existing:?}, {new_text:?}): visible_range"
        );

        let exp_limits: Vec<u32> = row["show_hide_limits"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_u64().unwrap() as u32)
            .collect();
        let expected_vis: Vec<(String, bool)> = exp_limits
            .iter()
            .flat_map(|&lim| (0..CAMPAIGN_LEVEL_COUNT).map(move |i| (format!("level_{i}"), i <= lim)))
            .collect();
        assert_eq!(
            ctrl.root_node.visibility, expected_vis,
            "save({existing:?}, {new_text:?}): visibility"
        );
    }
    assert_eq!(save_count, 3, "expected 3 campaign_unlock_save rows");
}

#[test]
fn waved_mode_and_turn_manager_offsets_and_deltas_match_unicorn() {
    let rows = parse_jsonl(WAVED_FIXTURE);
    let mode_rows: Vec<&Value> = rows
        .iter()
        .filter(|r| r["suite"] == "ai_mode_manager_offsets")
        .collect();
    assert_eq!(mode_rows.len(), 1);
    let row = mode_rows[0];

    // Verify RcInner layout offsets (+0x30 time_mode, +0x31 axis_mode, +0x32 function_mode)
    let rc_size = row["rc_size"].as_u64().unwrap() as usize;
    let self_off = row["self_offset_in_rc"].as_u64().unwrap() as usize;
    assert_eq!(self_off + size_of::<GraphwarModeManager>(), rc_size);
    assert_eq!(self_off + offset_of!(GraphwarModeManager, time_mode), 0x30);
    assert_eq!(self_off + offset_of!(GraphwarModeManager, axis_mode), 0x31);
    assert_eq!(
        self_off + offset_of!(GraphwarModeManager, function_mode),
        0x32
    );

    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let container = Rc::new(RefCell::new(GraphwarModuleContainer::new()));

    let mode_mgr = GraphwarModeManager::new(&mut handler, queue.clone(), Rc::downgrade(&container));
    let turn_mgr = GraphwarTurnManager::new(&mut handler, queue.clone(), Rc::downgrade(&container));
    let life_mgr = LifeState::new(&mut handler, queue.clone());
    let tick_mgr = GraphwarTickHandler::new(&mut handler, queue.clone());
    {
        let mut c = container.borrow_mut();
        c.add_module(mode_mgr.clone());
        c.add_module(turn_mgr.clone());
        c.add_module(life_mgr.clone());
        c.add_module(tick_mgr.clone());
    }

    // Verify +0x30..+0x32 initial bytes [1, 3, 0]
    let init_bytes = {
        let m = mode_mgr.borrow();
        [m.time_mode as u8, m.axis_mode as u8, m.function_mode as u8]
    };
    let exp_init: Vec<u8> = row["init_rc_0x30_0x32"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_u64().unwrap() as u8)
        .collect();
    assert_eq!(init_bytes.as_slice(), exp_init.as_slice());
    assert_eq!(mode_mgr.borrow().time_mode, TimeMode::Timer1m);
    assert_eq!(mode_mgr.borrow().axis_mode, AxisMode::EveryUnit);
    assert_eq!(mode_mgr.borrow().function_mode, FunctionMode::NormalFunction);

    // Verify send_all_info_events produces [[45, 3], [46, 0], [48, 1]]
    mode_mgr.borrow_mut().send_all_info_events();
    let drained: Vec<[u32; 2]> = queue
        .borrow_mut()
        .drain_entries()
        .into_iter()
        .map(|entry| match entry {
            GraphwarEvent::AxisModeInfo(ge::AxisModeInfoEvent { axis_mode }) => {
                [45, axis_mode as u32]
            }
            GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent { function_mode }) => {
                [46, function_mode as u32]
            }
            GraphwarEvent::TimeModeInfo(ge::TimeModeInfoEvent { time_mode }) => {
                [48, time_mode as u32]
            }
            other => panic!("unexpected mode info event {other:?}"),
        })
        .collect();
    assert_eq!(json!(drained), row["send_all_info_events"]);

    // Verify GraphwarTurnManager (Vec<soldier_id>, cursor) arrival order & cursor init 0
    let p16 = &row["turn_manager_player16_entry"];
    let pid = p16["map_key_player_id"].as_u64().unwrap() as u32;
    let soldier_order: Vec<u32> = p16["soldier_vec_order"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_u64().unwrap() as u32)
        .collect();
    for (idx, &sid) in soldier_order.iter().enumerate() {
        turn_mgr.borrow_mut().set_turn(pid, sid);
        let data = turn_mgr.borrow().data.lock().unwrap().clone();
        assert_eq!(
            data.players[&pid].current, idx,
            "cursor must start at 0 and track inserted soldier index"
        );
    }
    let _ = queue.borrow_mut().drain_entries();
    {
        let tm = turn_mgr.borrow();
        let data = tm.data.lock().unwrap();
        assert_eq!(data.players[&pid].soldiers, soldier_order);
        assert_eq!(
            data.players[&pid].current,
            p16["cursor_after_3_inserts"].as_u64().unwrap() as usize
        );
    }

    // Also verify initialize_soldiers_turns initializes cursor to 0 with preserved arrival Vec order
    {
        let player_mgr =
            GraphwarPlayerManager::new(&mut handler, queue.clone(), Rc::downgrade(&container));
        let soldier_mgr = SoldierTable::new(&mut handler, queue.clone(), Rc::downgrade(&container));
        {
            let mut c = container.borrow_mut();
            c.add_module(player_mgr.clone());
            c.add_module(soldier_mgr.clone());
        }
        player_mgr.borrow_mut().add_player(pid, 1);
        for &sid in &soldier_order {
            soldier_mgr.borrow_mut().add_soldier(sid, pid);
        }
        let fresh_turn =
            GraphwarTurnManager::new(&mut handler, queue.clone(), Rc::downgrade(&container));
        fresh_turn.borrow_mut().initialize_soldiers_turns();
        let ft = fresh_turn.borrow();
        let data = ft.data.lock().unwrap();
        assert_eq!(data.players[&pid].current, 0);
        assert_eq!(data.players[&pid].soldiers.len(), soldier_order.len());
        let mut sorted_got = data.players[&pid].soldiers.clone();
        let mut sorted_exp = soldier_order.clone();
        sorted_got.sort_unstable();
        sorted_exp.sort_unstable();
        assert_eq!(sorted_got, sorted_exp);
        let _ = queue.borrow_mut().drain_entries();
    }

    // Mark all 3 soldiers alive and verify all 6 time_mode deltas from tick 100
    for &sid in &soldier_order {
        life_mgr.borrow_mut().set_alive(sid, true, None);
    }
    let _ = queue.borrow_mut().drain_entries();

    let deltas = row["time_mode_deltas_from_tick_100"].as_array().unwrap();
    assert_eq!(deltas.len(), 6);
    for entry in deltas {
        let tm_byte = entry["time_mode_byte"].as_u64().unwrap() as u8;
        let has_timer = entry["has_timer"].as_bool().unwrap();
        let exp_delta = entry["delta_ticks"].as_u64().map(|v| v as u32);
        let tm = match tm_byte {
            0 => TimeMode::Timer30s,
            1 => TimeMode::Timer1m,
            2 => TimeMode::Timer2m,
            3 => TimeMode::Timer3m,
            4 => TimeMode::Timer5m,
            5 => TimeMode::TimerInf,
            other => panic!("unexpected time_mode_byte {other}"),
        };
        mode_mgr.borrow_mut().set_time_mode(tm);
        let _ = queue.borrow_mut().drain_entries();
        tick_mgr.borrow_mut().current_tick = 100;
        turn_mgr.borrow_mut().next_turn();

        let deadline = turn_mgr.borrow().panel_deadline();
        assert_eq!(deadline.is_some(), has_timer, "time_mode {tm_byte}");
        assert_eq!(
            deadline.map(|t| t - 100),
            exp_delta,
            "time_mode {tm_byte}: delta_ticks"
        );

        let eot_events: Vec<(u32, TimeMode)> = queue
            .borrow_mut()
            .drain_entries()
            .into_iter()
            .filter_map(|e| match e {
                GraphwarEvent::EndOfTurnInfo(ge::EndOfTurnInfoEvent {
                    end_of_turn_tick,
                    time_mode,
                }) => Some((end_of_turn_tick, time_mode)),
                _ => None,
            })
            .collect();
        assert_eq!(
            eot_events,
            vec![(exp_delta.map(|d| 100 + d).unwrap_or(0), tm)],
            "time_mode {tm_byte}: EndOfTurnInfo"
        );
    }
}

fn collect_bot_requests(event: &GraphwarEvent) -> Option<Value> {
    match event {
        GraphwarEvent::FunctionUpdateRequest(ge::FunctionUpdateRequestEvent {
            player_id,
            function,
        }) => Some(json!([34, player_id, function])),
        GraphwarEvent::FunctionFireRequest(ge::FunctionFireRequestEvent { player_id }) => {
            Some(json!([32, player_id]))
        }
        _ => None,
    }
}

#[test]
fn waved_ai_mode_dispatch_and_manager_writeback_match_unicorn() {
    let rows = parse_jsonl(WAVED_FIXTURE);

    // Rows 28..=29: 2 ai_mode_dispatch rows (Normal vs DiffEq from GraphwarModeManager +0x32)
    let mut dispatch_count = 0usize;
    for row in rows.iter().filter(|r| r["suite"] == "ai_mode_dispatch") {
        dispatch_count += 1;
        let mode_byte = row["rc_mode_plus_0x32"].as_u64().unwrap() as u8;
        let closure_mode = row["closure_plus_0x80"].as_u64().unwrap() as u8;
        let expected_score_calls = row["score_calls"].as_u64().unwrap() as usize;
        let expected_sent_len = row["sent_population_len"].as_u64().unwrap() as usize;

        assert_eq!(offset_of!(ComputerFunctionThread, mode), 0x80);
        assert_eq!(mode_byte, closure_mode);

        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let modules = assemble_remote_modules(queue.clone());
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let captured = Rc::new(RefCell::new(None::<ComputerFunctionThread>));
        let capture_slot = captured.clone();

        let bots = GraphwarComputerPlayerManager::new(&mut handler, queue.clone(), Rc::downgrade(&modules));
        let _worker = gw2_rebuild::_scaffold::offline_evolution::WorkerProbe::attach(&bots, move |job| {
            assert!(capture_slot.borrow_mut().replace(job).is_none());
            None
        });
        modules.borrow_mut().add_module(bots.clone());

        let posted = Rc::new(RefCell::new(Vec::<Value>::new()));
        for ev_name in [
            "function_update_request_event",
            "function_fire_request_event",
        ] {
            let sink = posted.clone();
            handler.subscribe_to_event(
                ev_name,
                Box::new(move |ev| {
                    if let Some(v) = collect_bot_requests(ev) {
                        sink.borrow_mut().push(v);
                    }
                }),
            );
        }

        // Prepare identical state to ThreadProbe::prepare(initial=())
        {
            let m = modules.borrow();
            let mask: Vec<u8> = (0..600_000).map(|i| i as u8).collect();
            m.get_module::<GraphwarObstacleManager>()
                .unwrap()
                .borrow()
                .data
                .lock()
                .unwrap()
                .cells = mask;
            m.get_module::<GraphwarModeManager>()
                .unwrap()
                .borrow_mut()
                .function_mode = match mode_byte {
                0 => FunctionMode::NormalFunction,
                1 => FunctionMode::DiffEqFunction,
                _ => unreachable!(),
            };
            m.get_module::<GraphwarPlanePosManager>()
                .unwrap()
                .borrow()
                .data
                .lock()
                .unwrap()
                .positions
                .extend([
                    (101, [0.0, 0.0, 0.45].into()),
                    (102, [1.0, 0.0, 0.45].into()),
                ]);
            let life = m
                .get_module::<GraphwarLifeManager>()
                .unwrap()
                .borrow()
                .data
                .clone();
            life.lock().unwrap().set(101, true, None);
            life.lock().unwrap().set(102, true, None);
            {
                let turn_arc = m
                    .get_module::<GraphwarTurnManager>()
                    .unwrap()
                    .borrow()
                    .data
                    .clone();
                let mut t = turn_arc.lock().unwrap();
                t.order = vec![7];
                t.players.insert(
                    7,
                    TurnHolder {
                        soldiers: vec![101],
                        current: 0,
                    },
                );
                t.timer_on = 1;
                t.end_of_turn_tick = 240;
            }
            m.get_module::<GraphwarFunctionManager>()
                .unwrap()
                .borrow()
                .data
                .lock()
                .unwrap()
                .set_function(101, MathFunction::from_tokens(vec![]));
            let team_arc = m
                .get_module::<GraphwarTeamManager>()
                .unwrap()
                .borrow()
                .data
                .clone();
            team_arc
                .lock()
                .unwrap()
                .teams
                .extend([(101, GraphwarTeam::Team1), (102, GraphwarTeam::Team2)]);
        }

        let seed: [u8; 32] = std::array::from_fn(|i| i as u8);
        let mut rng = ChaCha12::from_seed(&seed);
        let name_word = rng.next_u64();
        bots.borrow_mut()
            .add_with_name_word(NewBot::with_params(7, 1, 10, 5, 5), name_word);
        handler.process_events();

        queue
            .borrow_mut()
            .add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                player_id: 7,
                soldier_id: 101,
            }));
        handler.process_events();

        let mut job = captured.borrow_mut().take().expect("TurnInfo must launch worker");
        assert_eq!(job.mode as u8, closure_mode);

        // Also run an instrumented scoring count pass with identical inputs to verify exact score_calls
        {
            let m = modules.borrow();
            let mask_clone = job.mask.clone();
            let mut ai_probe = GraphwarFunctionEvolutionator::new(
                mask_clone,
                m.get_module::<GraphwarPlanePosManager>()
                    .unwrap()
                    .borrow()
                    .data
                    .clone(),
                m.get_module::<GraphwarLifeManager>()
                    .unwrap()
                    .borrow()
                    .data
                    .clone(),
                m.get_module::<GraphwarTurnManager>()
                    .unwrap()
                    .borrow()
                    .data
                    .clone(),
                m.get_module::<GraphwarFunctionManager>()
                    .unwrap()
                    .borrow()
                    .data
                    .clone(),
                m.get_module::<GraphwarTeamManager>()
                    .unwrap()
                    .borrow()
                    .data
                    .clone(),
                job.mode,
                job.params.limit,
                job.through_obstacles,
            );
            let search = job.params.search(job.mode);
            let mut rng_probe = ChaCha12::from_seed(&seed);
            let _ = rng_probe.next_u64();
            let mut score_calls = 0usize;
            let mut clock = || Duration::from_nanos(0);
            let _ = match job.mode {
                VarMode::Normal => GraphwarFunctionEvolutionator::calculate_functions_with_score(
                    vec![],
                    &search,
                    VarMode::Normal,
                    (0.0, 0.0),
                    false,
                    &mut || rng_probe.next_u64(),
                    &mut clock,
                    |func, phase| {
                        score_calls += 1;
                        ai_probe.score_function(func, 101, phase.step())
                    },
                ),
                VarMode::DiffEq => {
                    GraphwarFunctionEvolutionator::calculate_functions_old_with_score(
                        Some(MathFunction::from_tokens(vec![])),
                        &search,
                        VarMode::DiffEq,
                        (0.0, 0.0),
                        false,
                        &mut || rng_probe.next_u64(),
                        &mut clock,
                        |func, phase| {
                            score_calls += 1;
                            ai_probe.score_function(func, 101, phase.step())
                        },
                    )
                }
            };
            assert_eq!(
                score_calls, expected_score_calls,
                "mode={mode_byte}: score_calls mismatch"
            );
        }

        // Tee the real worker output channel and execute real computer_function_thread
        let (tee_tx, tee_rx) = mpsc::channel();
        let orig_tx = std::mem::replace(&mut job.sender, tee_tx);
        job.run_with(
            &mut || rng.next_u64(),
            &mut || Duration::from_nanos(0),
        );
        let sent_pop = tee_rx.try_recv().expect("worker must send population");
        assert_eq!(
            sent_pop.len(),
            expected_sent_len,
            "mode={mode_byte}: sent_population_len"
        );
        orig_tx.send(sent_pop).unwrap();

        queue
            .borrow_mut()
            .add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: 1 }));
        handler.process_events();
        assert_eq!(
            json!(*posted.borrow()),
            row["posted_events"],
            "mode={mode_byte}: posted_events"
        );
    }
    assert_eq!(dispatch_count, 2, "expected 2 ai_mode_dispatch rows");

    // Row 30: ai_manager_map_and_writeback
    let wb_rows: Vec<&Value> = rows
        .iter()
        .filter(|r| r["suite"] == "ai_manager_map_and_writeback")
        .collect();
    assert_eq!(wb_rows.len(), 1);
    let wb = wb_rows[0];
    let pid = wb["outer_map_key_player_id"].as_u64().unwrap() as u32;
    let sid = wb["inner_map_key_soldier_id"].as_u64().unwrap() as u32;
    let scores = wb["unsorted_send_scores"].as_array().unwrap();
    let score0 = scores[0].as_f64().unwrap();
    let score1 = scores[1].as_f64().unwrap();

    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let modules = assemble_remote_modules(queue.clone());
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let senders = Rc::new(RefCell::new(BTreeMap::new()));
    let spawned_meta = Rc::new(RefCell::new(None::<(usize, bool)>));
    let s_ref = senders.clone();
    let m_ref = spawned_meta.clone();

    let bots = GraphwarComputerPlayerManager::new(&mut handler, queue.clone(), Rc::downgrade(&modules));
    let _worker = gw2_rebuild::_scaffold::offline_evolution::WorkerProbe::attach(&bots, move |job| {
        *m_ref.borrow_mut() = Some((job.population.len(), job.through_obstacles));
        assert!(s_ref
            .borrow_mut()
            .insert(job.turn.player_id, job.sender)
            .is_none());
        None
    });
    modules.borrow_mut().add_module(bots.clone());

    let posted = Rc::new(RefCell::new(Vec::<Value>::new()));
    for ev_name in [
        "function_update_request_event",
        "function_fire_request_event",
    ] {
        let sink = posted.clone();
        handler.subscribe_to_event(
            ev_name,
            Box::new(move |ev| {
                if let Some(v) = collect_bot_requests(ev) {
                    sink.borrow_mut().push(v);
                }
            }),
        );
    }

    bots.borrow_mut()
        .add_with_name_word(NewBot::with_params(pid, 3, 10, 5, 5), 0);
    handler.process_events();

    let make_unsorted = || {
        vec![
            FunctionResult::with_evaluation(
                vec![Token::CONST(1.0)],
                Evaluation {
                    score: score0,
                    dist: 10.0,
                    hits: 1,
                    esi: 0,
                },
            ),
            FunctionResult::with_evaluation(
                vec![Token::VAR_X],
                Evaluation {
                    score: score1,
                    dist: 3.0,
                    hits: 0,
                    esi: 0,
                },
            ),
        ]
    };

    // Turn 1: Vacant entry -> index [0] chosen without sorting, stored pop len 0, through=false
    queue
        .borrow_mut()
        .add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
            player_id: pid,
            soldier_id: sid,
        }));
    handler.process_events();
    let _ = spawned_meta.borrow_mut().take().unwrap();
    senders
        .borrow_mut()
        .remove(&pid)
        .unwrap()
        .send(make_unsorted())
        .unwrap();
    queue
        .borrow_mut()
        .add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: 1 }));
    handler.process_events();
    assert_eq!(
        json!(std::mem::take(&mut *posted.borrow_mut())),
        wb["turn1_submitted_events"]
    );
    {
        let b = bots.borrow();
        let slot = &b.get(pid).unwrap().soldiers[&sid];
        assert_eq!(
            slot.winner.score,
            wb["turn1_selected_index0_score"].as_f64().unwrap()
        );
        assert_eq!(
            slot.population.len(),
            wb["turn1_stored_pop_len"].as_u64().unwrap() as usize
        );
        assert_eq!(
            slot.through_obstacles,
            wb["turn1_through_flag"].as_bool().unwrap()
        );
    }

    // Turn 2: Occupied entry + identical winner text -> stored pop len 2, through=true
    queue
        .borrow_mut()
        .add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
            player_id: pid,
            soldier_id: sid,
        }));
    handler.process_events();
    let (t2_spawn_len, _) = spawned_meta.borrow_mut().take().unwrap();
    assert_eq!(
        t2_spawn_len,
        wb["turn2_spawn_pop_len"].as_u64().unwrap() as usize
    );
    senders
        .borrow_mut()
        .remove(&pid)
        .unwrap()
        .send(make_unsorted())
        .unwrap();
    queue
        .borrow_mut()
        .add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: 2 }));
    handler.process_events();
    posted.borrow_mut().clear();
    {
        let b = bots.borrow();
        let slot = &b.get(pid).unwrap().soldiers[&sid];
        assert_eq!(
            slot.population.len(),
            wb["turn2_stored_pop_len"].as_u64().unwrap() as usize
        );
        assert_eq!(
            slot.through_obstacles,
            wb["turn2_through_flag"].as_bool().unwrap()
        );
    }

    // Turn 3: spawn takes 2-element population & through=true; table pop len becomes 0
    queue
        .borrow_mut()
        .add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
            player_id: pid,
            soldier_id: sid,
        }));
    handler.process_events();
    let (t3_spawn_len, t3_spawn_through) = spawned_meta.borrow_mut().take().unwrap();
    assert_eq!(
        t3_spawn_len,
        wb["turn3_spawn_pop_len"].as_u64().unwrap() as usize
    );
    assert_eq!(
        t3_spawn_through,
        wb["turn3_spawn_through_flag"].as_bool().unwrap()
    );
    {
        let b = bots.borrow();
        let slot = &b.get(pid).unwrap().soldiers[&sid];
        assert_eq!(
            slot.population.len(),
            wb["turn3_table_pop_len_after_take"].as_u64().unwrap() as usize
        );
    }
}

#[test]
fn waved_ai_obstacles_passthrough_and_target_independence_match_unicorn() {
    let rows = parse_jsonl(WAVED_FIXTURE);

    // Rows 31..=33: 3 ai_obstacles_passthrough rows
    let mut obs_count = 0usize;
    for row in rows
        .iter()
        .filter(|r| r["suite"] == "ai_obstacles_passthrough")
    {
        obs_count += 1;
        let case = row["case"].as_str().unwrap();
        let through = row["through_flag"].as_bool().unwrap();
        let fill_byte: u8 = match case {
            "air_default" => 0xff,
            "wall_default" | "wall_through" => 0x00,
            other => panic!("unexpected ai_obstacles_passthrough case {other}"),
        };

        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let modules = assemble_remote_modules(queue.clone());
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let captured = Rc::new(RefCell::new(None::<ComputerFunctionThread>));
        let cap_slot = captured.clone();

        let bots = GraphwarComputerPlayerManager::new(&mut handler, queue.clone(), Rc::downgrade(&modules));
        let _worker = gw2_rebuild::_scaffold::offline_evolution::WorkerProbe::attach(&bots, move |job| {
            assert!(cap_slot.borrow_mut().replace(job).is_none());
            None
        });
        modules.borrow_mut().add_module(bots.clone());

        let src_mask_ptr: *const u8;
        {
            let m = modules.borrow();
            let obs_arc = m
                .get_module::<GraphwarObstacleManager>()
                .unwrap()
                .borrow()
                .data
                .clone();
            {
                let mut obs = obs_arc.lock().unwrap();
                obs.cells = vec![fill_byte; 600_000];
                src_mask_ptr = obs.cells.as_ptr();
            }
            m.get_module::<GraphwarPlanePosManager>()
                .unwrap()
                .borrow()
                .data
                .lock()
                .unwrap()
                .positions
                .extend([
                    (101, [0.0, 0.0, 0.45].into()),
                    (102, [1.0, 0.0, 0.45].into()),
                ]);
            let life = m
                .get_module::<GraphwarLifeManager>()
                .unwrap()
                .borrow()
                .data
                .clone();
            life.lock().unwrap().set(101, true, None);
            life.lock().unwrap().set(102, true, None);
            {
                let turn_arc = m
                    .get_module::<GraphwarTurnManager>()
                    .unwrap()
                    .borrow()
                    .data
                    .clone();
                let mut t = turn_arc.lock().unwrap();
                t.order = vec![7];
                t.players.insert(
                    7,
                    TurnHolder {
                        soldiers: vec![101],
                        current: 0,
                    },
                );
                t.timer_on = 1;
                t.end_of_turn_tick = 240;
            }
            m.get_module::<GraphwarFunctionManager>()
                .unwrap()
                .borrow()
                .data
                .lock()
                .unwrap()
                .set_function(101, MathFunction::from_tokens(vec![Token::CONST(0.0)]));
            m.get_module::<GraphwarTeamManager>()
                .unwrap()
                .borrow()
                .data
                .lock()
                .unwrap()
                .teams
                .extend([(101, GraphwarTeam::Team1), (102, GraphwarTeam::Team2)]);
        }

        bots.borrow_mut()
            .add_with_name_word(NewBot::with_params(7, 1, 1, 1, 5), 0);
        queue
            .borrow_mut()
            .add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                player_id: 7,
                soldier_id: 101,
            }));
        handler.process_events();

        let job = captured.borrow_mut().take().unwrap();
        assert_eq!(
            job.mask.len(),
            row["cloned_mask_len"].as_u64().unwrap() as usize,
            "{case}: cloned_mask_len"
        );
        assert_eq!(
            job.mask.as_ptr() != src_mask_ptr,
            row["cloned_mask_distinct_ptr"].as_bool().unwrap(),
            "{case}: cloned_mask_distinct_ptr"
        );
        assert!(job.mask.iter().all(|&b| b == fill_byte));

        let m = modules.borrow();
        let mut ai = GraphwarFunctionEvolutionator::new(
            job.mask,
            m.get_module::<GraphwarPlanePosManager>()
                .unwrap()
                .borrow()
                .data
                .clone(),
            m.get_module::<GraphwarLifeManager>()
                .unwrap()
                .borrow()
                .data
                .clone(),
            m.get_module::<GraphwarTurnManager>()
                .unwrap()
                .borrow()
                .data
                .clone(),
            m.get_module::<GraphwarFunctionManager>()
                .unwrap()
                .borrow()
                .data
                .clone(),
            m.get_module::<GraphwarTeamManager>()
                .unwrap()
                .borrow()
                .data
                .clone(),
            VarMode::Normal,
            5,
            through,
        );
        let got_cfg_flags = [
            ai.config.rasterize_obstacles as u8,
            ai.config.function_mode as u8,
            ai.config.enabled as u8,
            ai.config.count_obstacles as u8,
        ];
        assert_eq!(
            json!(got_cfg_flags),
            row["shot_config_0x50_0x53"],
            "{case}: shot_config flags"
        );

        let eval = ai.evaluate_candidate(&[Token::CONST(0.0)], 101, Phase::Coarse);
        assert_eq!(
            round_decimals(eval.score, 6),
            row["first_score"].as_f64().unwrap(),
            "{case}: first_score"
        );
        assert_eq!(
            round_decimals(eval.dist, 6),
            row["first_dist"].as_f64().unwrap(),
            "{case}: first_dist"
        );
        assert_eq!(
            eval.hits,
            row["first_hits"].as_u64().unwrap() as u32,
            "{case}: first_hits"
        );
        assert_eq!(
            eval.esi,
            row["first_obstacle_count"].as_u64().unwrap() as u32,
            "{case}: first_obstacle_count"
        );
    }
    assert_eq!(obs_count, 3, "expected 3 ai_obstacles_passthrough rows");

    // Rows 34..=35: 2 ai_initial_candidates_target_independent rows
    let mut indep_count = 0usize;
    for row in rows
        .iter()
        .filter(|r| r["suite"] == "ai_initial_candidates_target_independent")
    {
        indep_count += 1;
        let mode_byte = row["mode"].as_u64().unwrap() as u8;
        let n_coarse = row["coarse_candidates_checked"].as_u64().unwrap() as usize;
        let (mode, slots, per, initial_present) = match mode_byte {
            0 => (VarMode::Normal, 3u32, 5u32, true),
            1 => (VarMode::DiffEq, 10u32, 5u32, false),
            other => panic!("unexpected mode {other}"),
        };

        let run_for_target = |target: (f64, f64, f64)| -> (Vec<Value>, Vec<Value>) {
            let mask = vec![0xff; 600_000];
            let tgt = Target {
                id: 102,
                x: target.0,
                y: target.1,
                radius: target.2,
            };
            let ctx = ScoringContext {
                x0: 0.0,
                y0: 0.0,
                flip: false,
                step: 0.01,
                mask: &mask,
                targets: &[tgt],
                limit: 10,
                shooter_id: 101,
                teams: &[(101, 0), (102, 1)],
            };
            let mut ai = GraphwarFunctionEvolutionator::from_context(&ctx, mode, false);
            let params = BotParams {
                level: 1,
                elite_count: slots,
                per_slot_individuals: per,
                limit: 10,
            }
            .search(mode);
            let seed: [u8; 32] = std::array::from_fn(|i| i as u8);
            let mut rng = ChaCha12::from_seed(&seed);
            let _ = rng.next_u64(); // Match ThreadProbe bot-name draw
            let mut clock = || Duration::from_nanos(0);
            let mut toks = Vec::new();
            let mut evals = Vec::new();
            let mut score = |func: &MathFunction, phase: Phase| {
                let e = ai.score_function(func, 101, phase.step());
                toks.push(encoded_ai_tokens(func.tokens()));
                evals.push(encoded_ai_eval(e));
                e
            };
            let _ = match mode {
                VarMode::Normal => GraphwarFunctionEvolutionator::calculate_functions_with_score(
                    vec![],
                    &params,
                    mode,
                    (0.0, 0.0),
                    false,
                    &mut || rng.next_u64(),
                    &mut clock,
                    &mut score,
                ),
                VarMode::DiffEq => {
                    GraphwarFunctionEvolutionator::calculate_functions_old_with_score(
                        initial_present.then(|| MathFunction::from_tokens(vec![])),
                        &params,
                        mode,
                        (0.0, 0.0),
                        false,
                        &mut || rng.next_u64(),
                        &mut clock,
                        &mut score,
                    )
                }
            };
            (toks, evals)
        };

        let (toks_a, evals_a) = run_for_target((1.0, 0.0, 0.45));
        let (toks_b, evals_b) = run_for_target((12.0, -7.5, 0.45));
        assert!(toks_a.len() >= n_coarse && toks_b.len() >= n_coarse);

        assert_eq!(
            toks_a[..n_coarse] == toks_b[..n_coarse],
            row["tokens_bit_identical"].as_bool().unwrap(),
            "mode={mode_byte}: tokens_bit_identical"
        );
        assert_eq!(
            evals_a[..n_coarse] != evals_b[..n_coarse],
            row["scores_differ_by_target"].as_bool().unwrap(),
            "mode={mode_byte}: scores_differ_by_target"
        );
        assert_eq!(
            toks_a[0], row["sample_cand0_tokens"],
            "mode={mode_byte}: sample_cand0_tokens"
        );
        assert_eq!(
            evals_a[0], row["sample_cand0_eval_target_A"],
            "mode={mode_byte}: sample_cand0_eval_target_A"
        );
        assert_eq!(
            evals_b[0], row["sample_cand0_eval_target_B"],
            "mode={mode_byte}: sample_cand0_eval_target_B"
        );
    }
    assert_eq!(
        indep_count, 2,
        "expected 2 ai_initial_candidates_target_independent rows"
    );
}

#[derive(Clone, Copy)]
enum LoopbackHttpAction {
    Respond {
        status: &'static str,
        body: &'static str,
    },
    TruncatedBody {
        advertised_len: usize,
        partial: &'static str,
    },
    CloseImmediately,
}

struct LoopbackHttpServer {
    addr: SocketAddr,
    hits: Arc<AtomicUsize>,
    requests: Arc<Mutex<Vec<String>>>,
    stop: Arc<AtomicBool>,
    handle: Option<thread::JoinHandle<()>>,
}

impl LoopbackHttpServer {
    fn start(action: LoopbackHttpAction) -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind 127.0.0.1 loopback listener");
        let addr = listener.local_addr().expect("loopback local_addr");
        assert!(addr.ip().is_loopback(), "broker test server must bind loopback");
        let hits = Arc::new(AtomicUsize::new(0));
        let requests = Arc::new(Mutex::new(Vec::new()));
        let stop = Arc::new(AtomicBool::new(false));

        let hits_bg = Arc::clone(&hits);
        let reqs_bg = Arc::clone(&requests);
        let stop_bg = Arc::clone(&stop);
        let handle = thread::spawn(move || {
            for incoming in listener.incoming() {
                if stop_bg.load(Ordering::Acquire) {
                    break;
                }
                let Ok(mut stream) = incoming else {
                    break;
                };
                if stop_bg.load(Ordering::Acquire) {
                    break;
                }
                hits_bg.fetch_add(1, Ordering::SeqCst);
                let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
                let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));

                let mut first_line = String::new();
                {
                    let mut reader = BufReader::new(&stream);
                    if reader.read_line(&mut first_line).is_ok() {
                        let trimmed = first_line.trim_end_matches(['\r', '\n']).to_owned();
                        if !trimmed.is_empty() {
                            reqs_bg.lock().unwrap().push(trimmed);
                        }
                        loop {
                            let mut hdr = String::new();
                            match reader.read_line(&mut hdr) {
                                Ok(0) | Err(_) => break,
                                Ok(_) if hdr == "\r\n" || hdr == "\n" => break,
                                Ok(_) => {}
                            }
                        }
                    }
                }

                match action {
                    LoopbackHttpAction::Respond { status, body } => {
                        let resp = format!(
                            "HTTP/1.1 {status}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                            body.len()
                        );
                        let _ = stream.write_all(resp.as_bytes());
                        let _ = stream.flush();
                    }
                    LoopbackHttpAction::TruncatedBody {
                        advertised_len,
                        partial,
                    } => {
                        let resp = format!(
                            "HTTP/1.1 200 OK\r\nContent-Length: {advertised_len}\r\nConnection: close\r\n\r\n{partial}"
                        );
                        let _ = stream.write_all(resp.as_bytes());
                        let _ = stream.flush();
                    }
                    LoopbackHttpAction::CloseImmediately => {}
                }
                let _ = stream.shutdown(Shutdown::Both);
            }
        });

        Self {
            addr,
            hits,
            requests,
            stop,
            handle: Some(handle),
        }
    }

    fn url(&self, path: &str) -> String {
        format!("http://{}{path}", self.addr)
    }

    fn finish(mut self) -> (usize, Vec<String>) {
        self.stop.store(true, Ordering::Release);
        let _ = TcpStream::connect_timeout(&self.addr, Duration::from_secs(1));
        if let Some(handle) = self.handle.take() {
            handle.join().expect("join loopback http server");
        }
        let hits = self.hits.load(Ordering::SeqCst);
        let reqs = self.requests.lock().unwrap().clone();
        (hits, reqs)
    }
}

#[cfg(not(feature = "gdext-bindings"))]
struct LoopbackHttpResponse {
    reader: BufReader<TcpStream>,
    content_length: Option<usize>,
}

#[cfg(not(feature = "gdext-bindings"))]
fn loopback_http_get(url: &str) -> Result<LoopbackHttpResponse, String> {
    let rest = url
        .strip_prefix("http://")
        .ok_or_else(|| format!("non-http url: {url}"))?;
    let (host_port, path) = match rest.find('/') {
        Some(idx) => (&rest[..idx], &rest[idx..]),
        None => (rest, "/"),
    };
    let addr: SocketAddr = host_port
        .parse()
        .map_err(|e| format!("invalid loopback address {host_port}: {e}"))?;
    assert!(
        addr.ip().is_loopback(),
        "loopback HTTP transport must never contact external host {addr}"
    );
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_secs(2))
        .map_err(|e| format!("connect {addr}: {e}"))?;
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
    let req = format!("GET {path} HTTP/1.1\r\nHost: {host_port}\r\nConnection: close\r\n\r\n");
    stream
        .write_all(req.as_bytes())
        .and_then(|_| stream.flush())
        .map_err(|e| format!("write request: {e}"))?;

    let mut reader = BufReader::new(stream);
    let mut status_line = String::new();
    let n = reader
        .read_line(&mut status_line)
        .map_err(|e| format!("read status line: {e}"))?;
    if n == 0 || !status_line.starts_with("HTTP/1.") {
        return Err(format!("incomplete HTTP status line: {status_line:?}"));
    }
    let mut content_length = None;
    loop {
        let mut line = String::new();
        let n = reader
            .read_line(&mut line)
            .map_err(|e| format!("read header: {e}"))?;
        if n == 0 {
            return Err("unexpected EOF while reading HTTP headers".to_owned());
        }
        if line == "\r\n" || line == "\n" {
            break;
        }
        if let Some((k, v)) = line.split_once(':') {
            if k.trim().eq_ignore_ascii_case("content-length") {
                content_length = v.trim().parse::<usize>().ok();
            }
        }
    }
    Ok(LoopbackHttpResponse {
        reader,
        content_length,
    })
}

#[cfg(not(feature = "gdext-bindings"))]
fn loopback_http_text(mut resp: LoopbackHttpResponse) -> Result<String, String> {
    let mut bytes = Vec::new();
    resp.reader
        .read_to_end(&mut bytes)
        .map_err(|e| format!("read body: {e}"))?;
    if let Some(expected) = resp.content_length {
        if bytes.len() < expected {
            return Err(format!(
                "unexpected EOF: read {} of {expected} advertised bytes",
                bytes.len()
            ));
        }
    }
    String::from_utf8(bytes).map_err(|e| format!("utf8 body decode: {e}"))
}

fn broker_fetch_via_endpoint(url: &str) -> (Option<SocketAddr>, Option<String>) {
    let diag = OnceLock::new();
    #[cfg(feature = "gdext-bindings")]
    let resolved = fetch_and_parse_global_server_address_from_url(url, &diag);
    #[cfg(not(feature = "gdext-bindings"))]
    let resolved = resolve_global_server_address_with_transport(
        url,
        &diag,
        loopback_http_get,
        loopback_http_text,
    )
    .ok();
    (resolved, diag.into_inner())
}

fn broker_fetch_stage(url: &str) -> (Result<SocketAddr, BrokerDirectoryStage>, Option<String>) {
    let diag = OnceLock::new();
    #[cfg(feature = "gdext-bindings")]
    let resolved = resolve_global_server_address_from_url(url, &diag);
    #[cfg(not(feature = "gdext-bindings"))]
    let resolved = resolve_global_server_address_with_transport(
        url,
        &diag,
        loopback_http_get,
        loopback_http_text,
    );
    (resolved, diag.into_inner())
}

#[test]
fn waved_network_broker_port_and_server_bind_match_unicorn() {
    let rows = parse_jsonl(WAVED_FIXTURE);

    // Row 36: network_broker_port
    let broker_rows: Vec<&Value> = rows
        .iter()
        .filter(|r| r["suite"] == "network_broker_port")
        .collect();
    assert_eq!(broker_rows.len(), 1);
    let b_row = broker_rows[0];
    let fetch_url = b_row["fetch_url_0x1c0f59"].as_str().unwrap();
    assert_eq!(GLOBAL_SERVER_URL, fetch_url);
    assert_eq!(DEFAULT_BROKER_URL, fetch_url);
    assert_eq!(DEFAULT_BROKER_PORT, 42970);

    let broker_cases = b_row["cases"].as_array().unwrap();
    assert_eq!(broker_cases.len(), 4);
    for case in broker_cases {
        let name = case["case"].as_str().unwrap();
        let target = case["target"].as_str();
        match name {
            "override_direct" => {
                let mut logs = Vec::new();
                let opts = Args::startup_from(
                    vec![
                        "graphwar".into(),
                        "--broker-address".into(),
                        target.unwrap().into(),
                    ],
                    |_, msg| logs.push(msg),
                );
                assert_eq!(
                    opts.broker_address.map(|a| a.to_string()).as_deref(),
                    target
                );
                assert!(logs.is_empty());
            }
            "fetched_valid" => {
                assert_eq!(case["url"].as_str().unwrap(), GLOBAL_SERVER_URL);

                // Exercise the real production HTTP fetch + trim + SocketAddr parse path over 127.0.0.1.
                let server = LoopbackHttpServer::start(LoopbackHttpAction::Respond {
                    status: "200 OK",
                    body: "192.0.2.123:42970\n",
                });
                let url = server.url("/graphwar_II_ip.txt");
                let (parsed, diag) = broker_fetch_via_endpoint(&url);
                let (hits, reqs) = server.finish();
                assert_eq!(hits, 1, "valid fetch must issue exactly 1 HTTP request");
                assert_eq!(reqs, vec!["GET /graphwar_II_ip.txt HTTP/1.1"]);
                assert_eq!(parsed.map(|a| a.to_string()).as_deref(), target);
                assert!(diag.is_none(), "valid HTTP 200 fetch must not log error: {diag:?}");

                // Also prove non-42970 ports with leading/trailing whitespace parse directly from HTTP body.
                let server = LoopbackHttpServer::start(LoopbackHttpAction::Respond {
                    status: "200 OK",
                    body: " \r\t198.51.100.2:80 \n",
                });
                let url = server.url("/graphwar_II_ip.txt");
                let (stage_res, diag) = broker_fetch_stage(&url);
                let (hits, reqs) = server.finish();
                assert_eq!(hits, 1);
                assert_eq!(reqs, vec!["GET /graphwar_II_ip.txt HTTP/1.1"]);
                assert_eq!(stage_res, Ok("198.51.100.2:80".parse().unwrap()));
                assert!(diag.is_none());
            }
            "fetched_missing_port_no_fallback" => {
                assert!(target.is_none());

                // HTTP 200 body missing a port must fail at Parse with zero implicit 42970 fallback.
                let server = LoopbackHttpServer::start(LoopbackHttpAction::Respond {
                    status: "200 OK",
                    body: "127.0.0.1",
                });
                let url = server.url("/graphwar_II_ip.txt");
                let (parsed, diag) = broker_fetch_via_endpoint(&url);
                let (hits, reqs) = server.finish();
                assert_eq!(hits, 1, "missing-port fetch must issue exactly 1 HTTP request");
                assert_eq!(reqs, vec!["GET /graphwar_II_ip.txt HTTP/1.1"]);
                assert!(
                    parsed.is_none(),
                    "HTTP 200 missing port must return None without inventing 42970"
                );
                let diag_msg = diag.expect("missing-port response must record parse diagnostic");
                assert!(
                    diag_msg.starts_with("Failed to parse global server address:"),
                    "unexpected diagnostic for missing-port HTTP body: {diag_msg}"
                );

                // Verify exact failure stage is `Parse` on the same production pipeline.
                let server = LoopbackHttpServer::start(LoopbackHttpAction::Respond {
                    status: "200 OK",
                    body: "127.0.0.1",
                });
                let url = server.url("/graphwar_II_ip.txt");
                let (stage_res, stage_diag) = broker_fetch_stage(&url);
                let (hits, _) = server.finish();
                assert_eq!(hits, 1);
                assert_eq!(stage_res, Err(BrokerDirectoryStage::Parse));
                assert!(stage_diag
                    .as_deref()
                    .unwrap_or("")
                    .starts_with("Failed to parse global server address:"));

                // Keep CLI `--broker-address` missing-port rejection check intact as well.
                let mut logs = Vec::new();
                let opts = Args::startup_from(
                    vec![
                        "graphwar".into(),
                        "--broker-address".into(),
                        "127.0.0.1".into(),
                    ],
                    |_, msg| logs.push(msg),
                );
                assert!(
                    opts.broker_address.is_none(),
                    "CLI missing port must not fallback to 42970"
                );
            }
            "fetched_get_error_no_fallback" => {
                assert!(target.is_none());

                // 1) HTTP 500 error page: original binary reads Response::text() without error_for_status()
                //    and rejects the non-SocketAddr body at Parse, returning None with zero fallback.
                let server = LoopbackHttpServer::start(LoopbackHttpAction::Respond {
                    status: "500 Internal Server Error",
                    body: "Internal Server Error",
                });
                let url = server.url("/graphwar_II_ip.txt");
                let (parsed, diag) = broker_fetch_via_endpoint(&url);
                let (hits, reqs) = server.finish();
                assert_eq!(hits, 1, "HTTP 500 must issue exactly 1 request with no retry");
                assert_eq!(reqs, vec!["GET /graphwar_II_ip.txt HTTP/1.1"]);
                assert!(parsed.is_none(), "HTTP 500 must return None without fallback to 42970");
                assert!(diag
                    .as_deref()
                    .unwrap_or("")
                    .starts_with("Failed to parse global server address:"));

                let server = LoopbackHttpServer::start(LoopbackHttpAction::Respond {
                    status: "500 Internal Server Error",
                    body: "Internal Server Error",
                });
                let url = server.url("/graphwar_II_ip.txt");
                let (stage_res, _) = broker_fetch_stage(&url);
                let (hits, _) = server.finish();
                assert_eq!(hits, 1);
                assert_eq!(stage_res, Err(BrokerDirectoryStage::Parse));

                // 2) Truncated HTTP 200 body: fails at Text stage, returns None with MSG_NO_GLOBAL_ADDR.
                let server = LoopbackHttpServer::start(LoopbackHttpAction::TruncatedBody {
                    advertised_len: 64,
                    partial: "192.0.2",
                });
                let url = server.url("/graphwar_II_ip.txt");
                let (parsed, diag) = broker_fetch_via_endpoint(&url);
                let (hits, reqs) = server.finish();
                assert_eq!(hits, 1, "truncated body must issue exactly 1 request");
                assert_eq!(reqs, vec!["GET /graphwar_II_ip.txt HTTP/1.1"]);
                assert!(parsed.is_none(), "truncated body must return None");
                assert!(diag.as_deref().unwrap_or("").starts_with(MSG_NO_GLOBAL_ADDR));

                let server = LoopbackHttpServer::start(LoopbackHttpAction::TruncatedBody {
                    advertised_len: 64,
                    partial: "192.0.2",
                });
                let url = server.url("/graphwar_II_ip.txt");
                let (stage_res, stage_diag) = broker_fetch_stage(&url);
                let (hits, _) = server.finish();
                assert_eq!(hits, 1);
                assert_eq!(stage_res, Err(BrokerDirectoryStage::Text));
                assert!(stage_diag
                    .as_deref()
                    .unwrap_or("")
                    .starts_with(MSG_NO_GLOBAL_ADDR));

                // 3) Socket closed immediately without HTTP response bytes: fails at Get stage.
                let server = LoopbackHttpServer::start(LoopbackHttpAction::CloseImmediately);
                let url = server.url("/graphwar_II_ip.txt");
                let (parsed, diag) = broker_fetch_via_endpoint(&url);
                let (hits, reqs) = server.finish();
                assert_eq!(hits, 1, "closed socket must issue exactly 1 request");
                assert_eq!(reqs, vec!["GET /graphwar_II_ip.txt HTTP/1.1"]);
                assert!(parsed.is_none(), "closed socket must return None without fallback");
                assert!(diag.as_deref().unwrap_or("").starts_with(MSG_NO_GLOBAL_ADDR));

                let server = LoopbackHttpServer::start(LoopbackHttpAction::CloseImmediately);
                let url = server.url("/graphwar_II_ip.txt");
                let (stage_res, stage_diag) = broker_fetch_stage(&url);
                let (hits, _) = server.finish();
                assert_eq!(hits, 1);
                assert_eq!(stage_res, Err(BrokerDirectoryStage::Get));
                assert!(stage_diag
                    .as_deref()
                    .unwrap_or("")
                    .starts_with(MSG_NO_GLOBAL_ADDR));

                // 4) Connection refused on closed ephemeral loopback port: fails at Get stage.
                let dead_listener = TcpListener::bind("127.0.0.1:0").unwrap();
                let dead_addr = dead_listener.local_addr().unwrap();
                drop(dead_listener);
                let dead_url = format!("http://{dead_addr}/graphwar_II_ip.txt");
                let (parsed, diag) = broker_fetch_via_endpoint(&dead_url);
                assert!(
                    parsed.is_none(),
                    "connection refused must return None without fallback to 42970"
                );
                assert!(diag.as_deref().unwrap_or("").starts_with(MSG_NO_GLOBAL_ADDR));

                let (stage_res, stage_diag) = broker_fetch_stage(&dead_url);
                assert_eq!(stage_res, Err(BrokerDirectoryStage::Get));
                assert!(stage_diag
                    .as_deref()
                    .unwrap_or("")
                    .starts_with(MSG_NO_GLOBAL_ADDR));

                // 5) Direct live-handler API with `None` still refuses to invent a fallback port.
                let mut backend = GraphwarBackend::default();
                assert!(
                    !backend.start_server_broker_handler_live(None),
                    "None broker addr must not invent a hardcoded fallback port"
                );
            }
            other => panic!("unexpected broker case {other}"),
        }
    }

    // Row 37: network_server_port_bind
    let bind_rows: Vec<&Value> = rows
        .iter()
        .filter(|r| r["suite"] == "network_server_port_bind")
        .collect();
    assert_eq!(bind_rows.len(), 1);
    let s_row = bind_rows[0];
    assert_eq!(s_row["none_port_rodata_0x1c14fe"].as_str().unwrap(), "[::]:0");

    let bind_cases = s_row["cases"].as_array().unwrap();
    assert_eq!(bind_cases.len(), 4);
    for case in bind_cases {
        let requested_port: Option<u16> =
            serde_json::from_value(case["requested_port"].clone()).unwrap();
        let occupied = case["occupied"].as_bool().unwrap();

        let mut server = GraphwarGameServer::new(requested_port, false);
        let (ready, wait) = mpsc::channel();
        let (tx, rx) = mpsc::channel();
        server.start_on(move |channels| {
            wait.recv().unwrap();
            let config = ServerThreadConfig {
                virtual_clock: true,
                max_ticks: Some(4),
                ..Default::default()
            };
            let mut binds = Vec::new();
            let result = game_server_thread_with(config, channels, |addr| {
                binds.push(addr.to_owned());
                if occupied {
                    Err(io::Error::new(
                        io::ErrorKind::AddrInUse,
                        "Address already in use (os error 98)",
                    ))
                } else {
                    Ok(server_io::Listener::default())
                }
            });
            tx.send((binds, result)).unwrap();
        });
        server.setup_level("stop");
        ready.send(()).unwrap();

        let (binds, result) = rx.recv_timeout(Duration::from_secs(5)).unwrap();
        assert_eq!(
            json!(binds),
            case["bind_calls"],
            "requested_port={requested_port:?}, occupied={occupied}: single-shot bind"
        );
        if occupied {
            let report = server.port_rx.take().unwrap().recv().unwrap();
            assert_eq!(report.as_ref().unwrap_err(), &case["errors"][0]);
            let (ptx, prx) = mpsc::channel();
            ptx.send(report).unwrap();
            server.port_rx = Some(prx);
        }
        assert_eq!(
            json!([server.get_server_port(), server.get_server_port()]),
            case["port_readings"],
            "requested_port={requested_port:?}, occupied={occupied}: port_readings"
        );
        let exited_cleanly = !result.stop_log.is_empty() && !occupied;
        assert_eq!(
            exited_cleanly,
            case["exited_cleanly"].as_bool().unwrap(),
            "requested_port={requested_port:?}, occupied={occupied}: exited_cleanly"
        );
        server.stop();
    }
}

#[test]
fn all_101_fixture_rows_have_known_kinds_and_suites() {
    let phase5 = parse_jsonl(PHASE5_FIXTURE);
    let waved = parse_jsonl(WAVED_FIXTURE);
    assert_eq!(phase5.len(), 64);
    assert_eq!(waved.len(), 37);
    assert_eq!(phase5.len() + waved.len(), 101);

    let mut phase5_counts: BTreeMap<String, usize> = BTreeMap::new();
    for r in &phase5 {
        *phase5_counts
            .entry(r["kind"].as_str().unwrap().to_owned())
            .or_default() += 1;
    }
    assert_eq!(
        phase5_counts,
        BTreeMap::from([
            ("eval".to_owned(), 22),
            ("settlement".to_owned(), 5),
            ("trajectory".to_owned(), 37),
        ])
    );

    let mut waved_counts: BTreeMap<String, usize> = BTreeMap::new();
    for r in &waved {
        *waved_counts
            .entry(r["suite"].as_str().unwrap().to_owned())
            .or_default() += 1;
    }
    assert_eq!(
        waved_counts,
        BTreeMap::from([
            ("ai_initial_candidates_target_independent".to_owned(), 2),
            ("ai_manager_map_and_writeback".to_owned(), 1),
            ("ai_mode_dispatch".to_owned(), 2),
            ("ai_mode_manager_offsets".to_owned(), 1),
            ("ai_obstacles_passthrough".to_owned(), 3),
            ("campaign_unlock_elf".to_owned(), 1),
            ("campaign_unlock_load".to_owned(), 6),
            ("campaign_unlock_save".to_owned(), 3),
            ("meta".to_owned(), 1),
            ("network_broker_port".to_owned(), 1),
            ("network_server_port_bind".to_owned(), 1),
            ("parse_parens".to_owned(), 13),
            ("parse_parens_direct_eval_panic".to_owned(), 2),
        ])
    );
}

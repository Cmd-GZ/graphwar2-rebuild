//! External verdicts from tools/evolutionator_oracle.py. The scorer and the
//! shot calculator run together in the ELF, including the mask and target scan.

use gw2_rebuild::graphwar_function_evolutionator::{
    Evaluation, GraphwarFunctionEvolutionator, Individual, VarMode,
};
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionData;
use gw2_rebuild::graphwar_life_manager::{GraphwarLifeData, Status};
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosData;
use gw2_rebuild::graphwar_shot_calculator::{GraphwarShotCalculator, GraphwarShotResult};
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamData};
use gw2_rebuild::graphwar_turn_manager::{GraphwarTurnData, TurnHolder, TurnMode};
use gw2_rebuild::math_function::MathFunction;
use gw2_rebuild::{Function, Token};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::mem::{offset_of, size_of};
use std::sync::{Arc, Mutex};

#[derive(Deserialize)]
struct Case {
    name: String,
    units: Vec<(u32, f64, f64, f64, Option<u8>)>,
    dead: Vec<u32>,
    missing: Vec<u32>,
    active: Vec<u32>,
    mode: u8,
    limit: u32,
    through: bool,
    tags: Vec<(u8, f64)>,
    step: f64,
    key: u32,
    walls: Vec<(usize, u8)>,
    fill: u8,
    simultaneous: bool,
    dig: bool,
    order: Vec<u32>,
    evaluation: Option<Value>,
    events: Vec<Value>,
    mask: Option<String>,
}

fn digest(bytes: impl IntoIterator<Item = u8>) -> String {
    let h = bytes.into_iter().fold(0xcbf29ce484222325u64, |h, byte| {
        (h ^ u64::from(byte)).wrapping_mul(0x100000001b3)
    });
    format!("{h:016x}")
}

fn bits(x: f64) -> String {
    format!("{:016x}", x.to_bits())
}

fn event(result: GraphwarShotResult) -> Value {
    match result {
        GraphwarShotResult::Path { points, owner } => {
            let bytes = points
                .iter()
                .flat_map(|&(x, y)| x.to_le_bytes().into_iter().chain(y.to_le_bytes()));
            json!(["path", owner, points.len(), digest(bytes)])
        }
        GraphwarShotResult::Hit { target, index } => json!(["hit", target, index]),
        GraphwarShotResult::Miss {
            owner,
            target,
            distance,
        } => json!(["miss", owner, target, bits(distance)]),
        GraphwarShotResult::Count { owner, count } => json!(["count", owner, count]),
        GraphwarShotResult::Obstacle { x, y, owner, index } => {
            json!(["obstacle", owner, index, bits(x), bits(y)])
        }
    }
}

impl Case {
    fn check(&self) {
        let mut pos = GraphwarPlanePosData::default();
        let mut teams = HashMap::new();
        let mut life = GraphwarLifeData::default();
        let mut turn = GraphwarTurnData::default();
        let mut functions = GraphwarFunctionData::default();
        let tokens: Vec<_> = self
            .tags
            .iter()
            .map(|&(tag, value)| Token::from_parts(Function::ALL[tag as usize], value))
            .collect();
        for &(id, x, y, r, team) in &self.units {
            pos.positions.insert(id, [x, y, r]);
            if let Some(t) = team {
                teams.insert(id, GraphwarTeam::from_byte(t).unwrap());
            }
            if self.dead.contains(&id) {
                life.set(id, Status::Dead, Some(42));
            } else if !self.missing.contains(&id) {
                life.set(id, Status::Alive, None);
            }
        }
        if self.simultaneous {
            turn.mode = TurnMode::SimultaneousTurns;
        } else {
            functions.set_function(102, MathFunction::from_tokens(vec![Token::op(Function::VarX)]));
        }
        for (n, &unit) in self.active.iter().enumerate() {
            let player = n as u32 + 7;
            turn.order.push(player);
            turn.players.insert(
                player,
                TurnHolder {
                    soldiers: vec![unit],
                    current: 0,
                },
            );
            if self.simultaneous {
                functions.set_function(unit, MathFunction::from_tokens(tokens.clone()));
            }
        }
        // Match the original bucket order without depending on Rust's per-process seeds.
        for (holder, &unit) in turn.players.values_mut().zip(&self.active) {
            holder.soldiers[0] = unit;
        }
        let mut mask = vec![self.fill; 600_000];
        for &(offset, value) in &self.walls {
            mask[offset] = value;
        }
        let mask_ptr = mask.as_ptr();
        let mode = if self.mode == 0 {
            VarMode::Normal
        } else {
            VarMode::DiffEq
        };
        let pos = Arc::new(Mutex::new(pos));
        let life = Arc::new(Mutex::new(life));
        let turn = Arc::new(Mutex::new(turn));
        let functions = Arc::new(Mutex::new(functions));
        let teams = Arc::new(Mutex::new(GraphwarTeamData { teams }));

        let mut ai = GraphwarFunctionEvolutionator::new(
            mask,
            pos.clone(),
            life.clone(),
            turn.clone(),
            functions.clone(),
            teams.clone(),
            mode,
            self.limit,
            self.through,
        );
        let cfg = &ai.config;
        assert_eq!(cfg.mask.lock().unwrap().as_ptr(), mask_ptr);
        assert!(Arc::ptr_eq(&ai.positions, &cfg.positions));
        assert!(Arc::ptr_eq(&ai.functions, &cfg.functions));
        assert!(Arc::ptr_eq(&ai.teams, &cfg.teams));
        assert_eq!(cfg.step, 0.01);
        assert_eq!(cfg.function_mode as u8, self.mode);
        assert_eq!(cfg.count_obstacles, self.through);
        assert_eq!(cfg.enabled, !self.through);
        assert!(!cfg.rasterize_obstacles);
        assert_eq!(
            cfg.turn.lock().unwrap().get_current_turn_soldiers(),
            self.active
        );
        pos.lock().unwrap().positions.clear();
        turn.lock().unwrap().players.clear();
        life.lock().unwrap().alive.clear();
        teams.lock().unwrap().teams.clear();
        functions.lock().unwrap().clear_functions();
        if let Some(want) = &self.evaluation {
            let prepared = MathFunction::from_tokens(tokens);
            let ev = ai.score_function(&prepared, self.key, self.step);
            let got = json!([bits(ev.score), bits(ev.dist), ev.hits, ev.esi]);
            assert_eq!(&got, want, "score for {}", self.name);
            let f = ai.functions.lock().unwrap();
            assert_eq!(f.functions.len(), 1);
            assert_eq!(f.get_function(self.key).unwrap(), prepared);
            let stored = &f.functions[&self.key];
            if !prepared.tokens().is_empty() {
                assert_ne!(stored.function.tokens().as_ptr(), prepared.tokens().as_ptr());
            }
            assert!(stored.function_text.is_none() && stored.corrected_function_text.is_none());
            assert!(stored.points.is_none() && stored.update_tick.is_none() && stored.active_tick.is_none());
        } else {
            ai.config.rasterize_obstacles = self.dig;
            ai.config.step = self.step;
        }
        assert_eq!(ai.config.step, self.step);
        let mut got: Vec<Value> = GraphwarShotCalculator::calculate_shot_results(&ai.config)
            .into_iter()
            .map(event)
            .collect();
        // Only equal-index hits and misses of the same owner are interchangeable
        // across different RandomState seeds. Keep every other order constraint.
        for group in got.chunk_by_mut(|a, b| {
            (a[0] == "hit" && b[0] == "hit" && a[2] == b[2])
                || (a[0] == "miss" && b[0] == "miss" && a[1] == b[1])
        }) {
            group.sort_by_key(|v| {
                let id = if v[0] == "hit" { &v[1] } else { &v[2] };
                self.order.iter().position(|k| id == k)
            });
        }
        assert_eq!(got, self.events, "results for {}", self.name);
        if let Some(expected) = &self.mask {
            assert_eq!(
                &digest(ai.config.mask.lock().unwrap().iter().copied()),
                expected,
                "mask for {}",
                self.name
            );
        }
    }
}

#[test]
fn score_and_contacts_from_linux_elf() {
    let mut names = std::collections::HashSet::new();
    for line in include_str!("../fixtures/evolutionator_truth.jsonl").lines() {
        // The native probe writes f64 arguments directly, including the two adjacent
        // values either side of a contact. There is no network decode before scoring.
        let row: Case = serde_json::from_value(serde_json::from_str(line).unwrap()).unwrap();
        assert!(names.insert(row.name.clone()));
        row.check();
    }
    for case in [
        "direct",
        "near",
        "through_two",
        "through_net_zero",
        "mirror",
        "ode_rk4",
        "sim_tie",
    ] {
        assert!(names.contains(case));
    }
}

#[test]
fn sorted_contacts_keep_the_original_first_hit_and_every_distance() {
    #[derive(Deserialize)]
    struct Contacts {
        name: String,
        input: Vec<Value>,
        retained: Vec<usize>,
    }

    let mut lengths = std::collections::HashSet::new();
    for line in include_str!("../fixtures/contact_order_truth.jsonl").lines() {
        let Contacts {
            name,
            input,
            retained,
        } = serde_json::from_str(line).unwrap();
        lengths.insert(input.len());
        let records = input
            .iter()
            .map(|value| {
                let word = |i: usize| u32::try_from(value[i].as_u64().unwrap()).unwrap();
                match value[0].as_str().unwrap() {
                    "hit" => GraphwarShotResult::Hit {
                        target: word(1),
                        index: word(2),
                    },
                    "miss" => GraphwarShotResult::Miss {
                        owner: word(1),
                        target: word(2),
                        distance: f64::from_bits(
                            u64::from_str_radix(value[3].as_str().unwrap(), 16).unwrap(),
                        ),
                    },
                    other => panic!("unexpected contact {other}"),
                }
            })
            .collect();
        let actual: Vec<_> = GraphwarShotCalculator::remove_duplicate_hits(records)
            .into_iter()
            .map(event)
            .collect();
        let expected: Vec<_> = retained.into_iter().map(|i| input[i].clone()).collect();
        assert_eq!(actual, expected, "{name}");
    }
    for n in [0, 1, 2, 20, 21, 128, 129] {
        assert!(lengths.contains(&n));
    }
}

#[test]
fn x86_64_layout() {
    assert_eq!(size_of::<GraphwarLifeData>(), 96);
    assert_eq!(size_of::<GraphwarFunctionEvolutionator>(), 96);
    assert_eq!(offset_of!(GraphwarFunctionEvolutionator, config), 24);
    assert_eq!(offset_of!(GraphwarFunctionEvolutionator, limit), 88);
    assert_eq!(offset_of!(GraphwarFunctionEvolutionator, mode), 92);
    assert_eq!(
        offset_of!(GraphwarFunctionEvolutionator, through_obstacles),
        93
    );
    assert_eq!(size_of::<Individual>(), 48);
    assert_eq!(size_of::<Evaluation>(), 24);
}

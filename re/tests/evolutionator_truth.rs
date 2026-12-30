//! External verdicts from tools/evolutionator_oracle.py. The scorer and the
//! shot calculator run together in the ELF, including the mask and target scan.

use gw2_rebuild::graphwar_function_evolutionator::{
    Evaluation, GraphwarFunctionEvolutionator, FunctionResult, VarMode,
};
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionData;
use gw2_rebuild::graphwar_life_manager::GraphwarLifeData;
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosData;
use gw2_rebuild::graphwar_shot_calculator::{GraphwarShotCalculator, GraphwarShotResult};
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamData};
use gw2_rebuild::graphwar_turn_manager::{GraphwarTurnData, TurnHolder, TurnMode};
use gw2_rebuild::math_function::MathFunction;
use gw2_rebuild::{_scaffold::token::Function, Token};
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
    flips: Vec<bool>,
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

fn event(result: GraphwarShotResult, original: impl Fn(u32) -> u32) -> Value {
    match result {
        GraphwarShotResult::Path { points, owner, .. } => {
            let bytes = points
                .iter()
                .flat_map(|p| p.x.to_le_bytes().into_iter().chain(p.y.to_le_bytes()));
            json!(["path", original(owner), points.len(), digest(bytes)])
        }
        GraphwarShotResult::Hit { target, index } => json!(["hit", original(target), index]),
        GraphwarShotResult::Miss {
            owner,
            target,
            distance,
        } => json!(["miss", original(owner), original(target), bits(distance)]),
        GraphwarShotResult::Count { owner, count } => json!(["count", original(owner), count]),
        GraphwarShotResult::Obstacle { x, y, owner, index } => {
            json!(["obstacle", original(owner), index, bits(x), bits(y)])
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
        // Assign original IDs to the existing buckets before filling in the values.
        // All tables share that permutation. No event is moved after the solve.
        for &(id, x, y, r, _) in &self.units {
            pos.positions.insert(id, [x, y, r].into());
        }
        let originals: HashMap<_, _> = pos.positions.keys().copied().zip(self.order.iter().copied()).collect();
        let slots: HashMap<_, _> = originals.iter().map(|(&slot, &id)| (id, slot)).collect();
        assert_eq!(slots.len(), self.units.len());
        assert_eq!(self.order.len(), self.units.len());
        // Some negative cases intentionally request an owner absent from the position table.
        let slot = |id: u32| slots.get(&id).copied().unwrap_or(id);
        let original = |id: u32| originals[&id];
        let active: Vec<_> = self.active.iter().copied().map(slot).collect();
        let key = slot(self.key);
        for &(raw, x, y, r, team) in &self.units {
            let id = slots[&raw];
            *pos.positions.get_mut(&id).unwrap() = [x, y, r].into();
            if let Some(t) = team {
                teams.insert(id, GraphwarTeam::from_byte(t).unwrap());
            }
            if self.dead.contains(&raw) {
                life.set(id, false, Some(42));
            } else if !self.missing.contains(&raw) {
                life.set(id, true, None);
            }
        }
        if self.simultaneous {
            turn.mode = TurnMode::SimultaneousTurns;
        } else {
            functions.set_function(slot(102), MathFunction::from_tokens(vec![Token::op(Function::VarX)]));
        }
        for (n, &unit) in active.iter().enumerate() {
            let player = n as u32 + 7;
            turn.rotation.ids.push(player);
            turn.players.insert(
                player,
                TurnHolder {
                    ids: vec![unit],
                    current: 0,
                },
            );
            if self.simultaneous {
                functions.set_function(unit, MathFunction::from_tokens(tokens.clone()));
            }
        }
        // Match the original bucket order without depending on Rust's per-process seeds.
        for (holder, &unit) in turn.players.values_mut().zip(&active) {
            holder.ids[0] = unit;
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
        assert_eq!(cfg.mask.lock().unwrap().cells.as_ptr(), mask_ptr);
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
            active
        );
        let live_order: Vec<_> = cfg.positions.lock().unwrap().positions.keys().copied().map(original).collect();
        assert_eq!(live_order, self.order, "input order for {}", self.name);
        pos.lock().unwrap().positions.clear();
        turn.lock().unwrap().players.clear();
        life.lock().unwrap().alive.clear();
        teams.lock().unwrap().teams.clear();
        functions.lock().unwrap().clear_functions();
        if let Some(want) = &self.evaluation {
            let prepared = MathFunction::from_tokens(tokens);
            let ev = ai.score_function(&prepared, key, self.step);
            let got = json!([bits(ev.score), bits(ev.dist), ev.hits, ev.esi]);
            assert_eq!(&got, want, "score for {}", self.name);
            let f = ai.functions.lock().unwrap();
            assert_eq!(f.functions.len(), 1);
            assert_eq!(f.get_function(key).unwrap(), prepared);
            let stored = &f.functions[&key];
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
        let results = ai.config.calculate_shot_results();
        let flips: Vec<_> = results.iter().filter_map(|entry| match entry {
            GraphwarShotResult::Path { flip, .. } => Some(*flip),
            _ => None,
        }).collect();
        assert_eq!(flips, self.flips, "directions for {}", self.name);
        let got: Vec<_> = results.into_iter().map(|entry| event(entry, original)).collect();
        assert_eq!(got, self.events, "results for {}", self.name);
        if let Some(expected) = &self.mask {
            assert_eq!(
                &digest(ai.config.mask.lock().unwrap().cells.iter().copied()),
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
        "cross_lr",
        "cross_rl",
        "center_lr",
        "center_rl",
        "contacts_20",
        "contacts_21",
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
        let actual: Vec<_> = gw2_rebuild::_scaffold::shot_settle::remove_duplicate_hits(records)
            .into_iter()
            .map(|entry| event(entry, std::convert::identity))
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
    assert_eq!(size_of::<GraphwarShotCalculator>(), 64);
    assert_eq!(size_of::<GraphwarFunctionEvolutionator>(), 96);
    assert_eq!(offset_of!(GraphwarFunctionEvolutionator, config), 24);
    assert_eq!(offset_of!(GraphwarFunctionEvolutionator, limit), 88);
    assert_eq!(offset_of!(GraphwarFunctionEvolutionator, mode), 92);
    assert_eq!(
        offset_of!(GraphwarFunctionEvolutionator, through_obstacles),
        93
    );
    assert_eq!(size_of::<FunctionResult>(), 48);
    assert_eq!(size_of::<Evaluation>(), 24);
}

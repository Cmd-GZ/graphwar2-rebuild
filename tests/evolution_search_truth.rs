//! Same stream as tools/evolution_search_oracle.py. Verify every temporary
//! scoring expression, step, score tuple and the whole vector moved to mpsc.

use gw2_rebuild::_scaffold::rng::ChaCha12;
use gw2_rebuild::graphwar_computer_player_manager::BotParams;
use gw2_rebuild::graphwar_function_evolutionator::{
    Evaluation, GraphwarFunctionEvolutionator as AI, Individual, Phase, ScoringContext, VarMode,
};
use gw2_rebuild::graphwar_shot_calculator::settle::Target;
use gw2_rebuild::math_function::MathFunction;
use gw2_rebuild::{Function, Token};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{cell::Cell, time::Duration};

type Input = Vec<(u8, f64)>;

#[derive(Deserialize)]
struct Case {
    name: String,
    key: [u8; 32],
    first: u64,
    mode: u8,
    generations: u32,
    slots: u32,
    per: u32,
    limit: u32,
    initial: Option<Input>,
    previous: Vec<Input>,
    air: bool,
    through: bool,
    origin: (f64, f64),
    flip: bool,
    target: (f64, f64, f64),
    times: Vec<u64>,
    scores: Vec<(String, usize, f64, Value, Value)>,
    cpu_offsets: Vec<(usize, String)>,
    sent: Value,
    words: usize,
}

fn input(row: &Input) -> Vec<Token> {
    row.iter()
        .map(|&(tag, v)| match tag {
            0 => Token::op(Function::VarX),
            1 => Token::op(Function::VarY),
            3 => Token::op(Function::Add),
            14 => Token::op(Function::Sin),
            17 => Token::constant(v),
            _ => panic!("unexpected input tag {tag}"),
        })
        .collect()
}

fn bits(v: f64) -> String {
    format!("{:016x}", v.to_bits())
}

fn encoded(tokens: &[Token]) -> Value {
    Value::Array(
        tokens
            .iter()
            .map(|t| match t.tag() {
                Function::Const => json!(bits(t.value())),
                _ => json!(t.tag() as u64),
            })
            .collect(),
    )
}

fn evaluation(e: Evaluation) -> Value {
    json!([bits(e.score), bits(e.dist), e.hits, e.esi])
}

impl Case {
    fn check(&self) {
        let mode = if self.mode == 0 {
            VarMode::Normal
        } else {
            VarMode::DiffEq
        };
        let params = BotParams {
            level: self.generations,
            elite_count: self.slots,
            per_slot_individuals: self.per,
            limit: self.limit,
        }
        .search(mode);
        let previous = self
            .previous
            .iter()
            .enumerate()
            .map(|(i, row)| {
                Individual::with_evaluation(
                    input(row),
                    Evaluation {
                        score: i as f64,
                        dist: 1.,
                        hits: 2,
                        esi: 3,
                    },
                )
            })
            .collect();
        let mask = if self.air {
            vec![255; 600000]
        } else {
            (0..600000).map(|i| i as u8).collect()
        };
        let target = Target {
            id: 102,
            x: self.target.0,
            y: self.target.1,
            radius: self.target.2,
        };
        let ctx = ScoringContext {
            x0: self.origin.0,
            y0: self.origin.1,
            flip: self.flip,
            step: 0.01,
            mask: &mask,
            targets: &[target],
            limit: self.limit,
            shooter_id: 101,
            teams: &[(101, 0), (102, 1)],
        };
        let mut ai = AI::from_context(&ctx, mode, self.through);
        let mut rng = ChaCha12::from_seed(&self.key);
        assert_eq!(rng.next_u64(), self.first);
        let pairs = Cell::new(0);
        let mut next = || {
            pairs.set(pairs.get() + 1);
            rng.next_u64()
        };
        let name = &self.name;
        let mut times = self.times.iter();
        let mut now = || Duration::from_nanos(*times.next().expect("extra clock read"));
        let mut i = 0;
        let score = |function: &MathFunction, phase: Phase| {
            let (site, words, step, prepared, eval) = &self.scores[i];
            let at = format!("{name} #{i} {site}");
            // Words takes two u32s from the injected u64 stream and caches
            // its spare high half across candidates and generations.
            assert_eq!(pairs.get(), words.div_ceil(2), "{at} draw count");
            assert_eq!(phase.step(), *step, "{at} step");
            // At one call both operands of addsd are NaNs of opposite signs.
            // Keep Unicorn's value in the trace and compare to the ELF's SSE2
            // result on the CPU. No tolerance or NaN normalization.
            let mut expected = prepared.clone();
            if let Some((_, bits)) = self.cpu_offsets.iter().find(|&&(n, _)| n == i) {
                let last = expected.as_array_mut().unwrap().last_mut().unwrap();
                assert_ne!(last, bits);
                *last = json!(bits);
            }
            assert_eq!(encoded(function.tokens()), expected, "{at} expression");
            let e = ai.score_function(function, 101, phase.step());
            assert_eq!(evaluation(e), *eval, "{at} evaluation");
            i += 1;
            e
        };
        let emitted = if mode == VarMode::Normal {
            AI::calculate_functions(
                previous,
                &params,
                mode,
                self.origin,
                self.flip,
                &mut next,
                &mut now,
                score,
            )
        } else {
            AI::calculate_functions_old(
                self.initial.as_ref().map(input).map(MathFunction::from_tokens),
                &params,
                mode,
                self.origin,
                self.flip,
                &mut next,
                &mut now,
                score,
            )
        };
        assert_eq!(times.len(), 0, "{name} clock reads");
        assert_eq!(i, self.scores.len(), "{name} score count");
        assert_eq!(
            pairs.get(),
            self.words.div_ceil(2),
            "{name} final random position"
        );
        let sent = Value::Array(
            emitted
                .iter()
                .map(|v| json!([encoded(v.function.tokens()), evaluation(v.evaluation())]))
                .collect(),
        );
        assert_eq!(sent, self.sent, "{name} queued population");
    }
}

#[test]
fn worker_search_matches_every_linux_score_and_queued_result() {
    for line in include_str!("../fixtures/evolution_search_truth.jsonl").lines() {
        serde_json::from_str::<Case>(line).unwrap().check();
    }
}

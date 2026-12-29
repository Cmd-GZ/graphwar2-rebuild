//! Replay tools/evolution_search_oracle.py and tools/windows_evolution.py.
//! Verify every scoring expression, step, score tuple and the whole vector
//! passed to mpsc. The downstream manager delivery trace comes from Linux.

use gw2_rebuild::_scaffold::rng::ChaCha12;
use gw2_rebuild::_scaffold::offline_evolution::{ComputerFunctionThread, ScoringContext};
use gw2_rebuild::graphwar_computer_player_manager::{
    BotParams, GraphwarComputerPlayerManager as Bots, NewBot, TurnInfo,
};
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::_scaffold::evolution_trials::Words;
use gw2_rebuild::graphwar_function_evolutionator::{
    Evaluation, GraphwarFunctionEvolutionator as AI, FunctionResult, Phase, VarMode,
};
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_life_manager::GraphwarLifeManager;
use gw2_rebuild::graphwar_mode_manager::{FunctionMode, GraphwarModeManager};
use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use gw2_rebuild::_scaffold::remote::assemble_remote_modules;
use gw2_rebuild::_scaffold::shot_settle::Target;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use gw2_rebuild::graphwar_turn_manager::{GraphwarTurnManager, TurnHolder};
use gw2_rebuild::math_function::MathFunction;
use gw2_rebuild::{_scaffold::token::Function, Token};
use serde::Deserialize;
use serde_json::{json, Value};
use std::{cell::Cell, time::Duration};
use std::{cell::RefCell, collections::BTreeMap, rc::Rc, sync::mpsc};

type Input = Vec<(u8, f64)>;

// Exercise the live argument boundaries with the stream used by bot_slot_boundaries.py.
#[test]
fn a_zero_per_slot_count_still_draws_missing_sources() {
    let mask = vec![0; 600000];
    let mut ai = AI::from_context(&ScoringContext {
        x0: 0.0, y0: 0.0, flip: false, step: 0.5, mask: &mask, targets: &[],
        limit: 5, shooter_id: 101, teams: &[(101, 0)],
    }, VarMode::Normal, false);
    let turn = TurnInfo { player_id: 7, soldier_id: 101 };
    for (slots, previous, expected_words) in [(0, 0, 0), (2, 0, 32), (2, 1, 22), (1, 1, 0)] {
        let old = vec![FunctionResult::new(vec![Token::op(Function::VarX)]); previous];
        let mut rng = ChaCha12::from_seed(&std::array::from_fn(|i| i as u8));
        let mut words = 0;
        let mut draw = || {
            words += 2;
            rng.next_u64()
        };
        let limit = Duration::from_secs(25);
        let mut clock = [Duration::ZERO, limit, limit + Duration::from_nanos(1)].into_iter();
        let result = ai.calculate_functions(
            turn, 2, slots, 0, old,
            Some((Words::new(&mut draw), &mut || clock.next().unwrap())),
        );
        assert!(result.is_empty());
        assert_eq!(clock.len(), 0);
        assert_eq!(words, expected_words, "slots={slots}, prior={previous}");
    }
}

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
    fn population(&self) -> Vec<FunctionResult> {
        self.previous
            .iter()
            .enumerate()
            .map(|(i, row)| {
                FunctionResult::with_evaluation(
                    input(row),
                    Evaluation {
                        score: i as f64,
                        dist: 1.,
                        hits: 2,
                        esi: 3,
                    },
                )
            })
            .collect()
    }

    fn mask(&self) -> Vec<u8> {
        if self.air {
            vec![255; 600000]
        } else {
            (0..600000).map(|i| i as u8).collect()
        }
    }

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
        let previous = self.population();
        let mask = self.mask();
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
            assert_eq!(encoded(function.tokens()), *prepared, "{at} expression");
            let e = ai.score_function(function, 101, phase.step());
            assert_eq!(evaluation(e), *eval, "{at} evaluation");
            i += 1;
            e
        };
        let emitted = if mode == VarMode::Normal {
            AI::calculate_functions_with_score(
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
            AI::calculate_functions_old_with_score(
                self.initial
                    .as_ref()
                    .map(input)
                    .map(MathFunction::from_tokens),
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

#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
#[path = "support/windows_x87.rs"]
mod windows_x87;

#[derive(Deserialize)]
struct Constant(usize, usize, String, String, String);

impl Constant {
    fn apply(self, tokens: &mut Value, precision: Option<u16>) {
        let Self(_, j, linux, double, extended) = self;
        assert_eq!(tokens[j], linux);
        assert!(linux != double || linux != extended);
        for bits in [&linux, &double, &extended] {
            assert_eq!(bits.len(), 16);
            u64::from_str_radix(bits, 16).unwrap();
        }
        tokens[j] = Value::String(match precision {
            None => linux,
            Some(0x027f) => double,
            Some(0x037f) => extended,
            _ => unreachable!(),
        });
    }
}

#[derive(Deserialize)]
struct WindowsDeltas {
    name: String,
    scores: Vec<Constant>,
    sent: Vec<Constant>,
}

fn reference_cases(precision: Option<u16>) -> BTreeMap<String, Case> {
    let mut cases = BTreeMap::new();
    for line in include_str!("../fixtures/evolution_search_truth.jsonl").lines() {
        let mut case: Case = serde_json::from_str(line).unwrap();
        // Linux SSE2 retains the left NaN in addsd. Preserve the original
        // Unicorn result in the source file and verify the CPU correction.
        for (i, value) in &case.cpu_offsets {
            let last = case.scores[*i]
                .3
                .as_array_mut()
                .unwrap()
                .last_mut()
                .unwrap();
            assert_ne!(last, value);
            *last = json!(value);
        }
        assert!(cases.insert(case.name.clone(), case).is_none());
    }
    // Both images agree on call order, draws and Evaluation fields. Check
    // the base words even on Linux so stale Windows deltas cannot pass.
    for line in include_str!("../fixtures/windows_evolution_deltas.jsonl").lines() {
        let delta: WindowsDeltas = serde_json::from_str(line).unwrap();
        let case = cases.get_mut(&delta.name).unwrap();
        for change in delta.scores {
            let i = change.0;
            change.apply(&mut case.scores[i].3, precision);
        }
        for change in delta.sent {
            let i = change.0;
            change.apply(&mut case.sent[i][0], precision);
        }
    }
    cases
}

fn check_profiles(check: impl Fn(BTreeMap<String, Case>)) {
    #[cfg(all(target_os = "windows", target_arch = "x86_64"))]
    for word in [0x027f, 0x037f] {
        let _guard = windows_x87::Precision::select(word);
        check(reference_cases(Some(word)));
        assert_eq!(windows_x87::x87_control_word(), word);
    }
    #[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
    check(reference_cases(None));
}

#[test]
fn worker_search_matches_every_original_score_and_queued_result() {
    check_profiles(|references| {
        for case in references.into_values() {
            case.check();
        }
    });
}

#[derive(Deserialize)]
struct Delivery {
    name: String,
    remove: Option<u32>,
    delivered: bool,
    posted: Value,
}

impl Case {
    fn check_delivery(&self, delivery: Delivery) {
        let name = &self.name;
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let modules = assemble_remote_modules(queue.clone());
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let capture = Rc::new(RefCell::new(None));
        let retained = capture.clone();
        let bots = Bots::new(&mut handler, queue.clone(), Rc::downgrade(&modules));
        let _worker = gw2_rebuild::_scaffold::offline_evolution::WorkerProbe::attach(&bots, move |job: ComputerFunctionThread| {
            assert!(retained.borrow_mut().replace(job).is_none());
            None
        });
        modules.borrow_mut().add_module(bots.clone());
        let mut rng = ChaCha12::from_seed(&self.key);
        assert_eq!(rng.next_u64(), self.first);
        bots.borrow_mut().add_with_name_word(
            NewBot::with_params(7, self.generations, self.slots, self.per, self.limit),
            self.first,
        );
        let m = modules.borrow();
        let data = m
            .get_module::<GraphwarObstacleManager>()
            .unwrap()
            .borrow()
            .data
            .clone();
        data.lock().unwrap().cells = self.mask();
        m.get_module::<GraphwarModeManager>()
            .unwrap()
            .borrow_mut()
            .function_mode = match self.mode {
            0 => FunctionMode::NormalFunction,
            1 => FunctionMode::DiffEqFunction,
            _ => unreachable!(),
        };
        let positions = m
            .get_module::<GraphwarPlanePosManager>()
            .unwrap()
            .borrow()
            .data
            .clone();
        let life = m
            .get_module::<GraphwarLifeManager>()
            .unwrap()
            .borrow()
            .data
            .clone();
        let turns = m
            .get_module::<GraphwarTurnManager>()
            .unwrap()
            .borrow()
            .data
            .clone();
        let functions = m
            .get_module::<GraphwarFunctionManager>()
            .unwrap()
            .borrow()
            .data
            .clone();
        let teams = m
            .get_module::<GraphwarTeamManager>()
            .unwrap()
            .borrow()
            .data
            .clone();
        drop(m);
        queue.borrow_mut().add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
            player_id: 7,
            soldier_id: 101,
        }));
        handler.process_events();
        let mut job = capture.take().expect("TurnInfo should enqueue a job");
        // The mask is captured at spawn. Managers are copied later, at worker entry.
        data.lock().unwrap().cells = vec![0; 600000];
        positions.lock().unwrap().positions.extend([
            (101, [self.origin.0, self.origin.1, 0.45].into()),
            (102, [self.target.0, self.target.1, self.target.2].into()),
        ]);
        for soldier in [101, 102] {
            life.lock().unwrap().set(soldier, true, None);
        }
        {
            let mut t = turns.lock().unwrap();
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
        if let Some(initial) = self.initial.as_ref() {
            functions
                .lock()
                .unwrap()
                .set_function(101, MathFunction::from_tokens(input(initial)));
        }
        for (soldier, team) in [(101, self.flip), (102, !self.flip)] {
            teams.lock().unwrap().teams.insert(
                soldier,
                if team {
                    GraphwarTeam::Team2
                } else {
                    GraphwarTeam::Team1
                },
            );
        }
        job.population = self.population();
        job.through_obstacles = self.through;
        if let Some(id) = delivery.remove {
            queue
                .borrow_mut()
                .add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: id }));
            handler.process_events();
        }
        // Only normal samples tee the outgoing vector. Removal samples use the
        // real channel unchanged to exercise the receiver's lifetime.
        let tap = delivery.remove.is_none().then(|| {
            let (sender, receiver) = mpsc::channel();
            (std::mem::replace(&mut job.sender, sender), receiver)
        });
        let mut times = self.times.iter();
        let mut pairs = 0;
        job.run_with(
            &mut || {
                pairs += 1;
                rng.next_u64()
            },
            &mut || Duration::from_nanos(*times.next().expect("extra worker clock read")),
        );
        assert_eq!(times.len(), 0, "{name} worker clock reads");
        assert_eq!(
            pairs,
            self.words.div_ceil(2),
            "{name} worker random position"
        );
        if let Some((sender, receiver)) = tap {
            let result = receiver.try_recv().expect("missing worker result");
            assert_eq!(
                receiver.try_recv().unwrap_err(),
                mpsc::TryRecvError::Disconnected
            );
            let observed = Value::Array(
                result
                    .iter()
                    .map(|v| json!([encoded(v.function.tokens()), evaluation(v.evaluation())]))
                    .collect(),
            );
            assert_eq!(observed, self.sent, "{name} full worker population");
            sender.send(result).unwrap();
        }

        let posted = Rc::new(RefCell::new(Vec::new()));
        for event in [
            "function_update_request_event",
            "function_fire_request_event",
        ] {
            let sink = posted.clone();
            handler.subscribe_to_event(event, Box::new(move |req| {
                sink.borrow_mut().push(match req {
                    GraphwarEvent::FunctionUpdateRequest(ge::FunctionUpdateRequestEvent {
                        player_id,
                        function,
                    }) => json!([34, player_id, function]),
                    GraphwarEvent::FunctionFireRequest(ge::FunctionFireRequestEvent {
                        player_id,
                    }) => json!([32, player_id]),
                    _ => unreachable!(),
                });
            }));
        }
        for tick in [1, 2] {
            queue
                .borrow_mut()
                .add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: tick }));
            handler.process_events();
            assert_eq!(
                json!(*posted.borrow()),
                delivery.posted,
                "{name} tick {tick}"
            );
        }
        let bots = bots.borrow();
        assert_eq!(bots.get(7).is_some(), delivery.delivered);
        if let Some(bot) = bots.get(7) {
            assert!(bot.can_think());
            let soldier = &bot.soldiers[&101];
            assert!(soldier.population.is_empty());
            assert!(!soldier.through_obstacles);
            let winner = &soldier.winner;
            assert_eq!(
                json!([
                    encoded(winner.function.tokens()),
                    evaluation(winner.evaluation())
                ]),
                self.sent[0]
            );
        }
    }
}

#[test]
fn captured_job_to_manager_tick_matches_linux_delivery_even_after_removal() {
    check_profiles(check_delivery);
}

fn check_delivery(references: BTreeMap<String, Case>) {
    let mut intact = Vec::new();
    let mut removed = Vec::new();
    for line in include_str!("../fixtures/worker_delivery_truth.jsonl").lines() {
        let row: Delivery = serde_json::from_str(line).unwrap();
        if let Some(id) = row.remove {
            removed.push((row.name.clone(), id));
        } else {
            intact.push(row.name.clone());
        }
        references[&row.name].check_delivery(row);
    }
    intact.sort();
    assert_eq!(intact, references.into_keys().collect::<Vec<_>>());
    assert_eq!(
        removed,
        [
            ("cold".into(), 7),
            ("cold".into(), 101),
            ("old_cold".into(), 7),
            ("old_cold".into(), 101)
        ]
    );
}

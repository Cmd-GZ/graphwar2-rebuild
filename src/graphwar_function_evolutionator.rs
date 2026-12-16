//! Genetic algorithm engine for computer-controlled players, covering weighted random formula
//! generation, two-phase trajectory fitness scoring, and normal/differential-equation evolution.

use crate::graphwar_computer_player_manager::TurnInfo;
use crate::graphwar_function_manager::GraphwarFunctionData;
use crate::graphwar_life_manager::GraphwarLifeData;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosData;
use crate::graphwar_shot_calculator::{GraphwarShotCalculator, GraphwarShotResult, ShotConfig};
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamData};
use crate::graphwar_turn_manager::{GraphwarTurnData, TurnHolder};
use std::collections::HashMap;
use std::sync::{Arc, Mutex};

use crate::_scaffold::rng::normal;
use crate::math_function::{FunctionRandomizer, FunctionRng, MathFunction};

use crate::{Function, Token};

/// Total weight modulus (`random % 85`) used when drawing random token tags.
pub const TOTAL_WEIGHT: u32 = 85;

/// Standard deviation applied when drawing random constant values (`N(0, 1) * 10.2`).
pub const CONST_SCALE: f64 = 10.2;

/// Formula variable mode controlling whether random variable slots emit only `x` or both `x` and `y`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum VarMode {
    /// Explicit function mode `y = f(x)` (all 10 variable weight slots emit `x`).
    Normal,
    /// First-order ODE mode `y' = f(x, y)` (6 weight slots emit `x` and 4 emit `y`).
    DiffEq,
}

/// Weighted token-tag table for [`VarMode::Normal`], summing to [`TOTAL_WEIGHT`].
const TABLE_NORMAL: &[(Function, u32)] = &[
    (Function::Const, 11),
    (Function::VarX, 10),
    (Function::Add, 10),
    (Function::Sub, 5),
    (Function::Mul, 11),
    (Function::Divide, 7),
    (Function::Pow, 2),
    (Function::Sqrt, 1),
    (Function::Log, 1),
    (Function::Ln, 1),
    (Function::Exp, 6),
    (Function::Abs, 7),
    (Function::Sin, 7),
    (Function::Cos, 5),
    (Function::Tan, 1),
];

/// Weighted token-tag table for [`VarMode::DiffEq`], summing to [`TOTAL_WEIGHT`].
const TABLE_DIFFEQ: &[(Function, u32)] = &[
    (Function::Const, 11),
    (Function::VarX, 6),
    (Function::VarY, 4),
    (Function::Add, 10),
    (Function::Sub, 5),
    (Function::Mul, 11),
    (Function::Divide, 7),
    (Function::Pow, 2),
    (Function::Sqrt, 1),
    (Function::Log, 1),
    (Function::Ln, 1),
    (Function::Exp, 6),
    (Function::Abs, 7),
    (Function::Sin, 7),
    (Function::Cos, 5),
    (Function::Tan, 1),
];

/// Returns the token-tag weight table for `mode`.
pub fn table(mode: VarMode) -> &'static [(Function, u32)] {
    match mode {
        VarMode::Normal => TABLE_NORMAL,
        VarMode::DiffEq => TABLE_DIFFEQ,
    }
}

/// 32-bit word-stream adapter over a `FnMut() -> u64` ChaCha block source.
///
/// Consumes the low 32 bits of each `u64` first and buffers the high 32 bits for the next
/// single-word draw so 32-bit and 64-bit draws advance the underlying block cursor identically
/// to a native 32-bit RNG buffer.
pub struct Words<'a> {
    src: &'a mut dyn FnMut() -> u64,
    /// Buffered upper 32 bits from the previous `u64` draw, if not yet consumed.
    spare: Option<u32>,
}

impl<'a> Words<'a> {
    /// Wraps a `FnMut() -> u64` source as a 32-bit word stream.
    pub fn new(src: &'a mut dyn FnMut() -> u64) -> Self {
        Self { src, spare: None }
    }

    /// Draws a single `u32` word.
    pub fn word(&mut self) -> u32 {
        match self.spare.take() {
            Some(w) => w,
            None => {
                let v = (self.src)();
                self.spare = Some((v >> 32) as u32);
                v as u32
            }
        }
    }

    /// Draws two consecutive `u32` words packed as `lo | (hi << 32)`.
    pub fn u64(&mut self) -> u64 {
        let lo = u64::from(self.word());
        let hi = u64::from(self.word());
        lo | (hi << 32)
    }

    /// Draws a standard normal sample `N(0, 1)` from the word stream.
    pub fn normal(&mut self) -> f64 {
        let mut wide = || self.u64();
        normal(&mut wide)
    }

    /// Draws a signed 32-bit integer used for 50/50 sign-bit branch decisions.
    pub fn sign(&mut self) -> i32 {
        self.word() as i32
    }
}

impl FunctionRng for Words<'_> {
    fn word(&mut self) -> u32 { Words::word(self) }
    fn index(&mut self) -> usize { self.u64() as usize }
    fn normal(&mut self, mean: f64, sigma: f64) -> f64 {
        let value = Words::normal(self) * sigma;
        if mean == 0.0 { value } else { value + mean }
    }
}

impl From<VarMode> for FunctionRandomizer {
    fn from(mode: VarMode) -> Self {
        Self { diff_eq: mode == VarMode::DiffEq }
    }
}

/// Draws a raw prefix-region length `trunc(N(0, 1) * 5.0 + 10.0)` (which may be zero or negative).
pub fn random_length(next: &mut dyn FnMut() -> u64) -> i32 {
    random_length_w(&mut Words::new(next))
}

/// Word-stream variant of [`random_length`].
pub fn random_length_w(w: &mut Words<'_>) -> i32 {
    (w.normal() * 5.0 + 10.0) as i32
}

/// Draws a single weighted [`Function`] tag without sampling constant values.
pub fn draw_tag(next: &mut dyn FnMut() -> u64, mode: VarMode) -> Function {
    draw_tag_w(&mut Words::new(next), mode)
}

/// Word-stream variant of [`draw_tag`].
pub fn draw_tag_w(w: &mut Words<'_>, mode: VarMode) -> Function {
    FunctionRandomizer::from(mode).draw_tag(w.word())
}

/// Draws a complete [`Token`], sampling `N(0, 1) * 10.2` when [`Function::Const`] is chosen.
pub fn draw_token(next: &mut dyn FnMut() -> u64, mode: VarMode) -> Token {
    draw_token_w(&mut Words::new(next), mode)
}

/// Word-stream variant of [`draw_token`].
pub fn draw_token_w(w: &mut Words<'_>, mode: VarMode) -> Token {
    FunctionRandomizer::from(mode).draw_token(w)
}

/// Applies a fine-tuning value mutation to a randomly selected leaf (`x`, `y`, or constant) in `tokens`.
///
/// Constants are either scaled by `1 + N(0, 1)` or replaced with `N(0, 1) * 10.2` with equal
/// probability; variables are wrapped as `(op const var)` where `op` is `+`, `*`, or `/` with
/// probabilities 50%, 25%, and 25%. Returns `true` if at least one leaf token was present.
pub fn mutate(tokens: &mut Vec<Token>, next: &mut dyn FnMut() -> u64) -> bool {
    mutate_w(tokens, &mut Words::new(next))
}

/// Word-stream variant of [`mutate`].
pub fn mutate_w(tokens: &mut Vec<Token>, w: &mut Words<'_>) -> bool {
    let any = tokens.iter().any(|t| matches!(t, Token::VAR_X | Token::VAR_Y | Token::CONST(_)));
    *tokens = FunctionRandomizer::mutate_fine_tune(std::mem::take(tokens), w);
    any
}

/// Genetic algorithm hyperparameters derived from a bot's difficulty level.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Params {
    /// Maximum number of evolutionary generations per turn.
    pub generations: u32,
    /// Total candidates evaluated per generation in [`VarMode::Normal`] (`slots * per_slot`).
    pub population: u32,
    /// Offspring evaluated per survivor slot in [`VarMode::Normal`] (1 simplified parent + 4 mutated children).
    pub per_slot: u32,
    /// Hard token-count complexity cap (`len > limit` incurs a `5e7` score penalty).
    pub limit: u32,
}

impl Params {
    /// Adapts `population` for `mode`: [`VarMode::DiffEq`] uses the legacy search loop where
    /// `population` equals the slot count directly without multiplying by `per_slot`.
    pub fn for_mode(self, mode: VarMode) -> Self {
        match mode {
            VarMode::Normal => self,
            VarMode::DiffEq => Self { population: self.population / self.per_slot.max(1), ..self },
        }
    }
}

/// Maps discrete UI bot tier `1..=6` (clamping out-of-range values to tier 6) to [`Params`].
pub fn params(level: u8) -> Params {
    let (generations, population, limit) = match level {
        1 => (3, 50, 5),
        2 => (10, 100, 5),
        3 => (25, 150, 10),
        4 => (100, 200, 15),
        5 => (250, 250, 25),
        _ => (1000, 250, 200),
    };
    Params { generations, population, per_slot: 5, limit }
}

/// Maps a raw `BotAddedEvent` `difficulty` value directly to [`Params`].
///
/// `difficulty` itself becomes `generations`, while slot count (`population / 5`) and `limit`
/// are selected by threshold brackets (`< 4`, `< 11`, `< 26`, `< 101`, `< 251`, `>= 251`).
pub fn difficulty_params(difficulty: u32) -> Params {
    let (s, limit) = if difficulty < 4 {
        (10u32, 5u32)
    } else if difficulty < 11 {
        (20, 5)
    } else if difficulty < 26 {
        (30, 10)
    } else if difficulty < 101 {
        (40, 15)
    } else if difficulty < 251 {
        (50, 25)
    } else {
        (50, 200)
    };
    Params { generations: difficulty, population: s * 5, per_slot: 5, limit }
}

/// Trajectory sampling step used during coarse population evaluation.
pub const COARSE_STEP: f64 = 0.5;

/// Trajectory sampling step used during fine verification of top candidates.
pub const FINE_STEP: f64 = 0.01;

/// Number of top-ranked survivors verified with [`FINE_STEP`] at the end of each normal generation.
pub const FINE_RANKS: usize = 3;

/// Maximum `|fine.dist - coarse.dist|` tolerance considered consistent in normal-mode evolution.
pub const CONSISTENCY_TOL: f64 = 0.5;

/// Initial distance sentinel used when no missed enemy provides a closer distance.
pub const DIST_SENTINEL: f64 = 1_000_000.0;

/// Sentinel team byte returned when an entity ID is absent from the team map (e.g. practice targets).
pub const TEAM_UNKNOWN: u8 = 2;

/// Determines whether hitting `entity_team` from `shooter_team` counts as friendly fire (`true`)
/// or an enemy hit (`false`).
///
/// Entities missing from the team map ([`TEAM_UNKNOWN`]) are considered friendly only if the
/// shooter is also [`TEAM_UNKNOWN`]; otherwise team membership is compared by the lowest bit.
pub fn is_friendly(entity_team: u8, shooter_team: u8) -> bool {
    if entity_team == TEAM_UNKNOWN {
        return shooter_team == TEAM_UNKNOWN;
    }
    if shooter_team == TEAM_UNKNOWN {
        return false;
    }
    (entity_team ^ shooter_team) & 1 == 0
}

/// Looks up `id`'s team byte in a flat `(entity_id, team_byte)` slice, defaulting to [`TEAM_UNKNOWN`].
pub fn team_of(teams: &[(i64, u8)], id: i64) -> u8 {
    teams
        .iter()
        .find(|(k, _)| *k == id)
        .map(|(_, t)| *t)
        .unwrap_or(TEAM_UNKNOWN)
}

/// Evaluation resolution stage passed to the shared shot-scoring core.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Phase {
    /// Coarse evaluation applied to every candidate in a generation.
    Coarse,
    /// Fine evaluation applied to top candidates to filter out coarse-step aliasing artifacts.
    Fine,
}

impl Phase {
    /// Returns the trajectory sampling step for this phase.
    pub const fn step(self) -> f64 {
        match self {
            Phase::Coarse => COARSE_STEP,
            Phase::Fine => FINE_STEP,
        }
    }
}

/// Four-component result returned by [`GraphwarFunctionEvolutionator::score_function`].
#[derive(Debug, Clone, Copy, PartialEq)]
#[repr(C)]
pub struct Evaluation {
    /// Composite fitness score used for descending candidate sorting.
    pub score: f64,
    /// Minimum miss distance to any unhit enemy target (or [`DIST_SENTINEL`] if none).
    pub dist: f64,
    /// Net effective hit term multiplied by `2e6` in [`score_from_terms`].
    pub hits: u32,
    /// Accumulated obstacle-penetration sample count when `through_obstacles` is enabled.
    pub esi: u32,
}

impl Evaluation {
    /// Wraps a scalar fitness value into an [`Evaluation`] with sentinel distance and zero hits.
    pub const fn scalar(score: f64) -> Self {
        Self { score, dist: DIST_SENTINEL, hits: 0, esi: 0 }
    }

    /// Returns `true` when `self` (fine) matches `coarse` in `hits` and stays within
    /// [`CONSISTENCY_TOL`] in `dist` (treating `NaN` distance differences as consistent).
    pub fn consistent_with(self, coarse: &Evaluation) -> bool {
        if self.hits != coarse.hits {
            return false;
        }
        !((self.dist - coarse.dist).abs() > CONSISTENCY_TOL)
    }
}

/// Adapts a phase-independent scalar fitness closure into a two-phase scorer.
pub fn scalar_scorer<F>(mut f: F) -> impl FnMut(&[Token], Phase) -> Evaluation
where
    F: FnMut(&[Token]) -> f64,
{
    move |tokens: &[Token], _phase: Phase| Evaluation::scalar(f(tokens))
}

/// Candidate formula paired with its most recent four-component [`Evaluation`].
#[derive(Debug, Clone, PartialEq)]
#[repr(C)]
pub struct Individual {
    /// Candidate prefix expression (without shooter-offset adjustment).
    pub function: MathFunction,
    /// Primary sort key from the latest coarse evaluation.
    pub score: f64,
    /// Miss-distance term from the latest coarse evaluation.
    pub dist: f64,
    /// Effective hit term from the latest coarse evaluation.
    pub hits: u32,
    /// Obstacle-penetration sample count from the latest coarse evaluation.
    pub esi: u32,
}

impl Individual {
    /// Constructs an unscored individual with `score = 0.0` and `dist = DIST_SENTINEL`.
    pub fn new(tokens: Vec<Token>) -> Self {
        Self { function: MathFunction::from_tokens(tokens), score: 0.0, dist: DIST_SENTINEL, hits: 0, esi: 0 }
    }

    /// Constructs an individual initialized with `eval`.
    pub fn with_evaluation(tokens: Vec<Token>, eval: Evaluation) -> Self {
        Self { function: MathFunction::from_tokens(tokens), score: eval.score, dist: eval.dist, hits: eval.hits, esi: eval.esi }
    }

    /// Extracts the stored evaluation components.
    pub fn evaluation(&self) -> Evaluation {
        Evaluation {
            score: self.score,
            dist: self.dist,
            hits: self.hits,
            esi: self.esi,
        }
    }

    /// Overwrites the stored evaluation components.
    pub fn set_evaluation(&mut self, eval: Evaluation) {
        self.score = eval.score;
        self.dist = eval.dist;
        self.hits = eval.hits;
        self.esi = eval.esi;
    }
}

/// Returns the operand arity of a prefix token tag (`0` for leaves, `2` for binary, `1` for unary).
fn arity(tag: Function) -> i64 {
    match tag {
        Function::Const | Function::VarX | Function::VarY | Function::VarDy => 0,
        Function::Add | Function::Sub | Function::Mul | Function::Divide | Function::Pow => 2,
        _ => 1,
    }
}

/// Returns `true` if `tokens` forms a single complete, balanced prefix expression tree.
pub fn is_well_formed(tokens: &[Token]) -> bool {
    let mut need: i64 = 1;
    for t in tokens {
        need -= 1;
        need += arity(t.tag());
        if need < 0 {
            return false;
        }
    }
    need == 0
}

/// Truncates trailing tokens once a complete prefix tree is formed, or pads missing leaf operands
/// with weighted random constants and variables (`50%` constant, `34%` `x`, `16%` mode variable).
pub fn repair(tokens: &mut Vec<Token>, mode: VarMode, next: &mut dyn FnMut() -> u64) {
    assemble_w(tokens, mode, &mut Words::new(next));
}

/// Word-stream variant of [`repair`].
pub fn assemble_w(tokens: &mut Vec<Token>, mode: VarMode, w: &mut Words<'_>) {
    *tokens = FunctionRandomizer::from(mode).adjust_tokens(std::mem::take(tokens), w);
}

/// Draws an unadjusted random token sequence of length `max(0, trunc(N(0, 1) * 5.0 + 10.0))`.
pub fn random_function(next: &mut dyn FnMut() -> u64, mode: VarMode) -> Vec<Token> {
    gen_tokens_w(&mut Words::new(next), mode)
}

/// Word-stream variant of [`random_function`].
pub fn gen_tokens_w(w: &mut Words<'_>, mode: VarMode) -> Vec<Token> {
    FunctionRandomizer::from(mode).create_random_region(w)
}

/// Generates a well-formed random prefix expression by drawing raw tokens and repairing arity.
pub fn random_individual(next: &mut dyn FnMut() -> u64, mode: VarMode) -> Vec<Token> {
    random_individual_w(&mut Words::new(next), mode)
}

/// Word-stream variant of [`random_individual`].
pub fn random_individual_w(w: &mut Words<'_>, mode: VarMode) -> Vec<Token> {
    let mut tokens = gen_tokens_w(w, mode);
    assemble_w(&mut tokens, mode, w);
    tokens
}

/// Replaces a random slice of `parent` with a newly generated token region and repairs arity.
pub fn cross_from(parent: &[Token], mode: VarMode, next: &mut dyn FnMut() -> u64) -> Vec<Token> {
    cross_from_w(parent, mode, &mut Words::new(next))
}

/// Word-stream variant of [`cross_from`].
pub fn cross_from_w(parent: &[Token], mode: VarMode, w: &mut Words<'_>) -> Vec<Token> {
    FunctionRandomizer::from(mode).replace_region(parent.to_vec(), w)
}

/// Legacy two-parent prefix/suffix splice retained for historical comparison tests.
pub fn crossover(
    a: &[Token],
    b: &[Token],
    mode: VarMode,
    next: &mut dyn FnMut() -> u64,
) -> Vec<Token> {
    let mut w = Words::new(next);
    let mut out = Vec::new();
    if !a.is_empty() {
        let ca = (w.u64() % a.len() as u64) as usize + 1;
        out.extend_from_slice(&a[..ca]);
    }
    if !b.is_empty() {
        let cb = (w.u64() % b.len() as u64) as usize;
        out.extend_from_slice(&b[cb..]);
    }
    assemble_w(&mut out, mode, &mut w);
    out
}

/// Re-evaluates the top [`FINE_RANKS`] survivors at [`FINE_STEP`] and replaces any inconsistent
/// individual's formula in place with a fresh random function while leaving its coarse score fields intact.
fn fine_pass<F>(
    survivors: &mut [Individual],
    mode: VarMode,
    w: &mut Words<'_>,
    score: &mut F,
) where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    for rank in 0..FINE_RANKS.min(survivors.len()) {
        let coarse = survivors[rank].evaluation();
        let fine = score(survivors[rank].function.tokens(), Phase::Fine);
        if fine.consistent_with(&coarse) {
            continue;
        }
        survivors[rank].function = FunctionRandomizer::from(mode).create_random_function(w);
    }
}

/// Produces one mutated child from `parent` by randomly choosing fine-tuning or region replacement.
pub fn factory_child(parent: &[Token], mode: VarMode, next: &mut dyn FnMut() -> u64) -> Vec<Token> {
    factory_child_w(parent, mode, &mut Words::new(next))
}

/// Word-stream variant of [`factory_child`].
pub fn factory_child_w(parent: &[Token], mode: VarMode, w: &mut Words<'_>) -> Vec<Token> {
    FunctionRandomizer::from(mode).mutate_function(parent.to_vec(), w)
}

/// Runs one normal-mode generation and returns the top `population / per_slot` survivors sorted by descending score.
pub fn next_generation<F>(
    pop: &[Individual],
    p: &Params,
    mode: VarMode,
    next: &mut dyn FnMut() -> u64,
    mut score: F,
) -> Vec<Individual>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    next_generation_w(pop, p, mode, &mut Words::new(next), &mut score)
}

/// Word-stream variant of [`next_generation`].
pub fn next_generation_w<F>(
    pop: &[Individual],
    p: &Params,
    mode: VarMode,
    w: &mut Words<'_>,
    score: &mut F,
) -> Vec<Individual>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    generation_with_lengths(pop, p, mode, w, score, |_| {})
}

/// Runs one normal-mode generation while reporting each candidate's pre-clamping token length.
pub(crate) fn generation_with_lengths<F>(
    pop: &[Individual],
    p: &Params,
    mode: VarMode,
    w: &mut Words<'_>,
    score: &mut F,
    mut record_length: impl FnMut(usize),
) -> Vec<Individual>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    let per_slot = p.per_slot.max(1) as usize;
    let survivors = p.population as usize / per_slot;
    let mut out = Vec::with_capacity(survivors * per_slot);

    for i in 0..survivors {
        let fresh;
        let source = if let Some(previous) = pop.get(i) {
            &previous.function
        } else {
            fresh = FunctionRandomizer::from(mode).create_random_function(w);
            &fresh
        };
        let parent = source.simplify().into_tokens();
        for k in 0..per_slot {
            let mut tokens = if k == 0 {
                parent.clone()
            } else {
                factory_child_w(&parent, mode, w)
            };
            // Replace over-limit unadjusted candidates with constant 0 before scoring.
            record_length(tokens.len());
            if tokens.len() > p.limit as usize {
                tokens = vec![Token::constant(0.0)];
            }
            let eval = score(&tokens, Phase::Coarse);
            out.push(Individual::with_evaluation(tokens, eval));
        }
    }

    out.sort_by(|a, b| score_ordering(b.score, a.score));
    out.truncate(survivors);

    fine_pass(&mut out, mode, w, score);
    out
}

/// Evolves `pop` for `p.generations` generations without a wall-clock timeout.
pub fn evolve<F>(
    pop: Vec<Individual>,
    p: &Params,
    mode: VarMode,
    next: &mut dyn FnMut() -> u64,
    score: F,
) -> Vec<Individual>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    evolve_with_budget(pop, p, mode, next, score, None)
}

/// Per-turn wall-clock time budget in seconds (`elapsed > 25 s` terminates generation loops).
pub const GAME_TIME_BUDGET_SECS: f64 = 25.0;

/// Coarse trajectory sampling step used by [`GraphwarFunctionEvolutionator::calculate_functions_old`].
pub const VARIANT_B_STEP_COARSE: f64 = 0.5;
/// Fine trajectory sampling step used by [`GraphwarFunctionEvolutionator::calculate_functions_old`].
pub const VARIANT_B_STEP_FINE: f64 = 0.01;

/// Returns `true` when a fine evaluation in `calculate_functions_old` agrees with its coarse
/// evaluation (`hits` equal and `|fine.dist - coarse.dist| < 0.5`).
#[must_use]
pub fn variant_b_converged(
    prev_count: u32,
    new_count: u32,
    prev_score: f64,
    new_score: f64,
) -> bool {
    prev_count == new_count && (new_score - prev_score).abs() < 0.5
}

/// Evolves `pop` for up to `p.generations` generations, stopping early if `max_secs` elapses.
pub fn evolve_with_budget<F>(
    pop: Vec<Individual>,
    p: &Params,
    mode: VarMode,
    next: &mut dyn FnMut() -> u64,
    score: F,
    max_secs: Option<f64>,
) -> Vec<Individual>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    let start = std::time::Instant::now();
    evolve_with_clock(pop, p, mode, next, score, max_secs, || start.elapsed())
}

fn evolve_with_clock<F>(
    mut pop: Vec<Individual>,
    p: &Params,
    mode: VarMode,
    next: &mut dyn FnMut() -> u64,
    mut score: F,
    max_secs: Option<f64>,
    mut now: impl FnMut() -> std::time::Duration,
) -> Vec<Individual>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    let start = now();
    let mut w = Words::new(next);
    for _ in 0..p.generations {
        if let Some(limit) = max_secs {
            if now().saturating_sub(start).as_secs_f64() > limit {
                break;
            }
        }
        pop = next_generation_w(&pop, p, mode, &mut w, &mut score);
    }
    pop
}

/// Generates an explicit initial population of `p.population` repaired random individuals for experiments.
pub fn initial_population(p: &Params, mode: VarMode, next: &mut dyn FnMut() -> u64) -> Vec<Individual> {
    let mut w = Words::new(next);
    (0..p.population)
        .map(|_| Individual::new(random_individual_w(&mut w, mode)))
        .collect()
}

/// Worker-thread AI evaluator holding isolated snapshots of board state and shot configuration.
#[repr(C)]
#[derive(Debug)]
pub struct GraphwarFunctionEvolutionator {
    pub functions: Arc<Mutex<GraphwarFunctionData>>,
    pub teams: Arc<Mutex<GraphwarTeamData>>,
    pub positions: Arc<Mutex<GraphwarPlanePosData>>,
    pub config: ShotConfig,
    pub limit: u32,
    pub mode: VarMode,
    pub through_obstacles: bool,
}

impl GraphwarFunctionEvolutionator {
    /// Snapshots all shared manager tables into thread-private clones and builds the internal [`ShotConfig`].
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        mask: Vec<u8>,
        positions: Arc<Mutex<GraphwarPlanePosData>>,
        life: Arc<Mutex<GraphwarLifeData>>,
        turn: Arc<Mutex<GraphwarTurnData>>,
        functions: Arc<Mutex<GraphwarFunctionData>>,
        teams: Arc<Mutex<GraphwarTeamData>>,
        mode: VarMode,
        limit: u32,
        through_obstacles: bool,
    ) -> Self {
        let mask = Arc::new(Mutex::new(mask));
        let functions = Arc::new(Mutex::new(functions.lock().unwrap().clone()));
        let positions = Arc::new(Mutex::new(positions.lock().unwrap().clone()));
        let life = Arc::new(Mutex::new(life.lock().unwrap().clone()));
        let turn = Arc::new(Mutex::new(turn.lock().unwrap().clone()));
        let teams = Arc::new(Mutex::new(teams.lock().unwrap().clone()));
        let config = ShotConfig {
            step: FINE_STEP,
            mask,
            positions: positions.clone(),
            life,
            turn,
            functions: functions.clone(),
            teams: teams.clone(),
            rasterize_obstacles: false,
            function_mode: match mode {
                VarMode::Normal => crate::graphwar_mode_manager::FunctionMode::NormalFunction,
                VarMode::DiffEq => crate::graphwar_mode_manager::FunctionMode::DiffEqFunction,
            },
            enabled: !through_obstacles,
            count_obstacles: through_obstacles,
        };
        Self { functions, teams, positions, config, limit, mode, through_obstacles }
    }

    /// Projects a standalone single-shooter [`ScoringContext`] into an isolated [`GraphwarFunctionEvolutionator`].
    pub fn from_context(ctx: &ScoringContext, mode: VarMode, through: bool) -> Self {
        let owner = ctx.shooter_id as u32;
        let mut pos = GraphwarPlanePosData::default();
        pos.positions.insert(owner, [ctx.x0, ctx.y0, 0.0].into());
        let mut life = GraphwarLifeData::default();
        life.set(owner, true, None);
        let mut teams = HashMap::new();
        let source_team = team_of(ctx.teams, ctx.shooter_id);
        let swap = source_team != TEAM_UNKNOWN && (source_team == 1) != ctx.flip;
        for &(id, value) in ctx.teams {
            if let Some(team) = GraphwarTeam::from_byte(value ^ u8::from(swap)) {
                teams.insert(id as u32, team);
            }
        }
        for t in ctx.targets {
            let id = t.id as u32;
            if id == owner { continue; }
            pos.positions.insert(id, [t.x, t.y, t.radius].into());
            life.set(id, true, None);
        }
        let mut turn = GraphwarTurnData::default();
        turn.order.push(owner);
        turn.players.insert(owner, TurnHolder { soldiers: vec![owner], current: 0 });
        Self::new(
            ctx.mask.to_vec(),
            Arc::new(Mutex::new(pos)),
            Arc::new(Mutex::new(life)),
            Arc::new(Mutex::new(turn)),
            Arc::default(),
            Arc::new(Mutex::new(GraphwarTeamData { teams })),
            mode,
            ctx.limit,
            through,
        )
    }

    /// Simulates firing `prepared` from `owner` with sampling `step` and returns its [`Evaluation`].
    pub fn score_function(&mut self, prepared: &MathFunction, owner: u32, step: f64) -> Evaluation {
        self.score_with_contacts(prepared, owner, step).0
    }

    /// Scores `prepared` while also returning raw `(enemy_hits, friendly_hits)` counts for diagnostics.
    pub(crate) fn score_with_contacts(
        &mut self, prepared: &MathFunction, owner: u32, step: f64,
    ) -> (Evaluation, u32, u32) {
        {
            let mut functions = self.functions.lock().unwrap();
            functions.clear_functions();
            functions.set_function(owner, prepared.clone());
        }
        self.config.step = step;
        let events = GraphwarShotCalculator::calculate_shot_results(&self.config);
        let teams = self.teams.lock().unwrap();
        let team = |id: u32| teams.get_team(id).map(|team| team.as_byte()).unwrap_or(TEAM_UNKNOWN);
        let shooter = team(owner);
        let mut enemies = 0u32;
        let mut allies = 0u32;
        let mut dist = DIST_SENTINEL;
        let mut esi = 0u32;
        for event in events {
            match event {
                GraphwarShotResult::Hit { target, .. } => {
                    if is_friendly(team(target), shooter) {
                        allies += 1;
                    } else {
                        enemies += 1;
                    }
                }
                GraphwarShotResult::Miss { target, distance, .. } => {
                    if !is_friendly(team(target), shooter) && distance < dist {
                        dist = distance;
                    }
                }
                GraphwarShotResult::Count { count, .. } => esi = esi.wrapping_add(count),
                GraphwarShotResult::Obstacle { .. } | GraphwarShotResult::Path { .. } => {}
            }
        }
        let net = i64::from(enemies.wrapping_sub(allies) as i32);
        let (score, hits) = score_from_terms(prepared.tokens().len(), net, dist, step, self.limit, esi);
        (Evaluation { score, dist, hits, esi }, enemies, allies)
    }

    pub(crate) fn shooter_origin(&self, owner: u32) -> ((f64, f64), bool) {
        let pos = self.positions.lock().unwrap().get_position(owner).unwrap_or_default();
        let flip = self.teams.lock().unwrap().get_team(owner) == Some(GraphwarTeam::Team2);
        ((pos.pos_x, pos.pos_y), flip)
    }

    /// Applies shooter-offset preparation to `tokens` (in normal mode) and evaluates it at `phase`.
    pub fn evaluate_candidate(&mut self, tokens: &[Token], owner: u32, phase: Phase) -> Evaluation {
        let (origin, flip) = self.shooter_origin(owner);
        let prepared = prepare_score_function(tokens, self.mode, origin, flip);
        self.score_function(&prepared, owner, phase.step())
    }

    /// Runs normal-mode multi-slot evolution for `turn.soldier_id` under [`GAME_TIME_BUDGET_SECS`].
    pub fn calculate_functions(
        &mut self,
        turn: TurnInfo,
        previous: Vec<Individual>,
        p: &Params,
        next: &mut dyn FnMut() -> u64,
        now: &mut dyn FnMut() -> std::time::Duration,
    ) -> Vec<Individual> {
        let owner = turn.soldier_id;
        let (origin, flip) = self.shooter_origin(owner);
        Self::calculate_functions_with_score(
            previous, p, self.mode, origin, flip, next, now,
            |tokens, phase| self.score_function(tokens, owner, phase.step()),
        )
    }

    /// Runs single-incumbent evolution (used for differential-equation mode) starting from the
    /// shooter's current formula in the function table.
    pub fn calculate_functions_old(
        &mut self,
        turn: TurnInfo,
        _previous: Vec<Individual>,
        p: &Params,
        next: &mut dyn FnMut() -> u64,
        now: &mut dyn FnMut() -> std::time::Duration,
    ) -> Vec<Individual> {
        let owner = turn.soldier_id;
        let initial = self.functions.lock().unwrap().get_function(owner);
        let (origin, flip) = self.shooter_origin(owner);
        Self::calculate_functions_old_with_score(
            initial, p, self.mode, origin, flip, next, now,
            |tokens, phase| self.score_function(tokens, owner, phase.step()),
        )
    }

    /// Runs normal-mode evolution with an injected scorer and monotonic clock under [`GAME_TIME_BUDGET_SECS`].
    #[allow(clippy::too_many_arguments)]
    pub fn calculate_functions_with_score<F>(
        previous: Vec<Individual>,
        p: &Params,
        mode: VarMode,
        origin: (f64, f64),
        flip: bool,
        next: &mut dyn FnMut() -> u64,
        now: &mut dyn FnMut() -> std::time::Duration,
        mut score: F,
    ) -> Vec<Individual>
    where
        F: FnMut(&MathFunction, Phase) -> Evaluation,
    {
        evolve_with_clock(
            previous, p, mode, next,
            |tokens, phase| score(&prepare_score_function(tokens, mode, origin, flip), phase),
            Some(GAME_TIME_BUDGET_SECS), now,
        )
    }

    /// Runs single-incumbent evolution with an injected scorer and monotonic clock under [`GAME_TIME_BUDGET_SECS`].
    ///
    /// - Starts from `initial` if `Some` (stripping any existing offset in [`VarMode::Normal`]),
    ///   or generates a fresh random formula if `None`.
    /// - Each generation evaluates slot `0` (incumbent), slots `1..=20` (random formulas),
    ///   slots `21..=35` (mutations of the raw incumbent), and slots `36..population` (mutations
    ///   of the simplified incumbent) at [`COARSE_STEP`], sorts stably by descending score, and
    ///   adopts the first candidate whose [`FINE_STEP`] evaluation satisfies [`variant_b_converged`].
    /// - Simplifies the winning incumbent before returning a single-element `Vec<Individual>`.
    pub fn calculate_functions_old_with_score<F>(
        initial: Option<MathFunction>,
        p: &Params,
        mode: VarMode,
        origin: (f64, f64),
        flip: bool,
        next: &mut dyn FnMut() -> u64,
        now: &mut dyn FnMut() -> std::time::Duration,
        mut score: F,
    ) -> Vec<Individual>
    where
        F: FnMut(&MathFunction, Phase) -> Evaluation,
    {
        evolve_old_with_clock(
            initial, p, mode, next,
            |tokens, phase| score(&prepare_score_function(tokens, mode, origin, flip), phase),
            Some(GAME_TIME_BUDGET_SECS), now,
        )
    }
}

fn evolve_old_with_clock<F>(
    initial: Option<MathFunction>,
    p: &Params,
    mode: VarMode,
    next: &mut dyn FnMut() -> u64,
    mut score: F,
    max_secs: Option<f64>,
    mut now: impl FnMut() -> std::time::Duration,
) -> Vec<Individual>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    let mut w = Words::new(next);
    let mut function = initial.unwrap_or_else(|| FunctionRandomizer::from(mode).create_random_function(&mut w));
    if mode == VarMode::Normal {
        function.remove_offset();
    }
    let mut best = Individual { function, score: 0.0, dist: 0.0, hits: 0, esi: 0 };
    let started = now();
    for _ in 0..p.generations {
        if let Some(limit) = max_secs {
            if now().saturating_sub(started).as_secs_f64() > limit {
                break;
            }
        }
        if let Some(accepted) = old_generation_w(&best, p, mode, &mut w, &mut score) {
            best = accepted;
        }
    }
    best.function = best.function.simplify();
    vec![best]
}

/// Runs a single generation of `calculate_functions_old`, returning `None` if every candidate fails fine verification.
pub(crate) fn old_generation_w<F>(
    best: &Individual,
    p: &Params,
    mode: VarMode,
    w: &mut Words<'_>,
    score: &mut F,
) -> Option<Individual>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    let simplified = best.function.simplify().into_tokens();
    let mut candidates = Vec::with_capacity(p.population as usize);
    for slot in 0..p.population {
        let tokens = match slot {
            0 => best.function.tokens.clone(),
            1..=20 => FunctionRandomizer::from(mode).create_random_function(w).into_tokens(),
            21..=35 => factory_child_w(best.function.tokens(), mode, w),
            _ => factory_child_w(&simplified, mode, w),
        };
        let evaluation = score(&tokens, Phase::Coarse);
        candidates.push(Individual::with_evaluation(tokens, evaluation));
    }
    candidates.sort_by(|a, b| score_ordering(b.score, a.score));
    candidates.into_iter().find(|candidate| {
        let fine = score(candidate.function.tokens(), Phase::Fine);
        variant_b_converged(candidate.hits, fine.hits, candidate.dist, fine.dist)
    })
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_function_evolutionator__old_evolution_tests.rs"]
mod old_evolution_tests;

/// Per-soldier formula slot tracking the latest evolved prefix expression and turn number.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct FunctionSlot {
    /// Soldier entity ID owning this formula slot.
    pub owner_id: i64,
    /// Current prefix token sequence (`empty` at match start before the soldier's first turn).
    pub tokens: Vec<Token>,
    /// Last turn number on which this slot was updated (`None` if never evolved).
    pub updated_turn: Option<u64>,
}

impl FunctionSlot {
    pub fn new(owner_id: i64) -> Self {
        Self { owner_id, tokens: Vec::new(), updated_turn: None }
    }

    /// Returns `true` if the soldier's formula is still empty.
    pub fn is_empty(&self) -> bool {
        self.tokens.is_empty()
    }
}

/// Deterministic `soldier_id -> FunctionSlot` table isolating formulas per individual soldier.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct SoldierFunctions {
    slots: std::collections::BTreeMap<i64, FunctionSlot>,
}

impl SoldierFunctions {
    pub fn new() -> Self {
        Self { slots: std::collections::BTreeMap::new() }
    }

    /// Ensures an empty [`FunctionSlot`] exists for `soldier_id` without overwriting existing tokens.
    pub fn register(&mut self, soldier_id: i64) -> &mut FunctionSlot {
        self.slots.entry(soldier_id).or_insert_with(|| FunctionSlot::new(soldier_id))
    }

    /// Looks up `soldier_id`'s [`FunctionSlot`].
    pub fn slot(&self, soldier_id: i64) -> Option<&FunctionSlot> {
        self.slots.get(&soldier_id)
    }

    /// Returns `soldier_id`'s current token slice, if registered.
    pub fn tokens(&self, soldier_id: i64) -> Option<&[Token]> {
        self.slots.get(&soldier_id).map(|s| s.tokens.as_slice())
    }

    /// Overwrites `soldier_id`'s formula and records `turn`.
    pub fn set(&mut self, soldier_id: i64, tokens: Vec<Token>, turn: u64) -> &mut FunctionSlot {
        let slot = self.slots.entry(soldier_id).or_insert_with(|| FunctionSlot::new(soldier_id));
        slot.tokens = tokens;
        slot.updated_turn = Some(turn);
        slot
    }

    /// Returns the turn number on which `soldier_id` was last updated.
    pub fn updated_turn(&self, soldier_id: i64) -> Option<u64> {
        self.slots.get(&soldier_id).and_then(|s| s.updated_turn)
    }

    /// Returns the number of registered soldier slots.
    pub fn len(&self) -> usize {
        self.slots.len()
    }

    pub fn is_empty(&self) -> bool {
        self.slots.is_empty()
    }

    /// Iterates over registered soldier IDs in ascending order.
    pub fn soldier_ids(&self) -> impl Iterator<Item = i64> + '_ {
        self.slots.keys().copied()
    }
}

/// Output of running one AI turn for a single soldier via [`SoldierEvolver::evolve_soldier`].
#[derive(Debug, Clone, PartialEq)]
pub struct SoldierTurn {
    pub soldier_id: i64,
    /// Turn index recorded into [`FunctionSlot::updated_turn`].
    pub turn: u64,
    /// Winning formula tokens stored into [`SoldierFunctions`].
    pub tokens: Vec<Token>,
    /// Final sorted survivors returned by the evolutionary loop.
    pub survivors: Vec<Individual>,
}

/// Standalone per-soldier evolution driver used by offline match harnesses.
pub struct SoldierEvolver<'a> {
    /// Difficulty hyperparameters.
    pub params: Params,
    /// Formula variable mode (`Normal` or `DiffEq`).
    pub mode: VarMode,
    /// Board and shooter scoring context for the active turn.
    pub ctx: ScoringContext<'a>,
    /// Optional wall-clock limit in seconds (`Some(25.0)` in live games, `None` for deterministic tests).
    pub budget_secs: Option<f64>,
    /// Whether obstacle collisions are counted rather than halting the trajectory.
    pub through_obstacles: bool,
}

impl<'a> SoldierEvolver<'a> {
    pub fn new(params: Params, mode: VarMode, ctx: ScoringContext<'a>) -> Self {
        Self { params, mode, ctx, budget_secs: None, through_obstacles: false }
    }

    /// Sets the wall-clock time budget in seconds.
    pub fn with_budget(mut self, secs: Option<f64>) -> Self {
        self.budget_secs = secs;
        self
    }

    /// Generates an explicit initial population for standalone experiments.
    pub fn seed_population(&self, next: &mut dyn FnMut() -> u64) -> Vec<Individual> {
        initial_population(&self.params, self.mode, next)
    }

    /// Evolves a formula for `soldier_id` and stores the winning tokens into `slots`.
    pub fn evolve_soldier(
        &self,
        slots: &mut SoldierFunctions,
        soldier_id: i64,
        turn: u64,
        pop: Vec<Individual>,
        next: &mut dyn FnMut() -> u64,
    ) -> SoldierTurn {
        let ctx = &self.ctx;
        let mode = self.mode;
        let mut ai = GraphwarFunctionEvolutionator::from_context(ctx, mode, self.through_obstacles);
        let owner = ctx.shooter_id as u32;
        let score = |tokens: &[Token], phase: Phase| {
            let prepared = prepare_score_function(tokens, mode, (ctx.x0, ctx.y0), ctx.flip);
            ai.score_function(&prepared, owner, phase.step())
        };
        let params = self.params.for_mode(mode);
        let survivors = match mode {
            VarMode::Normal => evolve_with_budget(
                pop, &params, mode, next, score, self.budget_secs,
            ),
            VarMode::DiffEq => {
                let initial = slots.tokens(soldier_id).map(|s| MathFunction::from_tokens(s.to_vec()));
                let start = std::time::Instant::now();
                evolve_old_with_clock(
                    initial, &params, mode, next, score, self.budget_secs, || start.elapsed(),
                )
            }
        };
        let tokens = survivors.first().map(|ind| ind.function.tokens.clone()).unwrap_or_default();
        slots.set(soldier_id, tokens.clone(), turn);
        SoldierTurn { soldier_id, turn, tokens, survivors }
    }
}

/// Compares two fitness scores using `partial_cmp().unwrap()`, panicking if either score is `NaN`.
pub fn score_ordering(a: f64, b: f64) -> core::cmp::Ordering {
    a.partial_cmp(&b).unwrap()
}

/// Sorts `scores` in ascending order via [`score_ordering`], panicking on `NaN`.
pub fn sort_scores(scores: &mut [f64]) {
    scores.sort_by(|a, b| score_ordering(*a, *b));
}

/// Flat single-shooter board snapshot used for standalone fitness evaluation and diagnostics.
pub struct ScoringContext<'a> {
    pub x0: f64,
    pub y0: f64,
    pub flip: bool,
    /// Trajectory sampling step (`0.5` for coarse, `0.01` for fine).
    pub step: f64,
    /// Rasterized obstacle bitmask.
    pub mask: &'a [u8],
    /// Non-shooter target entities on the plane.
    pub targets: &'a [crate::graphwar_shot_calculator::settle::Target],
    /// Hard token-length cap (`V > limit` incurs a `5e7` penalty).
    pub limit: u32,
    /// Entity ID of the firing soldier.
    pub shooter_id: i64,
    /// Flat `(entity_id, team_byte)` lookup slice covering the shooter and targets.
    pub teams: &'a [(i64, u8)],
}

impl<'a> ScoringContext<'a> {
    /// Returns a shallow copy of this context with `step` replaced.
    pub fn with_step(&self, step: f64) -> ScoringContext<'a> {
        ScoringContext {
            x0: self.x0,
            y0: self.y0,
            flip: self.flip,
            step,
            mask: self.mask,
            targets: self.targets,
            limit: self.limit,
            shooter_id: self.shooter_id,
            teams: self.teams,
        }
    }

    /// Evaluates unadjusted `tokens` under `mode` and `phase`.
    pub fn evaluate_mode(&self, tokens: &[Token], mode: VarMode, phase: Phase) -> Evaluation {
        let ctx = self.with_step(phase.step());
        fitness_eval_mode(tokens, mode, &ctx)
    }

    /// Evaluates unadjusted `tokens` in [`VarMode::Normal`] at `phase`.
    pub fn evaluate(&self, tokens: &[Token], phase: Phase) -> Evaluation {
        self.evaluate_mode(tokens, VarMode::Normal, phase)
    }
}

/// Returns the scalar fitness score of unadjusted `tokens` in [`VarMode::Normal`].
pub fn fitness(tokens: &[Token], ctx: &ScoringContext) -> f64 {
    fitness_eval(tokens, ctx).score
}

/// Computes `(score, hits)` from the prepared token length `v`, signed `net` hit count,
/// closest enemy miss `dist`, sampling `step`, complexity `limit`, and obstacle sample count `esi`.
///
/// When `esi != 0` and `net > 0`, effective hits are clamped to `1` and `esi * (step * 100.0)`
/// is subtracted before adding `hits * 2e6 - dist - v^2 / 100.0 - (v > limit ? 5e7 : 0.0)`.
pub fn score_from_terms(
    v: usize,
    net: i64,
    dist: f64,
    step: f64,
    limit: u32,
    esi: u32,
) -> (f64, u32) {
    let mut eax = if net <= 0 { net } else { 1 };
    if esi == 0 {
        eax = net;
    }
    let mut score = 0.0;
    if eax > 0 {
        score = 0.0 - (f64::from(esi) * (step * 100.0));
    }
    score += eax as f64 * 2_000_000.0;
    score -= dist;
    score -= v.wrapping_mul(v) as f64 / 100.0;
    if v > limit as usize {
        score -= 50_000_000.0;
    }
    (score, eax as u32)
}

/// Builds the temporary [`MathFunction`] passed to [`GraphwarFunctionEvolutionator::score_function`].
///
/// In [`VarMode::Normal`], prepends `Add` and appends `Const(y0 - eval(tokens, +-x0))` so the curve
/// passes through `origin` (`len = tokens.len() + 2`); in [`VarMode::DiffEq`], clones `tokens` unchanged.
pub(crate) fn prepare_score_function(
    tokens: &[Token],
    mode: VarMode,
    origin: (f64, f64),
    flip: bool,
) -> MathFunction {
    let mut function = MathFunction::from_tokens(tokens.to_vec());
    if mode == VarMode::Normal {
        let start = [origin.0, origin.1];
        let offset = GraphwarShotCalculator::calculate_function_offset(&function, &start, flip);
        function.add_offset(offset);
    }
    function
}

/// Returns the temporary offset-adjusted prefix token vector used when scoring `tokens`.
pub fn prepare_score_tokens(
    tokens: &[Token],
    mode: VarMode,
    origin: (f64, f64),
    flip: bool,
) -> Vec<Token> {
    prepare_score_function(tokens, mode, origin, flip).into_tokens()
}

/// Evaluates already-prepared `tokens` directly without adding a second shooter offset.
pub fn score_prepared_tokens(tokens: &[Token], mode: VarMode, ctx: &ScoringContext) -> Evaluation {
    let function = MathFunction::from_tokens(tokens.to_vec());
    GraphwarFunctionEvolutionator::from_context(ctx, mode, false)
        .score_function(&function, ctx.shooter_id as u32, ctx.step)
}

/// Evaluates unadjusted candidate `tokens` under `mode` against `ctx`.
pub fn fitness_eval_mode(tokens: &[Token], mode: VarMode, ctx: &ScoringContext) -> Evaluation {
    let prepared = prepare_score_function(tokens, mode, (ctx.x0, ctx.y0), ctx.flip);
    GraphwarFunctionEvolutionator::from_context(ctx, mode, false)
        .score_function(&prepared, ctx.shooter_id as u32, ctx.step)
}

/// Evaluates unadjusted candidate `tokens` in [`VarMode::Normal`] against `ctx`.
pub fn fitness_eval(tokens: &[Token], ctx: &ScoringContext) -> Evaluation {
    fitness_eval_mode(tokens, VarMode::Normal, ctx)
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_function_evolutionator__tests.rs"]
mod tests;

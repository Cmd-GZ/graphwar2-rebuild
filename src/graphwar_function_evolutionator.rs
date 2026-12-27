//! Genetic algorithm engine for computer-controlled players, covering weighted random formula
//! generation, two-phase trajectory fitness scoring, and normal/differential-equation evolution.

#[cfg(not(feature = "player-build"))]
use crate::_scaffold::offline_evolution::SearchInputs;
use crate::graphwar_computer_player_manager::TurnInfo;
use crate::graphwar_function_manager::GraphwarFunctionData;
use crate::graphwar_life_manager::GraphwarLifeData;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosData;
use crate::graphwar_obstacle_manager::GraphwarObstacleData;
use crate::graphwar_shot_calculator::{GraphwarShotCalculator, GraphwarShotResult};
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamData};
use crate::graphwar_turn_manager::GraphwarTurnData;
use std::sync::{Arc, Mutex};

use crate::math_function::{FunctionRandomizer, FunctionRng, MathFunction};

#[cfg(not(feature = "player-build"))]
use crate::Function;
use crate::Token;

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
#[cfg(not(feature = "player-build"))]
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
#[cfg(not(feature = "player-build"))]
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
#[cfg(not(feature = "player-build"))]
pub fn table(mode: VarMode) -> &'static [(Function, u32)] {
    match mode {
        VarMode::Normal => TABLE_NORMAL,
        VarMode::DiffEq => TABLE_DIFFEQ,
    }
}

/// Live workers draw the requested width. Recorded sources provide two words per call.
pub struct Words<'a> {
    src: Option<&'a mut dyn FnMut() -> u64>,
    spare: Option<u32>,
}

impl<'a, F: FnMut() -> u64> From<&'a mut F> for Words<'a> {
    fn from(src: &'a mut F) -> Self {
        Self::new(src)
    }
}

impl<'a> From<&'a mut (dyn FnMut() -> u64 + 'a)> for Words<'a> {
    fn from(src: &'a mut (dyn FnMut() -> u64 + 'a)) -> Self {
        Self::new(src)
    }
}

impl<'a> Words<'a> {
    pub(crate) fn thread() -> Self {
        Self { src: None, spare: None }
    }

    /// Wraps a `FnMut() -> u64` source as a 32-bit word stream.
    pub fn new(src: &'a mut dyn FnMut() -> u64) -> Self {
        Self { src: Some(src), spare: None }
    }

    /// Draws a single `u32` word.
    pub fn word(&mut self) -> u32 {
        match self.spare.take() {
            Some(w) => w,
            None => {
                let Some(draw) = &mut self.src else {
                    return rand::random::<u32>();
                };
                let v = draw();
                self.spare = Some((v >> 32) as u32);
                v as u32
            }
        }
    }

    /// Draws two consecutive `u32` words packed as `lo | (hi << 32)`.
    pub fn u64(&mut self) -> u64 {
        if self.src.is_none() {
            return rand::random::<u64>();
        }
        let lo = u64::from(self.word());
        let hi = u64::from(self.word());
        lo | (hi << 32)
    }

    /// Draws a standard normal sample `N(0, 1)` from the word stream.
    pub fn normal(&mut self) -> f64 {
        use rand::distributions::Distribution;
        if self.src.is_none() {
            return rand_distr::StandardNormal.sample(&mut rand::thread_rng());
        }
        rand_distr::StandardNormal.sample(self)
    }

    /// Draws a signed 32-bit integer used for 50/50 sign-bit branch decisions.
    pub fn sign(&mut self) -> i32 {
        self.word() as i32
    }
}

impl rand::RngCore for Words<'_> {
    fn next_u32(&mut self) -> u32 {
        self.word()
    }

    fn next_u64(&mut self) -> u64 {
        self.u64()
    }

    fn fill_bytes(&mut self, dest: &mut [u8]) {
        for chunk in dest.chunks_mut(4) {
            chunk.copy_from_slice(&self.word().to_le_bytes()[..chunk.len()]);
        }
    }

    fn try_fill_bytes(&mut self, dest: &mut [u8]) -> Result<(), rand::Error> {
        self.fill_bytes(dest);
        Ok(())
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
#[cfg(not(feature = "player-build"))]
pub fn draw_tag(next: &mut dyn FnMut() -> u64, mode: VarMode) -> Function {
    draw_tag_w(&mut Words::new(next), mode)
}

/// Word-stream variant of [`draw_tag`].
#[cfg(not(feature = "player-build"))]
pub fn draw_tag_w(w: &mut Words<'_>, mode: VarMode) -> Function {
    FunctionRandomizer::from(mode).token_for_word(w.word(), || 0.0).tag()
}

/// Draws a complete [`Token`], sampling `N(0, 1) * 10.2` for constants.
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
pub struct FunctionResult {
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

impl FunctionResult {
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
#[cfg(not(feature = "player-build"))]
fn arity(tag: Function) -> i64 {
    match tag {
        Function::Const | Function::VarX | Function::VarY | Function::VarDy => 0,
        Function::Add | Function::Sub | Function::Mul | Function::Divide | Function::Pow => 2,
        _ => 1,
    }
}

/// Returns `true` if `tokens` forms a single complete, balanced prefix expression tree.
#[cfg(not(feature = "player-build"))]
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
fn fine_pass<F, T>(
    survivors: &mut [FunctionResult],
    mode: VarMode,
    w: &mut Words<'_>,
    score: &mut F,
) where
    F: FnMut(&[Token], Phase) -> (Evaluation, T),
{
    for rank in 0..FINE_RANKS.min(survivors.len()) {
        let coarse = survivors[rank].evaluation();
        let (fine, _prepared) = score(survivors[rank].function.tokens(), Phase::Fine);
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
    pop: &[FunctionResult],
    p: &Params,
    mode: VarMode,
    next: &mut dyn FnMut() -> u64,
    mut score: F,
) -> Vec<FunctionResult>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    next_generation_w(pop, p, mode, &mut Words::new(next), &mut score)
}

/// Word-stream variant of [`next_generation`].
pub fn next_generation_w<F>(
    pop: &[FunctionResult],
    p: &Params,
    mode: VarMode,
    w: &mut Words<'_>,
    score: &mut F,
) -> Vec<FunctionResult>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    generation_with_lengths(pop, p, mode, w, score, |_| {})
}

/// Runs one normal-mode generation while reporting each candidate's pre-clamping token length.
pub(crate) fn generation_with_lengths<F>(
    pop: &[FunctionResult],
    p: &Params,
    mode: VarMode,
    w: &mut Words<'_>,
    score: &mut F,
    record_length: impl FnMut(usize),
) -> Vec<FunctionResult>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    let per_slot = p.per_slot.max(1);
    normal_generation(
        pop, p.population / per_slot, per_slot, p.limit, mode, w,
        |tokens, phase| (score(tokens, phase), ()), record_length,
    )
}

#[allow(clippy::too_many_arguments)]
fn normal_generation<T>(
    pop: &[FunctionResult],
    slots: u32,
    per_slot: u32,
    limit: u32,
    mode: VarMode,
    w: &mut Words<'_>,
    mut score: impl FnMut(&[Token], Phase) -> (Evaluation, T),
    mut record_length: impl FnMut(usize),
) -> Vec<FunctionResult> {
    let mut out = Vec::new();

    for i in 0..slots as usize {
        let source = match pop.get(i) {
            Some(previous) => previous.function.clone(),
            None => FunctionRandomizer::from(mode).create_random_function(w),
        };
        for k in 0..per_slot {
            let parent = source.simplify().into_tokens();
            let mut tokens = if k == 0 {
                parent
            } else {
                FunctionRandomizer::from(mode).mutate_function(parent, w)
            };
            // Replace over-limit unadjusted candidates with a freshly parsed "0" before scoring.
            record_length(tokens.len());
            if tokens.len() > limit as usize {
                tokens = MathFunction::new("0".to_owned()).into_tokens();
            }
            let (eval, _prepared) = score(&tokens, Phase::Coarse);
            out.push(FunctionResult::with_evaluation(tokens, eval));
        }
    }

    out.sort_by(|a, b| score_ordering(b.score, a.score));
    out.truncate(slots as usize);

    fine_pass(&mut out, mode, w, &mut score);
    out
}

/// Evolves `pop` for `p.generations` generations without a wall-clock timeout.
pub fn evolve<F>(
    pop: Vec<FunctionResult>,
    p: &Params,
    mode: VarMode,
    next: &mut dyn FnMut() -> u64,
    score: F,
) -> Vec<FunctionResult>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    evolve_with_budget(pop, p, mode, next, score, None)
}

#[cfg(not(feature = "gdext-bindings"))]
fn search_clock() -> impl FnMut() -> std::time::Duration {
    let mut start = None;
    move || {
        let now = std::time::Instant::now();
        now.duration_since(*start.get_or_insert(now))
    }
}

#[cfg(feature = "gdext-bindings")]
fn search_clock() -> impl FnMut() -> std::time::Duration {
    crate::bot_workers::WORKERS.clock()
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
    pop: Vec<FunctionResult>,
    p: &Params,
    mode: VarMode,
    next: &mut dyn FnMut() -> u64,
    score: F,
    max_secs: Option<f64>,
) -> Vec<FunctionResult>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    let start = std::time::Instant::now();
    evolve_with_clock(pop, p, mode, next, score, max_secs, || start.elapsed())
}

fn evolve_with_clock<'a, F>(
    pop: Vec<FunctionResult>,
    p: &Params,
    mode: VarMode,
    next: impl Into<Words<'a>>,
    mut score: F,
    max_secs: Option<f64>,
    now: impl FnMut() -> std::time::Duration,
) -> Vec<FunctionResult>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    let mut w = next.into();
    normal_search(pop, p.generations, max_secs, now, |current| {
        next_generation_w(current, p, mode, &mut w, &mut score)
    })
}

fn normal_search(
    mut pop: Vec<FunctionResult>,
    generations: u32,
    max_secs: Option<f64>,
    mut now: impl FnMut() -> std::time::Duration,
    mut generate: impl FnMut(&[FunctionResult]) -> Vec<FunctionResult>,
) -> Vec<FunctionResult> {
    let start = now();
    for _ in 0..generations {
        if let Some(limit) = max_secs {
            if now().saturating_sub(start).as_secs_f64() > limit {
                break;
            }
        }
        pop = generate(&pop);
    }
    pop
}

/// Generates an explicit initial population of `p.population` repaired random individuals for experiments.
pub fn initial_population(p: &Params, mode: VarMode, next: &mut dyn FnMut() -> u64) -> Vec<FunctionResult> {
    let mut w = Words::new(next);
    (0..p.population)
        .map(|_| FunctionResult::new(random_individual_w(&mut w, mode)))
        .collect()
}

/// Worker-thread AI evaluator holding isolated snapshots of board state and shot configuration.
#[repr(C)]
#[derive(Debug)]
pub struct GraphwarFunctionEvolutionator {
    pub functions: Arc<Mutex<GraphwarFunctionData>>,
    pub teams: Arc<Mutex<GraphwarTeamData>>,
    pub positions: Arc<Mutex<GraphwarPlanePosData>>,
    pub config: GraphwarShotCalculator,
    pub limit: u32,
    pub mode: VarMode,
    pub through_obstacles: bool,
}

impl GraphwarFunctionEvolutionator {
    /// Snapshots all shared manager tables into thread-private clones and builds the internal [`GraphwarShotCalculator`].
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
        let mask = Arc::new(Mutex::new(GraphwarObstacleData { cells: mask }));
        let functions = Arc::new(Mutex::new(functions.lock().unwrap().clone()));
        let positions = Arc::new(Mutex::new(positions.lock().unwrap().clone()));
        let life = Arc::new(Mutex::new(life.lock().unwrap().clone()));
        let turn = Arc::new(Mutex::new(turn.lock().unwrap().clone()));
        let teams = Arc::new(Mutex::new(teams.lock().unwrap().clone()));
        let config = GraphwarShotCalculator {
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

    /// Runs normal-mode multi-slot evolution for `turn.soldier_id` under [`GAME_TIME_BUDGET_SECS`].
    pub fn calculate_functions(
        &mut self,
        turn: TurnInfo,
        generations: u32,
        slots: u32,
        per_slot: u32,
        previous: Vec<FunctionResult>,
        #[cfg(not(feature = "player-build"))]
        inputs: SearchInputs<'_, '_>,
    ) -> Vec<FunctionResult> {
        let owner = turn.soldier_id;
        let (origin, flip) = self.shooter_origin(owner);
        let mode = self.mode;
        let mut clock = search_clock();
        let (words, now) = (Words::thread(), &mut clock);
        #[cfg(not(feature = "player-build"))]
        let (words, now) = inputs.unwrap_or((words, now));
        let mut w = words;
        normal_search(previous, generations, Some(GAME_TIME_BUDGET_SECS), now, |current| {
            normal_generation(current, slots, per_slot, self.limit, mode, &mut w, |tokens, phase| {
                let prepared = prepare_score_function(tokens, mode, origin, flip);
                (self.score_function(&prepared, owner, phase.step()), prepared)
            }, |_| {})
        })
    }

    /// Scores a prepared function and returns the raw contact counts.
    pub(crate) fn score_with_contacts(
        &mut self, prepared: &MathFunction, owner: u32, step: f64,
    ) -> (Evaluation, u32, u32) {
        self.functions.lock().unwrap().clear_functions();
        self.functions.lock().unwrap().set_function(owner, prepared.clone());
        self.config.step = step;
        let events = self.config.calculate_shot_results();
        let team = |id: u32| {
            self.teams.lock().unwrap().get_team(id).map(|t| t.as_byte()).unwrap_or(TEAM_UNKNOWN)
        };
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

    /// Runs single-incumbent evolution (used for differential-equation mode) starting from the
    /// shooter's current formula in the function table.
    pub fn calculate_functions_old(
        &mut self,
        turn: TurnInfo,
        generations: u32,
        slots: u32,
        _previous: Vec<FunctionResult>,
        #[cfg(not(feature = "player-build"))]
        inputs: SearchInputs<'_, '_>,
    ) -> Vec<FunctionResult> {
        let owner = turn.soldier_id;
        let initial = self.functions.lock().unwrap().get_function(owner);
        let mode = self.mode;
        let mut clock = search_clock();
        let (words, now) = (Words::thread(), &mut clock);
        #[cfg(not(feature = "player-build"))]
        let (words, now) = inputs.unwrap_or((words, now));
        single_search(
            initial, generations, mode, words, Some(GAME_TIME_BUDGET_SECS), now,
            |best, raw, simplified, w| {
                let (origin, flip) = self.shooter_origin(owner);
                select_candidate(best, raw, simplified, slots, mode, w, |tokens, phase| {
                    let prepared = prepare_score_function(tokens, mode, origin, flip);
                    (self.score_function(&prepared, owner, phase.step()), prepared)
                });
            },
        )
    }

    /// Simulates firing `prepared` from `owner` with sampling `step` and returns its [`Evaluation`].
    pub fn score_function(&mut self, prepared: &MathFunction, owner: u32, step: f64) -> Evaluation {
        self.score_with_contacts(prepared, owner, step).0
    }

    #[cfg(not(feature = "player-build"))]
    /// Runs normal-mode evolution with an injected scorer and monotonic clock under [`GAME_TIME_BUDGET_SECS`].
    #[allow(clippy::too_many_arguments)]
    pub fn calculate_functions_with_score<'a, F>(
        previous: Vec<FunctionResult>,
        p: &Params,
        mode: VarMode,
        origin: (f64, f64),
        flip: bool,
        next: impl Into<Words<'a>>,
        now: &mut dyn FnMut() -> std::time::Duration,
        mut score: F,
    ) -> Vec<FunctionResult>
    where
        F: FnMut(&MathFunction, Phase) -> Evaluation,
    {
        evolve_with_clock(
            previous, p, mode, next,
            |tokens, phase| score(&prepare_score_function(tokens, mode, origin, flip), phase),
            Some(GAME_TIME_BUDGET_SECS), now,
        )
    }

    #[cfg(not(feature = "player-build"))]
    /// Runs single-incumbent evolution with an injected scorer and monotonic clock under [`GAME_TIME_BUDGET_SECS`].
    ///
    /// - Starts from `initial` if `Some` (stripping any existing offset in [`VarMode::Normal`]),
    ///   or generates a fresh random formula if `None`.
    /// - Each generation evaluates slot `0` (incumbent), slots `1..=20` (random formulas),
    ///   slots `21..=35` (mutations of the raw incumbent), and slots `36..population` (mutations
    ///   of the simplified incumbent) at [`COARSE_STEP`], sorts stably by descending score, and
    ///   adopts the first candidate whose [`FINE_STEP`] evaluation satisfies [`variant_b_converged`].
    /// - Simplifies the winning incumbent before returning a single-element `Vec<FunctionResult>`.
    pub fn calculate_functions_old_with_score<'a, F>(
        initial: Option<MathFunction>,
        p: &Params,
        mode: VarMode,
        origin: (f64, f64),
        flip: bool,
        next: impl Into<Words<'a>>,
        now: &mut dyn FnMut() -> std::time::Duration,
        mut score: F,
    ) -> Vec<FunctionResult>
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

#[cfg(not(feature = "player-build"))]
pub(crate) fn evolve_old_with_clock<'a, F>(
    initial: Option<MathFunction>,
    p: &Params,
    mode: VarMode,
    next: impl Into<Words<'a>>,
    mut score: F,
    max_secs: Option<f64>,
    now: impl FnMut() -> std::time::Duration,
) -> Vec<FunctionResult>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    single_search(initial, p.generations, mode, next.into(), max_secs, now, |best, raw, simplified, w| {
        select_candidate(best, raw, simplified, p.population, mode, w, |t, phase| (score(t, phase), ()));
    })
}

fn single_search(
    initial: Option<MathFunction>,
    generations: u32,
    mode: VarMode,
    mut w: Words<'_>,
    max_secs: Option<f64>,
    mut now: impl FnMut() -> std::time::Duration,
    mut generation: impl FnMut(&mut FunctionResult, &MathFunction, &MathFunction, &mut Words<'_>),
) -> Vec<FunctionResult> {
    let mut function = match initial {
        Some(function) => function.clone(),
        None => FunctionRandomizer::from(mode).create_random_function(&mut w),
    };
    if mode == VarMode::Normal {
        function.remove_offset();
    }
    let mut best = FunctionResult { function, score: 0.0, dist: 0.0, hits: 0, esi: 0 };
    let started = now();
    for _ in 0..generations {
        if let Some(limit) = max_secs {
            if now().saturating_sub(started).as_secs_f64() > limit {
                break;
            }
        }
        let simplified = best.function.simplify();
        let raw = best.function.clone();
        generation(&mut best, &raw, &simplified, &mut w);
    }
    best.function = best.function.simplify();
    let mut out = Vec::new();
    out.push(best);
    out
}

pub(crate) fn select_candidate<T>(
    best: &mut FunctionResult,
    raw: &MathFunction,
    simplified: &MathFunction,
    slots: u32,
    mode: VarMode,
    w: &mut Words<'_>,
    mut score: impl FnMut(&[Token], Phase) -> (Evaluation, T),
) -> bool {
    let mut candidates = Vec::new();
    for slot in 0..slots {
        let tokens = match slot {
            0 => raw.tokens.clone(),
            1..=20 => FunctionRandomizer::from(mode).create_random_function(w).into_tokens(),
            21..=35 => factory_child_w(raw.tokens(), mode, w),
            _ => factory_child_w(simplified.tokens(), mode, w),
        };
        let (evaluation, _prepared) = score(&tokens, Phase::Coarse);
        candidates.push(FunctionResult::with_evaluation(tokens, evaluation));
    }
    candidates.sort_by(|a, b| score_ordering(b.score, a.score));
    for candidate in candidates {
        let (fine, _prepared) = score(candidate.function.tokens(), Phase::Fine);
        if variant_b_converged(candidate.hits, fine.hits, candidate.dist, fine.dist) {
            *best = candidate.clone();
            return true;
        }
    }
    false
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_function_evolutionator__old_evolution_tests.rs"]
mod old_evolution_tests;

/// Compares two fitness scores using `partial_cmp().unwrap()`, panicking if either score is `NaN`.
pub fn score_ordering(a: f64, b: f64) -> core::cmp::Ordering {
    a.partial_cmp(&b).unwrap()
}

/// Sorts `scores` in ascending order via [`score_ordering`], panicking on `NaN`.
pub fn sort_scores(scores: &mut [f64]) {
    scores.sort_by(|a, b| score_ordering(*a, *b));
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

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_function_evolutionator__tests.rs"]
mod tests;

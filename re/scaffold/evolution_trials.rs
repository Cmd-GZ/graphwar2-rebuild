//! Deterministic word streams and isolated search experiments.

use crate::graphwar_function_evolutionator::{
    normal_generation, normal_search, prepare_score_function, score_ordering, select_candidate,
    single_search, Evaluation, FunctionResult, GraphwarFunctionEvolutionator, Phase, VarMode,
    DIST_SENTINEL, GAME_TIME_BUDGET_SECS,
};
use crate::math_function::{FunctionRandomizer, MathFunction};
use crate::{_scaffold::token::Function, Token};

#[cfg(not(feature = "gdext-bindings"))]
pub(crate) fn search_clock() -> impl FnMut() -> std::time::Duration {
    let mut start = None;
    move || {
        let now = std::time::Instant::now();
        now.duration_since(*start.get_or_insert(now))
    }
}

#[cfg(feature = "gdext-bindings")]
pub(crate) fn search_clock() -> impl FnMut() -> std::time::Duration {
    crate::bot_workers::WORKERS.clock()
}

pub(crate) fn search_timer(
    max_secs: Option<f64>,
    mut now: impl FnMut() -> std::time::Duration,
) -> impl FnMut() -> bool {
    let start = now();
    move || max_secs.is_some_and(|limit| now().saturating_sub(start).as_secs_f64() > limit)
}

/// Injects deterministic draws into expression generation.
pub trait FunctionRng {
    fn word(&mut self) -> u32;
    fn index(&mut self) -> usize;
    fn normal(&mut self, mean: f64, sigma: f64) -> f64;
}

#[cfg(test)]
#[derive(Default)]
pub(crate) struct Draws {
    pub(crate) words: std::vec::IntoIter<u32>,
    pub(crate) indices: std::vec::IntoIter<usize>,
    pub(crate) samples: std::vec::IntoIter<f64>,
    pub(crate) requested: Vec<(f64, f64)>,
}

#[cfg(test)]
impl Draws {
    pub(crate) fn new(words: &[u32], indices: &[usize], samples: &[f64]) -> Self {
        Self {
            words: words.to_vec().into_iter(),
            indices: indices.to_vec().into_iter(),
            samples: samples.to_vec().into_iter(),
            requested: Vec::new(),
        }
    }
}

#[cfg(test)]
impl FunctionRng for Draws {
    fn word(&mut self) -> u32 {
        self.words.next().expect("unexpected u32")
    }
    fn index(&mut self) -> usize {
        self.indices.next().expect("unexpected index")
    }
    fn normal(&mut self, mean: f64, sigma: f64) -> f64 {
        self.requested.push((mean, sigma));
        self.samples.next().expect("unexpected normal draw")
    }
}

/// Total weight modulus (`random % 85`) used when drawing random token tags.
pub const TOTAL_WEIGHT: u32 = 85;

/// Standard deviation applied when drawing random constant values (`N(0, 1) * 10.2`).
pub const CONST_SCALE: f64 = 10.2;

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

/// Live workers draw the requested width. Recorded sources provide two words per call.
pub struct Words<'a> {
    src: Option<&'a mut dyn FnMut() -> u64>,
    pub(crate) spare: Option<u32>,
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
        Self {
            src: None,
            spare: None,
        }
    }

    /// Wraps a `FnMut() -> u64` source as a 32-bit word stream.
    pub fn new(src: &'a mut dyn FnMut() -> u64) -> Self {
        Self {
            src: Some(src),
            spare: None,
        }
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
    fn word(&mut self) -> u32 {
        Words::word(self)
    }
    fn index(&mut self) -> usize {
        if self.src.is_none() {
            rand::random()
        } else {
            self.u64() as usize
        }
    }
    fn normal(&mut self, mean: f64, sigma: f64) -> f64 {
        rand_distr::Normal::new(mean, sigma).unwrap().from_zscore(Words::normal(self))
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
    single_token(w, mode, false).tag()
}

/// Draws a complete [`Token`], sampling `N(0, 1) * 10.2` for constants.
pub fn draw_token(next: &mut dyn FnMut() -> u64, mode: VarMode) -> Token {
    draw_token_w(&mut Words::new(next), mode)
}

/// Word-stream variant of [`draw_token`].
pub fn draw_token_w(w: &mut Words<'_>, mode: VarMode) -> Token {
    single_token(w, mode, true)
}

// Force a one-token region without advancing the stream for its length.
// Tag-only experiments also skip the constant payload.
fn single_token(w: &mut Words<'_>, mode: VarMode, with_value: bool) -> Token {
    struct One<'a> {
        source: &'a mut dyn FunctionRng,
        with_value: bool,
    }

    impl FunctionRng for One<'_> {
        fn word(&mut self) -> u32 {
            self.source.word()
        }
        fn index(&mut self) -> usize {
            unreachable!("a region does not draw an index")
        }
        fn normal(&mut self, mean: f64, sigma: f64) -> f64 {
            if (mean, sigma) == (10.0, 5.0) {
                return 1.0;
            }
            assert_eq!((mean, sigma), (0.0, CONST_SCALE));
            if self.with_value { self.source.normal(mean, sigma) } else { 0.0 }
        }
    }

    let mut draw = One { source: w, with_value };
    let tokens = FunctionRandomizer::from(mode).create_random_region(&mut draw);
    assert_eq!(tokens.len(), 1);
    tokens[0]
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
    let any = tokens
        .iter()
        .any(|t| matches!(t, Token::VAR_X | Token::VAR_Y | Token::CONST(_)));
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
            VarMode::DiffEq => Self {
                population: self.population / self.per_slot.max(1),
                ..self
            },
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
    Params {
        generations,
        population,
        per_slot: 5,
        limit,
    }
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
    Params {
        generations: difficulty,
        population: s * 5,
        per_slot: 5,
        limit,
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
    // Inject the replacement selector without consuming a word from the experiment.
    struct Region<'a> {
        source: &'a mut dyn FunctionRng,
        select: bool,
    }

    impl FunctionRng for Region<'_> {
        fn word(&mut self) -> u32 {
            if std::mem::take(&mut self.select) { 0 } else { self.source.word() }
        }
        fn index(&mut self) -> usize {
            self.source.index()
        }
        fn normal(&mut self, mean: f64, sigma: f64) -> f64 {
            self.source.normal(mean, sigma)
        }
    }

    FunctionRandomizer::from(mode).mutate_function(
        parent.to_vec(),
        &mut Region { source: w, select: true },
    )
}

/// Legacy two-parent prefix/suffix splice retained for historical comparison tests.
pub fn crossover(a: &[Token], b: &[Token], mode: VarMode, next: &mut dyn FnMut() -> u64) -> Vec<Token> {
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
        pop,
        p.population / per_slot,
        per_slot,
        p.limit,
        mode,
        w,
        |tokens, phase| (score(tokens, phase), ()),
        record_length,
    )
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

pub(crate) fn evolve_with_clock<'a, F>(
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
    normal_search(pop, p.generations, || search_timer(max_secs, now), |current| {
        next_generation_w(current, p, mode, &mut w, &mut score)
    })
}

/// Generates an explicit initial population of `p.population` repaired random individuals for experiments.
pub fn initial_population(p: &Params, mode: VarMode, next: &mut dyn FnMut() -> u64) -> Vec<FunctionResult> {
    let mut w = Words::new(next);
    (0..p.population)
        .map(|_| FunctionResult::new(random_individual_w(&mut w, mode)))
        .collect()
}

impl Evaluation {
    /// Wraps a scalar fitness value into an [`Evaluation`] with sentinel distance and zero hits.
    pub const fn scalar(score: f64) -> Self {
        Self { score, dist: DIST_SENTINEL, hits: 0, esi: 0 }
    }
}

/// Adapts a phase-independent scalar fitness closure into a two-phase scorer.
pub fn scalar_scorer<F>(mut f: F) -> impl FnMut(&[Token], Phase) -> Evaluation
where
    F: FnMut(&[Token]) -> f64,
{
    move |tokens: &[Token], _phase: Phase| Evaluation::scalar(f(tokens))
}

/// Sorts `scores` in ascending order via [`score_ordering`], panicking on `NaN`.
pub fn sort_scores(scores: &mut [f64]) {
    scores.sort_by(|a, b| score_ordering(*a, *b));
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

impl FunctionResult {
    /// Constructs an unscored individual with `score = 0.0` and `dist = DIST_SENTINEL`.
    pub fn new(tokens: Vec<Token>) -> Self {
        Self { function: MathFunction::from_tokens(tokens), score: 0.0, dist: DIST_SENTINEL, hits: 0, esi: 0 }
    }

    /// Overwrites the stored evaluation components.
    pub fn set_evaluation(&mut self, eval: Evaluation) {
        self.score = eval.score;
        self.dist = eval.dist;
        self.hits = eval.hits;
        self.esi = eval.esi;
    }
}

impl GraphwarFunctionEvolutionator {
    /// Applies shooter-offset preparation to `tokens` (in normal mode) and evaluates it at `phase`.
    pub fn evaluate_candidate(&mut self, tokens: &[Token], owner: u32, phase: Phase) -> Evaluation {
        let pos = self.positions.lock().unwrap().get_position(owner).unwrap_or_default();
        let flip = self.teams.lock().unwrap().get_team(owner)
            == Some(crate::graphwar_team_manager::GraphwarTeam::Team2);
        let origin = (pos.pos_x, pos.pos_y);
        let prepared = prepare_score_function(tokens, self.mode, origin, flip);
        self.score_function(&prepared, owner, phase.step())
    }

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

    /// Runs single-incumbent evolution with an injected scorer and monotonic clock under [`GAME_TIME_BUDGET_SECS`].
    /// The production search controls mutation, ranking and convergence.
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
    single_search(initial, p.generations, mode, next.into(), || search_timer(max_secs, now), |best, raw, simplified, w| {
        select_candidate(best, raw, simplified, p.population, mode, w, |t, phase| (score(t, phase), ()));
    })
}

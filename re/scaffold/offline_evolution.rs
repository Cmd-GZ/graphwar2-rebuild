//! Offline per-soldier evolution harness and standalone single-shooter scoring helpers.
//!
//! Extracted from `src/graphwar_function_evolutionator.rs` so the original module holds
//! only the live `GraphwarFunctionEvolutionator` and its evolution/scoring primitives.

use std::cell::RefCell;
use std::collections::{BTreeMap, HashMap};
use std::rc::{Rc, Weak};
use std::thread::JoinHandle;

use std::sync::{mpsc::Sender, Arc, Mutex};

use crate::graphwar_computer_player_manager::{BotParams, GraphwarComputerPlayerManager, TurnInfo};
use crate::graphwar_function_manager::GraphwarFunctionData;

use crate::graphwar_function_evolutionator::{
    evolve_old_with_clock, evolve_with_budget, initial_population, prepare_score_function,
    Evaluation, GraphwarFunctionEvolutionator, FunctionResult, Params, Phase, VarMode, TEAM_UNKNOWN,
};
use crate::graphwar_life_manager::GraphwarLifeData;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosData;
use crate::graphwar_shot_calculator::settle::Target;
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamData};
use crate::graphwar_turn_manager::{GraphwarTurnData, TurnHolder};
use crate::math_function::MathFunction;
use crate::Token;

/// Offline view of the fields captured by the bot worker.
pub struct ComputerFunctionThread {
    pub sender: Sender<Vec<FunctionResult>>,
    pub mask: Vec<u8>,
    pub(crate) positions: Arc<Mutex<GraphwarPlanePosData>>,
    pub(crate) life: Arc<Mutex<GraphwarLifeData>>,
    pub(crate) turn_data: Arc<Mutex<GraphwarTurnData>>,
    pub(crate) functions: Arc<Mutex<GraphwarFunctionData>>,
    pub(crate) teams: Arc<Mutex<GraphwarTeamData>>,
    pub population: Vec<FunctionResult>,
    pub turn: TurnInfo,
    pub params: BotParams,
    pub mode: VarMode,
    pub through_obstacles: bool,
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    use std::mem::{offset_of, size_of};
    assert!(size_of::<ComputerFunctionThread>() == 136);
    assert!(offset_of!(ComputerFunctionThread, sender) == 0x00);
    assert!(offset_of!(ComputerFunctionThread, mask) == 0x10);
    assert!(offset_of!(ComputerFunctionThread, population) == 0x28);
    assert!(offset_of!(ComputerFunctionThread, positions) == 0x40);
    assert!(offset_of!(ComputerFunctionThread, life) == 0x48);
    assert!(offset_of!(ComputerFunctionThread, turn_data) == 0x50);
    assert!(offset_of!(ComputerFunctionThread, functions) == 0x58);
    assert!(offset_of!(ComputerFunctionThread, teams) == 0x60);
    assert!(offset_of!(ComputerFunctionThread, turn) == 0x68);
    assert!(offset_of!(ComputerFunctionThread, params) == 0x70);
    assert!(offset_of!(ComputerFunctionThread, mode) == 0x80);
    assert!(offset_of!(ComputerFunctionThread, through_obstacles) == 0x81);
};

pub(crate) type SearchInputs<'a, 'b> = Option<(
    crate::graphwar_function_evolutionator::Words<'a>,
    &'b mut dyn FnMut() -> std::time::Duration,
)>;

type Owner = Weak<RefCell<GraphwarComputerPlayerManager>>;
type Launcher = RefCell<dyn FnMut(ComputerFunctionThread) -> Option<JoinHandle<()>>>;

thread_local! {
    static PROBES: RefCell<Vec<(Owner, Rc<Launcher>)>> = const { RefCell::new(Vec::new()) };
}

/// Intercept only the selected manager on the current thread. Ordinary sessions
/// keep their own subscriptions, hash stream and thread launcher.
#[must_use]
pub struct WorkerProbe(Owner);

impl WorkerProbe {
    pub fn attach(
        manager: &Rc<RefCell<GraphwarComputerPlayerManager>>,
        launch: impl FnMut(ComputerFunctionThread) -> Option<JoinHandle<()>> + 'static,
    ) -> Self {
        let owner = Rc::downgrade(manager);
        PROBES.with_borrow_mut(|probes| {
            assert!(!probes.iter().any(|(key, _)| key.ptr_eq(&owner)));
            probes.push((owner.clone(), Rc::new(RefCell::new(launch))));
        });
        Self(owner)
    }
}

impl Drop for WorkerProbe {
    fn drop(&mut self) {
        PROBES.with_borrow_mut(|probes| {
            let i = probes.iter().position(|(key, _)| key.ptr_eq(&self.0)).unwrap();
            probes.swap_remove(i)
        });
    }
}

pub(crate) fn worker_for(owner: &Owner) -> Option<Rc<Launcher>> {
    PROBES.with_borrow(|probes| {
        probes.iter().find(|(key, _)| key.ptr_eq(owner)).map(|(_, launch)| launch.clone())
    })
}

impl BotParams {
    /// Computes evolutionator search parameters for the active function mode.
    /// `Normal` multiplies `elite_count * per_slot_individuals`, while `DiffEq` uses `elite_count` directly.
    pub fn search(&self, mode: VarMode) -> Params {
        let population = match mode {
            VarMode::Normal => self.elite_count.wrapping_mul(self.per_slot_individuals),
            VarMode::DiffEq => self.elite_count,
        };
        Params {
            generations: self.level,
            population,
            per_slot: self.per_slot_individuals,
            limit: self.limit,
        }
    }
}

impl ComputerFunctionThread {
    /// Run the captured worker with a deterministic stream and clock.
    pub fn run_with<'a>(
        self,
        next: impl Into<crate::graphwar_function_evolutionator::Words<'a>>,
        now: &mut dyn FnMut() -> std::time::Duration,
    ) {
        GraphwarComputerPlayerManager::computer_function_thread(
            self.sender,
            self.turn.player_id,
            self.turn.soldier_id,
            self.params.level,
            self.params.elite_count,
            self.params.per_slot_individuals,
            self.params.limit,
            self.mask,
            self.positions,
            self.life,
            self.turn_data,
            self.functions,
            self.teams,
            self.mode,
            self.through_obstacles,
            self.population,
            Some((next.into(), now)),
        );
    }
}

/// Looks up `id`'s team byte in a flat `(entity_id, team_byte)` slice, defaulting to [`TEAM_UNKNOWN`].
pub fn team_of(teams: &[(i64, u8)], id: i64) -> u8 {
    teams
        .iter()
        .find(|(k, _)| *k == id)
        .map(|(_, t)| *t)
        .unwrap_or(TEAM_UNKNOWN)
}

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
    slots: BTreeMap<i64, FunctionSlot>,
}

impl SoldierFunctions {
    pub fn new() -> Self {
        Self { slots: BTreeMap::new() }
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
    pub survivors: Vec<FunctionResult>,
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
    pub targets: &'a [Target],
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

impl GraphwarFunctionEvolutionator {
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
            if id == owner {
                continue;
            }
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
    pub fn seed_population(&self, next: &mut dyn FnMut() -> u64) -> Vec<FunctionResult> {
        initial_population(&self.params, self.mode, next)
    }

    /// Evolves a formula for `soldier_id` and stores the winning tokens into `slots`.
    pub fn evolve_soldier(
        &self,
        slots: &mut SoldierFunctions,
        soldier_id: i64,
        turn: u64,
        pop: Vec<FunctionResult>,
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
            VarMode::Normal => {
                evolve_with_budget(pop, &params, mode, next, score, self.budget_secs)
            }
            VarMode::DiffEq => {
                let initial =
                    slots.tokens(soldier_id).map(|s| MathFunction::from_tokens(s.to_vec()));
                let start = std::time::Instant::now();
                evolve_old_with_clock(
                    initial,
                    &params,
                    mode,
                    next,
                    score,
                    self.budget_secs,
                    || start.elapsed(),
                )
            }
        };
        let tokens = survivors.first().map(|ind| ind.function.tokens.clone()).unwrap_or_default();
        slots.set(soldier_id, tokens.clone(), turn);
        SoldierTurn { soldier_id, turn, tokens, survivors }
    }
}

/// Returns the scalar fitness score of unadjusted `tokens` in [`VarMode::Normal`].
pub fn fitness(tokens: &[Token], ctx: &ScoringContext) -> f64 {
    fitness_eval(tokens, ctx).score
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

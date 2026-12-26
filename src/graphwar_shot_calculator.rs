//! Trajectory offset formatting, arc-length curve sampling, and multi-shot
//! obstacle/target collision resolution.

use crate::graphwar_function_manager::GraphwarFunctionData;
use crate::graphwar_life_manager::GraphwarLifeData;
use crate::graphwar_mode_manager::FunctionMode;
use crate::graphwar_obstacle_manager::GraphwarObstacleData;
use crate::graphwar_plane_pos_manager::{GraphwarPlanePosData, PosDef};
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamData};
use crate::graphwar_turn_manager::GraphwarTurnData;
use crate::math_function::{eval, MathFunction};
#[cfg(all(test, not(feature = "player-build")))]
use crate::Function;
use crate::{
    Token, STEP_DEFAULT, LENGTH_TOL, MAX_ABS_X, MAX_ABS_Y, MAX_BISECT_STEPS, TOTAL_LEN,
};
use std::collections::HashSet;
use std::sync::{Arc, Mutex};

#[cfg(not(feature = "player-build"))] #[doc(hidden)]
pub use crate::_scaffold::shot_settle as settle;

/// Computes the vertical offset `c = y0 - f(+/-x0)` so that `f(x) + c` passes through `(x0, y0)`.
pub fn correction(tokens: &[Token], x0: f64, y0: f64, flip: bool) -> f64 {
    y0 - eval(tokens, if flip { -x0 } else { x0 }, 0.0, 0.0)
}

/// Formats the vertical offset suffix displayed next to the function input (e.g. `" + 0.591"`).
pub fn correction_text(tokens: &[Token], x0: f64, y0: f64, flip: bool) -> String {
    format_offset(correction(tokens, x0, y0, flip))
}

fn format_offset(c: f64) -> String {
    // Non-negative values, -0.0, and NaN all format with the `" + "` prefix.
    let (prefix, value) = if c < 0.0 { (" - ", -c) } else { (" + ", c) };
    let digits = format!("{value:.3}");
    let mut out = prefix.to_owned();
    out.push_str(&digits);
    out
}

/// Appends an additive constant offset `c` to a prefix token list.
pub fn shifted_tokens(tokens: &[Token], c: f64) -> Vec<Token> {
    let mut function = MathFunction::from_tokens(tokens.to_vec());
    function.add_offset(c);
    function.into_tokens()
}

/// Parses `text`, optionally applies vertical offset correction in normal mode, and samples the trajectory.
pub fn shot_points(
    text: &str,
    x0: f64,
    y0: f64,
    step: f64,
    flip: bool,
    mode: FunctionMode,
    apply_correction: bool,
) -> Vec<(f64, f64)> {
    let mut function = MathFunction::new(text.to_owned());
    if apply_correction && mode == FunctionMode::NormalFunction {
        let c = GraphwarShotCalculator::calculate_function_offset(&function, &[x0, y0], flip);
        function.add_offset(c);
    }
    GraphwarShotCalculator::calculate_function(
        &function,
        flip,
        mode,
        x0,
        y0,
        step,
    )
}

/// Samples a normal-mode trajectory using [`STEP_DEFAULT`] and automatic offset correction.
pub fn shot_default(text: &str, x0: f64, y0: f64) -> Vec<(f64, f64)> {
    shot_points(
        text,
        x0,
        y0,
        STEP_DEFAULT,
        false,
        FunctionMode::NormalFunction,
        true,
    )
}

use crate::plane::{empty_mask, is_occupied, rasterize, CANVAS_H, CANVAS_W};

/// Circular obstacle specification for standalone single-shot simulations.
#[derive(Debug, Clone, Copy)]
pub struct Obstacle {
    pub x: f64,
    pub y: f64,
    pub size: f64,
}

/// Single-shot obstacle simulation outcome.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ShotOutcome {
    /// Sampled point index of the first obstacle hit (`0` = start point), or `None`.
    pub hit_index: Option<usize>,
    /// Total number of sampled trajectory points.
    pub point_count: usize,
}

/// Rasterizes `obstacles` onto a fresh mask and checks sampled trajectory points for the first hit.
pub fn simulate(
    text: &str,
    x0: f64,
    y0: f64,
    step: f64,
    flip: bool,
    mode: FunctionMode,
    obstacles: &[Obstacle],
) -> ShotOutcome {
    let mut mask = empty_mask();
    for ob in obstacles {
        rasterize(&mut mask, ob.x, ob.y, ob.size, 0x00);
    }
    let pts = shot_points(text, x0, y0, step, flip, mode, true);
    let hit_index = pts.iter().position(|&(x, y)| is_occupied(&mask, x, y));
    ShotOutcome { hit_index, point_count: pts.len() }
}

/// Total byte count of the obstacle pixel mask buffer.
pub const MASK_BYTES: usize = CANVAS_W as usize * CANVAS_H as usize;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_shot_calculator__tests.rs"]
mod tests;

/// Formats `text` with auto-closed parentheses and a signed 3-decimal offset suffix.
pub fn corrected_text(text: &str, x0: f64, y0: f64, flip: bool) -> String {
    GraphwarShotCalculator::calculate_corrected_function(text, &[x0, y0], flip)
}

/// Computes the maximum number of sampled segments after the initial point for a given chord `step`.
pub fn point_budget(step: f64) -> i32 {
    ((TOTAL_LEN / step) as i32).max(1)
}

/// Shared tables and sampling options for a round or a single AI search.
#[repr(C)]
#[derive(Debug, Clone)]
pub struct GraphwarShotCalculator {
    pub step: f64,
    pub mask: Arc<Mutex<GraphwarObstacleData>>,
    pub positions: Arc<Mutex<GraphwarPlanePosData>>,
    pub life: Arc<Mutex<GraphwarLifeData>>,
    pub turn: Arc<Mutex<GraphwarTurnData>>,
    pub functions: Arc<Mutex<GraphwarFunctionData>>,
    pub teams: Arc<Mutex<GraphwarTeamData>>,
    pub rasterize_obstacles: bool,
    pub function_mode: FunctionMode,
    pub enabled: bool,
    pub count_obstacles: bool,
}

impl GraphwarShotCalculator {
    /// Computes the vertical offset `start[1] - f(+/-start[0], 0, 0)`.
    pub fn calculate_function_offset(function: &MathFunction, start: &[f64; 2], flip: bool) -> f64 {
        let x = if flip { -start[0] } else { start[0] };
        start[1] - function.evaluate(x, 0.0, 0.0)
    }

    /// Samples a trajectory starting at `(x0, y0)` with target chord length `step`.
    ///
    /// Uses bisection (up to [`MAX_BISECT_STEPS`] iterations per point) to advance along the curve,
    /// evaluating either `y = f(x)` in normal mode (with a half-step monotonicity guard) or fourth-order
    /// Runge-Kutta (`y' = f(x, y)`) in differential-equation mode. Stops on NaN, board boundary exit,
    /// bisection non-convergence, or exhaustion of [`point_budget`].
    pub fn calculate_function(
        function: &MathFunction,
        flip: bool,
        mode: FunctionMode,
        x0: f64,
        y0: f64,
        step: f64,
    ) -> Vec<(f64, f64)> {
        use crate::math_function::hypot;
        let evaluate = |x, y| {
            #[cfg(all(test, not(feature = "player-build")))]
            crate::_scaffold::sampler::truth::record(x, y, 0.0);
            function.evaluate(x, y, 0.0)
        };
        let mut points = Vec::new();
        points.push((x0, y0));
        let mut x = if flip { -x0 } else { x0 };
        let mut y = y0;
        'next: for _ in 0..point_budget(step) {
            let k1 = if mode == FunctionMode::DiffEqFunction {
                evaluate(x, y)
            } else {
                0.0
            };
            let mut lo = x;
            let mut hi = x + step;
            for _ in 0..MAX_BISECT_STEPS {
                let mid = (lo + hi) * 0.5;
                let h = mid - x;
                let next_y = match mode {
                    FunctionMode::NormalFunction => evaluate(mid, 0.0),
                    FunctionMode::DiffEqFunction => {
                        let half = x + h * 0.5;
                        let k2 = evaluate(half, y + k1 * h * 0.5);
                        let k3 = evaluate(half, y + k2 * h * 0.5);
                        let k4 = evaluate(x + h, y + k3 * h);
                        y + (h / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4)
                    }
                };
                let chord = hypot(h, next_y - y);
                if !(LENGTH_TOL > (chord - step).abs()) {
                    if chord > step || chord.is_nan() {
                        hi = mid;
                    } else {
                        lo = mid;
                    }
                    continue;
                }

                if mode == FunctionMode::NormalFunction {
                    // Reset both bisection bounds if the half-step chord is not strictly shorter.
                    let half = (x + mid) * 0.5;
                    let half_y = evaluate(half, 0.0);
                    if !(chord > hypot(half - x, half_y - y)) {
                        lo = x;
                        hi = half;
                        continue;
                    }
                }

                if mid.is_nan()
                    || next_y.is_nan()
                    || mid.abs() > MAX_ABS_X
                    || next_y.abs() > MAX_ABS_Y
                {
                    return points;
                }
                points.push((if flip { -mid } else { mid }, next_y));
                x = mid;
                y = next_y;
                continue 'next;
            }
            break;
        }
        points
    }

    /// Parses `text` and formats its signed 3-decimal vertical offset (`" + 0.591"`, `" - 1.000"`, `" + NaN"`).
    pub fn calculate_function_offset_str(text: &str, start: &[f64; 2], flip: bool) -> String {
        let function = MathFunction::new(text.to_owned());
        format_offset(Self::calculate_function_offset(&function, start, flip))
    }

    /// Appends closing `')'` characters for any unmatched `'('` in `text`, followed by the formatted offset suffix.
    pub fn calculate_corrected_function(text: &str, start: &[f64; 2], flip: bool) -> String {
        let mut depth = 0i32;
        for ch in text.chars() {
            match ch {
                '(' => depth = depth.wrapping_add(1),
                ')' if depth > 0 => depth -= 1,
                _ => {}
            }
        }
        let mut out = text.to_owned();
        for _ in 0..depth {
            out.push(')');
        }
        out.push_str(&Self::calculate_function_offset_str(text, start, flip));
        out
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_shot_calculator__correction_tests.rs"]
mod correction_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_shot_calculator__denom_truth_tests.rs"]
mod denom_truth_tests;

/// Sampled trajectory for an active shooter on the current turn.
#[derive(Debug)]
#[repr(C)]
pub(crate) struct FunctionResult {
    points: Vec<(f64, f64)>,
    owner: u32,
    flip: bool,
}

/// Outcome record produced by [`GraphwarShotCalculator::calculate_shot_results`].
#[derive(Debug, Clone, PartialEq)]
pub enum GraphwarShotResult {
    /// Final (possibly obstacle-truncated) trajectory points for `owner`.
    Path { points: Vec<(f64, f64)>, owner: u32, flip: bool },
    /// Point index and coordinates where `owner`'s shot struck the obstacle mask.
    Obstacle { x: f64, y: f64, owner: u32, index: u32 },
    /// Earliest point index along any shot that hit `target`.
    Hit { target: u32, index: u32 },
    /// Closest distance to `target` within its x-span when `owner`'s shot missed it.
    Miss { distance: f64, owner: u32, target: u32 },
    /// Number of obstacle mask points traversed by `owner` prior to the earliest global hit index.
    Count { owner: u32, count: u32 },
}

/// Converts board coordinates `(x, y)` into obstacle mask pixel coordinates `(col, row)`.
///
/// Preserves the exact three-step rounding sequence `1000.0 * coord / 50.0 + offset`
/// and maps `NaN` to `0` while saturating finite out-of-range values to `i32`.
#[must_use]
pub fn mask_pixel(x: f64, y: f64) -> (i32, i32) {
    let cx = 1000.0 * x / 50.0 + 500.0;
    let cy = 1000.0 * y / 50.0 + 300.0;
    let col_i = if cx.is_nan() { 0 } else { cx as i32 };
    let row_i = if cy.is_nan() { 0 } else { cy as i32 };
    (col_i, row_i)
}

/// Returns the linear obstacle mask index for `(x, y)`, or `None` if outside the 1000-by-600 canvas.
#[must_use]
pub fn mask_slot(x: f64, y: f64) -> Option<usize> {
    let (col, row) = mask_pixel(x, y);
    if !crate::plane::in_canvas(col, row) {
        return None;
    }
    Some(row as usize * 1000 + col as usize)
}

/// Returns `true` if `(x, y)` lies inside the canvas and its mask byte is unoccupied.
#[must_use]
pub fn mask_allows(mask: &[u8], x: f64, y: f64) -> bool {
    match mask_slot(x, y) {
        None => false,
        Some(i) => mask[i] == 0xff,
    }
}

impl FunctionResult {
    /// Binary-searches to the target's near horizontal bound and scans through the far bound for a hit.
    fn probe(&self, target: u32, PosDef { pos_x: x, pos_y: y, radius }: PosDef) -> GraphwarShotResult {
        let (near, far) = if self.flip { (x + radius, x - radius) } else { (x - radius, x + radius) };
        let before = |a, b| if self.flip { a > b } else { a < b };
        let mut lo = 0;
        let mut hi = self.points.len().saturating_sub(1);
        while hi > lo + 1 {
            let mid = (lo + hi) >> 1;
            let px = self.points[mid].0;
            if before(px, near) {
                lo = mid;
            } else if px == near {
                lo = mid;
                break;
            } else {
                hi = mid;
            }
        }
        let mut distance = f64::MAX;
        for (i, &(px, py)) in self.points.iter().enumerate().skip(lo) {
            if before(far, px) {
                break;
            }
            let d = sqrt_sumsq(px - x, py - y);
            if radius > d {
                return GraphwarShotResult::Hit { target, index: i as u32 };
            }
            distance = distance.min(d);
        }
        GraphwarShotResult::Miss { distance, owner: self.owner, target }
    }
}

impl GraphwarShotCalculator {
    /// Sorts target contacts so hits precede misses ordered by point index, and retains only the earliest hit per target.
    #[must_use]
    pub fn remove_duplicate_hits(mut contacts: Vec<GraphwarShotResult>) -> Vec<GraphwarShotResult> {
        use std::cmp::Ordering;
        use GraphwarShotResult::Hit;

        contacts.sort_by(|a, b| match (a, b) {
            (Hit { index: i, .. }, Hit { index: j, .. }) => i.cmp(j),
            (Hit { .. }, _) => Ordering::Less,
            (_, Hit { .. }) => Ordering::Greater,
            _ => Ordering::Equal,
        });
        let mut seen = HashSet::new();
        contacts.retain(|event| match event {
            Hit { target, .. } => seen.insert(*target),
            _ => true,
        });
        contacts
    }

    /// Samples all active shooters' curves and resolves interleaved obstacle collisions, target hits, and AI scoring counts.
    pub fn calculate_shot_results(&self) -> Vec<GraphwarShotResult> {
        use GraphwarShotResult::{Count, Hit, Obstacle, Path};

        let active = self.turn.lock().unwrap().get_current_turn_soldiers();
        let mode = self.function_mode;
        let mut paths = Vec::new();
        for owner in active {
            // Keep all three tables locked through sampling, even when checking a missing entry.
            let path = match (
                self.functions.lock().unwrap().get_function(owner),
                self.positions.lock().unwrap().get_position(owner),
                self.teams.lock().unwrap().get_team(owner),
            ) {
                (Some(function), Some(pos), Some(team)) => {
                    let flip = team == GraphwarTeam::Team2;
                    let points = Self::calculate_function(
                        &function, flip, mode, pos.pos_x, pos.pos_y, self.step,
                    );
                    FunctionResult { points, owner, flip }
                }
                _ => continue,
            };
            paths.push(path);
        }

        let mut out = Vec::new();
        // Interleave obstacle checks by point index so craters carved by earlier shooters affect subsequent paths.
        if self.enabled {
            let mut mask = self.mask.lock().unwrap();
            let max_len = paths.iter().map(|p| p.points.len()).max().unwrap_or(0);
            for i in 0..max_len {
                for path in &mut paths {
                    let Some(&(x, y)) = path.points.get(i) else { continue };
                    if !mask_allows(&mask.cells, x, y) {
                        out.push(Obstacle { x, y, owner: path.owner, index: i as u32 });
                        path.points.truncate(i + 1);
                        if self.rasterize_obstacles {
                            crate::plane::rasterize(&mut mask.cells, x, y, 0.5, 0xff);
                        }
                    }
                }
            }
        }

        // Probe every live non-owner entity in hash-table order for each trajectory.
        let mut contacts = Vec::new();
        for path in &paths {
            let mut local = Vec::new();
            {
                let positions = self.positions.lock().unwrap();
                let life = self.life.lock().unwrap();
                for (&target, &pos) in positions.get_all_positions() {
                    if target != path.owner && life.get_alive(target) == Some(true) {
                        local.push(path.probe(target, pos));
                    }
                }
            }
            contacts.append(&mut local);
        }
        out.extend(Self::remove_duplicate_hits(contacts));

        // Count obstacle pixels encountered prior to the earliest global hit index when scoring AI candidates.
        if self.count_obstacles {
            let end = out.iter().filter_map(|event| match event {
                Hit { index, .. } => Some(*index),
                _ => None,
            }).min().unwrap_or(u32::MAX);
            let mask = self.mask.lock().unwrap();
            for path in &paths {
                let count = path.points.iter().take(end as usize)
                    .filter(|&&(x, y)| !mask_allows(&mask.cells, x, y)).count() as u32;
                out.push(Count { owner: path.owner, count });
            }
        }
        out.extend(paths.into_iter().map(|FunctionResult { points, owner, flip }| {
            Path { points, owner, flip }
        }));
        out
    }
}

/// Computes Euclidean distance as direct `sqrt(a * a + b * b)` without `hypot` rescaling.
#[must_use]
pub fn sqrt_sumsq(a: f64, b: f64) -> f64 {
    (a * a + b * b).sqrt()
}

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_shot_calculator::*;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_shot_calculator__heavy2_tests.rs"]
mod heavy2_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_shot_calculator__heavy2_seg_tests.rs"]
mod heavy2_seg_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_shot_calculator__heavy2_rest.rs"]
mod heavy2_rest;

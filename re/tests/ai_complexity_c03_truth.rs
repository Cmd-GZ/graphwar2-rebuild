//! P3 Conflict C-03 truth verification:
//! Normal-mode AI complexity penalty uses `v = source_len + 2` (temporary shifted
//! token vector `[Add, ..source, Const(y0 - eval)]`), while DiffEq mode skips
//! offset insertion and uses `v = source_len`.
//!
//! Raw scoring-core arithmetic (`score_from_terms` and `score_prepared_tokens`)
//! does NOT shift tokens internally and reads `v = input_tokens.len()` directly.
//! All eight direct callers in the original binaries (`calculate_functions` x5
//! and `calculate_functions_old` x3) clone the candidate, insert the Normal-mode
//! offset into the temporary `Vec<Token>`, pass that shifted Vec to the scoring
//! core, and save the uncorrected candidate (`source_len`) to the population.

use gw2_rebuild::_scaffold::ai_explain::{self, Entity, Situation};
use gw2_rebuild::_scaffold::offline_evolution::{
    fitness_eval, fitness_eval_mode, score_prepared_tokens, ScoringContext, SoldierEvolver,
    SoldierFunctions,
};
use gw2_rebuild::_scaffold::evolution_trials::{prepare_score_tokens, Params};
use gw2_rebuild::graphwar_function_evolutionator::{
    score_from_terms, Evaluation, GraphwarFunctionEvolutionator, FunctionResult,
    Phase, VarMode, COARSE_STEP, DIST_SENTINEL, FINE_STEP,
};
use gw2_rebuild::_scaffold::shot_settle::Target;
use gw2_rebuild::_scaffold::token::{eval, parse};
use gw2_rebuild::math_function::MathFunction;
use gw2_rebuild::_scaffold::plane::empty_mask;
use gw2_rebuild::{_scaffold::token::Function, Token};
use std::time::Duration;

fn empty_ctx<'a>(mask: &'a [u8], targets: &'a [Target], limit: u32, teams: &'a [(i64, u8)]) -> ScoringContext<'a> {
    ScoringContext {
        x0: 0.0,
        y0: 0.0,
        flip: false,
        step: COARSE_STEP,
        mask,
        targets,
        limit,
        shooter_id: 101,
        teams,
    }
}

#[test]
fn raw_score_from_terms_keeps_unshifted_v_and_matches_synth_truth() {
    // Direct boundary check: v == limit has no -5e7 penalty; v == limit + 1 triggers -5e7.
    let (at_limit, hits_at) = score_from_terms(5, 0, DIST_SENTINEL, COARSE_STEP, 5, 0);
    let (over_limit, hits_over) = score_from_terms(6, 0, DIST_SENTINEL, COARSE_STEP, 5, 0);
    assert_eq!(hits_at, 0);
    assert_eq!(hits_over, 0);
    assert_eq!(at_limit.to_bits(), (-DIST_SENTINEL - 0.25).to_bits());
    assert_eq!(over_limit.to_bits(), (-DIST_SENTINEL - 0.36 - 50_000_000.0).to_bits());

    // All 22 synthetic unicorn truth rows match bit-for-bit on raw v.
    let mut rows = 0usize;
    for line in include_str!("../fixtures/score_truth_synth.tsv").lines() {
        if line.starts_with('#') || line.trim().is_empty() || line.starts_with("case\t") {
            continue;
        }
        let f: Vec<&str> = line.split('\t').collect();
        let v: usize = f[1].parse().unwrap();
        let step: f64 = f[2].parse().unwrap();
        let limit: u32 = f[3].parse().unwrap();
        let net: i64 = f[7].parse().unwrap();
        let t_score = u64::from_str_radix(f[8], 16).unwrap();
        let t_dist = f64::from_bits(u64::from_str_radix(f[9], 16).unwrap());
        let t_hits: u32 = f[10].parse().unwrap();
        let t_esi: u32 = f[11].parse().unwrap();
        let (score, hits) = score_from_terms(v, net, t_dist, step, limit, t_esi);
        assert_eq!(score.to_bits(), t_score, "{}: raw score_from_terms mismatch", f[0]);
        assert_eq!(hits, t_hits, "{}: raw hits mismatch", f[0]);
        rows += 1;
    }
    assert_eq!(rows, 22);
}

#[test]
fn prepare_score_tokens_matches_normal_and_diffeq_caller_layout() {
    let source = parse("sin(x)");
    assert_eq!(source.len(), 2);

    // Normal, unflipped: [Add, ..source, Const(y0 - f(x0))]
    let normal = prepare_score_tokens(&source, VarMode::Normal, (2.0, 3.5), false);
    assert_eq!(normal.len(), source.len() + 2);
    assert_eq!(normal[0].tag(), Function::Add);
    assert_eq!(&normal[1..=source.len()], source.as_slice());
    assert_eq!(normal[source.len() + 1].tag(), Function::Const);
    let expected_offset = 3.5 - eval(&source, 2.0, 0.0, 0.0);
    assert_eq!(normal[source.len() + 1].value().to_bits(), expected_offset.to_bits());

    // Normal, flipped: evaluates at -x0
    let flipped = prepare_score_tokens(&source, VarMode::Normal, (2.0, 3.5), true);
    assert_eq!(flipped.len(), source.len() + 2);
    let expected_flipped_offset = 3.5 - eval(&source, -2.0, 0.0, 0.0);
    assert_eq!(flipped[source.len() + 1].value().to_bits(), expected_flipped_offset.to_bits());

    // Normal with empty source still inserts Add + Const(y0) (len = 0 + 2 = 2)
    let empty_normal = prepare_score_tokens(&[], VarMode::Normal, (1.5, -4.0), false);
    assert_eq!(empty_normal.len(), 2);
    assert_eq!(empty_normal[0].tag(), Function::Add);
    assert_eq!(empty_normal[1].tag(), Function::Const);
    assert_eq!(empty_normal[1].value().to_bits(), (-4.0f64).to_bits());

    // DiffEq: unchanged, len == source_len
    let diffeq = prepare_score_tokens(&source, VarMode::DiffEq, (2.0, 3.5), false);
    assert_eq!(diffeq, source);
    assert_eq!(diffeq.len(), source.len());
}

#[test]
fn score_truth_fixture_matches_raw_core_and_normal_shifted_v_plus_two() {
    let mask = empty_mask();
    let mut rows = 0usize;
    for line in include_str!("../fixtures/score_scenarios.tsv").lines() {
        if line.starts_with('#') || line.trim().is_empty() || line.starts_with("case\t") {
            continue;
        }
        let f: Vec<&str> = line.split('\t').collect();
        let case = f[0];
        let v: usize = f[1].parse().unwrap();
        let tokens = parse(f[2]);
        assert_eq!(tokens.len(), v, "{case}: source token count mismatch");
        let x0: f64 = f[3].parse().unwrap();
        let y0: f64 = f[4].parse().unwrap();
        let flip = f[5] == "1";
        let step: f64 = f[6].parse().unwrap();
        let limit: u32 = f[7].parse().unwrap();
        let shooter_id: i64 = f[8].parse().unwrap();
        let shooter_team: u8 = f[9].parse().unwrap();
        let mut teams = vec![(shooter_id, shooter_team)];
        let mut sit = Situation::empty(x0, y0, flip, shooter_team, limit);
        let mut targets = Vec::new();
        for one in f[10].split(';').filter(|s| !s.is_empty()) {
            let g: Vec<&str> = one.split(',').collect();
            let id: i64 = g[0].parse().unwrap();
            targets.push(Target {
                id,
                x: g[1].parse().unwrap(),
                y: g[2].parse().unwrap(),
                radius: g[3].parse().unwrap(),
            });
            let team = g[4].parse().unwrap();
            teams.push((id, team));
            let t = targets.last().unwrap();
            let entity = if g[5] == "t" { Entity::target } else { Entity::soldier };
            sit.entities.push(entity(id, t.x, t.y, t.radius, team));
        }
        let t_score = u64::from_str_radix(f[12], 16).unwrap();
        let t_dist = f64::from_bits(u64::from_str_radix(f[13], 16).unwrap());
        let t_hits: u32 = f[14].parse().unwrap();
        let t_esi: u32 = f[15].parse().unwrap();

        let ctx = ScoringContext {
            x0,
            y0,
            flip,
            step,
            mask: &mask,
            targets: &targets,
            limit,
            shooter_id,
            teams: &teams,
        };

        // 1) Raw scoring core keeps v = input_tokens.len() (17/17 bit-for-bit match).
        let raw = score_prepared_tokens(&tokens, VarMode::Normal, &ctx);
        assert_eq!(raw.score.to_bits(), t_score, "{case}: raw score mismatch");
        assert_eq!(raw.dist.to_bits(), t_dist.to_bits(), "{case}: raw dist mismatch");
        assert_eq!(raw.hits, t_hits, "{case}: raw hits mismatch");
        assert_eq!(raw.esi, t_esi, "{case}: raw esi mismatch");

        // 2) Normal-mode caller shifts before scoring -> v = source_len + 2.
        let normal = fitness_eval(&tokens, &ctx);
        let want_score = u64::from_str_radix(f[16], 16).unwrap();
        let want_dist = u64::from_str_radix(f[17], 16).unwrap();
        let want_hits: u32 = f[18].parse().unwrap();
        let want_esi: u32 = f[19].parse().unwrap();
        assert_eq!(normal.score.to_bits(), want_score, "{case}: Normal shifted score mismatch");
        assert_eq!(normal.dist.to_bits(), want_dist, "{case}: Normal shifted dist mismatch");
        assert_eq!(normal.hits, want_hits, "{case}: Normal shifted hits mismatch");
        assert_eq!(normal.esi, want_esi, "{case}: Normal shifted esi mismatch");
        let report = ai_explain::evaluate(&tokens, &sit, step);
        assert_eq!(report.score.to_bits(), want_score, "{case}: explanation score");
        assert_eq!(report.dist.to_bits(), want_dist, "{case}: explanation distance");
        assert_eq!(report.net_hits() as u32, want_hits, "{case}: explanation hits");

        // S14_hit_over_limit has source_len = 1, limit = 1:
        // raw core (v = 1 <= 1) has NO -5e7 penalty, while Normal caller (v = 3 > 1) DOES!
        if case == "S14_hit_over_limit" {
            assert_eq!(raw.score, 1_000_000.0 - 0.01);
            assert!(normal.score < -40_000_000.0, "Normal v=1+2=3 > limit=1 must incur -5e7");
        }
        rows += 1;
    }
    assert_eq!(rows, 17);
}

#[test]
fn normal_vs_diffeq_limit_boundary_across_all_evaluators() {
    // Difficulty tiers 1 & 2 use limit = 5.
    // Under the true C-03 rule:
    // - Normal mode: source_len = 3 -> v = 5 <= 5 (no penalty), source_len = 4 -> v = 6 > 5 (-5e7).
    // - DiffEq mode: source_len = 5 -> v = 5 <= 5 (no penalty), source_len = 6 -> v = 6 > 5 (-5e7).
    let mask = empty_mask();
    let teams = [(101, 0u8)];
    let ctx = empty_ctx(&mask, &[], 5, &teams);
    let sit = Situation::empty(0.0, 0.0, false, 0, 5);

    let len3 = parse("abs(sin(x))");
    let len4 = parse("abs(sin(cos(x)))");
    let len5 = parse("1+2+x");
    let len6 = parse("sin(1+2+x)");
    assert_eq!(len3.len(), 3);
    assert_eq!(len4.len(), 4);
    assert_eq!(len5.len(), 5);
    assert_eq!(len6.len(), 6);

    // Normal mode: len3 (v=5) OK, len4 (v=6) penalized by -5e7.
    let n3_fit = fitness_eval(&len3, &ctx);
    let n4_fit = fitness_eval(&len4, &ctx);
    assert_eq!(n3_fit.score.to_bits(), (-DIST_SENTINEL - 0.25).to_bits());
    assert_eq!(n4_fit.score.to_bits(), (-DIST_SENTINEL - 0.36 - 50_000_000.0).to_bits());

    for phase in [Phase::Coarse, Phase::Fine] {
        let n3_ctx = ctx.evaluate(&len3, phase);
        let n4_ctx = ctx.evaluate(&len4, phase);
        assert_eq!(n3_ctx.score.to_bits(), n3_fit.score.to_bits());
        assert_eq!(n4_ctx.score.to_bits(), n4_fit.score.to_bits());
    }

    for step in [COARSE_STEP, FINE_STEP] {
        let n3_ai = ai_explain::evaluate(&len3, &sit, step);
        let n4_ai = ai_explain::evaluate(&len4, &sit, step);
        assert_eq!(n3_ai.score.to_bits(), n3_fit.score.to_bits());
        assert_eq!(n4_ai.score.to_bits(), n4_fit.score.to_bits());
    }

    // DiffEq mode: len5 (v=5) OK, len6 (v=6) penalized by -5e7.
    let d5_fit = fitness_eval_mode(&len5, VarMode::DiffEq, &ctx);
    let d6_fit = fitness_eval_mode(&len6, VarMode::DiffEq, &ctx);
    assert_eq!(d5_fit.score.to_bits(), (-DIST_SENTINEL - 0.25).to_bits());
    assert_eq!(d6_fit.score.to_bits(), (-DIST_SENTINEL - 0.36 - 50_000_000.0).to_bits());

    for phase in [Phase::Coarse, Phase::Fine] {
        let d5_ctx = ctx.evaluate_mode(&len5, VarMode::DiffEq, phase);
        let d6_ctx = ctx.evaluate_mode(&len6, VarMode::DiffEq, phase);
        assert_eq!(d5_ctx.score.to_bits(), d5_fit.score.to_bits());
        assert_eq!(d6_ctx.score.to_bits(), d6_fit.score.to_bits());
    }

    for step in [COARSE_STEP, FINE_STEP] {
        let d5_ai = ai_explain::evaluate_in_mode(&len5, &sit, step, VarMode::DiffEq);
        let d6_ai = ai_explain::evaluate_in_mode(&len6, &sit, step, VarMode::DiffEq);
        assert_eq!(d5_ai.score.to_bits(), d5_fit.score.to_bits());
        assert_eq!(d6_ai.score.to_bits(), d6_fit.score.to_bits());
    }
}

#[test]
fn diffeq_mode_samples_ode_with_unshifted_complexity() {
    // dy/dx = 0.2 starting at (0, 0) => y(x) = 0.2 * x, hitting enemy at (10, 2.0).
    // Source token count is 1 ([Const(0.2)]):
    // - DiffEq keeps v = 1 (-0.01) and hits (10, 2.0).
    // - Normal shifts y = 0.2 + (-0.2) = 0 (horizontal line y = 0), misses (10, 2.0), and uses v = 3 (-0.09).
    let mask = empty_mask();
    let targets = [Target { id: 201, x: 10.0, y: 2.0, radius: 0.5 }];
    let teams = [(101, 0u8), (201, 1u8)];
    let ctx = empty_ctx(&mask, &targets, 2, &teams);
    let mut sit = Situation::empty(0.0, 0.0, false, 0, 2);
    sit.entities.push(Entity::soldier(201, 10.0, 2.0, 0.5, 1));

    let slope = vec![Token::constant(0.2)];
    let d_fit = fitness_eval_mode(&slope, VarMode::DiffEq, &ctx);
    assert_eq!(d_fit.hits, 1, "DiffEq dy/dx = 0.2 must hit (10, 2.0)");
    assert_eq!(d_fit.dist, DIST_SENTINEL);
    assert_eq!(
        d_fit.score.to_bits(),
        (2_000_000.0 - d_fit.dist - 0.01).to_bits(),
        "DiffEq v=1 <= limit=2 must incur -0.01 and no -5e7 penalty"
    );

    let d_ai = ai_explain::evaluate_in_mode(&slope, &sit, COARSE_STEP, VarMode::DiffEq);
    assert_eq!((d_ai.kills, d_ai.friendly), (1, 0));
    assert_eq!(
        d_ai.score.to_bits(),
        (2_000_000.0 - DIST_SENTINEL - 0.01).to_bits(),
        "ai_explain DiffEq v=1 <= limit=2 must incur -0.01 and no -5e7 penalty"
    );

    // Same token under Normal mode with limit = 2:
    // shifted len = 3 > 2 => triggers -5e7 AND misses (10, 2.0).
    let n_fit = fitness_eval(&slope, &ctx);
    assert_eq!(n_fit.hits, 0);
    assert_eq!(n_fit.dist.to_bits(), 0x40000031ffb1e0f4); // S16, same horizontal path
    assert_eq!(n_fit.score.to_bits(), (-n_fit.dist - 0.09 - 50_000_000.0).to_bits());
}

#[test]
fn ga_callers_score_shifted_tokens_but_store_uncorrected_source_tokens() {
    let mask = empty_mask();
    let targets = [Target { id: 201, x: 10.0, y: 0.0, radius: 0.5 }];
    let teams = [(101, 0u8), (201, 1u8)];
    let ctx = empty_ctx(&mask, &targets, 5, &teams);

    // Candidate of length 4: Normal shifted length is 6 > limit(5) (-5e7),
    // whereas candidate of length 3 has shifted length 5 <= limit(5) (no -5e7).
    // Both trace y = 0 from (0, 0) and hit enemy 201 at (10, 0).
    // 0x51b993 folds all-constant subtrees before scoring. Keep x to preserve both lengths.
    let short_hit = parse("0*x");
    let long_hit = parse("sin(0*x)");
    assert_eq!(short_hit.len(), 3);
    assert_eq!(long_hit.len(), 4);

    // 1) SoldierEvolver (Normal mode, per_slot=1 so no random children interfere)
    //    picks len-3 (v=5 <= limit=5) over len-4 (v=6 > limit=5, penalized -5e7)
    //    and stores uncorrected source_len=3 tokens.
    let p = Params { generations: 1, population: 2, per_slot: 1, limit: 5 };
    let evolver = SoldierEvolver::new(p, VarMode::Normal, ctx);
    let mut slots = SoldierFunctions::new();
    let mut seed_counter = 1u64;
    let mut next = || {
        seed_counter = seed_counter.wrapping_mul(6364136223846793005).wrapping_add(1);
        seed_counter
    };
    let pop = vec![FunctionResult::new(long_hit.clone()), FunctionResult::new(short_hit.clone())];
    let out = evolver.evolve_soldier(&mut slots, 101, 1, pop, &mut next);
    assert_eq!(out.tokens, short_hit, "stored Normal winner must be uncorrected source_len=3");
    assert_eq!(out.survivors.len(), 2);
    assert_eq!(out.survivors[0].score, 1_000_000.0 - 0.25);
    assert_eq!(
        out.survivors[0].score.to_bits(),
        (2_000_000.0 - out.survivors[0].dist - 0.25).to_bits(),
        "Normal len=3 candidate must be scored with v=3+2=5 (-0.25)"
    );
    assert!(
        out.survivors[1].score < -40_000_000.0,
        "Normal len=4 candidate (v=4+2=6 > limit=5) must take -5e7 penalty, got {}",
        out.survivors[1].score
    );
    assert_eq!(out.survivors[1].function.tokens(), long_hit, "stored Normal runner-up must stay uncorrected");

    // 1b) DiffEq uses the old loop. One slot scores its current function without a
    // length reset or offset. Only the returned tokens are folded, keeping the coarse score.
    let d_ctx = empty_ctx(&mask, &targets, 5, &teams);
    let d_evolver = SoldierEvolver::new(Params { population: 1, ..p }, VarMode::DiffEq, d_ctx);
    for (expr, length, penalty) in [("0+0+0", 5, 0.), ("sin(0+0+0)", 6, 50_000_000.)] {
        let source = parse(expr);
        assert_eq!(source.len(), length);
        slots.set(101, source, 0);
        let turn = d_evolver.evolve_soldier(
            &mut slots, 101, 1, Vec::new(), &mut || panic!("one old slot consumes no RNG"),
        );
        assert_eq!(turn.survivors.len(), 1);
        assert_eq!(turn.tokens, vec![Token::constant(0.)]);
        let best = &turn.survivors[0];
        assert_eq!(best.hits, 1);
        assert_eq!(
            best.score.to_bits(),
            (2_000_000.0 - best.dist - (length * length) as f64 / 100. - penalty).to_bits(),
            "DiffEq must score {length} unshifted tokens before final folding",
        );
    }

    // 2) calculate_functions_old (Normal mode) passes source_len + 2 to raw scorer
    //    and stores uncorrected source tokens.
    let mut seen_lens = Vec::new();
    let old_ctx = empty_ctx(&mask, &targets, 5, &teams);
    let old_out = GraphwarFunctionEvolutionator::calculate_functions_old_with_score(
        Some(MathFunction::from_text("0*0")),
        &Params { generations: 1, population: 1, per_slot: 5, limit: 5 },
        VarMode::Normal,
        (0.0, 0.0),
        false,
        &mut || panic!("population=1 consumes no RNG"),
        &mut || Duration::ZERO,
        |prepared, phase| {
            seen_lens.push(prepared.tokens().len());
            score_prepared_tokens(prepared.tokens(), VarMode::Normal, &old_ctx.with_step(phase.step()))
        },
    );
    assert_eq!(seen_lens, [5, 5], "calculate_functions_old must pass len = source_len + 2 to coarse & fine scorer");
    assert_eq!(old_out[0].score, 1_000_000.0 - 0.25);
    // Final return simplifies 0*0 -> Const(0.0) (uncorrected, NOT wrapped in +offset).
    assert_eq!(old_out[0].function.tokens(), vec![Token::constant(0.0)]);

    // 3) calculate_functions_old (DiffEq mode) passes source_len unchanged.
    let mut seen_diffeq_lens = Vec::new();
    let old_diffeq = GraphwarFunctionEvolutionator::calculate_functions_old_with_score(
        Some(MathFunction::from_text("sin(x)")),
        &Params { generations: 1, population: 1, per_slot: 5, limit: 5 },
        VarMode::DiffEq,
        (0.0, 0.0),
        false,
        &mut || panic!("population=1 consumes no RNG"),
        &mut || Duration::ZERO,
        |prepared, phase| {
            seen_diffeq_lens.push(prepared.tokens().len());
            Evaluation::scalar(-(prepared.tokens().len() as f64) + phase.step() * 0.0)
        },
    );
    assert_eq!(seen_diffeq_lens, [2, 2], "DiffEq calculate_functions_old must pass unshifted source_len");
    assert_eq!(old_diffeq[0].function.tokens(), parse("sin(x)"));
}

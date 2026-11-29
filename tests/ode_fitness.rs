//! ODE fitness regressions based on the Windows call chain recorded in
//! fixtures/windows_ode_fitness_evidence.json. Target coordinates come from
//! analytic solutions, independently of the path sampler implementation.
//! These tests protect mode plumbing; they are not a native score bitwise oracle.

use gw2_rebuild::graphwar_function_evolutionator::{fitness_eval, Phase, ScoringContext};
use gw2_rebuild::graphwar_path_calculator::Mode;
use gw2_rebuild::graphwar_shot_calculator::settle::Target;
use gw2_rebuild::plane::{empty_mask, rasterize};
use gw2_rebuild::{Function, Token};

fn context<'a>(mask: &'a [u8], targets: &'a [Target]) -> ScoringContext<'a> {
    ScoringContext {
        x0: -4.0,
        y0: 3.0,
        flip: false,
        sampling_mode: Mode::Ode,
        step: 0.01,
        mask,
        targets,
        limit: 200,
        shooter_id: 1,
        teams: &[(1, 0), (2, 1)],
    }
}

#[test]
fn ode_constant_slope_reaches_analytic_target_in_both_scoring_phases_and_directions() {
    // y'=1, y(-4)=3 => y(0)=7. A vertical correction would instead produce
    // y'=3; Normal evaluation would remain at y=3. Both must miss this target.
    let mask = empty_mask();
    let targets = [Target { id: 2, x: 0.0, y: 7.0, radius: 0.4 }];
    let tokens = [Token::constant(1.0)];
    for flip in [false, true] {
        let mut ctx = context(&mask, &targets);
        ctx.x0 = if flip { 4.0 } else { -4.0 };
        ctx.flip = flip;
        for phase in [Phase::Coarse, Phase::Fine] {
            let evaluation = ctx.evaluate(&tokens, phase);
            assert_eq!(evaluation.hits, 1, "{phase:?}, flip={flip}: slope must be integrated without offset");
            assert!(evaluation.score > 0.0);
        }
    }
}

#[test]
fn ode_y_leaf_receives_the_integrated_state() {
    // y'=y, y(0)=2 => y(ln(2))=4. Passing y=0 gives a horizontal path;
    // applying the Normal offset yields y'=y+2, whose value there is 6.
    let mask = empty_mask();
    let targets = [Target { id: 2, x: std::f64::consts::LN_2, y: 4.0, radius: 0.1 }];
    let mut ctx = context(&mask, &targets);
    ctx.x0 = 0.0;
    ctx.y0 = 2.0;
    let evaluation = fitness_eval(&[Token::op(Function::VarY)], &ctx);
    assert_eq!(evaluation.hits, 1, "the y leaf must use the evolving RK4 state");
    assert!(evaluation.score > 0.0);
}

#[test]
fn ode_y_prime_leaf_is_zero_and_empty_function_is_also_zero_derivative() {
    let mask = empty_mask();
    let targets = [Target { id: 2, x: 0.0, y: 3.0, radius: 0.4 }];
    let ctx = context(&mask, &targets);
    for tokens in [&[Token::op(Function::VarDy)][..], &[][..]] {
        let evaluation = ctx.evaluate(tokens, Phase::Fine);
        assert_eq!(evaluation.hits, 1, "zero derivative must travel horizontally from y0, even with no tokens");
        assert!(evaluation.score > 0.0);
    }
}

#[test]
fn ode_fitness_respects_obstacle_stopping_and_friendly_fire() {
    let mut mask = empty_mask();
    let targets = [Target { id: 2, x: 0.0, y: 7.0, radius: 0.4 }];
    let tokens = [Token::constant(1.0)];
    let ctx = context(&mask, &targets);
    let friendly = ScoringContext { teams: &[(1, 0), (2, 0)], ..ctx };
    let evaluation = fitness_eval(&tokens, &friendly);
    assert_eq!(evaluation.hits, u32::MAX, "ODE uses the same signed friendly-hit accumulator");
    assert!(evaluation.score < -2_000_000.0);

    // This circle lies on y=x+7 and blocks the analytic trajectory before x=0.
    rasterize(&mut mask, -2.0, 5.0, 0.7, 0x00);
    let blocked = fitness_eval(&tokens, &context(&mask, &targets));
    assert_eq!(blocked.hits, 0);
    assert!(blocked.score < 0.0);
}

#[test]
fn normal_scoring_still_corrects_the_function_through_the_shooter() {
    let mask = empty_mask();
    let targets = [Target { id: 2, x: 0.0, y: 3.0, radius: 0.4 }];
    let ctx = context(&mask, &targets);
    let normal = ScoringContext { sampling_mode: Mode::Normal, ..ctx };
    let tokens = [Token::constant(1.0)];
    assert_eq!(fitness_eval(&tokens, &normal).hits, 1);
    assert_eq!(fitness_eval(&tokens, &context(&mask, &targets)).hits, 0);
}

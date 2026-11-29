//! Separate already-prepared direct-core arithmetic from automatically corrected
//! Normal fitness. Expected bits and full empty-path hashes came from the original
//! Windows DLL, with probe boundaries documented in the fixture.

use gw2_rebuild::_scaffold::ai_explain::{self, Entity, Situation};
use gw2_rebuild::graphwar_function_evolutionator::{fitness_eval, score_from_terms, ScoringContext};
use gw2_rebuild::graphwar_path_calculator::{calculate, Mode};
use gw2_rebuild::graphwar_shot_calculator::{correction, shifted_tokens};
use gw2_rebuild::graphwar_shot_calculator::settle::Target;
use gw2_rebuild::math_function::eval;
use gw2_rebuild::plane::empty_mask;
use gw2_rebuild::{Function, Token};
use serde_json::Value;

fn truth() -> Value {
    serde_json::from_str(include_str!("../fixtures/windows_normal_fitness_truth.json")).unwrap()
}

fn hex(value: &Value) -> u64 {
    u64::from_str_radix(value.as_str().unwrap(), 16).unwrap()
}

fn context<'a>(mask: &'a [u8], targets: &'a [Target], mode: Mode, limit: u32) -> ScoringContext<'a> {
    ScoringContext {
        x0: -4.0,
        y0: 3.0,
        flip: false,
        sampling_mode: mode,
        step: 0.5,
        mask,
        targets,
        limit,
        shooter_id: 1,
        teams: &[(1, 0), (2, 1)],
    }
}

#[test]
fn direct_core_arithmetic_matches_original_windows_tail_outputs() {
    let data = truth();
    let input = &data["native_tail_probe"]["inputs"];
    let cases = data["native_tail_probe"]["cases"].as_array().unwrap();
    assert_eq!(cases.len(), 8);
    for case in cases {
        let (score, hits) = score_from_terms(
            case["v"].as_u64().unwrap() as usize,
            input["net"].as_i64().unwrap(),
            input["dist"].as_f64().unwrap(),
            input["step"].as_f64().unwrap(),
            case["limit"].as_u64().unwrap() as u32,
            input["esi"].as_u64().unwrap() as u32,
        );
        assert_eq!(score.to_bits(), hex(&case["score_bits"]), "{}", case["id"]);
        assert_eq!(hits, case["hits"].as_u64().unwrap() as u32);
    }
}

#[test]
fn automatic_fitness_charges_prepared_normal_length_and_original_ode_length() {
    let data = truth();
    let cases = data["native_tail_probe"]["cases"].as_array().unwrap();
    let mask = empty_mask();
    // Offset is exactly zero: even an unchanged constant function still acquires
    // Add/Const and must be charged as V3, rather than being optimized back to V1.
    let constant = [Token::constant(3.0)];
    for (tokens, mode, limit, id) in [
        (&constant[..], Mode::Normal, 25, "v3_limit25"),
        (&constant[..], Mode::Normal, 1, "v3_limit1"),
        (&[][..], Mode::Normal, 25, "v2_limit25"),
        (&[][..], Mode::Normal, 0, "v2_limit0"),
        (&constant[..], Mode::Ode, 25, "v1_limit25"),
        (&[][..], Mode::Ode, 25, "v0_limit25"),
    ] {
        let expected = cases.iter().find(|row| row["id"].as_str() == Some(id)).unwrap();
        let evaluation = fitness_eval(tokens, &context(&mask, &[], mode, limit));
        assert_eq!(evaluation.score.to_bits(), hex(&expected["score_bits"]), "{id}");
        assert_eq!(evaluation.dist.to_bits(), hex(&expected["dist_bits"]), "{id}");
        assert_eq!(evaluation.hits, 0, "{id}");
        assert_eq!(evaluation.esi, 0, "{id}");
        if mode == Mode::Normal {
            let explain = ai_explain::evaluate(tokens, &Situation::empty(-4.0, 3.0, false, 0, limit), 0.5);
            assert_eq!(explain.score.to_bits(), hex(&expected["score_bits"]), "explain {id}");
        }
    }
}

#[test]
fn empty_normal_preparation_reproduces_original_evaluation_and_entire_path() {
    let data = truth();
    for case in data["native_empty_normal_paths"]["cases"].as_array().unwrap() {
        let y0 = case["y0"].as_f64().unwrap();
        let prepared = shifted_tokens(&[], correction(&[], -4.0, y0, false));
        assert_eq!(prepared, [Token::op(Function::Add), Token::constant(y0)]);
        assert_eq!(eval(&prepared, -4.0, 0.0, 0.0).to_bits(), hex(&case["eval_bits"]));
        let points = calculate(&prepared, -4.0, y0, 0.5, false, Mode::Normal);
        assert_eq!(points.len(), case["point_count"].as_u64().unwrap() as usize);
        let mut hash = 14_695_981_039_346_656_037u64;
        for &(x, y) in &points {
            for byte in x.to_bits().to_le_bytes().into_iter().chain(y.to_bits().to_le_bytes()) {
                hash = (hash ^ u64::from(byte)).wrapping_mul(1_099_511_628_211);
            }
        }
        assert_eq!(hash, hex(&case["fnv1a64_le_points"]));
        for point in case["points"].as_array().unwrap() {
            let index = point["index"].as_u64().unwrap() as usize;
            assert_eq!(points[index].0.to_bits(), hex(&point["x_bits"]));
            assert_eq!(points[index].1.to_bits(), hex(&point["y_bits"]));
        }
    }
}

#[test]
fn empty_normal_full_fitness_can_reach_the_external_native_path_point() {
    let data = truth();
    let native_case = &data["native_empty_normal_paths"]["cases"][1];
    let native_point = &native_case["points"][2]; // index8, four units away from the shooter.
    let targets = [Target {
        id: 2,
        x: f64::from_bits(hex(&native_point["x_bits"])),
        y: f64::from_bits(hex(&native_point["y_bits"])),
        radius: 0.001,
    }];
    let mask = empty_mask();
    let evaluation = fitness_eval(&[], &context(&mask, &targets, Mode::Normal, 25));
    assert_eq!(evaluation.hits, 1, "an empty candidate must not return before tracing its corrected path");
    assert_eq!(evaluation.dist.to_bits(), 0.0f64.to_bits());
    assert!(evaluation.score > 0.0);

    let mut situation = Situation::empty(-4.0, 3.0, false, 0, 25);
    situation.entities.push(Entity::soldier(2, targets[0].x, targets[0].y, targets[0].radius, 1));
    let explain = ai_explain::evaluate(&[], &situation, 0.5);
    assert_eq!(explain.kills, 1);
    assert!(explain.score > 0.0);
}

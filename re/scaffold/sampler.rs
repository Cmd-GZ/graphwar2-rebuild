//! Compatibility for offline callers of graphwar_path_calculator::calculate.
//! The game calls GraphwarShotCalculator directly with its FunctionMode.

use crate::graphwar_mode_manager::FunctionMode;
use crate::graphwar_plane_pos_manager::PosDef;
use crate::graphwar_shot_calculator::{format_offset, GraphwarShotCalculator};
use crate::{Token, STEP_DEFAULT};
use crate::math_function::MathFunction;

/// Computes the vertical offset `c = y0 - f(+/-x0)` so that `f(x) + c` passes through `(x0, y0)`.
pub fn correction(tokens: &[Token], x0: f64, y0: f64, flip: bool) -> f64 {
    let function = MathFunction::from_tokens(tokens.to_vec());
    GraphwarShotCalculator::calculate_function_offset(&function, &[x0, y0], flip)
}

/// Formats the vertical offset suffix displayed next to the function input (e.g. `" + 0.591"`).
pub fn correction_text(tokens: &[Token], x0: f64, y0: f64, flip: bool) -> String {
    format_offset(correction(tokens, x0, y0, flip))
}

/// Appends an additive constant offset `c` to a prefix token list.
pub fn shifted_tokens(tokens: &[Token], c: f64) -> Vec<Token> {
    let mut function = MathFunction::from_tokens(tokens.to_vec());
    function.add_offset(c);
    function.into_tokens()
}

/// Formats `text` with auto-closed parentheses and a signed 3-decimal offset suffix.
pub fn corrected_text(text: &str, x0: f64, y0: f64, flip: bool) -> String {
    GraphwarShotCalculator::calculate_corrected_function(text, &PosDef::from([x0, y0, 0.0]), flip)
}

#[allow(non_upper_case_globals)]
impl FunctionMode {
    pub const Normal: Self = Self::NormalFunction;
    pub const Ode: Self = Self::DiffEqFunction;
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
    GraphwarShotCalculator::calculate_function(&function, flip, mode, x0, y0, step)
        .into_iter()
        .map(Into::into)
        .collect()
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

pub fn calculate(
    tokens: &[Token],
    x0: f64,
    y0: f64,
    step: f64,
    flip: bool,
    mode: FunctionMode,
) -> Vec<(f64, f64)> {
    let function = MathFunction::from_tokens(tokens.to_vec());
    GraphwarShotCalculator::calculate_function(&function, flip, mode, x0, y0, step)
        .into_iter()
        .map(Into::into)
        .collect()
}

#[cfg(test)]
pub(crate) mod truth {
    use super::*;
    use serde_json::Value;
    use std::cell::RefCell;

    type Site = &'static std::panic::Location<'static>;

    #[derive(Default)]
    struct Trace {
        bytes: Vec<u8>,
        sites: Vec<Site>,
    }

    thread_local! {
        static INPUTS: RefCell<Option<Trace>> = const { RefCell::new(None) };
    }

    pub(crate) struct Traced<'a>(pub(crate) &'a MathFunction);

    impl Traced<'_> {
        #[track_caller]
        pub(crate) fn evaluate(&self, x: f64, y: f64, dy: f64) -> f64 {
            let site = std::panic::Location::caller();
            INPUTS.with(|trace| {
                if let Some(trace) = trace.borrow_mut().as_mut() {
                    trace.sites.push(site);
                    for v in [x, y, dy] {
                        trace.bytes.extend(v.to_le_bytes());
                    }
                }
            });
            self.0.evaluate(x, y, dy)
        }
    }

    fn digest(bytes: &[u8]) -> String {
        let hash = bytes.iter().fold(0xcbf29ce484222325u64, |h, &b| {
            (h ^ u64::from(b)).wrapping_mul(0x100000001b3)
        });
        format!("{hash:016x}")
    }

    fn number(value: &Value) -> f64 {
        f64::from_bits(u64::from_str_radix(value.as_str().unwrap(), 16).unwrap())
    }

    #[test]
    fn correction_strings_and_capacities_match_machine_code() {
        for line in include_str!("../fixtures/correction_string_truth.jsonl").lines() {
            let row: Value = serde_json::from_str(line).unwrap();
            let text = row["text"].as_str().unwrap();
            let start = PosDef::from([
                number(&row["start"][0]), number(&row["start"][1]), 0.0,
            ]);
            let flag = row["flag"].as_u64().unwrap();
            // Non-bool register probes are tested through their observed boolean equivalents.
            let outputs = |flip| {
                let full = GraphwarShotCalculator::calculate_corrected_function(text, &start, flip);
                let offset =
                    GraphwarShotCalculator::calculate_function_offset_str(text, &start, flip);
                serde_json::json!([[full.capacity(), full], [offset.capacity(), offset]])
            };
            let linux = serde_json::json!([row["corrected"], row["offset"]]);
            assert_eq!(outputs(flag as u8 != 0), linux, "Linux {}", row["case"]);
            let arm = if row["android"].is_null() {
                &linux
            } else {
                &row["android"]
            };
            assert_eq!(&outputs(flag != 0), arm, "Android {}", row["case"]);
        }
    }

    #[test]
    fn empty_input_matches_room_cycle_endpoints() {
        use crate::graphwar_shot_calculator::shot_points;
        // room_cycle_truth.jsonl empty / timeout_ode. Normal goes through
        // FunctionInfo before sampling, ODE keeps the original empty text.
        for (mode, flip, x0, end) in [
            (
                FunctionMode::NormalFunction,
                false,
                -4.0,
                24.996874999997523,
            ),
            (FunctionMode::DiffEqFunction, true, 4.0, -24.996874999997523),
        ] {
            let points = shot_points("", x0, 0., crate::STEP_DEFAULT, flip, mode, true);
            assert_eq!(points.first(), Some(&(x0, 0.0)));
            assert_eq!(points.last(), Some(&(end, 0.0)));
        }
    }

    #[test]
    fn sampler_evaluations_and_points_match_machine_code() {
        let raw = std::env::var_os("GW2_SAMPLER_BYTES").map(|p| std::fs::read(p).unwrap());
        // Bind first-use order within each mode, as in sampler_calls.py.
        let mut known = [None; 6];
        let mut offset = 0;
        for (i, line) in include_str!("../fixtures/sampler_truth.jsonl")
            .lines()
            .enumerate()
        {
            let row: Value = serde_json::from_str(line).unwrap();
            let [x, y, step] = std::array::from_fn(|j| number(&row["args"][j]));
            let mode = if row["mode"] == 0 {
                FunctionMode::NormalFunction
            } else {
                FunctionMode::DiffEqFunction
            };
            let function = MathFunction::from_text(row["text"].as_str().unwrap());
            let flip = row["flip"].as_bool().unwrap();
            INPUTS.with(|v| v.replace(Some(Trace::default())));
            let points =
                GraphwarShotCalculator::calculate_function(&function, flip, mode, x, y, step);
            let Trace { bytes: trace, sites } = INPUTS.with(|v| v.take().unwrap());
            let calls: [usize; 6] = serde_json::from_value(row["calls"].clone()).unwrap();
            let roles = match mode {
                FunctionMode::NormalFunction => 0..2,
                FunctionMode::DiffEqFunction => 2..6,
            };
            let mut counts = [0; 6];
            for site in sites {
                let slot = known.iter().position(|&s| s == Some(site))
                    .or_else(|| roles.clone().find(|&i| known[i].is_none()))
                    .unwrap_or_else(|| panic!("unexpected sampler site {site}, case {i}"));
                assert!(roles.contains(&slot), "shared sampler site {site}, case {i}");
                known[slot] = Some(site);
                counts[slot] += 1;
            }
            assert_eq!(counts, calls, "input counts by site, case {i}");
            assert_eq!(trace.len(), calls.iter().sum::<usize>() * 24, "input count, case {i}");
            let got = digest(&trace);
            if cfg!(target_arch = "aarch64") && row.get("android_trace").is_some() {
                assert_eq!(got, row["android_trace"], "AArch64 case {i}");
            } else {
                assert_eq!(got, row["trace"], "case {i}");
            }
            assert_eq!(points.capacity(), row["capacity"], "capacity case {i}");
            assert_eq!(points.len(), row["size"], "length case {i}");
            let bytes: Vec<u8> = points
                .iter()
                .flat_map(|p| p.x.to_le_bytes().into_iter().chain(p.y.to_le_bytes()))
                .collect();
            assert_eq!(digest(&bytes), row["points"], "points case {i}");
            if let Some(raw) = raw.as_deref() {
                for data in [trace.as_slice(), bytes.as_slice()] {
                    let end = offset + data.len();
                    assert!(
                        raw[offset..end] == *data,
                        "raw Linux bytes, case {i}, offset {offset}"
                    );
                    offset = end;
                }
            }
        }
        assert!(known.iter().all(Option::is_some), "missing sampler sites");
        if let Some(raw) = raw {
            assert_eq!(offset, raw.len());
        }
    }
}

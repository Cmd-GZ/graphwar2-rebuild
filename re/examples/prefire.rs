//! Anonymous stdin protocol for tools/prefire_corpus.py. Run prediction and
//! grading in separate processes so predictions can be frozen before scoring.
use gw2_rebuild::_scaffold::recording::{placement_preimages, recording_views};
use gw2_rebuild::_scaffold::replaydiff::{
    compare_batch, Batch, Inputs, Msg, Policy, Predictor, Replay, ReplayInput, ShotInput,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, BufRead, Write};

#[derive(Deserialize)]
#[serde(rename_all = "lowercase")]
enum Input {
    Open(Vec<String>),
    Turn(Turn),
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Turn {
    removed: Vec<u32>,
    shots: Vec<(u32, String)>,
}

type Predictions = [Vec<String>; 2];

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Grade {
    observed: Vec<String>,
    prediction: Predictions,
}

fn choose(observed: f64, weights: &[(f64, u32)]) -> Result<[f64; 2], String> {
    let &(weighted, _) = weights
        .iter()
        .min_by(|(a, na), (b, nb)| {
            nb.cmp(na)
                .then_with(|| (a - observed).abs().total_cmp(&(b - observed).abs()))
                .then_with(|| a.total_cmp(b))
        })
        .ok_or("no placement candidate")?;
    let single = if weights.len() == 1 {
        weighted
    } else {
        observed
    };
    Ok([single, weighted])
}

struct Model {
    predictor: Predictor,
    positions: BTreeMap<i64, (f64, f64)>,
}

impl Model {
    fn predict(
        &mut self,
        turn: &Turn,
        teams: &BTreeMap<i64, String>,
    ) -> Result<Vec<String>, String> {
        for &id in &turn.removed {
            self.positions.remove(&i64::from(id));
            self.predictor.apply_input(ReplayInput::Removed(id));
        }
        // No file offsets or captured execution times. All scheduling uses
        // the same relative origin and the model commits its own delayed state.
        let mut batch = Batch {
            start: 0,
            end: 0,
            tail_end: 0,
            shots: vec![],
        };
        let mut seen = BTreeSet::new();
        for (id, text) in &turn.shots {
            if *id == 0 || !seen.insert(*id) {
                return Err("invalid or repeated shooter".into());
            }
            let owner = i64::from(*id);
            let &(x0, y0) = self
                .positions
                .get(&owner)
                .ok_or("missing shooter position")?;
            let flip = match teams.get(&owner).map(String::as_str) {
                Some("Team1") => false,
                Some("Team2") => true,
                _ => return Err("missing shooter team".into()),
            };
            batch.shots.push(ShotInput {
                owner,
                x0,
                y0,
                flip,
                text: text.clone(),
            });
        }
        if batch.shots.is_empty() {
            return Ok(vec![]);
        }
        let prediction = self.predictor.predict(&batch, 0);
        if !prediction.invalid.is_empty() {
            return Err("invalid predicted messages".into());
        }
        let mode = self.predictor.function_mode();
        let output = recording_views(&batch.shots, mode, &prediction.msgs)?;
        Ok(output
            .recorded
            .iter()
            .map(|m| format!(r#"{{"{}":{}}}"#, m.kind, m.body_raw))
            .collect())
    }
}

struct Game {
    teams: BTreeMap<i64, String>,
    models: [Model; 2],
}

fn opening(wires: &[String]) -> Result<(Game, Value), String> {
    let mut setup = Replay::default();
    for wire in wires {
        let m = Msg::parse_wire(wire).map_err(|e| e.to_string())?;
        match m.kind.as_str() {
            "SoldierInfo" | "SkinGraphicsInfo" | "EntityRemoved" | "FunctionModeInfo"
            | "TeamInfo" | "RemoveTeam" | "LifeInfo" | "PosInfo" | "TargetInfo"
            | "ClearObstacles" | "AddObstacle" | "TurnModeInfo" | "TurnCountInfo"
            | "TurnLimitInfo" | "AxisModeInfo" | "TimeModeInfo" => setup.msgs.push(m),
            _ => return Err(format!("disallowed setup event {}", m.kind)),
        }
    }
    let mut inputs = Inputs::scan(&setup, setup.msgs.len());
    let mut profile = vec![];
    let mut positions = [BTreeMap::new(), BTreeMap::new()];
    for (&id, &(x, y)) in &inputs.pos {
        let mut axes = vec![];
        let mut xy = [[0.; 2]; 2];
        for (axis, v) in [x, y].into_iter().enumerate() {
            let weights = placement_preimages(v, axis == 1);
            let selected = choose(v, &weights)?;
            for j in 0..2 {
                xy[j][axis] = selected[j];
            }
            let candidates: Vec<_> = weights.iter().map(|&(a, n)| (a.to_bits(), n)).collect();
            axes.push((v.to_bits(), candidates, selected.map(f64::to_bits)));
        }
        for (map, [x, y]) in positions.iter_mut().zip(xy) {
            map.insert(id, (x, y));
        }
        profile.push((id, axes));
    }
    let [control, weighted] = positions;
    let mut model = |pos| -> Result<Model, String> {
        inputs.pos = pos;
        let predictor = Predictor::from_setup(&inputs, Policy::default(), 0)?;
        Ok(Model {
            predictor,
            positions: std::mem::take(&mut inputs.pos),
        })
    };
    let models = [model(control)?, model(weighted)?];
    Ok((
        Game {
            teams: inputs.team,
            models,
        },
        json!(profile),
    ))
}

fn predict(state: &mut Option<Game>, line: &str) -> Result<Value, String> {
    match serde_json::from_str(line).map_err(|e| e.to_string())? {
        Input::Open(wires) => {
            let (game, profile) = opening(&wires)?;
            *state = Some(game);
            Ok(profile)
        }
        Input::Turn(turn) => {
            let game = state.as_mut().ok_or("missing setup")?;
            let [control, weighted] = &mut game.models;
            Ok(json!([
                control.predict(&turn, &game.teams)?,
                weighted.predict(&turn, &game.teams)?
            ]))
        }
    }
}

fn grade(line: &str) -> Result<Value, String> {
    let item: Grade = serde_json::from_str(line).map_err(|e| e.to_string())?;
    let observed = item
        .observed
        .iter()
        .map(|s| Msg::parse_line(s))
        .collect::<Result<Vec<_>, _>>()
        .map_err(|e| e.to_string())?;
    let mut scores = vec![];
    for wires in item.prediction {
        let msgs = wires
            .iter()
            .map(|s| Msg::parse_wire(s))
            .collect::<Result<Vec<_>, _>>()
            .map_err(|e| e.to_string())?;
        let v = compare_batch(&msgs, &observed, &Policy::default(), 0);
        scores.push([v.kind_seq_ok, v.content_ok, v.order_ok]);
    }
    Ok(json!(scores))
}

fn main() -> Result<(), String> {
    let grading = match std::env::args().skip(1).collect::<Vec<_>>().as_slice() {
        [arg] if arg == "--predict" => false,
        [arg] if arg == "--grade" => true,
        _ => return Err("usage: prefire --predict | --grade (JSONL on stdin)".into()),
    };
    let mut state = None;
    let mut stdout = io::BufWriter::new(io::stdout().lock());
    for (i, line) in io::stdin().lock().lines().enumerate() {
        let line = line.map_err(|e| e.to_string())?;
        let row = if grading {
            grade(&line)
        } else {
            predict(&mut state, &line)
        }
        .map_err(|err| format!("line {}: {err}", i + 1))?;
        writeln!(stdout, "{row}").map_err(|e| e.to_string())?;
    }
    stdout.flush().map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn independent_selection_for_the_same_received_coordinate() {
        // The two server values in recording_endpoints.jsonl's ambiguous-a/b.
        let received = -23.72311439353351;
        let other = -23.723114393533514;
        let words = placement_preimages(received, false);
        assert_eq!(words, [(received, 1), (other, 2)]);
        assert_eq!(choose(received, &words).unwrap(), [received, other]);
        assert_eq!(choose(received, &[(other, 1)]).unwrap(), [other; 2]);
        assert!(choose(received, &[]).is_err());
    }

    #[test]
    fn ties_are_independent_of_generation_order() {
        for weights in [[(-3., 2), (-1., 2)], [(-1., 2), (-3., 2)]] {
            assert_eq!(choose(-1., &weights).unwrap(), [-1., -1.]);
            assert_eq!(choose(-2., &weights).unwrap(), [-2., -3.]);
            assert_eq!(choose(-1.5, &weights).unwrap(), [-1.5, -1.]);
        }
    }

    #[test]
    fn no_grade_or_wall_clock_in_prediction_input() {
        for bad in [
            r#"{"prediction":[[],[]],"observed":[]}"#,
            r#"{"turn":{"removed":[],"shots":[],"active_tick":75}}"#,
            r#"{"turn":{"removed":[],"shots":[[2,"raw","corrected"]]}}"#,
        ] {
            assert!(serde_json::from_str::<Input>(bad).is_err());
        }
        let future = r#"{"FunctionActive":{"owner_id":7,"active_tick":64}}"#;
        assert!(matches!(opening(&[future.into()]), Err(e) if e.contains("disallowed")));
    }
}

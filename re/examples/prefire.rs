//! Anonymous stdin protocol for tools/prefire_corpus.py. Run prediction and
//! grading in separate processes so predictions can be frozen before scoring.
//! An open starts the control/weighted pair. A trial starts one fixed opening
//! assignment and returns the same profile, followed by one wire list per turn.
use gw2_rebuild::_scaffold::recording::{placement_preimages, recording_views};
use gw2_rebuild::_scaffold::replaydiff::{
    compare_batch, Batch, Inputs, Msg, Policy, Predictor, Replay, ReplayInput, ShotInput,
};
use gw2_rebuild::graphwar_event::GraphwarEvent;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, BufRead, Write};

#[derive(Deserialize)]
#[serde(rename_all = "lowercase")]
enum Input {
    Open(Vec<String>),
    Trial((Vec<String>, u64)),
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
    primary: Model,
    weighted: Option<Model>,
}

type Objects = BTreeMap<String, BTreeMap<String, Value>>;

fn validate_trial_wire(wire: &str) -> Result<(), String> {
    // The wire parser accepts trailing data and the event types ignore extra
    // fields. Require exactly the projected scalar fields before scanning.
    let raw: Objects = serde_json::from_str(wire).map_err(|e| e.to_string())?;
    let event: GraphwarEvent = serde_json::from_str(wire).map_err(|e| e.to_string())?;
    let schema = serde_json::to_value(event).map_err(|e| e.to_string())?;
    for (kind, fields) in raw {
        let expected = schema[&kind].as_object().ok_or("invalid setup event")?;
        if fields.len() != expected.len()
            || fields
                .iter()
                .any(|(k, v)| !expected.contains_key(k) || v.is_array() || v.is_object())
        {
            return Err(format!("invalid setup fields for {kind}"));
        }
    }
    Ok(())
}

fn opening(wires: &[String], mut trial: Option<u64>) -> Result<(Game, Value), String> {
    let mut setup = Replay::default();
    for wire in wires {
        if trial.is_some() {
            validate_trial_wire(wire)?;
        }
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
    let mut primary = BTreeMap::new();
    let mut weighted = trial.is_none().then(BTreeMap::new);
    for (&id, &(x, y)) in &inputs.pos {
        let mut axes = vec![];
        let mut xy = [0.; 2];
        let mut weighted_xy = [0.; 2];
        for (axis, v) in [x, y].into_iter().enumerate() {
            let weights = placement_preimages(v, axis == 1);
            let selected = choose(v, &weights)?;
            xy[axis] = if let Some(n) = &mut trial {
                // Sorted ID, x then y, least significant digit first. choose()
                // already rejected empty axes. Never form the Cartesian product.
                let radix = weights.len() as u64;
                let digit = (*n % radix) as usize;
                *n /= radix;
                weights[digit].0
            } else {
                selected[0]
            };
            weighted_xy[axis] = selected[1];
            let candidates: Vec<_> = weights.iter().map(|&(a, n)| (a.to_bits(), n)).collect();
            axes.push((v.to_bits(), candidates, selected.map(f64::to_bits)));
        }
        primary.insert(id, (xy[0], xy[1]));
        if let Some(map) = &mut weighted {
            map.insert(id, (weighted_xy[0], weighted_xy[1]));
        }
        profile.push((id, axes));
    }
    if trial.is_some_and(|n| n != 0) {
        return Err("assignment outside opening profile".into());
    }
    let mut model = |pos| -> Result<Model, String> {
        inputs.pos = pos;
        let predictor = Predictor::from_setup(&inputs, Policy::default(), 0)?;
        Ok(Model {
            predictor,
            positions: std::mem::take(&mut inputs.pos),
        })
    };
    let primary = model(primary)?;
    let weighted = weighted.map(model).transpose()?;
    Ok((
        Game {
            teams: inputs.team,
            primary,
            weighted,
        },
        json!(profile),
    ))
}

fn predict(state: &mut Option<Game>, line: &str) -> Result<Value, String> {
    let (wires, trial) = match serde_json::from_str(line).map_err(|e| e.to_string())? {
        Input::Open(wires) => (wires, None),
        Input::Trial((wires, n)) => (wires, Some(n)),
        Input::Turn(turn) => {
            let game = state.as_mut().ok_or("missing setup")?;
            if game.weighted.is_none() {
                // Serde also accepts positional arrays for named structs.
                serde_json::from_str::<Objects>(line).map_err(|e| e.to_string())?;
            }
            let first = game.primary.predict(&turn, &game.teams)?;
            return match &mut game.weighted {
                Some(model) => Ok(json!([first, model.predict(&turn, &game.teams)?])),
                None => Ok(json!(first)),
            };
        }
    };
    let (game, profile) = opening(&wires, trial)?;
    *state = Some(game);
    Ok(profile)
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

    const POS: &str = r#"{"PosInfo":{"entity_id":101,"pos_x":-23.72311439353351,"pos_y":0.0324569185983119,"radius":0.5}}"#;
    const TEAM: &str = r#"{"TeamInfo":{"entity_id":101,"team":"Team1"}}"#;
    const EMPTY: &str = r#"{"turn":{"removed":[],"shots":[]}}"#;

    #[test]
    fn trial_uses_every_position_in_sorted_profile_order() {
        let setup = [POS.replace("101", "202"), POS.to_owned()];
        let choices = [-23.72311439353351, -23.723114393533514];
        for n in 0..4 {
            let (game, _) = opening(&setup, Some(n)).unwrap();
            assert!(game.weighted.is_none());
            assert_eq!(game.primary.positions[&101].0, choices[(n % 2) as usize]);
            assert_eq!(game.primary.positions[&202].0, choices[(n / 2) as usize]);
        }
        for n in [4, u64::MAX] {
            assert!(matches!(opening(&setup, Some(n)), Err(e) if e.contains("outside")));
        }
    }

    #[test]
    fn trial_commits_turns_and_restarts_without_changing_open() {
        let mut state = None;
        let open = json!({"open":[POS, TEAM]}).to_string();
        let shot = r#"{"turn":{"removed":[],"shots":[[101,"sin(x+23.72311439353351)/(x+23.72311439353351)"]]}}"#;
        let profile = predict(&mut state, &open).unwrap();
        let pair = predict(&mut state, shot).unwrap();
        assert_ne!(pair[0], pair[1]);
        for n in [1usize, 0, 1] {
            let line = json!({"trial":[[POS, TEAM], n]}).to_string();
            assert_eq!(predict(&mut state, &line).unwrap(), profile);
            assert_eq!(predict(&mut state, EMPTY).unwrap(), json!([]));
            assert_eq!(predict(&mut state, shot).unwrap(), pair[n]);
            let removed = r#"{"turn":{"removed":[101],"shots":[]}}"#;
            assert_eq!(predict(&mut state, removed).unwrap(), json!([]));
            assert!(predict(&mut state, shot).is_err());
        }
        assert_eq!(predict(&mut state, &open).unwrap(), profile);
        assert_eq!(predict(&mut state, EMPTY).unwrap(), json!([[], []]));
        assert_eq!(predict(&mut state, shot).unwrap(), pair);
    }

    #[test]
    fn reject_malformed_trials_and_unprojected_data() {
        let mut state = None;
        assert!(predict(&mut state, EMPTY).is_err());
        for bad in [
            r#"{"trial":[[],0]}"#,
            r#"{"trial":[[]]}"#,
            r#"{"trial":[[],0,[]]}"#,
            r#"{"swap":[{"removed":[],"shots":[]},0]}"#,
        ] {
            assert!(predict(&mut state, bad).is_err(), "{bad}");
        }
        for bad in [
            "-1",
            "0.0",
            "null",
            "true",
            "18446744073709551616",
            r#""0""#,
        ] {
            let line = format!(r#"{{"trial":[{},{}]}}"#, json!([POS]), bad);
            assert!(predict(&mut state, &line).is_err(), "{line}");
        }
        for wire in [
            r#"{"FunctionPoints":{}}"#,
            r#"{"TeamInfo":{"entity_id":101,"team":"Team1","active_tick":4}}"#,
            r#"{"TurnLimitInfo":{}}"#,
            r#"{"PosInfo":{"entity_id":3,"pos_x":1.0}}"#,
            r#"{"ClearObstacles":{}} {"observed":[]}"#,
        ] {
            let line = json!({"trial":[[POS, wire], 0]}).to_string();
            assert!(predict(&mut state, &line).is_err(), "{line}");
        }
        assert!(state.is_none());
        let trial = json!({"trial":[[POS, TEAM], 0]}).to_string();
        assert!(grade(&trial).is_err());
        predict(&mut state, &trial).unwrap();
        for bad in [
            r#"{"turn":[[],[]]}"#,
            r#"{"turn":{"shots":[]}}"#,
            r#"{"turn":{"removed":[],"shots":[],"observed":[]}}"#,
            r#"{"turn":{"removed":[],"shots":[[101,"raw","corrected"]]}}"#,
        ] {
            assert!(predict(&mut state, bad).is_err(), "{bad}");
        }
    }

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
        assert!(matches!(opening(&[future.into()], None), Err(e) if e.contains("disallowed")));
    }
}

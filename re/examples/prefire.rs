//! Anonymous stdin protocol for tools/prefire_corpus.py. Run prediction and
//! grading in separate processes so predictions can be frozen before scoring.
//! An open starts the control/weighted pair. A trial starts one fixed opening
//! assignment and returns the same profile, followed by one wire list per turn.
//! --predict-delayed retains the tick outputs in the control/weighted pair.
//! --send-trial and --receive split that trial across two processes so
//! the room and recorder can run under independently selected math libraries.
use gw2_rebuild::_scaffold::recording::{
    placement_preimages, recording_views, recording_views_for_teams,
};
use gw2_rebuild::_scaffold::replaydiff::{
    compare_batch, Batch, Inputs, Msg, Policy, Predictor, Replay, ReplayInput, ShotInput,
};
use gw2_rebuild::graphwar_event::GraphwarEvent;
use gw2_rebuild::graphwar_mode_manager::FunctionMode;
use serde::{Deserialize, Serialize};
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

/// Retain the exact tick output. Also publish a separate receiver view after
/// canonical server serialization and one decode, without applying the recorder.
fn delayed_view(wire: &str) -> Result<String, String> {
    use gw2_rebuild::graphwar_event::DestroyObstacleEvent;
    let msg = Msg::parse_wire(wire).map_err(|e| e.to_string())?;
    let coord = |key| msg.get_f64(key).ok_or("missing obstacle field");
    let event = match msg.kind.as_str() {
        "LifeInfo" => serde_json::from_str(wire).map_err(|e| e.to_string())?,
        "DestroyObstacle" => GraphwarEvent::DestroyObstacle(DestroyObstacleEvent {
            pos_x: coord("pos_x")?,
            pos_y: coord("pos_y")?,
            radius: coord("radius")?,
        }),
        _ => return Err(format!("unexpected delayed message: {wire}")),
    };
    let bytes = event.serialize().ok_or("delayed serialization failed")?;
    let decoded = GraphwarEvent::deserialize(&bytes).ok_or("delayed decode failed")?;
    serde_json::to_string(&decoded).map_err(|e| e.to_string())
}

struct Model {
    predictor: Predictor,
    positions: BTreeMap<i64, (f64, f64)>,
}

impl Model {
    fn send(
        &mut self,
        turn: &Turn,
        teams: &BTreeMap<i64, String>,
        observe: impl FnMut(u32, &[String]),
    ) -> Result<(Vec<ShotInput>, Vec<Msg>), String> {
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
            return Ok((vec![], vec![]));
        }
        let prediction = self.predictor.predict_with_ticks(&batch, 0, observe);
        if !prediction.invalid.is_empty() {
            return Err("invalid predicted messages".into());
        }
        Ok((batch.shots, prediction.msgs))
    }

    fn predict(
        &mut self,
        turn: &Turn,
        teams: &BTreeMap<i64, String>,
        delayed: bool,
    ) -> Result<Value, String> {
        let mut end: u32 = 0;
        let mut events = Vec::new();
        let (shots, messages) = self.send(turn, teams, |tick, emitted| {
            if delayed {
                assert_eq!(tick, end.wrapping_add(1));
                end = tick;
                for wire in emitted {
                    events.push(delayed_view(wire).map(|view| (tick, wire.clone(), view)));
                }
            }
        })?;
        if shots.is_empty() {
            return Ok(if delayed {
                json!({"wires":[],"end":null,"events":[]})
            } else {
                json!([])
            });
        }
        let output = recording_views(&shots, self.predictor.function_mode(), &messages)?;
        let recorded = wires(&output.recorded);
        if delayed {
            let events = events.into_iter().collect::<Result<Vec<_>, _>>()?;
            Ok(json!({"wires":recorded,"end":end,"events":events}))
        } else {
            Ok(json!(recorded))
        }
    }
}

fn wires(messages: &[Msg]) -> Vec<String> {
    messages
        .iter()
        .map(|m| format!(r#"{{"{}":{}}}"#, m.kind, m.body_raw))
        .collect()
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Delivery {
    mode: FunctionMode,
    teams: Vec<(i64, bool)>,
    wires: Vec<String>,
}

fn receive(line: &str) -> Result<Value, String> {
    let raw: BTreeMap<String, Value> = serde_json::from_str(line).map_err(|e| e.to_string())?;
    if raw.len() != 3 {
        return Err("invalid delivery".into());
    }
    let d: Delivery = serde_json::from_str(line).map_err(|e| e.to_string())?;
    let mut owners = BTreeSet::new();
    for &(owner, _) in &d.teams {
        if owner <= 0 || !owners.insert(owner) {
            return Err("invalid or repeated owner".into());
        }
    }
    if d.teams.is_empty() && d.wires.is_empty() {
        return Ok(json!([]));
    }
    let mut messages = Vec::with_capacity(d.wires.len());
    for wire in &d.wires {
        // Validate framing without re-encoding the decimal tokens.
        let _: serde::de::IgnoredAny = serde_json::from_str(wire).map_err(|e| e.to_string())?;
        let m = Msg::parse_wire(wire).map_err(|e| e.to_string())?;
        if m.kind == "FunctionPoints"
            && !owners.remove(&m.get_i64("owner_id").ok_or("missing owner")?)
        {
            return Err("unknown or repeated shot".into());
        }
        messages.push(m);
    }
    if !owners.is_empty() || d.teams.is_empty() {
        return Err("delivery does not cover the specified shooters".into());
    }
    let output = recording_views_for_teams(d.teams, d.mode, &messages)?;
    Ok(json!(wires(&output.recorded)))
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
    forecast(state, line, false)
}

fn forecast(state: &mut Option<Game>, line: &str, room_only: bool) -> Result<Value, String> {
    forecast_inner(state, line, room_only, false)
}

fn forecast_inner(
    state: &mut Option<Game>,
    line: &str,
    room_only: bool,
    delayed: bool,
) -> Result<Value, String> {
    let (wires, trial) = match serde_json::from_str(line).map_err(|e| e.to_string())? {
        Input::Open(_) if room_only => return Err("fixed trial required".into()),
        Input::Open(wires) => {
            if delayed {
                for wire in &wires {
                    validate_trial_wire(wire)?;
                }
            }
            (wires, None)
        }
        Input::Trial(_) if delayed => return Err("paired opening required".into()),
        Input::Trial((wires, n)) => (wires, Some(n)),
        Input::Turn(turn) => {
            let game = state.as_mut().ok_or("missing setup")?;
            if delayed && game.weighted.is_none() {
                return Err("paired opening required".into());
            }
            if game.weighted.is_none() || delayed {
                // Serde also accepts positional arrays for named structs.
                serde_json::from_str::<Objects>(line).map_err(|e| e.to_string())?;
            }
            if room_only {
                if game.weighted.is_some() {
                    return Err("fixed trial required".into());
                }
                let (shots, messages) = game.primary.send(&turn, &game.teams, |_, _| {})?;
                return Ok(json!(Delivery {
                    mode: game.primary.predictor.function_mode(),
                    teams: shots.iter().map(|s| (s.owner, s.flip)).collect(),
                    wires: wires(&messages),
                }));
            }
            let first = game.primary.predict(&turn, &game.teams, delayed)?;
            return match &mut game.weighted {
                Some(model) => Ok(json!([first, model.predict(&turn, &game.teams, delayed)?])),
                None => Ok(first),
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
    let args: Vec<_> = std::env::args().skip(1).collect();
    let action =
        match args.as_slice() {
            [arg]
                if matches!(
                    arg.as_str(),
                    "--predict" | "--predict-delayed" | "--grade" | "--send-trial" | "--receive"
                ) =>
            {
                arg.as_str()
            }
            _ => return Err(
                "usage: prefire --predict | --predict-delayed | --grade | --send-trial | --receive (JSONL on stdin)"
                    .into(),
            ),
        };
    let mut state = None;
    let mut stdout = io::BufWriter::new(io::stdout().lock());
    for (i, line) in io::stdin().lock().lines().enumerate() {
        let line = line.map_err(|e| e.to_string())?;
        let row = match action {
            "--predict" => predict(&mut state, &line),
            "--predict-delayed" => forecast_inner(&mut state, &line, false, true),
            "--grade" => grade(&line),
            "--send-trial" => forecast(&mut state, &line, true),
            "--receive" => receive(&line),
            _ => unreachable!(),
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
    fn delayed_preserves_pairs_and_rejects_fixed_trials() {
        let mut state = None;
        let mut base = None;
        let open = json!({"open":[POS, TEAM]}).to_string();
        let trial = json!({"trial":[[POS, TEAM], 1]}).to_string();
        let shot = r#"{"turn":{"removed":[],"shots":[[101,"sin(x)+1"]]}}"#;
        let delayed = |s: &mut Option<Game>, line| forecast_inner(s, line, false, true);
        let extra = json!({"open":[POS, r#"{"ClearObstacles":{"observed":1}}"#]}).to_string();
        assert!(delayed(&mut state, &extra).is_err());
        assert!(delayed(&mut state, &trial).is_err());
        predict(&mut state, &trial).unwrap();
        assert!(delayed(&mut state, shot).is_err());
        assert_eq!(delayed(&mut state, &open), predict(&mut base, &open));
        assert!(delayed(&mut state, r#"{"turn":[[],[]]}"#).is_err());
        for request in [EMPTY, shot, shot] {
            let views = delayed(&mut state, request).unwrap();
            let normal = predict(&mut base, request).unwrap();
            for i in 0..2 {
                assert_eq!(views[i]["wires"], normal[i]);
                assert_eq!(views[i]["end"].is_null(), request == EMPTY);
                assert!(views[i]["events"].is_array());
            }
        }
    }

    #[test]
    fn delayed_view_rounds_once_and_keeps_negative_zero() {
        let y = f64::from_bits(0x4027e7997e296b96);
        let wire = format!(r#"{{"DestroyObstacle":{{"pos_x":-0,"pos_y":{y},"radius":0.5}}}}"#);
        let view = delayed_view(&wire).unwrap();
        let msg = Msg::parse_wire(&view).unwrap();
        assert_eq!(msg.get_f64("pos_x").unwrap().to_bits(), (-0.0f64).to_bits());
        assert_eq!(msg.get_f64("pos_y").unwrap().to_bits(), 0x4027e7997e296b97);
        assert!(delayed_view(r#"{"ClearObstacles":{}}"#).is_err());
    }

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
    fn split_delivery_preserves_trial_and_rejects_mixed_inputs() {
        let mut room = None;
        let mut control = None;
        let open = json!({"open":[POS, TEAM]}).to_string();
        let trial = json!({"trial":[[POS, TEAM], 1]}).to_string();
        let shot = r#"{"turn":{"removed":[],"shots":[[101,"sin(x)+1"]]}}"#;
        assert!(forecast(&mut room, &open, true).is_err());
        assert_eq!(
            forecast(&mut room, &trial, true),
            predict(&mut control, &trial)
        );
        assert!(receive(&trial).is_err());
        for request in [EMPTY, shot, shot] {
            let mut packet = forecast(&mut room, request, true).unwrap();
            let output = receive(&packet.to_string()).unwrap();
            assert_eq!(output, predict(&mut control, request).unwrap());
            if request == shot {
                assert!(!output.as_array().unwrap().is_empty());
                let mut wrong = packet.clone();
                wrong["teams"][0][0] = json!(202);
                assert!(receive(&wrong.to_string()).is_err());
                wrong["teams"] = json!([[101, false], [101, false]]);
                assert!(receive(&wrong.to_string()).is_err());
                wrong["teams"] = packet["teams"].clone();
                wrong["wires"][0] = json!(format!("{} null", packet["wires"][0].as_str().unwrap()));
                assert!(receive(&wrong.to_string()).is_err());
            }
            packet["observed"] = json!([]);
            assert!(receive(&packet.to_string()).is_err());
        }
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

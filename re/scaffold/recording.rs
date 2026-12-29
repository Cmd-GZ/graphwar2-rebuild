//! The recording side of the offline comparison. Linux 0x5041b0 decodes
//! the room payloads. 0x3e2830 rebuilds the path and 0x456810 queues the
//! retained endpoints. The recorder at 0x3d4fa0 observes the *queued* events.
//! No recorded endpoint, corrected text or explosion is accepted as input.

use super::replaydiff::{Batch, Inputs, Msg, Policy, Predictor, Replay, ShotInput};
use crate::graphwar_event::{FunctionModeInfoEvent, GraphwarEvent, TeamInfoEvent};
use crate::graphwar_game_client::GraphwarGameClient;
use crate::graphwar_game_recorder::GraphwarGameRecorder;
use crate::_scaffold::level_catalog::{place_entity_x_abs, place_entity_y};
use crate::graphwar_mode_manager::FunctionMode;
use crate::_scaffold::remote::ModuleContainerRemoteHost;
use crate::graphwar_team_manager::GraphwarTeam;
use std::collections::BTreeMap;
use std::rc::Rc;

pub struct RecordingViews {
    /// Receiver-side decode only, without re-sampling.
    pub decoded: Vec<Msg>,
    /// Payloads after the real module subscriptions and recorder callback.
    pub recorded: Vec<Msg>,
}

fn message(event: &GraphwarEvent) -> Msg {
    let bytes = event.serialize().expect("serialize projected event");
    Msg::parse_wire(std::str::from_utf8(&bytes).unwrap()).expect("parse projected event")
}

/// Isolate function and effect messages in one batch. All other messages
/// are passed through unchanged, including the unobserved diagnostic events.
/// Use an offline client with a fresh table. No clock, socket or saving phase.
pub fn recording_views(
    shots: &[ShotInput],
    mode: FunctionMode,
    server: &[Msg],
) -> Result<RecordingViews, String> {
    recording_views_for_teams(shots.iter().map(|s| (s.owner, s.flip)), mode, server)
}

/// Replay a single room delivery without carrying shooter coordinates or
/// submitted text across the room / receiver process boundary.
pub fn recording_views_for_teams(
    teams: impl IntoIterator<Item = (i64, bool)>,
    mode: FunctionMode,
    server: &[Msg],
) -> Result<RecordingViews, String> {
    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let mut host =
        ModuleContainerRemoteHost::new(client.event_queue.clone(), Rc::downgrade(&client.modules));
    host.dispatch_graphwar_event(GraphwarEvent::FunctionModeInfo(FunctionModeInfoEvent {
        function_mode: mode,
    }));
    for (owner, flip) in teams {
        let entity_id = u32::try_from(owner).map_err(|_| "invalid owner ID")?;
        let team = if flip {
            GraphwarTeam::Team2
        } else {
            GraphwarTeam::Team1
        };
        host.dispatch_graphwar_event(GraphwarEvent::TeamInfo(TeamInfoEvent { entity_id, team }));
    }
    client.event_handler.process_events();
    client.start_game_recorder();
    let recorder = client
        .modules
        .borrow()
        .get_module::<GraphwarGameRecorder>()
        .unwrap();

    let mut decoded = Vec::with_capacity(server.len());
    let mut recorded = Vec::with_capacity(server.len());
    for msg in server {
        if !matches!(
            msg.kind.as_str(),
            "FunctionInfo" | "FunctionPoints" | "EffectInfo"
        ) {
            decoded.push(msg.clone());
            recorded.push(msg.clone());
            continue;
        }
        // Preserve decimal bytes until the first network decode. In particular
        // do not parse the number, serialize it again, then feed it to serde.
        let wire = format!(r#"{{"{}":{}}}"#, msg.kind, msg.body_raw);
        let event = GraphwarEvent::deserialize(wire.as_bytes())
            .ok_or_else(|| format!("invalid outgoing {} payload", msg.kind))?;
        decoded.push(message(&event));
        let before = recorder.borrow().len();
        host.dispatch_graphwar_event(event);
        client.event_handler.process_events();
        // An empty retained path may have no setter event. Never substitute
        // the server's original endpoint when the client does not publish one.
        for entry in &recorder.borrow().events()[before..] {
            recorded.push(message(&entry.event));
        }
    }
    Ok(RecordingViews { decoded, recorded })
}

/// Search near the inverse of the original place_entity (Linux 0x465b4b).
/// Count distinct server f64 values, not the random words producing them.
/// This is a bounded inference for generated positions, not a claim of
/// uniqueness over arbitrary f64 inputs, other versions or custom maps.
pub fn placement_candidates(observed: f64, vertical: bool) -> Vec<f64> {
    placement_preimages(observed, vertical)
        .into_iter()
        .map(|(coordinate, _)| coordinate)
        .collect()
}

/// Distinct coordinates in generation order, with the number of k values
/// mapping to each one. This does not model position rejection or RNG state.
pub fn placement_preimages(observed: f64, vertical: bool) -> Vec<(f64, u32)> {
    const DEN: u64 = 1 << 53;
    const RANGE: u64 = 32;
    let t = if vertical {
        (observed + 14.) / 28.
    } else {
        (observed.abs() - 1.) / 23.
    };
    if !(0.0..=1.0).contains(&t) {
        return vec![];
    }
    let center = (t * DEN as f64).round() as u64;
    let mut values: Vec<(f64, u32)> = Vec::new();
    for k in center.saturating_sub(RANGE)..=(center + RANGE).min(DEN - 1) {
        let mut next = || k << 11;
        let value = if vertical {
            place_entity_y(&mut next)
        } else {
            place_entity_x_abs(&mut next).copysign(observed)
        };
        let bytes = serde_json::to_vec(&value).unwrap();
        let received: f64 = serde_json::from_slice(&bytes).unwrap();
        if received.to_bits() != observed.to_bits() {
            continue;
        }
        if let Some((last, count)) = values.last_mut() {
            if last.to_bits() == value.to_bits() {
                *count += 1;
                continue;
            }
        }
        values.push((value, 1));
    }
    values
}

/// Separate hypothesis with the same stateful predictor. All decisions are
/// fixed before the first shot using only the initial PosInfo coordinates.
pub struct PlacementPredictor {
    inner: Predictor,
    positions: BTreeMap<i64, Placement>,
}

struct Placement {
    observed: (f64, f64),
    source: (f64, f64),
    counts: [usize; 2],
}

impl PlacementPredictor {
    pub fn new(replay: &Replay, start: usize, policy: Policy) -> Result<Self, String> {
        Self::with_variant(replay, start, policy, None)
    }

    /// Cartesian product across *all* initial positions, including non-shooters.
    pub fn combinations(replay: &Replay, start: usize) -> Result<usize, String> {
        Inputs::scan(replay, start)
            .pos
            .values()
            .try_fold(1usize, |n, &(x, y)| {
                let xs = placement_candidates(x, false);
                let ys = placement_candidates(y, true);
                if xs.is_empty() || ys.is_empty() {
                    return Err(format!("no placement candidates for ({x}, {y})"));
                }
                n.checked_mul(xs.len())
                    .and_then(|n| n.checked_mul(ys.len()))
                    .ok_or_else(|| "placement combination count overflows".to_owned())
            })
    }

    /// Some(i) selects one fixed assignment for the entire replay. This is
    /// for compatibility analysis only. None makes an input-only prediction.
    pub fn with_variant(
        replay: &Replay,
        start: usize,
        policy: Policy,
        mut variant: Option<usize>,
    ) -> Result<Self, String> {
        let mut inputs = Inputs::scan(replay, start);
        let mut positions = BTreeMap::new();
        for (&id, xy) in &mut inputs.pos {
            let observed = *xy;
            let x = placement_candidates(xy.0, false);
            let y = placement_candidates(xy.1, true);
            for (value, candidates) in [(&mut xy.0, &x), (&mut xy.1, &y)] {
                if let Some(index) = &mut variant {
                    if candidates.is_empty() {
                        return Err(format!("entity {id} has no placement candidates"));
                    }
                    *value = candidates[*index % candidates.len()];
                    *index /= candidates.len();
                } else if let [only] = candidates.as_slice() {
                    // For a tie or no candidate keep the observed value.
                    *value = *only;
                }
            }
            positions.insert(
                id,
                Placement {
                    observed,
                    source: *xy,
                    counts: [x.len(), y.len()],
                },
            );
        }
        if variant.unwrap_or_default() != 0 {
            return Err("placement index out of bounds".to_owned());
        }
        let inner = Predictor::from_inputs(replay, inputs, policy)?;
        Ok(Self { inner, positions })
    }

    pub fn predict(
        &mut self,
        batch: &Batch,
        tick: i64,
    ) -> Result<(Vec<Msg>, Vec<[usize; 2]>), String> {
        let mut batch = batch.clone();
        let mut counts = Vec::new();
        for shot in &mut batch.shots {
            let placement = self
                .positions
                .get(&shot.owner)
                .filter(|p| p.observed == (shot.x0, shot.y0))
                .ok_or_else(|| format!("owner {} has no matching setup position", shot.owner))?;
            (shot.x0, shot.y0) = placement.source;
            counts.push(placement.counts);
        }
        let prediction = self.inner.predict(&batch, tick);
        if !prediction.invalid.is_empty() {
            return Err("invalid predicted wire data".into());
        }
        let views = recording_views(&batch.shots, self.inner.function_mode(), &prediction.msgs)?;
        Ok((views.recorded, counts))
    }
}

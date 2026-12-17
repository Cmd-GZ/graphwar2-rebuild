//! Early Wave 1 offline shot-flight lifecycle and campaign/versus match verdict models.
//!
//! Extracted from `src/graphwar_game_state_manager.rs` so the original module contains
//! only the live 296-byte `GraphwarGameStateManager` and its native plan types.

use std::collections::VecDeque;

use crate::graphwar_game_state_manager::GraphwarGameResult;

/// Flight phase of a locally tracked trajectory.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ShotPhase {
    Idle,
    InFlight,
}

/// Victim category for a planned trajectory hit.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum KillKind {
    Soldier,
    Target,
}

/// Scheduled entity hit that lands once the trajectory reveals up to `point`.
#[derive(Debug, Clone, PartialEq)]
pub struct PlannedKill {
    /// Zero-based trajectory point index at which the hit occurs.
    pub point: usize,
    pub kind: KillKind,
    /// Soldier index when `kind == KillKind::Soldier`, or `-1` for targets.
    pub index: i64,
    /// Target entity ID when `kind == KillKind::Target`, or `-1` for soldiers.
    pub target_id: i64,
    /// Victim world position (used for spawning the hit effect).
    pub pos: (f64, f64),
}

impl PlannedKill {
    pub fn soldier(point: usize, index: i64, pos: (f64, f64)) -> Self {
        PlannedKill {
            point,
            kind: KillKind::Soldier,
            index,
            target_id: -1,
            pos,
        }
    }

    pub fn target(point: usize, target_id: i64, pos: (f64, f64)) -> Self {
        PlannedKill {
            point,
            kind: KillKind::Target,
            index: -1,
            target_id,
            pos,
        }
    }

    fn kind_index(&self) -> u8 {
        match self.kind {
            KillKind::Soldier => 0,
            KillKind::Target => 1,
        }
    }
}

/// Visual/state event emitted as a trajectory advances or finishes.
#[derive(Debug, Clone, PartialEq)]
pub enum ShotEvent {
    SoldierKilled {
        point: usize,
        index: i64,
        pos: (f64, f64),
    },
    TargetKilled {
        point: usize,
        target_id: i64,
        pos: (f64, f64),
    },
    Arrived {
        stop: (f64, f64),
    },
}

/// Result of calling `ShotLifecycle::settle`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SettleOutcome {
    /// `true` if this call settled a new turn, `false` if the shot had already settled.
    pub settled: bool,
    /// Cumulative number of settled turns.
    pub turns_used: i64,
}

/// Tracks progressive point reveal, deduplicated hit landing, and turn settlement for a fired shot.
#[derive(Debug, Clone)]
pub struct ShotLifecycle {
    phase: ShotPhase,
    total_points: usize,
    reveal: usize,
    pending: VecDeque<PlannedKill>,
    stop: (f64, f64),
    settled: bool,
    turns_used: i64,
    hit_soldiers: Vec<i64>,
    hit_targets: Vec<i64>,
    kills_landed: i64,
    targets_landed: i64,
}

impl Default for ShotLifecycle {
    fn default() -> Self {
        ShotLifecycle::new()
    }
}

impl ShotLifecycle {
    pub fn new() -> Self {
        ShotLifecycle {
            phase: ShotPhase::Idle,
            total_points: 0,
            reveal: 0,
            pending: VecDeque::new(),
            stop: (0.0, 0.0),
            settled: false,
            turns_used: 0,
            hit_soldiers: Vec::new(),
            hit_targets: Vec::new(),
            kills_landed: 0,
            targets_landed: 0,
        }
    }

    /// Resets flight state and cumulative turn count.
    pub fn reset(&mut self) {
        *self = ShotLifecycle::new();
    }

    /// Starts tracking a trajectory with `total_points`, sorting all planned hits by point index.
    pub fn begin(
        &mut self,
        total_points: usize,
        kills: Vec<PlannedKill>,
        target_kills: Vec<PlannedKill>,
        stop: (f64, f64),
        already_settled: bool,
    ) {
        self.phase = ShotPhase::InFlight;
        self.total_points = total_points;
        self.reveal = 0;
        self.stop = stop;
        self.settled = already_settled;
        self.hit_soldiers.clear();
        self.hit_targets.clear();
        self.kills_landed = 0;
        self.targets_landed = 0;
        self.pending = kills.into_iter().chain(target_kills).collect();
        self.pending
            .make_contiguous()
            .sort_by(|a, b| a.point.cmp(&b.point).then(a.kind_index().cmp(&b.kind_index())));
    }

    pub fn total_points(&self) -> usize {
        self.total_points
    }

    /// Returns `true` when fewer than 2 points exist or all points have been revealed.
    pub fn arrived(&self) -> bool {
        self.total_points < 2 || self.reveal >= self.total_points
    }

    /// Advances the revealed point count to `reveal` and returns any newly landed hits and arrival event.
    pub fn advance(&mut self, reveal: usize) -> Vec<ShotEvent> {
        let mut out = Vec::new();
        if self.phase != ShotPhase::InFlight {
            return out;
        }
        if reveal > self.reveal {
            self.reveal = reveal;
        }
        self.land_until(self.reveal, &mut out);
        if self.arrived() {
            self.reveal = self.reveal.max(self.total_points);
            self.land_until(usize::MAX, &mut out);
            self.phase = ShotPhase::Idle;
            out.push(ShotEvent::Arrived { stop: self.stop });
        }
        out
    }

    fn land_until(&mut self, upto: usize, out: &mut Vec<ShotEvent>) {
        while let Some(k) = self.pending.front() {
            if k.point > upto {
                break;
            }
            let k = self
                .pending
                .pop_front()
                .expect("front already checked non-empty");
            match k.kind {
                KillKind::Soldier => {
                    if self.hit_soldiers.contains(&k.index) {
                        continue;
                    }
                    self.hit_soldiers.push(k.index);
                    self.kills_landed += 1;
                    out.push(ShotEvent::SoldierKilled {
                        point: k.point,
                        index: k.index,
                        pos: k.pos,
                    });
                }
                KillKind::Target => {
                    if self.hit_targets.contains(&k.target_id) {
                        continue;
                    }
                    self.hit_targets.push(k.target_id);
                    self.targets_landed += 1;
                    out.push(ShotEvent::TargetKilled {
                        point: k.point,
                        target_id: k.target_id,
                        pos: k.pos,
                    });
                }
            }
        }
    }

    /// Immediately reveals all remaining points and completes flight.
    pub fn flush(&mut self) -> Vec<ShotEvent> {
        self.advance(usize::MAX)
    }

    /// Lands all remaining hits immediately without emitting `Arrived` or leaving `InFlight`.
    pub fn land_all(&mut self) -> Vec<ShotEvent> {
        let mut out = Vec::new();
        if self.phase != ShotPhase::InFlight {
            return out;
        }
        self.land_until(usize::MAX, &mut out);
        out
    }

    /// Marks the current shot as settled once and increments `turns_used`.
    pub fn settle(&mut self) -> SettleOutcome {
        if self.settled {
            return SettleOutcome {
                settled: false,
                turns_used: self.turns_used,
            };
        }
        self.settled = true;
        self.turns_used += 1;
        SettleOutcome {
            settled: true,
            turns_used: self.turns_used,
        }
    }

    /// Aborts an in-flight shot and clears unlanded hits.
    pub fn abort(&mut self) {
        self.phase = ShotPhase::Idle;
        self.pending.clear();
    }

    pub fn phase(&self) -> ShotPhase {
        self.phase
    }

    pub fn in_flight(&self) -> bool {
        self.phase == ShotPhase::InFlight
    }

    pub fn revealed(&self) -> usize {
        self.reveal
    }

    pub fn pending_count(&self) -> usize {
        self.pending.len()
    }

    pub fn pending_soldiers(&self) -> usize {
        self.pending
            .iter()
            .filter(|k| k.kind == KillKind::Soldier)
            .count()
    }

    pub fn pending_targets(&self) -> usize {
        self.pending
            .iter()
            .filter(|k| k.kind == KillKind::Target)
            .count()
    }

    pub fn kills_landed(&self) -> i64 {
        self.kills_landed
    }

    pub fn targets_landed(&self) -> i64 {
        self.targets_landed
    }

    pub fn settled(&self) -> bool {
        self.settled
    }

    pub fn turns_used(&self) -> i64 {
        self.turns_used
    }

    pub fn snapshot(&self) -> LifecycleSnapshot {
        LifecycleSnapshot {
            in_flight: self.in_flight(),
            revealed: self.reveal,
            total_points: self.total_points,
            pending: self.pending.len(),
            kills_landed: self.kills_landed,
            targets_landed: self.targets_landed,
            settled: self.settled,
            turns_used: self.turns_used,
        }
    }
}

/// Read-only state snapshot of a `ShotLifecycle`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LifecycleSnapshot {
    pub in_flight: bool,
    pub revealed: usize,
    pub total_points: usize,
    pub pending: usize,
    pub kills_landed: i64,
    pub targets_landed: i64,
    pub settled: bool,
    pub turns_used: i64,
}

/// Zero-based team index (`1` = `Team2`) to which campaign targets belong.
pub const TARGET_TEAM: i64 = 1;

/// Descriptive classification of a level's objective composition.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LevelKind {
    Versus,
    Targets,
    Both,
}

impl LevelKind {
    pub fn as_str(self) -> &'static str {
        match self {
            LevelKind::Versus => "versus",
            LevelKind::Targets => "targets",
            LevelKind::Both => "both",
        }
    }

    fn from_flags(has_targets: bool, has_opponent: bool) -> Self {
        match (has_targets, has_opponent) {
            (true, true) => LevelKind::Both,
            (true, false) => LevelKind::Targets,
            (false, _) => LevelKind::Versus,
        }
    }
}

/// Survival and turn-counter snapshot evaluated by `LevelRules`.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct MatchState {
    pub alive_team0: i64,
    pub alive_team1: i64,
    pub teams_present: Vec<i64>,
    pub targets_total: i64,
    pub targets_alive: i64,
    pub turns_used: i64,
}

impl MatchState {
    pub fn alive_of(&self, team: i64) -> i64 {
        match team {
            0 => self.alive_team0,
            1 => self.alive_team1,
            _ => 0,
        }
    }

    /// Total surviving entities for `team`, counting both soldiers and (for `TARGET_TEAM`) targets.
    pub fn survivors_of(&self, team: i64) -> i64 {
        let mut n = self.alive_of(team);
        if team == TARGET_TEAM && self.targets_total > 0 {
            n += self.targets_alive;
        }
        n
    }
}

/// Match outcome verdict computed by `LevelRules::evaluate`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Verdict {
    pub over: bool,
    pub human_won: bool,
    pub winner_team: i64,
    pub reason: &'static str,
}

/// Offline rule evaluator for campaign and versus match states.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LevelRules {
    pub kind: LevelKind,
    pub human_team: i64,
    /// Turn limit (`0` indicates no limit).
    pub turn_limit: i64,
    pub level_index: i64,
    pub targets_planned: i64,
}

impl LevelRules {
    pub fn for_campaign(
        targets_planned: i64,
        has_bot: bool,
        turn_limit: i64,
        level_index: i64,
        human_team: i64,
    ) -> Self {
        LevelRules {
            kind: LevelKind::from_flags(targets_planned > 0, has_bot),
            human_team,
            turn_limit: turn_limit.max(0),
            level_index,
            targets_planned,
        }
    }

    pub fn for_versus(human_team: i64) -> Self {
        LevelRules {
            kind: LevelKind::Versus,
            human_team,
            turn_limit: 0,
            level_index: -1,
            targets_planned: 0,
        }
    }

    pub fn for_match(
        has_targets: bool,
        has_opponent: bool,
        turn_limit: i64,
        human_team: i64,
    ) -> Self {
        LevelRules {
            kind: LevelKind::from_flags(has_targets, has_opponent),
            human_team,
            turn_limit: turn_limit.max(0),
            level_index: -1,
            targets_planned: 0,
        }
    }

    pub fn kind_name(&self) -> &'static str {
        self.kind.as_str()
    }

    pub fn has_targets(&self) -> bool {
        matches!(self.kind, LevelKind::Targets | LevelKind::Both)
    }

    pub fn has_opponent_rule(&self) -> bool {
        matches!(self.kind, LevelKind::Versus | LevelKind::Both)
    }

    /// Evaluates whether the match has ended due to team elimination or turn-limit exhaustion.
    pub fn evaluate(&self, st: &MatchState) -> Verdict {
        let mut judged: Vec<i64> = Vec::new();
        for t in &st.teams_present {
            if !judged.contains(t) {
                judged.push(*t);
            }
        }
        if st.targets_total > 0 && !judged.contains(&TARGET_TEAM) {
            judged.push(TARGET_TEAM);
        }
        if judged.is_empty() {
            return Verdict {
                over: false,
                human_won: false,
                winner_team: self.human_team,
                reason: "no_verdict",
            };
        }

        let team1_alive = st.survivors_of(0) > 0;
        let team2_alive = st.survivors_of(1) > 0;
        let wiped: Vec<i64> = judged
            .iter()
            .copied()
            .filter(|t| st.survivors_of(*t) == 0)
            .collect();
        let limit_hit = self.turn_limit > 0 && st.turns_used >= self.turn_limit;

        if wiped.is_empty() && !limit_hit {
            return Verdict {
                over: false,
                human_won: false,
                winner_team: self.human_team,
                reason: "playing",
            };
        }

        let byte =
            GraphwarGameResult::from_alive(team1_alive, team2_alive, self.turn_limit > 0) as u8;
        let winner_from_byte = match byte {
            0 => Some(0),
            1 => Some(1),
            _ => None,
        };
        let human_won =
            winner_from_byte == Some(self.human_team) && !wiped.contains(&self.human_team);
        let reason: &'static str = if wiped.contains(&0) && wiped.contains(&1) {
            "mutual_wipe"
        } else if wiped.contains(&self.human_team) {
            "own_wiped"
        } else if !wiped.is_empty() {
            let w = wiped
                .iter()
                .copied()
                .find(|t| *t != self.human_team)
                .unwrap_or(TARGET_TEAM);
            if w == TARGET_TEAM && st.alive_of(w) == 0 && st.targets_total > 0 {
                "targets_cleared"
            } else {
                "enemy_wiped"
            }
        } else {
            "turn_limit"
        };

        let winner_team = winner_from_byte.unwrap_or_else(|| {
            if self.human_team == 0 {
                1
            } else {
                0
            }
        });
        Verdict {
            over: true,
            human_won,
            winner_team,
            reason,
        }
    }
}

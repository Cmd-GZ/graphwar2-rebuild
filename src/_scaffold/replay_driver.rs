//! Engine bridge, not an original module. Playback/navigation execute the recovered
//! GraphwarReplayPlayer, with one ReplayState projection and GraphwarTickHandler.
//!
//! Windows original: backend calls player.process (0x180130033) BEFORE client.process
//! (0x18013003b). The player samples the handler counter once, emits <= that sample,
//! and never pumps. Client catch-up then ticks/pumps while the clock returns None.
//! Injection/navigation instead use the original strict < bound and forced clock tail.
//! These are different operations, not two playback state machines.
//!
//! process_frame uses Instant. drive_frame/drive_ticks are explicit deterministic
//! diagnostic clock injection; the UI does not feed its delta into production time.
//! Manager object assembly, the ReplayState view projection, and callback adapters
//! remain scaffold. They are not claimed to reproduce the original object layout.

use std::path::Path;
use crate::events::Event;
use crate::graphwar_replay_player::{GraphwarReplayPlayer, Replay, ReplayError, ReplayEvent, ReplayInjectTarget, ReplayState, TICKS_PER_SECOND};
use crate::graphwar_tick_handler::{GraphwarTickHandler, NANOS_PER_SECOND};

pub const TICK_PERIOD_NS: u64 = crate::graphwar_tick_handler::NANOS_PER_TICK as u64;
pub const MAX_FRAME_NS: u64 = 3_600_000_000_000;
pub const TICKS_PER_SECOND_I64: i64 = TICKS_PER_SECOND;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SettlementBatch {
    pub index: usize,
    pub start_tick: i64,
    pub exec_tick: i64,
    pub next_start_tick: i64,
    pub shots: usize,
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct PumpReport {
    pub frames: u32,
    pub ticks: u32,
    /// Includes the extra per-event pumps performed by original injection.
    pub pumps: u32,
    pub events: usize,
    pub kinds: Vec<String>,
    pub dirty_actors: bool,
    pub dirty_layout: bool,
    pub dirty_shot: bool,
    pub settled: Vec<usize>,
    /// Player sample; the handler counter may already have advanced this frame.
    pub tick: i64,
    pub cursor: usize,
    pub batches_settled: usize,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct DriverStats {
    pub frames: u64,
    pub ticks: u64,
    pub pumps: u64,
    pub zero_tick_frames: u64,
}

/// Read-only compatibility shape. It contains no independent playback clock/cursor.
#[derive(Debug, Clone)]
pub struct ReplayProjection {
    pub replay: Replay,
    pub state: ReplayState,
}

#[derive(Clone)]
enum ReplayClock {
    Owned(GraphwarTickHandler),
    #[cfg(feature = "gdext-bindings")]
    Shared(std::rc::Rc<std::cell::RefCell<crate::_scaffold::root_wiring::TickHandlerSlot>>),
}
impl ReplayClock {
    fn read<R>(&self, f: impl FnOnce(&GraphwarTickHandler) -> R) -> R {
        match self {
            Self::Owned(clock) => f(clock),
            #[cfg(feature = "gdext-bindings")]
            Self::Shared(slot) => f(&slot.borrow().0),
        }
    }
    fn write<R>(&mut self, f: impl FnOnce(&mut GraphwarTickHandler) -> R) -> R {
        match self {
            Self::Owned(clock) => f(clock),
            #[cfg(feature = "gdext-bindings")]
            Self::Shared(slot) => f(&mut slot.borrow_mut().0),
        }
    }
}

#[derive(Clone)]
struct ReplayHost {
    projection: ReplayProjection,
    clock: ReplayClock,
    report: PumpReport,
    stats: DriverStats,
    dispatch: Option<fn(&ReplayEvent)>,
    pump: Option<fn(Vec<Event>)>,
    /// Original file indices, in split_batches order; never inferred from equal ticks.
    batch_exec_events: Vec<usize>,
    next_dispatch: usize,
    notify_settled: bool,
}
impl ReplayHost {
    fn new(replay: Replay) -> Self {
        let state = ReplayState::new(&replay.names, &replay.soldier_owner, &replay.targets);
        // Numeric Instant representation has an arbitrary positive origin so that
        // sync_to_now can subtract a forced u32 replay duration without negative u64.
        // This value is representation only, never an epoch or replay playhead.
        let clock = GraphwarTickHandler::new(0, 1_000_000_000_000);
        Self {
            projection: ReplayProjection { replay, state }, clock: ReplayClock::Owned(clock),
            report: PumpReport::default(), stats: DriverStats::default(), dispatch: None, pump: None,
            batch_exec_events: Vec::new(), next_dispatch: 0, notify_settled: false,
        }
    }
    fn force_tick(&mut self) {
        let _tick = self.clock.write(GraphwarTickHandler::tick);
        #[cfg(feature = "gdext-bindings")]
        if let ReplayClock::Shared(slot) = &self.clock {
            if let Some(bus) = crate::_scaffold::root_wiring::kernel_bus() {
                let same_clock = bus.borrow().wiring().tick_handler()
                    .is_some_and(|registered| std::rc::Rc::ptr_eq(slot, &registered));
                if same_clock {
                    // Replay emits TickEvent/TickRequest before subscribers append
                    // LifeInfo. Preserve that order in its existing outbox/pump;
                    // per-event injection pumps without a forced tick do not run Life.
                    let life_events = bus.borrow_mut().project_life_tick(_tick);
                    self.clock.write(|clock| clock.outbox.extend(life_events));
                }
            }
        }
        self.stats.ticks += 1;
        self.report.ticks = self.report.ticks.saturating_add(1);
    }
}
impl ReplayInjectTarget for ReplayHost {
    fn dispatch_replay_event(&mut self, ev: &ReplayEvent) {
        self.projection.state.apply(ev);
        if let Some(dispatch) = self.dispatch { dispatch(ev); }
        self.report.events += 1;
        self.report.kinds.push(ev.kind.clone());
        if self.notify_settled && ev.kind == "GameStateInfo"
            && ev.get_str("game_state").as_deref() == Some("ExecutingResults")
        {
            if let Ok(batch) = self.batch_exec_events.binary_search(&self.next_dispatch) {
                self.report.settled.push(batch);
            }
        }
        self.next_dispatch += 1;
        match ev.kind.as_str() {
            "PosInfo" | "TeamInfo" | "LifeInfo" | "SoldierInfo" | "EntityRemoved" |
            "SkinGraphicsInfo" | "FaceGraphicsInfo" | "HatGraphicsInfo" | "TargetInfo" | "ColorInfo" => self.report.dirty_actors = true,
            "AddObstacle" | "ClearObstacles" | "DestroyObstacle" => self.report.dirty_layout = true,
            "FunctionPoints" => { self.report.dirty_actors = true; self.report.dirty_shot = true; }
            _ => {}
        }
    }
    fn process_replay_events(&mut self) {
        let events = self.clock.write(GraphwarTickHandler::take_outbox);
        if let Some(pump) = self.pump { pump(events); }
        self.stats.pumps += 1;
        self.report.pumps = self.report.pumps.saturating_add(1);
    }
    fn game_state_byte(&self) -> u8 {
        crate::turnstate::GameState::from_str(&self.projection.state.game_state)
            .map(|state| state.index()).unwrap_or(0)
    }
    fn tick_handler_tick(&self) -> u32 { self.clock.read(|clock| clock.current_tick) }
    fn set_tick_handler_tick(&mut self, tick: u32) { self.clock.write(|clock| clock.current_tick = tick); }
    fn tick_handler_step(&mut self) { self.force_tick(); }
    fn game_client_step(&mut self) { self.force_tick(); }
    fn sync_tick_clock(&mut self) { self.clock.write(GraphwarTickHandler::sync_to_now); }
    fn tick_handler_base_nanos(&self) -> u32 {
        self.clock.read(|clock| clock.frozen_now.map(|time| time.1).unwrap_or(NANOS_PER_SECOND))
    }
    fn freeze_tick_handler(&mut self) { self.clock.write(GraphwarTickHandler::pause); }
    fn toggle_tick_clock(&mut self) { self.clock.write(GraphwarTickHandler::toggle_pause); }
}
impl crate::graphwar_game_client::ProcessLoop for ReplayHost {
    fn time_to_tick(&mut self) -> (u64, u32) { self.clock.read(GraphwarTickHandler::get_time_to_tick) }
    fn tick(&mut self) { self.game_client_step(); }
    fn process_events(&mut self) -> usize { self.process_replay_events(); 0 }
}

/// Original injector + single view projection. No legacy ReplayPlayer clock remains.
#[derive(Clone)]
pub struct ReplayDriver {
    original: GraphwarReplayPlayer,
    host: ReplayHost,
    batches: Vec<SettlementBatch>,
    batch_note: String,
    batch_cursor: usize,
    speed: f64,
}
impl ReplayDriver {
    pub fn from_bytes(bytes: &[u8]) -> Result<Self, ReplayError> {
        let replay = Replay::parse_bytes(bytes)?;
        Ok(Self::with_replay(replay, bytes))
    }
    pub fn load(path: &Path) -> Result<Self, ReplayError> {
        let bytes = std::fs::read(path).map_err(|_| ReplayError::Io)?;
        Self::from_bytes(&bytes)
    }
    pub fn with_replay(replay: Replay, bytes: &[u8]) -> Self {
        let original = GraphwarReplayPlayer::from_events(replay.events.clone());
        let (batches, batch_note, batch_exec_events) = split_settlement_batches(bytes, &replay.events);
        let mut host = ReplayHost::new(replay);
        host.batch_exec_events = batch_exec_events;
        let mut driver = Self { original, host, batches, batch_note, batch_cursor: 0, speed: 1.0 };
        // start_client_to_replay, Windows 0x18012f096: next checkpoint, then pause.
        driver.original.go_to_next_checkpoint(&mut driver.host);
        driver.finish_action();
        driver
    }
    pub fn player(&self) -> &ReplayProjection { &self.host.projection }
    pub fn first_tick(&self) -> i64 { self.player().replay.tick_range().0 }
    pub fn last_tick(&self) -> i64 { self.player().replay.tick_range().1 }
    pub fn tick(&self) -> i64 { self.original.tick as i64 }
    pub fn clock_tick(&self) -> i64 { self.host.tick_handler_tick() as i64 }
    pub fn fractional_tick(&self) -> f64 { self.host.clock.read(GraphwarTickHandler::get_fractional_tick) }
    pub fn cursor(&self) -> usize { if self.original.started == 0 { 0 } else { self.original.cursor + 1 } }
    pub fn event_count(&self) -> usize { self.original.events.len() }
    pub fn progress(&self) -> f64 {
        ((self.tick() - self.first_tick()) as f64 / (self.last_tick() - self.first_tick()).max(1) as f64).clamp(0.0, 1.0)
    }
    /// EOF describes event exhaustion only. Original process never pauses or rewinds.
    pub fn finished(&self) -> bool { self.cursor() >= self.event_count() }
    pub fn playing(&self) -> bool { !self.original.is_paused(&self.host) }
    pub fn speed(&self) -> f64 { self.speed }
    /// Compatibility for diagnostic injected time; production Instant has no speed multiplier.
    pub fn set_speed(&mut self, speed: f64) { self.speed = if speed.is_finite() { speed.max(0.0) } else { 1.0 }; }
    pub fn stats(&self) -> DriverStats { self.host.stats }
    pub fn batches(&self) -> &[SettlementBatch] { &self.batches }
    pub fn batch_note(&self) -> &str { &self.batch_note }
    pub fn batches_settled(&self) -> usize { self.batch_cursor }
    pub fn checkpoints(&self) -> &[u32] { &self.original.checkpoints }
    pub fn clip_checkpoints(&self) -> &[u32] { &self.original.clip_checkpoints }
    pub fn get_next_clip_checkpoint(&self, tick: u32) -> Option<u32> { self.original.get_next_clip_checkpoint(tick) }
    pub fn canonical(&self) -> String { self.player().state.canonical() }
    pub fn summary(&self) -> String {
        format!("tick {}/{} (clock {}) / events {}/{} / {}", self.tick(), self.last_tick(), self.clock_tick(), self.cursor(), self.event_count(), if self.playing() { "playing" } else { "paused" })
    }
    pub fn current_batch(&self) -> i64 {
        self.batches.iter().find(|batch| self.tick() >= batch.start_tick && self.tick() <= batch.next_start_tick).map(|batch| batch.index as i64).unwrap_or(-1)
    }
    pub fn phase(&self) -> &'static str {
        if self.batches.is_empty() { return "no_batches"; }
        for batch in &self.batches {
            if self.tick() < batch.start_tick { return "before"; }
            if self.tick() < batch.exec_tick { return "calculating"; }
            if self.tick() <= batch.next_start_tick { return "executing"; }
        }
        "after"
    }
    pub fn play(&mut self) { if !self.playing() { self.original.toggle_pause(&mut self.host); } }
    pub fn pause(&mut self) { self.original.pause(&mut self.host); }
    pub fn toggle(&mut self) { self.original.toggle_pause(&mut self.host); }
    pub fn go_to_first_checkpoint(&mut self) -> bool {
        self.begin_action();
        self.host.next_dispatch = 0;
        let before = (self.tick(), self.cursor());
        self.original.go_to_first_checkpoint(&mut self.host);
        self.finish_action();
        before != (self.tick(), self.cursor())
    }
    pub fn go_to_next_checkpoint(&mut self) -> bool {
        self.begin_action();
        let before = (self.tick(), self.cursor());
        self.original.go_to_next_checkpoint(&mut self.host);
        self.finish_action();
        before != (self.tick(), self.cursor())
    }
    pub fn go_to_previous_checkpoint(&mut self) -> bool {
        self.begin_action();
        self.host.next_dispatch = 0;
        let before = (self.tick(), self.cursor());
        self.original.go_to_previous_checkpoint(&mut self.host);
        self.finish_action();
        before != (self.tick(), self.cursor())
    }
    pub fn go_to_next_tick(&mut self) {
        self.begin_action();
        self.original.go_to_next_tick(&mut self.host);
        self.finish_action();
    }
    /// Diagnostic arbitrary injection. Same original strict bound and forced tail;
    /// no independent state_at() reconstruction or invented counter/accum reset.
    pub fn seek(&mut self, tick: i64) {
        self.begin_action();
        self.host.next_dispatch = 0;
        self.host.notify_settled = false; // An explicit seek resynchronizes without settlement notifications.
        self.original.inject_events(0, tick.max(0) as u32, &mut self.host);
        self.finish_action();
    }
    pub fn step_event(&mut self) -> Option<i64> {
        let next = self.original.events.get(self.cursor()).map(|event| event.tick)?;
        self.seek(next.saturating_add(1));
        Some(self.tick())
    }
    pub fn step_back_event(&mut self) -> Option<i64> {
        let previous = self.original.events.iter().map(|event| event.tick).filter(|tick| *tick < self.tick()).max()?;
        self.seek(previous);
        Some(self.tick())
    }
    fn begin_action(&mut self) {
        self.host.report = PumpReport::default();
        self.host.next_dispatch = self.cursor();
        self.host.notify_settled = true;
    }
    fn finish_action(&mut self) {
        self.host.projection.state.tick = self.tick();
        // Original process includes equality whereas inject excludes it. The file
        // cursor, not the playhead comparison, says whether ExecutingResults ran.
        let consumed = self.cursor();
        self.batch_cursor = self.host.batch_exec_events.partition_point(|index| *index < consumed);
        self.host.report.tick = self.tick();
        self.host.report.cursor = self.cursor();
        self.host.report.batches_settled = self.batch_cursor;
    }
    /// Real original backend order: player once, then unbounded client catch-up.
    pub fn process_frame(&mut self) -> PumpReport {
        self.begin_action();
        self.host.stats.frames += 1;
        self.host.report.frames = 1;
        self.original.process(&mut self.host);
        crate::graphwar_game_client::process(&mut self.host, 0.0);
        if self.host.report.ticks == 0 { self.host.stats.zero_tick_frames += 1; }
        self.finish_action();
        self.host.report.clone()
    }
    /// Deterministic test clock injection; it does not replace the production Instant.
    pub fn drive_frame(&mut self, seconds: f64) -> PumpReport {
        let ns = if seconds.is_finite() { (seconds.max(0.0) * self.speed * 1e9).round().min(MAX_FRAME_NS as f64) as u64 } else { 0 };
        self.advance_test_clock(ns);
        self.process_frame()
    }
    fn advance_test_clock(&mut self, ns: u64) {
        self.host.clock.write(|clock| {
            let now = clock.raw_now();
            let nanos = now.1 as u64 + ns;
            clock.set_clock_override(Some((now.0 + nanos / 1_000_000_000, (nanos % 1_000_000_000) as u32)));
        });
    }
    /// Forced original next-tick injection, including while paused, not frame playback.
    pub fn drive_ticks(&mut self, count: u64) -> PumpReport {
        self.begin_action();
        for _ in 0..count {
            self.host.next_dispatch = self.cursor();
            self.original.go_to_next_tick(&mut self.host);
        }
        self.finish_action();
        self.host.report.clone()
    }
    /// Numeric clock facts for tests/diagnostics, not another playback clock.
    pub fn clock_accum_ns(&self) -> u64 { self.host.clock.read(|clock| clock.elapsed_nanos) }
    pub fn clock_base(&self) -> (u64, u32) { self.host.clock.read(|clock| (clock.base_secs, clock.base_nanos)) }
    #[cfg(feature = "gdext-bindings")]
    pub fn activate(&mut self, slot: std::rc::Rc<std::cell::RefCell<crate::_scaffold::root_wiring::TickHandlerSlot>>, dispatch: fn(&ReplayEvent), pump: fn(Vec<Event>)) {
        // The UI has already assembled its fresh original client modules. Move the
        // authoritative clock into that same slot before replaying its initial prefix.
        let replay = self.player().replay.clone();
        let batch_exec_events = self.host.batch_exec_events.clone();
        self.host = ReplayHost::new(replay);
        self.host.batch_exec_events = batch_exec_events;
        let clock = self.host.clock.read(Clone::clone);
        slot.borrow_mut().0 = clock;
        self.host.clock = ReplayClock::Shared(slot);
        self.host.dispatch = Some(dispatch);
        self.host.pump = Some(pump);
        self.original = GraphwarReplayPlayer::from_events(self.player().replay.events.clone());
        self.original.go_to_next_checkpoint(&mut self.host);
        self.finish_action();
    }
}

fn split_settlement_batches(bytes: &[u8], events: &[ReplayEvent]) -> (Vec<SettlementBatch>, String, Vec<usize>) {
    use crate::_scaffold::replaydiff;
    let parsed = match replaydiff::Replay::from_bytes(bytes) {
        Ok(replay) => replay,
        Err(error) => return (Vec::new(), format!("batch parsing unavailable: {error}"), Vec::new()),
    };
    // Both parsers preserve file order. Validate index alignment before using an
    // index from split_batches; unrecognized input does not invent a batch mapping.
    if parsed.msgs.len() != events.len() || parsed.msgs.iter().zip(events)
        .any(|(message, event)| message.tick != event.tick || message.kind != event.kind)
    {
        return (Vec::new(), "batch parser event indices differ from replay events".to_string(), Vec::new());
    }
    let windows = replaydiff::split_batches(&parsed);
    if windows.is_empty() { return (Vec::new(), "no CalculatingResults/ExecutingResults batches".to_string(), Vec::new()); }
    let last_tick = parsed.msgs.last().map(|message| message.tick).unwrap_or(0);
    let batches = windows.iter().enumerate().map(|(index, window)| {
        let exec_tick = parsed.msgs[window.end].tick;
        SettlementBatch {
            index, start_tick: parsed.msgs[window.start].tick, exec_tick,
            next_start_tick: parsed.msgs.get(window.tail_end).map(|message| message.tick).unwrap_or(last_tick).max(exec_tick),
            shots: window.shots.len(),
        }
    }).collect();
    let batch_exec_events = windows.iter().map(|window| window.end).collect();
    (batches, String::new(), batch_exec_events)
}
fn wire_index(name: &str, value: &str) -> Option<i64> {
    crate::_scaffold::protocol::WIRE_VALUE_ENUMS.iter().find(|(key, _)| *key == name)?.1.iter().position(|entry| *entry == value).map(|index| index as i64)
}
pub fn axis_index(value: &str) -> i64 { wire_index("AxisMode", value).unwrap_or(3) }
pub fn function_index(value: &str) -> i64 { wire_index("FunctionMode", value).unwrap_or(0) }
pub fn turn_index(value: &str) -> i64 { wire_index("TurnMode", value).unwrap_or(0) }
pub fn time_index(value: &str) -> i64 { wire_index("TimeMode", value).unwrap_or(5) }

#[cfg(test)]
mod tests {
    use super::*;
    fn driver() -> ReplayDriver {
        ReplayDriver::from_bytes(concat!(
            "{\"event\":{\"GameStateInfo\":{\"game_state\":\"Setup\"}},\"tick\":1}\n",
            "{\"event\":{\"ClearObstacles\":{}},\"tick\":2}\n",
            "{\"event\":{\"AddObstacle\":{\"pos_x\":1.0,\"pos_y\":2.0,\"radius\":1.0}},\"tick\":2}\n",
            "{\"event\":{\"GameStateInfo\":{\"game_state\":\"ExecutingResults\"}},\"tick\":10}\n",
            "{\"event\":{\"LifeInfo\":{\"entity_id\":9,\"alive\":false}},\"tick\":12}\n",
            "{\"event\":{\"GameStateInfo\":{\"game_state\":\"WaitingForFunctions\"}},\"tick\":20}\n",
            "{\"event\":{\"EffectInfo\":{\"effect_id\":1,\"pos_x\":0.0,\"pos_y\":0.0,\"effect_type\":\"ExplosionEffect\",\"start_tick\":21}},\"tick\":21}\n",
            "{\"event\":{\"GameStateInfo\":{\"game_state\":\"EndingGame\"}},\"tick\":40}\n"
        ).as_bytes()).unwrap()
    }
    #[test]
    fn original_load_uses_first_checkpoint_with_exclusive_prefix() {
        // Windows start_client_to_replay0x18012f096 + inject0x18018df9d/dfa1.
        let d = driver();
        assert_eq!((d.tick(), d.clock_tick(), d.cursor()), (10, 10, 3));
        assert_eq!(d.player().state.game_state, "Setup");
        assert!(!d.playing());
    }
    #[test]
    fn paused_process_still_emits_equality_without_tick_or_pump() {
        // process0x18018f1b0/1b4 includes equality and has no pause guard.
        let mut d = driver();
        let report = d.process_frame();
        assert_eq!(report.kinds, vec!["GameStateInfo"]);
        assert_eq!((report.ticks, report.pumps), (0, 0));
        assert_eq!(d.player().state.game_state, "ExecutingResults");
    }
    #[test]
    fn original_navigation_uses_two_distinct_tables() {
        let d = driver();
        assert_eq!(d.checkpoints(), &[10, 30, 40]);
        assert_eq!(d.clip_checkpoints(), &[20, 40]);
        assert_eq!(d.get_next_clip_checkpoint(20), Some(40));
    }
    #[test]
    fn previous_reinjects_prefix_and_retains_clock_accumulation() {
        // previous0x18018e9db writes cp0 only to counter; does not zero accum.
        let mut d = driver();
        d.go_to_next_checkpoint();
        let accum = d.clock_accum_ns();
        d.go_to_previous_checkpoint();
        assert_eq!((d.tick(), d.clock_tick()), (10, 10));
        assert!(d.clock_accum_ns() >= accum);
        assert_eq!(d.player().state.obstacles.len(), 1);
    }
    #[test]
    fn previous_before_first_selects_first_not_none() {
        let mut d = driver();
        d.original.tick = 0;
        d.go_to_previous_checkpoint();
        assert_eq!(d.tick(), 10);
    }
    #[test]
    fn long_frame_samples_player_before_client_catch_up() {
        // Backend0x180130033/3b: one player pass, then unbounded client catch-up.
        let mut d = driver();
        d.play();
        let report = d.drive_frame(1.5);
        assert_eq!(d.tick(), 10);
        assert!(d.clock_tick() >= 99);
        assert!(report.ticks >= 89);
        assert_eq!(report.ticks, report.pumps);
        assert!(!d.finished());
        d.drive_frame(0.0);
        assert!(d.finished());
        assert!(d.playing(), "EOF is not a pause transition in original process");
    }
    #[test]
    fn playing_at_eof_does_not_restart_or_stop() {
        let mut d = driver();
        d.go_to_next_checkpoint(); d.go_to_next_checkpoint();
        assert_eq!(d.tick(), 40);
        assert!(!d.finished(), "event at40 remains pending until normal process");
        d.process_frame();
        assert!(d.finished());
        d.play(); d.drive_frame(1.0); d.drive_frame(0.0);
        assert!(d.tick() >= 99);
        assert!(d.playing());
        assert_eq!(d.cursor(), d.event_count());
    }
    #[test]
    fn explicit_reload_creates_new_original_cursor_and_clock() {
        let mut d = driver(); d.drive_ticks(100);
        let fresh = driver();
        assert_eq!(fresh.tick(), 10); assert_eq!(fresh.cursor(), 3);
        assert!(!fresh.playing());
    }
    #[test]
    fn next_tick_is_forced_even_while_paused() {
        let mut d = driver();
        let report = d.drive_ticks(2);
        assert_eq!((d.tick(), d.clock_tick()), (12, 12));
        assert!(!d.playing());
        assert!(report.ticks >= 2);
        assert!(!d.player().state.alive.contains_key(&9));
        d.process_frame();
        assert_eq!(d.player().state.alive.get(&9), Some(&false));
    }
    #[test]
    fn zero_tick_frame_can_dispatch_events_but_does_not_pump() {
        let mut d = driver(); let report = d.drive_frame(0.0);
        assert_eq!((report.events, report.ticks, report.pumps), (1, 0, 0));
    }
    #[test]
    fn empty_injection_still_runs_final_clock_tail() {
        let mut d = driver(); d.go_to_next_checkpoint(); d.go_to_next_checkpoint(); d.process_frame();
        let cursor = d.cursor(); d.drive_ticks(3);
        assert_eq!(d.cursor(), cursor); assert_eq!(d.tick(), 43); assert_eq!(d.clock_tick(), 43);
    }
    #[test]
    fn pause_preserves_effective_time_while_injected_raw_time_advances() {
        let mut d = driver(); d.process_frame(); let tick = d.clock_tick();
        d.drive_frame(5.0); assert_eq!(d.clock_tick(), tick);
        d.play(); d.drive_frame(0.0); assert_eq!(d.clock_tick(), tick);
    }
    #[test]
    fn canonical_uses_same_state_projection_not_legacy_player() {
        let mut d = driver(); d.go_to_next_checkpoint();
        let mut expected = d.player().replay.state_at(29); expected.tick = 30;
        assert_eq!(d.canonical(), expected.canonical());
    }
    // Report regression: two complete windows end at tick5, while the initial
    // ExecutingResults at tick1 has no CalculatingResults and is not a batch.
    fn same_tick_batches() -> ReplayDriver {
        ReplayDriver::from_bytes(concat!(
            "{\"event\":{\"GameStateInfo\":{\"game_state\":\"ExecutingResults\"}},\"tick\":1}\n",
            "{\"event\":{\"GameStateInfo\":{\"game_state\":\"CalculatingResults\"}},\"tick\":2}\n",
            "{\"event\":{\"GameStateInfo\":{\"game_state\":\"ExecutingResults\"}},\"tick\":5}\n",
            "{\"event\":{\"GameStateInfo\":{\"game_state\":\"CalculatingResults\"}},\"tick\":5}\n",
            "{\"event\":{\"GameStateInfo\":{\"game_state\":\"ExecutingResults\"}},\"tick\":5}\n",
            "{\"event\":{\"GameStateInfo\":{\"game_state\":\"EndingGame\"}},\"tick\":9}\n"
        ).as_bytes()).unwrap()
    }
    #[test]
    fn process_reports_only_actual_executing_events_in_file_batch_order() {
        let mut d = same_tick_batches();
        assert!(d.process_frame().settled.is_empty(), "unmatched startup marker is not a batch");
        d.seek(5);
        assert_eq!(d.batches_settled(), 0, "strict injection excludes both tick5 boundaries");
        let report = d.process_frame();
        assert_eq!(report.settled, vec![0, 1], "inclusive ordinary process consumes both same-tick windows");
        assert_eq!(report.batches_settled, 2);
        assert_eq!(report.tick, 5);
        assert!(d.process_frame().settled.is_empty(), "consumed boundaries do not notify twice");
    }
    #[test]
    fn forced_ticks_report_real_boundaries_and_seek_only_resynchronizes() {
        let mut d = same_tick_batches();
        d.seek(5);
        assert!(d.host.report.settled.is_empty());
        let report = d.drive_ticks(1);
        assert_eq!(report.settled, vec![0, 1]);
        assert_eq!(report.batches_settled, 2);
        assert!(d.drive_ticks(0).settled.is_empty());
        d.seek(9);
        assert!(d.host.report.settled.is_empty(), "explicit seek suppresses notifications");
        assert_eq!(d.batches_settled(), 2);
        d.seek(5);
        assert_eq!(d.batches_settled(), 0, "resync follows actual cursor, not stale tick comparisons");
    }
    #[test]
    fn long_frame_reports_batches_on_the_next_actual_player_dispatch() {
        let mut d = same_tick_batches();
        d.play();
        let before_dispatch = d.drive_frame(1.5);
        assert!(before_dispatch.settled.is_empty(), "clock catch-up alone did not consume future events");
        assert_eq!(d.batches_settled(), 0);
        let dispatched = d.drive_frame(0.0);
        assert_eq!(dispatched.settled, vec![0, 1]);
        assert_eq!(dispatched.batches_settled, 2);
    }
    #[test]
    fn checkpoint_reinjection_reports_the_original_boundary_indices() {
        let mut d = same_tick_batches();
        d.go_to_next_checkpoint(); // tick5, strict prefix; both boundaries pending.
        assert!(d.host.report.settled.is_empty());
        d.go_to_next_checkpoint(); // tick9, both tick5 windows are actually dispatched.
        assert_eq!(d.host.report.settled, vec![0, 1]);
        d.go_to_previous_checkpoint(); // reinject from file0 to tick5.
        assert!(d.host.report.settled.is_empty());
        assert_eq!(d.batches_settled(), 0);
        assert_eq!(d.process_frame().settled, vec![0, 1]);
    }
    #[cfg(feature = "gdext-bindings")]
    fn shared_test_pump(events: Vec<Event>) {
        if let Some(bus) = crate::_scaffold::root_wiring::kernel_bus() {
            let queue = bus.borrow().queue();
            for event in events { queue.borrow_mut().add_event(event); }
            bus.borrow_mut().pump();
        }
    }

    #[cfg(feature = "gdext-bindings")]
    fn shared_test_dispatch(event: &ReplayEvent) {
        use crate::graphwar_remote_event_handler::{dispatch, WireEvent};
        let id = event.get_i64("entity_id").unwrap_or(0);
        match event.kind.as_str() {
            "LifeInfo" => { dispatch(&WireEvent::LifeInfo { entity_id: id, alive: event.get_bool("alive").unwrap_or(false) }); }
            "LifeQueuedDeath" => { dispatch(&WireEvent::LifeQueuedDeath { entity_id: id, tick: event.get_i64("tick").unwrap_or(0) as u32 }); }
            _ => {}
        }
    }

    #[cfg(feature = "gdext-bindings")]
    #[test]
    fn shared_replay_tick_projects_life_once_without_turning_pumps_into_ticks_or_network_requests() {
        use crate::_scaffold::root_wiring::{install_kernel_bus, uninstall_kernel_bus};
        use crate::graphwar_remote_event_handler::{dispatch, WireEvent};
        uninstall_kernel_bus();
        let bus = install_kernel_bus();
        let clock = bus.borrow().wiring().tick_handler().unwrap();
        clock.borrow_mut().0.current_tick = 59;
        let life = bus.borrow().wiring().life_manager().unwrap();
        dispatch(&WireEvent::LifeInfo { entity_id: 70001, alive: true });
        dispatch(&WireEvent::LifeQueuedDeath { entity_id: 70001, tick: 60 });
        for name in ["tick_event", "tick_request_event", "life_info_event"] { bus.borrow_mut().subscribe(name); }
        let replay = Replay::parse_bytes(b"{\"event\":{\"GameStateInfo\":{\"game_state\":\"Setup\"}},\"tick\":1}").unwrap();
        let mut host = ReplayHost::new(replay);
        host.clock = ReplayClock::Shared(clock);
        host.pump = Some(shared_test_pump);
        host.process_replay_events();
        assert_eq!(life.borrow().get_alive(70001), 1, "an injection pump is not an integer tick");
        assert_eq!((host.report.ticks, host.report.pumps), (0, 1));
        let before = bus.borrow().delivered().len();
        host.force_tick();
        assert_eq!(life.borrow().get_alive(70001), 0);
        assert_eq!(life.borrow().get_death_tick(70001), Some(60));
        assert_eq!((host.report.ticks, host.report.pumps), (1, 1), "projection adds no artificial pump");
        host.process_replay_events();
        assert_eq!(&bus.borrow().delivered()[before..], &[Event::TickEvent, Event::TickRequest, Event::LifeInfo]);
        assert_eq!(bus.borrow_mut().take_tick_requests(), 0, "offline replay never sends live TickRequest messages");
        assert_eq!((host.report.ticks, host.report.pumps), (1, 2));
        host.process_replay_events();
        assert_eq!(life.borrow().get_death_tick(70001), Some(60));
        assert_eq!(host.report.ticks, 1);
        uninstall_kernel_bus();
    }

    #[cfg(feature = "gdext-bindings")]
    #[test]
    fn shared_replay_life_projection_preserves_player_before_client_and_all_report_counts() {
        use crate::_scaffold::root_wiring::{install_kernel_bus, uninstall_kernel_bus};
        let bytes = concat!(
            "{\"event\":{\"LifeInfo\":{\"entity_id\":70001,\"alive\":true}},\"tick\":1}\n",
            "{\"event\":{\"GameStateInfo\":{\"game_state\":\"ExecutingResults\"}},\"tick\":2}\n",
            "{\"event\":{\"LifeQueuedDeath\":{\"entity_id\":70001,\"tick\":4}},\"tick\":2}\n",
            "{\"event\":{\"GameStateInfo\":{\"game_state\":\"EndingGame\"}},\"tick\":8}\n"
        ).as_bytes();
        uninstall_kernel_bus();
        let bus = install_kernel_bus();
        let clock = bus.borrow().wiring().tick_handler().unwrap();
        let mut reference = ReplayDriver::from_bytes(bytes).unwrap();
        let mut shared = ReplayDriver::from_bytes(bytes).unwrap();
        shared.activate(clock, shared_test_dispatch, shared_test_pump);
        let life = bus.borrow().wiring().life_manager().unwrap();
        assert_eq!(shared.process_frame(), reference.process_frame());
        assert_eq!(life.borrow().get_alive(70001), 1);
        assert_eq!(life.borrow().get_death_tick(70001), None);
        let first = shared.drive_ticks(1);
        assert_eq!(first, reference.drive_ticks(1), "per-event pumps and forced ticks keep their original report meaning");
        assert_eq!(shared.clock_tick(), 3);
        assert_eq!(life.borrow().get_alive(70001), 1);
        let due = shared.drive_ticks(1);
        assert_eq!(due, reference.drive_ticks(1));
        assert_eq!(shared.clock_tick(), 4);
        assert_eq!(life.borrow().get_alive(70001), 0);
        assert_eq!(life.borrow().get_death_tick(70001), Some(4));
        assert_eq!(shared.stats(), reference.stats());
        uninstall_kernel_bus();
    }

    #[cfg(feature = "gdext-bindings")]
    #[test]
    fn a_foreign_shared_replay_clock_cannot_commit_the_active_sessions_life_bucket() {
        use crate::_scaffold::root_wiring::{install_kernel_bus, uninstall_kernel_bus, TickHandlerSlot};
        use crate::graphwar_remote_event_handler::{dispatch, WireEvent};
        uninstall_kernel_bus();
        let bus = install_kernel_bus();
        let life = bus.borrow().wiring().life_manager().unwrap();
        dispatch(&WireEvent::LifeInfo { entity_id: 70001, alive: true });
        dispatch(&WireEvent::LifeQueuedDeath { entity_id: 70001, tick: 1 });
        let clock = std::rc::Rc::new(std::cell::RefCell::new(TickHandlerSlot(GraphwarTickHandler::new(0, 0))));
        let replay = Replay::parse_bytes(b"{\"event\":{\"GameStateInfo\":{\"game_state\":\"Setup\"}},\"tick\":1}").unwrap();
        let mut host = ReplayHost::new(replay);
        host.clock = ReplayClock::Shared(clock);
        host.force_tick();
        assert_eq!(life.borrow().get_alive(70001), 1);
        assert_eq!(life.borrow().get_death_tick(70001), None);
        assert_eq!(host.clock.write(GraphwarTickHandler::take_outbox), vec![Event::TickEvent]);
        uninstall_kernel_bus();
    }

    #[test]
    fn parser_misalignment_does_not_guess_settlement_indices() {
        let replay = Replay::parse_bytes(b"{\"event\":{\"GameNameInfo\":{\"game_name\":\"different\"}},\"tick\":1}").unwrap();
        let text = b"{\"event\":{\"GameStateInfo\":{\"game_state\":\"CalculatingResults\"}},\"tick\":1}\n{\"event\":{\"GameStateInfo\":{\"game_state\":\"ExecutingResults\"}},\"tick\":2}";
        let (batches, note, indices) = split_settlement_batches(text, &replay.events);
        assert!(batches.is_empty() && indices.is_empty());
        assert!(note.contains("indices differ"));
    }
    #[test]
    fn native_period_and_mode_indices_keep_external_enum_contract() {
        assert_eq!(TICK_PERIOD_NS, 16_666_666);
        assert_eq!(axis_index("EveryUnit"), 3); assert_eq!(function_index("DiffEqFunction"), 1);
        assert_eq!(turn_index("SimultaneousTurns"), 1); assert_eq!(time_index("TimerInf"), 5);
    }
    #[test]
    fn unknown_mode_fallbacks_keep_prior_compatibility() {
        assert_eq!(axis_index("?"), 3); assert_eq!(function_index("?"), 0);
        assert_eq!(turn_index("?"), 0); assert_eq!(time_index("?"), 5);
    }
}

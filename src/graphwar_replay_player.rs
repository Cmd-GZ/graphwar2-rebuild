//! Replay event playback and checkpoint navigation controller.
//! Feeds recorded `EventInfo` streams into a live or simulated client and handles pause, single-tick step, and checkpoint seeks.

pub use crate::_scaffold::replay::*;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_replay_player::*;

use crate::graphwar_game_recorder::EventInfo;

/// State discriminant threshold (`Connecting = 0`, `Setup = 1`) below which `inject_events`
/// updates the tick counter directly instead of stepping the simulation tick-by-tick.
pub const GAME_STATE_GATE_LIMIT: u8 = 2;

/// Drives replay playback over an ordered `EventInfo` vector and sorted checkpoint tables.
#[derive(Debug, Clone, Default)]
#[repr(C)]
pub struct GraphwarReplayPlayer {
    /// Index of the most recently dispatched event, or `None` before playback starts.
    pub cursor: Option<usize>,
    /// Recorded replay events in file order.
    pub events: Vec<EventInfo>,
    /// Sorted, deduplicated standard navigation checkpoints (`ExecutingResults`, `Explosion + 9`, and final event tick).
    pub checkpoints: Vec<u32>,
    /// Sorted, deduplicated clip checkpoints (`WaitingForFunctions` and final event tick).
    pub clip_checkpoints: Vec<u32>,
    /// Current playback tick used for checkpoint binary searches.
    pub tick: u32,
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    use core::mem::{offset_of, size_of};
    assert!(size_of::<GraphwarReplayPlayer>() == 96);
    assert!(size_of::<Option<GraphwarReplayPlayer>>() == 96);
    assert!(offset_of!(GraphwarReplayPlayer, cursor) == 0);
    assert!(offset_of!(GraphwarReplayPlayer, events) == 16);
    assert!(offset_of!(GraphwarReplayPlayer, checkpoints) == 40);
    assert!(offset_of!(GraphwarReplayPlayer, clip_checkpoints) == 64);
    assert!(offset_of!(GraphwarReplayPlayer, tick) == 88);
};

impl GraphwarReplayPlayer {
    pub(crate) fn next_index(&self) -> usize {
        self.cursor.map_or(0, |i| i.wrapping_add(1))
    }

    /// Builds a replay player and precomputes the standard and clip checkpoint lists from `events`.
    pub fn new(events: Vec<EventInfo>) -> Self {
        let mut checkpoints = Vec::new();
        let mut clip_checkpoints = Vec::new();
        use crate::graphwar_effect_manager::EffectType;
        use crate::graphwar_event::GraphwarEvent;
        use crate::graphwar_game_state_manager::GraphwarGameState as GameState;
        for ev in &events {
            match &ev.event {
                GraphwarEvent::GameStateInfo(e) => match e.game_state {
                    GameState::ExecutingResults => checkpoints.push(ev.tick),
                    GameState::WaitingForFunctions => clip_checkpoints.push(ev.tick),
                    _ => {}
                },
                GraphwarEvent::EffectInfo(e) if e.effect_type == EffectType::Explosion => {
                    checkpoints.push(e.start_tick.wrapping_add(9));
                }
                _ => {}
            }
        }
        // Append the tick of the final event in file order to both checkpoint tables.
        if let Some(last) = events.last() {
            checkpoints.push(last.tick);
            clip_checkpoints.push(last.tick);
        }
        checkpoints.sort_unstable();
        checkpoints.dedup();
        clip_checkpoints.sort_unstable();
        clip_checkpoints.dedup();
        Self {
            events,
            checkpoints,
            clip_checkpoints,
            ..Self::default()
        }
    }

    /// Returns the first clip checkpoint strictly greater than `current`.
    pub fn get_next_clip_checkpoint(&self, current: u32) -> Option<u32> {
        let clips = &self.clip_checkpoints;
        clips
            .get(clips.partition_point(|&tick| tick <= current))
            .copied()
    }

    // Updates cursor before cloning and delivering the event to the target.
    fn dispatch<T: ReplayInjectTarget>(&mut self, index: usize, target: &mut T) {
        self.cursor = Some(index);
        #[cfg(all(test, not(feature = "player-build")))]
        crate::_scaffold::replay::player_truth::observe(self, target);
        target.dispatch_replay_event(&self.events[index]);
    }

    /// Advances normal playback by dispatching all consecutive unconsumed events with `event.tick <= captured_tick`.
    pub fn process<T: ReplayInjectTarget>(&mut self, target: &mut T) {
        let captured_tick = target.tick_handler_tick();
        let mut i = self.next_index();
        while i < self.events.len() {
            if self.events[i].tick > captured_tick {
                break;
            }
            self.dispatch(i, target);
            i += 1;
        }
        self.tick = captured_tick;
    }

    /// Seeks from event 0 to the first checkpoint (or tick 0 if empty) and pauses playback.
    pub fn go_to_first_checkpoint<T: ReplayInjectTarget>(&mut self, target: &mut T) {
        let tick = self.checkpoints.first().copied().unwrap_or(0);
        target.set_tick_handler_tick(tick);
        self.inject_events(0, tick, target);
        self.freeze_tick_clock_if_running(target);
    }

    /// Seeks from event 0 to the checkpoint immediately preceding `self.tick` (clamping to the first checkpoint) and pauses.
    pub fn go_to_previous_checkpoint<T: ReplayInjectTarget>(&mut self, target: &mut T) {
        let idx = self
            .checkpoints
            .partition_point(|&c| c < self.tick)
            .saturating_sub(1);
        if let Some(&until) = self.checkpoints.get(idx) {
            // Reset the tick counter to the initial checkpoint before re-injecting from event 0.
            target.set_tick_handler_tick(self.checkpoints[0]);
            self.inject_events(0, until, target);
        }
        self.freeze_tick_clock_if_running(target);
    }

    /// Seeks forward from the next unconsumed event to the first checkpoint strictly greater than `self.tick`, then pauses.
    pub fn go_to_next_checkpoint<T: ReplayInjectTarget>(&mut self, target: &mut T) {
        let idx = self.checkpoints.partition_point(|&c| c <= self.tick);
        if let Some(&until) = self.checkpoints.get(idx) {
            let from = self.next_index();
            self.inject_events(from, until, target);
        }
        self.freeze_tick_clock_if_running(target);
    }

    /// Injects consecutive events starting at `from` with `event.tick < until_tick`, stepping and pumping
    /// the simulation clock up to `until_tick` and synchronizing the tick clock afterward.
    pub fn inject_events<T: ReplayInjectTarget>(
        &mut self,
        from: usize,
        until_tick: u32,
        target: &mut T,
    ) {
        let mut i = from;
        while i < self.events.len() {
            let tick = self.events[i].tick;
            if tick >= until_tick {
                break;
            }
            self.dispatch(i, target);
            target.process_replay_events();
            if target.game_state_byte() < GAME_STATE_GATE_LIMIT {
                target.set_tick_handler_tick(tick);
            } else {
                while target.tick_handler_tick() < tick {
                    target.tick_handler_step();
                    target.process_replay_events();
                }
            }
            self.tick = tick;
            i += 1;
        }
        while target.tick_handler_tick() < until_tick {
            target.game_client_step();
            target.process_replay_events();
        }
        self.tick = until_tick;
        target.sync_tick_clock();
    }

    /// Advances playback by a single tick without changing the pause state.
    pub fn go_to_next_tick<T: ReplayInjectTarget>(&mut self, target: &mut T) {
        let from = self.next_index();
        self.inject_events(from, self.tick.wrapping_add(1), target);
    }

    /// Toggles the pause state of the target's tick clock.
    pub fn toggle_pause<T: ReplayInjectTarget>(&self, target: &mut T) {
        target.toggle_tick_clock();
    }

    /// Freezes the tick clock if it is currently running.
    pub fn pause<T: ReplayInjectTarget>(&self, target: &mut T) {
        self.freeze_tick_clock_if_running(target);
    }

    /// Returns `true` when the tick handler's freeze timestamp is active.
    pub fn is_paused<T: ReplayInjectTarget>(&self, target: &T) -> bool {
        target.tick_handler_base_nanos() != crate::graphwar_tick_handler::NANOS_PER_SECOND
    }

    fn freeze_tick_clock_if_running<T: ReplayInjectTarget>(&self, target: &mut T) {
        if target.tick_handler_base_nanos() == crate::graphwar_tick_handler::NANOS_PER_SECOND {
            target.freeze_tick_handler();
        }
    }
}

/// Target interface driven by [`GraphwarReplayPlayer`] during playback and checkpoint seeks.
pub trait ReplayInjectTarget {
    /// Dispatches a recorded server event without pumping the local event handler.
    fn dispatch_replay_event(&mut self, ev: &EventInfo);
    /// Pumps queued local events through the client event handler.
    fn process_replay_events(&mut self);
    /// Returns the current `GraphwarGameState` discriminant byte.
    fn game_state_byte(&self) -> u8;
    /// Returns the current simulation tick without sampling the wall clock.
    fn tick_handler_tick(&self) -> u32;
    /// Sets the tick counter directly without modifying accumulated duration or clock base.
    fn set_tick_handler_tick(&mut self, tick: u32);
    /// Advances the tick handler by one tick regardless of pause state without pumping events.
    fn tick_handler_step(&mut self);
    /// Runs a single game client simulation step during seek catch-up.
    fn game_client_step(&mut self);
    /// Re-anchors the clock base to the current monotonic time while preserving pause state.
    fn sync_tick_clock(&mut self);
    /// Returns the pause sentinel nanos (`NANOS_PER_SECOND` when unpaused).
    fn tick_handler_base_nanos(&self) -> u32;
    /// Freezes the tick handler at the current monotonic instant.
    fn freeze_tick_handler(&mut self);
    /// Toggles pause state while preserving sub-tick phase across pause intervals.
    fn toggle_tick_clock(&mut self);
}

impl ReplayInjectTarget for crate::graphwar_game_client::GraphwarGameClient {
    fn dispatch_replay_event(&mut self, ev: &EventInfo) {
        self.inject_event(ev.event.clone());
    }

    fn process_replay_events(&mut self) {
        self.process_events();
    }

    fn game_state_byte(&self) -> u8 {
        self.get_module::<crate::graphwar_game_state_manager::GraphwarGameStateManager>()
            .borrow()
            .game_state() as u8
    }

    fn tick_handler_tick(&self) -> u32 {
        self.get_module::<crate::graphwar_tick_handler::GraphwarTickHandler>()
            .borrow()
            .current_tick()
    }

    fn set_tick_handler_tick(&mut self, tick: u32) {
        self.get_module::<crate::graphwar_tick_handler::GraphwarTickHandler>()
            .borrow_mut()
            .set_tick(tick);
    }

    fn tick_handler_step(&mut self) {
        self.get_module::<crate::graphwar_tick_handler::GraphwarTickHandler>()
            .borrow_mut()
            .tick();
    }

    fn game_client_step(&mut self) {
        self.tick();
    }

    fn sync_tick_clock(&mut self) {
        self.get_module::<crate::graphwar_tick_handler::GraphwarTickHandler>()
            .borrow_mut()
            .sync_to_now();
    }

    fn tick_handler_base_nanos(&self) -> u32 {
        let tick = self.get_module::<crate::graphwar_tick_handler::GraphwarTickHandler>();
        let clock = tick.borrow();
        clock
            .frozen_now
            .map_or(crate::graphwar_tick_handler::NANOS_PER_SECOND, |now| {
                now.saturating_duration_since(clock.base).subsec_nanos()
            })
    }

    fn freeze_tick_handler(&mut self) {
        self.get_module::<crate::graphwar_tick_handler::GraphwarTickHandler>()
            .borrow_mut()
            .pause();
    }

    fn toggle_tick_clock(&mut self) {
        self.get_module::<crate::graphwar_tick_handler::GraphwarTickHandler>()
            .borrow_mut()
            .toggle_pause();
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_replay_player__replay_player_orig_tests.rs"]
mod replay_player_orig_tests;

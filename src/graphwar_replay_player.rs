//! Replay recorded server events on a game client and navigate checkpoints.

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::replay::*;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_replay_player::*;

use crate::graphwar_game_client::GraphwarGameClient;
use crate::graphwar_game_recorder::EventInfo;
use crate::graphwar_game_state_manager::GraphwarGameStateManager;
use crate::graphwar_tick_handler::GraphwarTickHandler;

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
            let tick = last.tick;
            checkpoints.push(tick);
            clip_checkpoints.push(tick);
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
        let idx = match clips.binary_search(&current) {
            Ok(index) => index + 1,
            Err(index) => index,
        };
        clips.get(idx).copied()
    }

    fn dispatch(&mut self, index: usize, client: &mut GraphwarGameClient) {
        self.cursor = Some(index);
        #[cfg(all(test, not(feature = "player-build")))]
        crate::_scaffold::replay::player_truth::observe(self, client);
        #[cfg(not(feature = "player-build"))]
        if let Some(probe) = crate::_scaffold::replay::probe::observer(client) {
            probe.delivery(&self.events[index]);
        }
        client.inject_event(self.events[index].event.clone());
    }

    /// Dispatch all consecutive events due at the start of this frame.
    pub fn process(&mut self, client: &mut GraphwarGameClient) {
        let clock = client.get_module::<GraphwarTickHandler>();
        let tick = clock.borrow().current_tick();
        let mut i = self.next_index();
        while i < self.events.len() && self.events[i].tick <= tick {
            self.dispatch(i, client);
            i += 1;
        }
        self.tick = tick;
    }

    pub fn go_to_first_checkpoint(&mut self, client: &mut GraphwarGameClient) {
        let clock = client.get_module::<GraphwarTickHandler>();
        let tick = self.checkpoints.first().copied().unwrap_or(0);
        clock.borrow_mut().set_tick(tick);
        self.inject_events(0, tick, client);
        if !clock.borrow().is_paused() {
            clock.borrow_mut().pause();
        }
    }

    pub fn go_to_previous_checkpoint(&mut self, client: &mut GraphwarGameClient) {
        let clock = client.get_module::<GraphwarTickHandler>();
        let idx = self
            .checkpoints
            .binary_search(&self.tick)
            .unwrap_or_else(|index| index)
            .saturating_sub(1);
        if let Some(&until) = self.checkpoints.get(idx) {
            clock.borrow_mut().set_tick(self.checkpoints[0]);
            self.inject_events(0, until, client);
        }
        if !clock.borrow().is_paused() {
            clock.borrow_mut().pause();
        }
    }

    pub fn go_to_next_checkpoint(&mut self, client: &mut GraphwarGameClient) {
        let idx = match self.checkpoints.binary_search(&self.tick) {
            Ok(index) => index + 1,
            Err(index) => index,
        };
        if let Some(&until) = self.checkpoints.get(idx) {
            self.inject_events(self.next_index(), until, client);
        }
        let clock = client.get_module::<GraphwarTickHandler>();
        if !clock.borrow().is_paused() {
            clock.borrow_mut().pause();
        }
    }

    /// Deliver events strictly before the target and advance the client up to it.
    pub fn inject_events(
        &mut self,
        from: usize,
        until_tick: u32,
        client: &mut GraphwarGameClient,
    ) {
        let clock = client.get_module::<GraphwarTickHandler>();
        let state = client.get_module::<GraphwarGameStateManager>();
        let mut i = from;
        while i < self.events.len() {
            let tick = self.events[i].tick;
            if tick >= until_tick {
                break;
            }
            self.dispatch(i, client);
            client.process_events();
            if (state.borrow().game_state() as u8) < GAME_STATE_GATE_LIMIT {
                clock.borrow_mut().set_tick(tick);
            } else {
                while clock.borrow().current_tick() < tick {
                    client.tick();
                    client.process_events();
                }
            }
            self.tick = tick;
            i += 1;
        }
        while clock.borrow().current_tick() < until_tick {
            client.tick();
            client.process_events();
        }
        self.tick = until_tick;
        clock.borrow_mut().sync_to_now();
    }

    /// Advance a single tick without changing the pause state.
    pub fn go_to_next_tick(&mut self, client: &mut GraphwarGameClient) {
        self.inject_events(self.next_index(), self.tick.wrapping_add(1), client);
    }

    pub fn toggle_pause(&self, client: &GraphwarGameClient) {
        let clock = client.get_module::<GraphwarTickHandler>();
        clock.borrow_mut().toggle_pause();
    }

    pub fn pause(&self, client: &GraphwarGameClient) {
        let clock = client.get_module::<GraphwarTickHandler>();
        if !clock.borrow().is_paused() {
            clock.borrow_mut().pause();
        }
    }

    pub fn is_paused(&self, client: &GraphwarGameClient) -> bool {
        client.get_module::<GraphwarTickHandler>().borrow().is_paused()
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_replay_player__replay_player_orig_tests.rs"]
mod replay_player_orig_tests;

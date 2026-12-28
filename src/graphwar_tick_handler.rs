//! Fixed-step 60 Hz simulation clock (`GraphwarTickHandler`), monotonic sub-tick
//! interpolation and periodic `TickRequest` scheduling.

use std::cell::RefCell;
use std::rc::{Rc, Weak};
use std::time::{Duration, Instant};

use crate::graphwar_event::{self as ge, GraphwarEvent};
#[cfg(not(feature = "player-build"))]
use crate::graphwar_event::Event;
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::weak_caller::WeakCaller;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::{
    re_meta::graphwar_tick_handler::*,
    server::{tick_at, TICKS_PER_SECOND},
    turnstate::{end_of_turn_tick, end_of_turn_tick_wire, turn_duration_ticks},
};

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_tick_handler__tests.rs"]
mod tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_tick_handler__end_of_turn_tests.rs"]
mod end_of_turn_tests;

/// Event name subscribed to by [`GraphwarTickHandler::new`].
pub const SUBSCRIPTION: &str = "connected_to_server_event";

/// Duration of one simulation tick in nanoseconds (`1_000_000_000 / 60` truncated toward zero).
pub const NANOS_PER_TICK: u32 = 16_666_666;

/// Number of nanoseconds in one second.
pub const NANOS_PER_SECOND: u32 = 1_000_000_000;

/// Interval in ticks between periodic `TickRequest` sync messages.
pub const TICKS_PER_REQUEST: u32 = 60;

#[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
/// Returns the duration of one simulation tick in seconds (`16_666_666 / 1e9`).
pub fn tick_seconds() -> f64 {
    TICK.as_secs_f64()
}

/// Monotonic 60 Hz simulation clock driving client, server, and replay tick events.
#[repr(C)]
#[derive(Debug, Clone)]
pub struct GraphwarTickHandler {
    pub base: Instant,
    pub elapsed: Duration,
    pub frozen_now: Option<Instant>,
    weak_self: Weak<RefCell<Self>>,
    queue: Rc<RefCell<GraphwarEventQueue>>,
    pub current_tick: u32,
}

const TICK: Duration = Duration::from_nanos(NANOS_PER_TICK as u64);

/// Creates a standalone clock backed by a private outbound event queue.
impl Default for GraphwarTickHandler {
    fn default() -> Self {
        Self::with_queue(Weak::new(), Rc::default())
    }
}

#[cfg(all(test, not(feature = "player-build")))]
use crate::_scaffold::replay::{
    player_truth::read_clock,
    probe::{observe_clock, ClockOp},
};

#[cfg(any(not(test), feature = "player-build"))]
fn read_clock() -> Instant {
    Instant::now()
}

impl GraphwarTickHandler {
    fn with_queue(weak_self: Weak<RefCell<Self>>, queue: Rc<RefCell<GraphwarEventQueue>>) -> Self {
        Self {
            base: read_clock(),
            elapsed: Duration::ZERO,
            frozen_now: None,
            weak_self,
            queue,
            current_tick: 0,
        }
    }

    /// Creates a shared tick handler wired to `queue` and subscribed to `connected_to_server_event`.
    pub fn new(
        handler: &mut GraphwarEventHandler,
        queue: Rc<RefCell<GraphwarEventQueue>>,
    ) -> Rc<RefCell<Self>> {
        let tick = Rc::new_cyclic(|weak| RefCell::new(Self::with_queue(weak.clone(), queue)));
        let connected = tick.borrow().weak_self.clone();
        handler.subscribe_to_event(
            SUBSCRIPTION,
            Box::new(move |event| {
                WeakCaller::call(
                    connected.clone(),
                    |tick, _| tick.handle_connected_to_server_event(),
                    event,
                );
            }),
        );
        tick
    }

    pub fn accum(&self) -> (u64, u32) {
        (self.elapsed.as_secs(), self.elapsed.subsec_nanos())
    }

    pub fn now(&self) -> Instant {
        self.frozen_now.unwrap_or_else(read_clock)
    }

    /// Freezes the clock at `base + duration` for deterministic frame and virtual-clock stepping.
    pub fn set_elapsed_time(&mut self, duration: Duration) {
        self.frozen_now = Some(self.base + duration);
    }

    pub fn clear_now(&mut self) {
        self.frozen_now = None;
    }

    pub fn is_paused(&self) -> bool {
        self.frozen_now.is_some()
    }

    pub fn pause(&mut self) {
        #[cfg(all(test, not(feature = "player-build")))]
        observe_clock(&self.queue, ClockOp::Freeze);
        self.frozen_now.get_or_insert_with(read_clock);
    }

    pub fn toggle_pause(&mut self) {
        #[cfg(all(test, not(feature = "player-build")))]
        observe_clock(&self.queue, ClockOp::Toggle);
        self.frozen_now = match self.frozen_now {
            Some(frozen) => {
                self.base += read_clock() - frozen;
                None
            }
            None => Some(read_clock()),
        };
    }

    pub fn sync_to_now(&mut self) {
        #[cfg(all(test, not(feature = "player-build")))]
        observe_clock(&self.queue, ClockOp::Sync(self.current_tick));
        self.base = read_clock() - self.elapsed;
        if self.is_paused() {
            self.frozen_now = Some(read_clock());
        }
    }

    /// Advances the accumulated duration by one tick, increments `current_tick` with wrapping,
    /// enqueues `TickEvent`, and enqueues `TickRequest` every 60 ticks.
    pub fn tick(&mut self) {
        self.elapsed += TICK;
        self.current_tick = self.current_tick.wrapping_add(1);
        self.queue
            .borrow_mut()
            .add_event(GraphwarEvent::Tick(ge::TickEvent {
                current_tick: self.current_tick,
            }));
        if self.current_tick % TICKS_PER_REQUEST == 0 {
            self.queue
                .borrow_mut()
                .add_event(GraphwarEvent::TickRequest(ge::TickRequestEvent {}));
        }
    }

    /// Returns `current_tick` plus the sub-tick elapsed fraction `((now - base) - elapsed) / TICK`.
    pub fn get_fractional_tick(&self) -> f64 {
        let remainder = self.now() - self.base - self.elapsed;
        self.current_tick as f64 + remainder.as_secs_f64() / TICK.as_secs_f64()
    }

    /// Returns the remaining duration until the next tick deadline, or `None` once overdue.
    pub fn get_time_to_tick(&self) -> Option<Duration> {
        let elapsed = self.now() - self.base;
        (self.elapsed + TICK).checked_sub(elapsed)
    }

    /// Returns whether the next tick deadline has elapsed.
    pub fn should_tick(&self) -> bool {
        self.get_time_to_tick().is_none()
    }

    pub fn set_tick(&mut self, tick: u32) {
        #[cfg(all(test, not(feature = "player-build")))]
        observe_clock(&self.queue, ClockOp::SetTick(tick));
        self.current_tick = tick;
    }

    #[cfg(all(test, not(feature = "player-build")))]
    pub fn current_tick(&self) -> u32 {
        observe_clock(&self.queue, ClockOp::Read);
        self.current_tick
    }

    #[cfg(any(not(test), feature = "player-build"))]
    pub const fn current_tick(&self) -> u32 {
        self.current_tick
    }

    /// Enqueues an immediate `TickRequest` upon connecting to a server.
    pub fn handle_connected_to_server_event(&mut self) {
        self.queue
            .borrow_mut()
            .add_event(GraphwarEvent::TickRequest(ge::TickRequestEvent {}));
    }

    #[cfg(not(feature = "player-build"))]
    /// Drains outbound event discriminants from a standalone (unshared) tick handler queue.
    pub fn take_outbox(&mut self) -> Vec<Event> {
        assert_eq!(self.weak_self.strong_count(), 0, "shared tick queue");
        self.queue.borrow_mut().drain_tags()
    }

    #[cfg(not(feature = "player-build"))]
    pub fn outbox_len(&self) -> usize {
        self.queue.borrow().len()
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_tick_handler__handler_tests.rs"]
mod handler_tests;

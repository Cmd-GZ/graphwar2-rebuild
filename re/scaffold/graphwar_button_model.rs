//! Offline model of the button clock and subscriber data.

use crate::graphwar_button::LONG_PRESS_HOLD_NANOS;

/// Nanoseconds per second (`1_000_000_000`), also used as the `Option<Instant>::None` sentinel.
pub const NANOS_PER_SEC: u32 = 1_000_000_000;

/// Deterministic timestamp representation matching `Option<Instant>` sentinel semantics for headless tests.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Stamp {
    pub secs: u64,
    pub nanos: u32,
}

impl Stamp {
    /// Sentinel value (`1_000_000_000` ns) indicating no active press.
    pub const RELEASED_NANOS: u32 = NANOS_PER_SEC;

    /// Initial unpressed timestamp state.
    pub const NONE: Stamp = Stamp {
        secs: 0,
        nanos: Self::RELEASED_NANOS,
    };

    pub const fn now(secs: u64, nanos: u32) -> Stamp {
        Stamp { secs, nanos }
    }

    pub const fn is_pressed(self) -> bool {
        self.nanos != Self::RELEASED_NANOS
    }

    /// Marks the timestamp as released while preserving `secs`.
    pub const fn released(self) -> Stamp {
        Stamp {
            secs: self.secs,
            nanos: Self::RELEASED_NANOS,
        }
    }
}

/// Observable side effects emitted during a press or release transition.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Effect {
    RecordPress(Stamp),
    StartAnimation(Stamp),
    StopAnimation,
    QueueRedraw,
}

/// Pure-Rust state projection of `GraphwarButton` for engine-independent behavioral tests.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ButtonState {
    pub animation_linked: bool,
    pub press: Stamp,
    pub hold: Stamp,
    pub input_text: String,
    pub long_press_input_text: String,
    pub subscribers: usize,
}

impl ButtonState {
    pub fn new() -> ButtonState {
        ButtonState {
            animation_linked: false,
            press: Stamp::NONE,
            hold: Stamp {
                secs: 0,
                nanos: LONG_PRESS_HOLD_NANOS,
            },
            input_text: String::new(),
            long_press_input_text: String::new(),
            subscribers: 0,
        }
    }

    /// Records the button press timestamp and starts any linked long-press animation.
    pub fn button_down(&mut self, now: Stamp, again: Stamp) -> Vec<Effect> {
        self.button_down_with_clock(now, || again)
    }

    /// Variant accepting a lazy second clock read that executes only when an animation node is linked.
    pub fn button_down_with_clock(
        &mut self,
        now: Stamp,
        again: impl FnOnce() -> Stamp,
    ) -> Vec<Effect> {
        self.press = now;
        let mut out = vec![Effect::RecordPress(now)];
        if self.animation_linked {
            out.push(Effect::StartAnimation(again()));
            out.push(Effect::QueueRedraw);
        }
        out
    }

    /// Clears the press timestamp and stops any linked long-press animation.
    pub fn button_up(&mut self) -> Vec<Effect> {
        self.press = self.press.released();
        let mut out = Vec::new();
        if self.animation_linked {
            out.push(Effect::StopAnimation);
            out.push(Effect::QueueRedraw);
        }
        out
    }

    /// Consumes an active press once when `long_press_input_text` is non-empty, returning it if subscribers exist.
    pub fn process(&mut self) -> Option<&str> {
        if self.long_press_input_text.is_empty() {
            return None;
        }
        if !self.press.is_pressed() {
            return None;
        }
        self.press = self.press.released();
        if self.subscribers == 0 {
            return None;
        }
        Some(&self.long_press_input_text)
    }

    /// Returns `input_text` for subscriber dispatch without mutating press state.
    pub fn pressed(&self) -> &str {
        &self.input_text
    }
}

impl Default for ButtonState {
    fn default() -> ButtonState {
        ButtonState::new()
    }
}

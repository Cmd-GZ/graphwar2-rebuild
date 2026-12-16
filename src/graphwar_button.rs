//! Custom Godot `Button` dispatching tap and one-shot long-press input strings to registered callbacks.

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_button::*;

/// Nanoseconds per second (`1_000_000_000`), also used as the `Option<Instant>::None` sentinel.
pub const NANOS_PER_SEC: u32 = 1_000_000_000;

/// Default hold duration initialized on button construction (`0.5` seconds).
pub const LONG_PRESS_HOLD_NANOS: u32 = 0x1dcd_6500;

/// Child `ColorRect` node name looked up recursively from the button's parent during `ready`.
pub const NODE_ANIMATION_RECT: &str = "AnimationRect";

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
    pub fn button_down_with_clock(&mut self, now: Stamp, again: impl FnOnce() -> Stamp) -> Vec<Effect> {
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

#[cfg(feature = "gdext-bindings")]
mod node_class {
    //! Godot `Button` subclass implementing `GraphwarButton`.

    use std::time::{Duration, Instant};

    use godot::classes::{Button, ColorRect, IButton};
    use godot::prelude::*;

    use crate::graphwar_button::{LONG_PRESS_HOLD_NANOS, NODE_ANIMATION_RECT};
    use crate::graphwar_long_press_animation::GraphwarLongPressAnimation;
    use crate::graphwar_nodes::GraphwarNodes;

    #[repr(C)]
    #[derive(GodotClass)]
    #[class(base = Button)]
    pub struct GraphwarButton {
        animation_rect: Option<Gd<ColorRect>>,
        long_press_animation: Option<Gd<GraphwarLongPressAnimation>>,
        subscribers: Vec<Box<dyn FnMut(&str)>>,
        long_press_duration: Duration,
        pressed_at: Option<Instant>,
        base: Base<Button>,
        #[export]
        input_text: GString,
        #[export]
        long_press_input_text: GString,
        #[cfg(not(feature = "player-build"))]
        diagnostics: ButtonDiagnostics,
    }

    #[cfg(target_pointer_width = "64")]
    const _: () = {
        use std::mem::{offset_of, size_of};
        type B = GraphwarButton;
        let extra = size_of::<Gd<ColorRect>>() - 16;
        assert!(offset_of!(B, animation_rect) == 0);
        assert!(offset_of!(B, long_press_animation) == 0x18 + extra);
        assert!(offset_of!(B, subscribers) == 0x38 + 2 * extra);
        assert!(offset_of!(B, long_press_duration) == 0x50 + 2 * extra);
        assert!(offset_of!(B, pressed_at) == 0x60 + 2 * extra);
        assert!(offset_of!(B, base) == 0x70 + 2 * extra);
        assert!(offset_of!(B, input_text) == 0x88 + 3 * extra);
        assert!(offset_of!(B, long_press_input_text) == 0x90 + 3 * extra);
        if !cfg!(debug_assertions) {
            assert!(extra == 0);
        }
        if cfg!(feature = "player-build") {
            assert!(size_of::<B>() == 0x98 + 3 * extra);
        }
    };

    impl GraphwarButton {
        pub fn set_input_text_native(&mut self, text: &str) {
            self.input_text = GString::from(text);
        }

        pub fn add_pressed_callback(&mut self, cb: Box<dyn FnMut(&str)>) {
            self.subscribers.push(cb);
        }

        pub fn input_text_native(&self) -> String {
            self.input_text.to_string()
        }
    }

    #[godot_api]
    impl IButton for GraphwarButton {
        fn init(base: Base<Button>) -> Self {
            Self {
                animation_rect: None,
                long_press_animation: None,
                subscribers: Vec::new(),
                long_press_duration: Duration::new(0, LONG_PRESS_HOLD_NANOS),
                pressed_at: None,
                base,
                input_text: GString::new(),
                long_press_input_text: GString::new(),
                #[cfg(not(feature = "player-build"))]
                diagnostics: ButtonDiagnostics::default(),
            }
        }

        fn ready(&mut self) {
            #[cfg(not(feature = "player-build"))]
            {
                self.diagnostics.ready_calls += 1;
            }
            let myself = self.to_gd();
            for signal in ["pressed", "button_up", "button_down"] {
                let callable = myself.callable(signal);
                self.base_mut().connect(signal, &callable);
            }
            if let Some(parent) = self.base().get_parent() {
                self.animation_rect =
                    GraphwarNodes::get_node_by_name_rec::<ColorRect>(parent, NODE_ANIMATION_RECT);
            }
        }

        // Empty long-press text leaves `pressed_at` intact; otherwise consume the press before notifying subscribers.
        fn process(&mut self, _delta: f64) {
            #[cfg(not(feature = "player-build"))]
            {
                self.diagnostics.process_calls += 1;
            }
            if self.long_press_input_text.is_empty() || self.pressed_at.take().is_none() {
                return;
            }
            for callback in &mut self.subscribers {
                callback(&self.long_press_input_text.to_string());
            }
            #[cfg(not(feature = "player-build"))]
            if !self.subscribers.is_empty() || !self.diagnostics.callables.is_empty() {
                self.diagnostics.dispatch(&self.long_press_input_text);
                self.diagnostics.long_press_emits += 1;
                self.signals().long_press_finished().emit();
            }
        }
    }

    #[godot_api]
    impl GraphwarButton {
        #[cfg(not(feature = "player-build"))]
        #[signal]
        fn long_press_finished();

        #[cfg(not(feature = "player-build"))]
        #[signal]
        fn input_selected(text: GString);

        #[func]
        fn button_down(&mut self) {
            #[cfg(not(feature = "player-build"))]
            {
                self.diagnostics.button_down_calls += 1;
            }
            self.pressed_at = Some(Instant::now());
            if let Some(animation) = &mut self.long_press_animation {
                let mut animation = animation.bind_mut();
                animation.start();
                animation.base_mut().queue_redraw();
            }
        }

        #[func]
        fn pressed(&mut self) {
            #[cfg(not(feature = "player-build"))]
            {
                self.diagnostics.pressed_calls += 1;
            }
            for callback in &mut self.subscribers {
                callback(&self.input_text.to_string());
            }
            #[cfg(not(feature = "player-build"))]
            {
                self.diagnostics.dispatch(&self.input_text);
                self.diagnostics.input_selected_emits += 1;
                let text = self.input_text.clone();
                self.signals().input_selected().emit(&text);
            }
        }

        #[func]
        fn button_up(&mut self) {
            #[cfg(not(feature = "player-build"))]
            {
                self.diagnostics.button_up_calls += 1;
            }
            self.pressed_at = None;
            if let Some(animation) = &mut self.long_press_animation {
                let mut animation = animation.bind_mut();
                animation.stop();
                animation.base_mut().queue_redraw();
            }
        }
    }

    #[cfg(not(feature = "player-build"))]
    include!("../re/scaffold/graphwar_button_diagnostics.rs");
    #[cfg(all(test, not(feature = "player-build")))]
    mod tests {
        include!("../re/scaffold/unit_tests/graphwar_button__d1_tests.rs");
    }
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;

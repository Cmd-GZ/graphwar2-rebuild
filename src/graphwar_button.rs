#[cfg(feature = "gdext-bindings")]
use std::time::{Duration, Instant};

#[cfg(feature = "gdext-bindings")]
use godot::classes::{Button, ColorRect, IButton, Node};
#[cfg(feature = "gdext-bindings")]
use godot::prelude::*;

#[cfg(feature = "gdext-bindings")]
use crate::{graphwar_long_press_animation::GraphwarLongPressAnimation, graphwar_nodes::GraphwarNodes};

#[cfg(feature = "gdext-bindings")]
#[derive(GodotClass)]
#[class(base = Button)]
pub struct GraphwarButton {
    base: Base<Button>,
    animation_rect: Option<Gd<ColorRect>>,
    long_press_animation: Option<Gd<GraphwarLongPressAnimation>>,
    subscribers: Vec<Box<dyn FnMut(&str)>>,
    long_press_duration: Duration,
    pressed_at: Option<Instant>,
    #[export]
    input_text: GString,
    #[export]
    long_press_input_text: GString,
}

/// Default hold duration initialized on button construction (`0.5` seconds).
pub const LONG_PRESS_HOLD_NANOS: u32 = 500_000_000;

/// Child `ColorRect` node name looked up recursively from the button's parent during `ready`.
pub const NODE_ANIMATION_RECT: &str = "AnimationRect";

#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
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
    assert!(size_of::<B>() == 0x98 + 3 * extra);
};

#[cfg(feature = "gdext-bindings")]
impl GraphwarButton {
    pub fn set_input_text_native(&mut self, text: &str) {
        self.input_text = GString::from(text);
    }

    pub fn add_pressed_callback(&mut self, cb: Box<dyn FnMut(&str)>) {
        self.subscribers.push(cb);
    }
}

#[cfg(feature = "gdext-bindings")]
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
        self.diag_inc_button_down();
        self.pressed_at = Some(Instant::now());
        if let Some(animation) = &mut self.long_press_animation {
            animation.bind_mut().start();
        }
    }

    #[func]
    fn pressed(&mut self) {
        #[cfg(not(feature = "player-build"))]
        self.diag_inc_pressed();
        for callback in &mut self.subscribers {
            callback(&self.input_text.to_string());
        }
        #[cfg(not(feature = "player-build"))]
        self.diag_notify_pressed();
    }

    #[func]
    fn button_up(&mut self) {
        #[cfg(not(feature = "player-build"))]
        self.diag_inc_button_up();
        self.pressed_at = None;
        if let Some(animation) = &mut self.long_press_animation {
            animation.bind_mut().stop();
        }
    }
}

#[cfg(feature = "gdext-bindings")]
#[godot_api]
impl IButton for GraphwarButton {
    fn init(base: Base<Button>) -> Self {
        Self {
            base,
            animation_rect: None,
            long_press_animation: None,
            subscribers: Vec::new(),
            long_press_duration: Duration::new(0, LONG_PRESS_HOLD_NANOS),
            pressed_at: None,
            input_text: GString::from(""),
            long_press_input_text: GString::from(""),
        }
    }

    fn ready(&mut self) {
        #[cfg(not(feature = "player-build"))]
        self.diag_inc_ready();
        let pressed = self.base().callable("pressed");
        self.base_mut().connect("pressed", &pressed);
        let up = self.base().callable("button_up");
        self.base_mut().connect("button_up", &up);
        let down = self.base().callable("button_down");
        self.base_mut().connect("button_down", &down);

        let parent = self.base().get_parent();
        if let Some(parent) = parent {
            let parent = parent.upcast::<Node>();
            self.animation_rect =
                GraphwarNodes::get_node_by_name_rec::<ColorRect>(parent, NODE_ANIMATION_RECT);
        }
    }

    // Consume a nonempty long-press action on the first frame.
    fn process(&mut self, _delta: f64) {
        #[cfg(not(feature = "player-build"))]
        self.diag_inc_process();
        if self.long_press_input_text.is_empty() || self.pressed_at.is_none() {
            return;
        }
        self.pressed_at = None;
        for callback in &mut self.subscribers {
            callback(&self.long_press_input_text.to_string());
        }
        #[cfg(not(feature = "player-build"))]
        self.diag_notify_long_press();
    }
}

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::{graphwar_button_model::*, re_meta::graphwar_button::*};

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
include!("../re/scaffold/graphwar_button_diagnostics.rs");

#[cfg(all(test, feature = "gdext-bindings", not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_button__d1_tests.rs"]
mod tests;

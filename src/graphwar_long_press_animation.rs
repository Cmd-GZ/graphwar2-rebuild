#[cfg(feature = "gdext-bindings")]
use std::time::Instant;

#[cfg(feature = "gdext-bindings")]
use godot::classes::{Control, DisplayServer, IControl};
#[cfg(feature = "gdext-bindings")]
use godot::prelude::*;

#[cfg(feature = "gdext-bindings")]
#[derive(GodotClass)]
#[class(base = Control)]
pub struct GraphwarLongPressAnimation {
    base: Base<Control>,
    started: Option<Instant>,
}
#[cfg(feature = "gdext-bindings")]
#[godot_api]
impl GraphwarLongPressAnimation {
    pub fn start(&mut self) {
        self.started = Some(Instant::now());
        self.base_mut().queue_redraw();
    }

    pub fn stop(&mut self) {
        self.started = None;
        self.base_mut().queue_redraw();
    }
}

#[cfg(feature = "gdext-bindings")]
#[godot_api]
impl IControl for GraphwarLongPressAnimation {
    fn init(base: Base<Control>) -> Self {
        Self { base, started: None }
    }

    fn ready(&mut self) {
        self.base_mut().set_z_index(10);
    }

    fn process(&mut self, _delta: f64) {
        if self.started.is_some() {
            self.base_mut().queue_redraw();
        }
    }

    fn draw(&mut self) {
        #[cfg(not(feature = "player-build"))]
        self.diag_inc_draw_calls();

        if let Some(started) = self.started {
            let parent_pos = self.base().get_parent().unwrap().try_cast::<Control>().unwrap().get_position();
            let parent_size = self.base().get_parent().unwrap().try_cast::<Control>().unwrap().get_size();
            let window = DisplayServer::singleton().window_get_size();
            let stroke = parent_size.y / 3.0;
            let margin = parent_size.x / 10.0;
            let radius = parent_size.y * 0.5 - stroke * 0.5;
            let x = if self.base().get_global_position().x < (window.x / 2) as f32 {
                parent_pos.x + (margin + (stroke * 0.5 + (parent_size.x + radius)))
            } else {
                parent_pos.x - (margin + (stroke * 0.5 + radius))
            };
            let center = Vector2::new(x, parent_pos.y + parent_size.y * 0.5);
            #[cfg(feature = "player-build")]
            let elapsed = started.elapsed();
            #[cfg(not(feature = "player-build"))]
            let elapsed = self.diag_elapsed(started, center);
            let angle = elapsed.as_secs_f64() * 4.0 * std::f64::consts::PI;
            let border = stroke * 0.2;
            let pad = border / radius;

            self.base_mut()
                .draw_arc_ex(
                    center,
                    radius,
                    -pad,
                    angle as f32 + pad,
                    30,
                    godot::builtin::Color::BLACK,
                )
                .width(border * 2.0 + stroke)
                .done();
            self.base_mut()
                .draw_arc_ex(center, radius, 0.0, angle as f32, 30, godot::builtin::Color::WHITE)
                .width(stroke)
                .done();
            #[cfg(not(feature = "player-build"))]
            self.diag_add_arcs(2);

            if angle > std::f64::consts::TAU {
                self.started = None;
                #[cfg(not(feature = "player-build"))]
                self.diag_inc_finished();
            }
        }
    }
}

#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
const _: () = {
    use std::mem::{offset_of, size_of};
    type A = GraphwarLongPressAnimation;
    let extra = size_of::<Gd<Control>>() - 16;
    assert!(offset_of!(A, base) == 0);
    assert!(offset_of!(A, started) == 0x18 + extra);
    if !cfg!(debug_assertions) {
        assert!(extra == 0);
    }
    assert!(size_of::<A>() == 0x28 + extra);
};

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::{
    graphwar_long_press_animation_model::{Color, *},
    re_meta::graphwar_long_press_animation::*,
};

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
include!("../re/scaffold/graphwar_long_press_animation_diagnostics.rs");

#[cfg(all(test, feature = "gdext-bindings", not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_long_press_animation__d1_tests.rs"]
mod tests;

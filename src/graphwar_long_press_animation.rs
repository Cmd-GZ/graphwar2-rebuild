//! Radial long-press progress indicator (`GraphwarLongPressAnimation`) that draws a white sweep
//! arc over a black outline arc next to its parent `Control` for 0.5 seconds.

/// Registered Godot class name.
pub const CLASS: &str = "GraphwarLongPressAnimation";

/// Number of nanoseconds per second.
pub const NANOS_PER_SEC: u32 = 1_000_000_000;

/// Subsecond nanosecond niche sentinel marking an inactive `Option<Instant>`.
pub const SENTINEL_NANOS: u32 = NANOS_PER_SEC;

/// Angular sweep rate in radians per second (`4 * pi` rad/s).
pub const SPIN_RATE: f64 = 4.0 * std::f64::consts::PI;

/// Completion threshold angle in radians (`2 * pi` rad, i.e. one full turn).
pub const SPIN_LIMIT: f64 = std::f64::consts::TAU;

/// Total animation duration in seconds (`SPIN_LIMIT / SPIN_RATE = 0.5`).
pub const SPIN_DURATION_SECS: f64 = 0.5;

/// RGBA color value in normalized `[0.0, 1.0]` floats.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Color {
    pub r: f32,
    pub g: f32,
    pub b: f32,
    pub a: f32,
}

impl Color {
    /// Opaque black background outline color.
    pub const BLACK: Color = Color {
        r: 0.0,
        g: 0.0,
        b: 0.0,
        a: 1.0,
    };
    /// Opaque white foreground progress color.
    pub const WHITE: Color = Color {
        r: 1.0,
        g: 1.0,
        b: 1.0,
        a: 1.0,
    };
}

/// Parameters for a single `CanvasItem::draw_arc` call.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct DrawCall {
    /// Arc center X coordinate.
    pub xmm0: f32,
    /// Arc center Y coordinate.
    pub xmm1: f32,
    /// Arc radius.
    pub xmm2: f32,
    /// Start angle in radians.
    pub xmm3: f32,
    /// End angle in radians.
    pub xmm4: f32,
    /// Stroke width.
    pub xmm5: f32,
    /// Stroke color.
    pub color: Color,
    /// Arc tessellation point count (30).
    pub esi: u32,
    /// Antialiasing flag (`0` = disabled).
    pub ecx: u32,
}

/// Pure representation of the animation start timestamp (`Option<Instant>` niche layout).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SpinState {
    pub secs: u64,
    pub nanos: u32,
}

impl SpinState {
    /// Inactive state marked by `nanos == SENTINEL_NANOS`.
    pub const STOPPED: SpinState = SpinState {
        secs: 0,
        nanos: SENTINEL_NANOS,
    };

    /// Active state starting at `(secs, nanos)`.
    pub const fn started(secs: u64, nanos: u32) -> SpinState {
        SpinState { secs, nanos }
    }

    /// Returns `true` when the animation is currently active.
    pub const fn is_running(self) -> bool {
        self.nanos != SENTINEL_NANOS
    }

    /// Transitions to the inactive sentinel state while preserving `secs`.
    pub const fn stopped(self) -> SpinState {
        SpinState {
            secs: self.secs,
            nanos: SENTINEL_NANOS,
        }
    }
}

/// Computes elapsed seconds between `start` and `(now_secs, now_nanos)` via normalized `Duration` subtraction.
pub fn elapsed_secs(start: SpinState, now_secs: u64, now_nanos: u32) -> f64 {
    use std::time::Duration;
    Duration::new(now_secs, now_nanos)
        .saturating_sub(Duration::new(start.secs, start.nanos))
        .as_secs_f64()
}

/// Converts elapsed seconds to the current sweep angle in radians.
pub fn spin_angle(elapsed: f64) -> f64 {
    elapsed * SPIN_RATE
}

/// Returns `true` once `angle` strictly exceeds one full revolution (`SPIN_LIMIT`).
pub fn is_finished(angle: f64) -> bool {
    angle > SPIN_LIMIT
}

/// Derived arc placement and stroke dimensions relative to the parent `Control`.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Geometry {
    /// Arc center X coordinate (placed to the right or left of the parent control).
    pub v8: f32,
    /// Arc center Y coordinate (`p1 + s1 * 0.5`).
    pub y: f32,
    /// Arc radius (`s1 * 0.5 - 0.5 * (s1 / 3.0)`).
    pub v10: f32,
    /// Foreground stroke width (`s1 / 3.0`).
    pub v4c: f32,
    /// Half foreground stroke width (`0.5 * v4c`).
    pub v44: f32,
    /// Horizontal margin (`s0 / 10.0`).
    pub v48: f32,
    /// `true` when placed to the right of the parent (`(window_width / 2) as f32 > global_x`).
    pub branch_positive: bool,
}

/// Computes the indicator geometry from parent position `p`, parent size `s`, window width, and global X.
///
/// Grouping of floating-point additions preserves exact IEEE-754 single-precision rounding.
pub fn geometry(p: (f32, f32), s: (f32, f32), window_width: i32, global_x: f32) -> Geometry {
    let (p0, p1) = p;
    let (s0, s1) = s;
    let v48 = s0 / 10.0;
    let v4c = s1 / 3.0;
    let v44 = 0.5 * v4c;
    let v10 = s1 * 0.5 - v44;
    let half_n = window_width / 2;
    let branch_positive = (half_n as f32) > global_x;
    let v8 = if branch_positive {
        p0 + (v48 + (v44 + (s0 + v10)))
    } else {
        p0 - (v48 + (v44 + v10))
    };
    Geometry {
        v8,
        y: p1 + s1 * 0.5,
        v10,
        v4c,
        v44,
        v48,
        branch_positive,
    }
}

/// Builds the two `draw_arc` calls (black outline followed by white progress arc) for a single frame.
pub fn draw_plan(g: Geometry, angle: f32) -> [DrawCall; 2] {
    let extra = 0.2 * g.v4c;
    let pad = extra / g.v10;
    [
        DrawCall {
            xmm0: g.v8,
            xmm1: g.y,
            xmm2: g.v10,
            xmm3: -pad,
            xmm4: angle + pad,
            xmm5: (extra + extra) + g.v4c,
            color: Color::BLACK,
            esi: 0x1e,
            ecx: 0,
        },
        DrawCall {
            xmm0: g.v8,
            xmm1: g.y,
            xmm2: g.v10,
            xmm3: 0.0,
            xmm4: angle,
            xmm5: g.v4c,
            color: Color::WHITE,
            esi: 0x1e,
            ecx: 0,
        },
    ]
}

/// Outcome of evaluating a single animation `draw` frame.
#[derive(Debug, Clone, PartialEq)]
pub enum Frame {
    /// Animation is stopped; nothing is drawn.
    Idle,
    /// Two arcs are drawn and the animation remains active.
    Drawing([DrawCall; 2]),
    /// Two arcs are drawn and the animation stops at the end of this frame.
    Finished([DrawCall; 2]),
}

/// Evaluates a single `draw` frame: checks active state first, builds the two-arc plan, and checks completion.
pub fn draw_frame(state: SpinState, now_secs: u64, now_nanos: u32, g: Geometry) -> Frame {
    if !state.is_running() {
        return Frame::Idle;
    }
    let elapsed = elapsed_secs(state, now_secs, now_nanos);
    let plan = draw_plan(g, spin_angle(elapsed) as f32);
    if is_finished(spin_angle(elapsed)) {
        Frame::Finished(plan)
    } else {
        Frame::Drawing(plan)
    }
}

#[cfg(feature = "gdext-bindings")]
mod node_class {
    use std::time::Instant;

    use godot::classes::{Control, DisplayServer, IControl};
    use godot::prelude::*;

    use crate::graphwar_long_press_animation::{
        self as lpa, Color as FxColor, DrawCall, Frame, SpinState,
    };

    fn color_of(c: FxColor) -> Color {
        Color::from_rgba(c.r, c.g, c.b, c.a)
    }

    /// Unpacks a `DrawCall` into `CanvasItem::draw_arc` arguments:
    /// `(center, radius, start_angle, end_angle, point_count, color, width, antialiased)`.
    fn arc_args(call: &DrawCall) -> ((f32, f32), f32, f32, f32, i32, FxColor, f32, bool) {
        (
            (call.xmm0, call.xmm1),
            call.xmm2,
            call.xmm3,
            call.xmm4,
            call.esi as i32,
            call.color,
            call.xmm5,
            call.ecx != 0,
        )
    }

    /// Splits a non-negative `f64` elapsed duration into `(secs, nanos)` below `NANOS_PER_SEC`.
    #[cfg(any(test, not(feature = "player-build")))]
    fn split_secs(elapsed: f64) -> (u64, u32) {
        if !(elapsed > 0.0) {
            return (0, 0);
        }
        let secs = elapsed.floor();
        let frac = elapsed - secs;
        let nanos = (frac * f64::from(lpa::NANOS_PER_SEC)).round();
        let nanos = nanos.clamp(0.0, f64::from(lpa::NANOS_PER_SEC - 1)) as u32;
        (secs as u64, nanos)
    }

    /// Godot `Control` node that renders the radial long-press progress ring while active.
    #[repr(C)]
    #[derive(GodotClass)]
    #[class(base = Control)]
    pub struct GraphwarLongPressAnimation {
        base: Base<Control>,
        started: Option<Instant>,
        #[cfg(not(feature = "player-build"))]
        diagnostics: AnimationDiagnostics,
    }

    #[cfg(target_pointer_width = "64")]
    const _: () = {
        use std::mem::{offset_of, size_of};
        type A = GraphwarLongPressAnimation;
        let extra = size_of::<Gd<Control>>() - 16;
        assert!(offset_of!(A, base) == 0);
        assert!(offset_of!(A, started) == 0x18 + extra);
        if !cfg!(debug_assertions) {
            assert!(extra == 0);
        }
        if cfg!(feature = "player-build") {
            assert!(size_of::<A>() == 0x28 + extra);
        }
    };

    #[godot_api]
    impl IControl for GraphwarLongPressAnimation {
        fn init(base: Base<Control>) -> Self {
            Self {
                base,
                started: None,
                #[cfg(not(feature = "player-build"))]
                diagnostics: AnimationDiagnostics::default(),
            }
        }

        fn ready(&mut self) {
            self.base_mut().set_z_index(10);
        }

        /// Requests a redraw each frame while `started` is active; completion is checked in `draw`.
        fn process(&mut self, _delta: f64) {
            if self.started.is_some() {
                self.base_mut().queue_redraw();
            }
        }

        /// Samples elapsed time, draws the black outline and white progress arcs, and clears `started` once `angle > 2 * pi`.
        fn draw(&mut self) {
            #[cfg(not(feature = "player-build"))]
            {
                self.diagnostics.draw_calls += 1;
            }

            let Some(started) = self.started else { return };
            let pos = self.base().get_parent().unwrap().cast::<Control>().get_position();
            let size = self.base().get_parent().unwrap().cast::<Control>().get_size();
            let window_width = DisplayServer::singleton().window_get_size().x;
            let global_x = self.base().get_global_position().x;
            let geometry = lpa::geometry((pos.x, pos.y), (size.x, size.y), window_width, global_x);
            #[cfg(not(feature = "player-build"))]
            let probe = self.diagnostics.probe_elapsed.map(split_secs);
            #[cfg(feature = "player-build")]
            let probe: Option<(u64, u32)> = None;
            let (secs, nanos) = probe.unwrap_or_else(|| {
                let elapsed = started.elapsed();
                (elapsed.as_secs(), elapsed.subsec_nanos())
            });
            #[cfg(not(feature = "player-build"))]
            {
                self.diagnostics.last_center = Vector2::new(geometry.v8, geometry.y);
                self.diagnostics.elapsed = lpa::elapsed_secs(SpinState::started(0, 0), secs, nanos);
                self.diagnostics.last_angle = lpa::spin_angle(self.diagnostics.elapsed);
            }
            let frame = lpa::draw_frame(SpinState::started(0, 0), secs, nanos, geometry);
            let finished = matches!(frame, Frame::Finished(_));

            match frame {
                Frame::Idle => {}
                Frame::Drawing(plan) | Frame::Finished(plan) => {
                    for call in &plan {
                        let (center, radius, start, end, points, color, width, antialiased) =
                            arc_args(call);
                        self.base_mut()
                            .draw_arc_ex(
                                Vector2::new(center.0, center.1),
                                radius,
                                start,
                                end,
                                points,
                                color_of(color),
                            )
                            .width(width)
                            .antialiased(antialiased)
                            .done();
                    }
                    #[cfg(not(feature = "player-build"))]
                    {
                        self.diagnostics.arc_total += plan.len() as i64;
                    }
                }
            }

            if finished {
                self.started = None;
                #[cfg(not(feature = "player-build"))]
                {
                    self.diagnostics.finished_count += 1;
                }
            }
        }
    }

    #[godot_api]
    impl GraphwarLongPressAnimation {
        pub fn start(&mut self) {
            self.begin_press(Instant::now());
        }

        pub fn stop(&mut self) {
            self.release();
        }

        pub(crate) fn begin_press(&mut self, started: Instant) {
            self.started = Some(started);
            #[cfg(not(feature = "player-build"))]
            {
                self.diagnostics.probe_elapsed = None;
                self.diagnostics.elapsed = 0.0;
                self.diagnostics.last_angle = 0.0;
            }
        }

        pub(crate) fn release(&mut self) {
            self.started = None;
        }
    }

    #[cfg(not(feature = "player-build"))]
    include!("../re/scaffold/graphwar_long_press_animation_diagnostics.rs");

    #[cfg(all(test, not(feature = "player-build")))]
    mod tests {
        include!("../re/scaffold/unit_tests/graphwar_long_press_animation__d1_tests.rs");
    }
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_long_press_animation::*;

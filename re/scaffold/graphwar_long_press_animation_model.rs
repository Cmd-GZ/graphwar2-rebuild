//! Offline argument model for the original two calls to draw_arc.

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

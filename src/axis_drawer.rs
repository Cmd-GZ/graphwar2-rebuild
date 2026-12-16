//! Coordinate grid and axis background renderer (`AxisDrawer`).
//! Draws the centered board transform, white board rectangle, and grid/axis lines for the active `AxisMode`.

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::axis_drawer::*;

/// Godot registered class name for `AxisDrawer`.
pub const CLASS_NAME: &str = "AxisDrawer";

/// Minimum board X coordinate.
pub const X_MIN: f32 = -25.0;
/// Maximum board X coordinate.
pub const X_MAX: f32 = 25.0;
/// Minimum board Y coordinate.
pub const Y_MIN: f32 = -15.0;
/// Maximum board Y coordinate.
pub const Y_MAX: f32 = 15.0;

/// Full board background rectangle in world units.
pub const BOARD_RECT: Rect2 = Rect2 {
    pos: Vec2::new(X_MIN, Y_MIN),
    size: Vec2::new(50.0, 30.0),
};

/// White board background color.
pub const BOARD_COLOR: Color = Color::new(1.0, 1.0, 1.0, 1.0);
/// Minor unit grid line color.
pub const MINOR_COLOR: Color = Color::new(0.9, 0.9, 0.9, 1.0);
/// Major 5-unit grid line color.
pub const MAJOR_COLOR: Color = Color::new(0.7, 0.7, 0.7, 1.0);
/// Main X/Y axis line color.
pub const AXIS_COLOR: Color = Color::new(0.2, 0.2, 0.2, 1.0);

/// Stroke width for minor and major grid lines in world units.
pub const GRID_WIDTH: f32 = 0.05;
/// Stroke width for the main X and Y axes in world units.
pub const AXIS_WIDTH: f32 = 0.075;
/// Stroke width argument passed to filled `draw_rect`.
pub const RECT_WIDTH: f32 = -1.0;

/// Horizontal board span (`X_MAX - X_MIN`) used to compute pixels per world unit.
pub const SCALE_DIVISOR: f32 = 50.0;
/// Centering factor (`0.5`) used to place the origin at the middle of the control.
pub const HALF: f32 = 0.5;
/// Sign-flip constant (`-0.0`) used when inverting the Y axis upward.
pub const Y_FLIP: f32 = -0.0;
/// Canvas transform rotation angle (`0.0`).
pub const ROTATION: f32 = 0.0;
/// Antialiasing flag passed to all `draw_*` calls.
pub const ANTIALIASED: bool = false;

/// Spacing between minor grid lines in world units.
pub const MINOR_STEP: i32 = 1;
/// Spacing between major grid lines in world units.
pub const MAJOR_STEP: i32 = 5;

/// 2D point in `f32` space matching Godot `Vector2`.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Vec2 {
    pub x: f32,
    pub y: f32,
}

impl Vec2 {
    pub const fn new(x: f32, y: f32) -> Self {
        Self { x, y }
    }
}

/// Normalized RGBA color matching Godot `Color`.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Color {
    pub r: f32,
    pub g: f32,
    pub b: f32,
    pub a: f32,
}

impl Color {
    pub const fn new(r: f32, g: f32, b: f32, a: f32) -> Self {
        Self { r, g, b, a }
    }
}

/// Axis-aligned rectangle matching Godot `Rect2`.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Rect2 {
    pub pos: Vec2,
    pub size: Vec2,
}

/// Drawing primitive emitted during a single `AxisDrawer::draw` pass.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Primitive {
    /// `CanvasItem::draw_set_transform(position, rotation, scale)`.
    SetTransform {
        position: Vec2,
        rotation: f32,
        scale: Vec2,
    },
    /// `CanvasItem::draw_rect(rect, color, filled, width, antialiased)`.
    Rect {
        rect: Rect2,
        color: Color,
        filled: bool,
        width: f32,
        antialiased: bool,
    },
    /// `CanvasItem::draw_line(from, to, color, width, antialiased)`.
    Line {
        from: Vec2,
        to: Vec2,
        color: Color,
        width: f32,
        antialiased: bool,
    },
}

pub use crate::graphwar_mode_manager::AxisMode;

impl AxisMode {
    /// All four `AxisMode` variants ordered by ascending discriminant.
    pub const ALL: [AxisMode; 4] = [
        AxisMode::NoAxis,
        AxisMode::OnlyMain,
        AxisMode::EveryFive,
        AxisMode::EveryUnit,
    ];

    /// Converts a valid discriminant (`0..=3`) into an [`AxisMode`].
    pub fn from_discriminant(v: u8) -> Option<AxisMode> {
        AxisMode::ALL.iter().copied().find(|m| *m as u8 == v)
    }

    /// Returns whether 1-unit minor grid lines are drawn (`EveryUnit`).
    pub fn draws_minor_grid(self) -> bool {
        matches!(self, AxisMode::EveryUnit)
    }

    /// Returns whether 5-unit major grid lines are drawn (`EveryFive` or `EveryUnit`).
    pub fn draws_major_grid(self) -> bool {
        (self as u8) >= AxisMode::EveryFive as u8
    }

    /// Returns whether the main X and Y axes are drawn (all modes except `NoAxis`).
    pub fn draws_main_axis(self) -> bool {
        (self as u8) != 0
    }

    /// Converts a raw byte to [`AxisMode`], preserving out-of-range fallback behavior (major grid + main axes).
    pub fn from_raw(v: u8) -> AxisMode {
        match AxisMode::from_discriminant(v) {
            Some(m) => m,
            None => AxisMode::EveryFive,
        }
    }
}

/// Pixels per world unit on a control of the given `size` (`size.x / 50.0`).
pub fn unit_px(size: Vec2) -> f32 {
    size.x / SCALE_DIVISOR
}

/// Materializes the ordered list of `CanvasItem` primitives emitted by `AxisDrawer::draw`.
pub fn axis_primitives(mode: AxisMode, size: Vec2) -> Vec<Primitive> {
    let mut out = Vec::with_capacity(2 + line_count(mode));
    emit_primitives(mode, size, |primitive| out.push(primitive));
    out
}

fn emit_primitives(mode: AxisMode, size: Vec2, mut emit: impl FnMut(Primitive)) {
    let unit = unit_px(size);

    // Center the origin on the control and invert Y so positive Y points upward.
    emit(Primitive::SetTransform {
        position: Vec2::new(size.x * HALF, size.y * HALF),
        rotation: ROTATION,
        scale: Vec2::new(unit, -unit),
    });

    // White board background.
    emit(Primitive::Rect {
        rect: BOARD_RECT,
        color: BOARD_COLOR,
        filled: true,
        width: RECT_WIDTH,
        antialiased: ANTIALIASED,
    });

    // Minor 1-unit grid lines across [-25, 25] and [-15, 15].
    if mode.draws_minor_grid() {
        let mut x = X_MIN as i32;
        while x <= X_MAX as i32 {
            emit(vline(x as f32, MINOR_COLOR, GRID_WIDTH));
            x += MINOR_STEP;
        }
        let mut y = Y_MIN as i32;
        while y <= Y_MAX as i32 {
            emit(hline(y as f32, MINOR_COLOR, GRID_WIDTH));
            y += MINOR_STEP;
        }
    }

    // Major 5-unit grid lines: left/bottom border lines emitted explicitly before stepping by 5.
    if mode.draws_major_grid() {
        emit(vline(X_MIN, MAJOR_COLOR, GRID_WIDTH));
        let mut x = X_MIN as i32 + MAJOR_STEP;
        while x <= X_MAX as i32 {
            emit(vline(x as f32, MAJOR_COLOR, GRID_WIDTH));
            x += MAJOR_STEP;
        }
        emit(hline(Y_MIN, MAJOR_COLOR, GRID_WIDTH));
        let mut y = Y_MIN as i32 + MAJOR_STEP;
        while y <= Y_MAX as i32 {
            emit(hline(y as f32, MAJOR_COLOR, GRID_WIDTH));
            y += MAJOR_STEP;
        }
    }

    // Main vertical (x = 0) and horizontal (y = 0) axes.
    if mode.draws_main_axis() {
        emit(Primitive::Line {
            from: Vec2::new(0.0, Y_MIN),
            to: Vec2::new(0.0, Y_MAX),
            color: AXIS_COLOR,
            width: AXIS_WIDTH,
            antialiased: ANTIALIASED,
        });
        emit(Primitive::Line {
            from: Vec2::new(X_MIN, 0.0),
            to: Vec2::new(X_MAX, 0.0),
            color: AXIS_COLOR,
            width: AXIS_WIDTH,
            antialiased: ANTIALIASED,
        });
    }
}

fn vline(x: f32, color: Color, width: f32) -> Primitive {
    Primitive::Line {
        from: Vec2::new(x, Y_MIN),
        to: Vec2::new(x, Y_MAX),
        color,
        width,
        antialiased: ANTIALIASED,
    }
}

fn hline(y: f32, color: Color, width: f32) -> Primitive {
    Primitive::Line {
        from: Vec2::new(X_MIN, y),
        to: Vec2::new(X_MAX, y),
        color,
        width,
        antialiased: ANTIALIASED,
    }
}

/// Returns the number of `draw_line` calls emitted for `mode` (`0`, `2`, `20`, or `102`).
pub fn line_count(mode: AxisMode) -> usize {
    let minor = if mode.draws_minor_grid() {
        (X_MAX as i32 - X_MIN as i32 + 1) + (Y_MAX as i32 - Y_MIN as i32 + 1)
    } else {
        0
    };
    let major = if mode.draws_major_grid() {
        let v = 1 + (X_MAX as i32 - X_MIN as i32) / MAJOR_STEP;
        let h = 1 + (Y_MAX as i32 - Y_MIN as i32) / MAJOR_STEP;
        v + h
    } else {
        0
    };
    let axes = if mode.draws_main_axis() { 2 } else { 0 };
    minor as usize + major as usize + axes
}

/// Drawing backend receiving the three `CanvasItem` primitives emitted by [`AxisDrawerCore::draw`].
pub trait AxisDrawerHost {
    fn draw_set_transform(&mut self, position: Vec2, rotation: f32, scale: Vec2);
    fn draw_rect(
        &mut self,
        rect: Rect2,
        color: Color,
        filled: bool,
        width: f32,
        antialiased: bool,
    );
    fn draw_line(&mut self, from: Vec2, to: Vec2, color: Color, width: f32, antialiased: bool);
}

/// Engine-agnostic state and draw logic for `AxisDrawer`.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct AxisDrawerCore {
    pub axis_mode: AxisMode,
}

impl AxisDrawerCore {
    /// Creates a new core defaulting to [`AxisMode::NoAxis`].
    pub fn new() -> Self {
        Self::default()
    }

    /// Updates the active axis mode.
    pub fn set_axis_mode(&mut self, mode: AxisMode) {
        self.axis_mode = mode;
    }

    /// Returns the active axis mode.
    pub fn axis_mode(&self) -> AxisMode {
        self.axis_mode
    }

    /// Pulls `axis_mode` from `GraphwarModeManager` and stores it.
    pub fn sync_from_mode_manager(
        &mut self,
        mode_mgr: &crate::graphwar_mode_manager::GraphwarModeManager,
    ) -> AxisMode {
        self.axis_mode = mode_mgr.axis_mode;
        self.axis_mode
    }

    /// Builds the ordered list of primitives for the current mode and control size.
    pub fn draw_primitives(&self, size: Vec2) -> Vec<Primitive> {
        axis_primitives(self.axis_mode, size)
    }

    /// Emits a full `AxisDrawer::draw` pass to `host`.
    pub fn draw(&self, size: Vec2, host: &mut dyn AxisDrawerHost) {
        emit_primitives(self.axis_mode, size, |prim| match prim {
            Primitive::SetTransform {
                position,
                rotation,
                scale,
            } => host.draw_set_transform(position, rotation, scale),
            Primitive::Rect {
                rect,
                color,
                filled,
                width,
                antialiased,
            } => host.draw_rect(rect, color, filled, width, antialiased),
            Primitive::Line {
                from,
                to,
                color,
                width,
                antialiased,
            } => host.draw_line(from, to, color, width, antialiased),
        });
    }
}

const _: () = {
    assert!(AxisMode::NoAxis as u8 == 0);
    assert!(AxisMode::OnlyMain as u8 == 1);
    assert!(AxisMode::EveryFive as u8 == 2);
    assert!(AxisMode::EveryUnit as u8 == 3);
};

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/axis_drawer__axis_mode_convergence_tests.rs"]
mod axis_mode_convergence_tests;

#[cfg(feature = "gdext-bindings")]
pub use node_class::AxisDrawer;

#[cfg(feature = "gdext-bindings")]
mod node_class {
    use super::{AxisDrawerCore, AxisDrawerHost, AxisMode, Color, Rect2, Vec2};
    use godot::classes::{Control, IControl};
    use godot::obj::WithBaseField;
    use godot::prelude::{godot_api, Base, GodotClass, Vector2};

    #[derive(GodotClass)]
    #[class(base = Control)]
    pub struct AxisDrawer {
        base: Base<Control>,
        #[cfg_attr(not(feature = "player-build"), export)]
        pub(crate) axis_mode: u8,
        // Diagnostic counters tracking emitted draw passes and lines for client selftests.
        draw_call_count: i64,
        drawn_line_total: i64,
    }

    #[godot_api]
    impl AxisDrawer {}

    #[godot_api]
    impl IControl for AxisDrawer {
        fn init(base: Base<Control>) -> Self {
            Self {
                base,
                axis_mode: AxisMode::NoAxis as u8,
                draw_call_count: 0,
                drawn_line_total: 0,
            }
        }

        fn process(&mut self, _delta: f64) {}

        fn draw(&mut self) {
            self.draw_call_count += 1;
            let size = self.base().get_size();
            let core = AxisDrawerCore {
                axis_mode: AxisMode::from_raw(self.axis_mode),
            };
            core.draw(Vec2::new(size.x, size.y), self);
        }
    }

    fn point(p: Vec2) -> Vector2 {
        Vector2::new(p.x, p.y)
    }

    fn rgba(c: Color) -> godot::builtin::Color {
        godot::builtin::Color::from_rgba(c.r, c.g, c.b, c.a)
    }

    impl AxisDrawerHost for AxisDrawer {
        fn draw_set_transform(&mut self, position: Vec2, rotation: f32, scale: Vec2) {
            self.base_mut()
                .draw_set_transform_ex(point(position))
                .rotation(rotation)
                .scale(point(scale))
                .done();
        }

        fn draw_rect(&mut self, rect: Rect2, color: Color, filled: bool, width: f32, aa: bool) {
            let area = godot::builtin::Rect2::new(point(rect.pos), point(rect.size));
            self.base_mut()
                .draw_rect_ex(area, rgba(color))
                .filled(filled)
                .width(width)
                .antialiased(aa)
                .done();
        }

        fn draw_line(&mut self, from: Vec2, to: Vec2, color: Color, width: f32, aa: bool) {
            self.base_mut()
                .draw_line_ex(point(from), point(to), rgba(color))
                .width(width)
                .antialiased(aa)
                .done();
            self.drawn_line_total += 1;
        }
    }

    #[cfg(not(feature = "player-build"))]
    include!("../re/scaffold/axis_drawer_diagnostics.rs");
}

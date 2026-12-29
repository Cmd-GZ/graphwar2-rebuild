use crate::axis_drawer::{
    AxisMode, Color, MAJOR_STEP, Primitive, Rect2, Vec2, X_MAX, X_MIN, Y_MAX, Y_MIN,
    emit_primitives,
};

// Engine-free canvas adapter and counting helpers.

/// Materializes the ordered list of `CanvasItem` primitives emitted by `AxisDrawer::draw`.
pub fn axis_primitives(mode: AxisMode, size: Vec2) -> Vec<Primitive> {
    let mut out = Vec::with_capacity(2 + line_count(mode));
    emit_primitives(&mut out, size, |_| mode, Vec::push);
    out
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
    fn draw_rect(&mut self, rect: Rect2, color: Color, filled: bool, width: f32, antialiased: bool);
    fn draw_line(&mut self, from: Vec2, to: Vec2, color: Color, width: f32, antialiased: bool);
}

/// Engine-agnostic state and draw logic for `AxisDrawer`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AxisDrawerCore {
    pub axis_mode: AxisMode,
}

impl Default for AxisDrawerCore {
    fn default() -> Self {
        Self { axis_mode: AxisMode::EveryUnit }
    }
}

impl AxisDrawerCore {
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
        emit_primitives(
            host,
            size,
            |_| self.axis_mode,
            |host, prim| match prim {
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
            },
        );
    }
}

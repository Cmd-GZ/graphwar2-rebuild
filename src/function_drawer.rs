//! Function trajectory renderer (`FunctionDrawer`).
//! Maintains per-soldier `Line2D` nodes, incrementally appends revealed points, updates fade alpha, and draws comet-head circles.

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::function_drawer::*;

/// Index passed to `Line2D::add_point` (`-1` appends at the end of the polyline).
pub const ADD_POINT_INDEX: i32 = -1;

/// Computes the half-open slice range of newly revealed points (`written..new_len`), or `None` if no points were added.
pub fn append_window(written: usize, new_len: usize) -> Option<std::ops::Range<usize>> {
    if new_len <= written {
        None
    } else {
        Some(written..new_len)
    }
}

/// Width passed to `Line2D::set_width` in world units.
pub const LINE_WIDTH: f32 = 0.125;

/// Fallback packed RGB color (pure red, low byte R) used when a soldier's owner or color is missing.
pub const MISSING_OWNER_COLOR_PACKED: u32 = 255;

/// Resolves a soldier's packed RGB trajectory color via `SoldierTable` and `GraphwarColorManager`.
pub(crate) fn function_color(
    id: u32,
    soldiers: &crate::graphwar_soldier_manager::SoldierTable,
    colors: &crate::graphwar_color_manager::GraphwarColorManager,
) -> u32 {
    soldiers
        .get_soldier_owner(id)
        .and_then(|owner| colors.get_color(owner))
        .map(|color| color.to_u32())
        .unwrap_or(MISSING_OWNER_COLOR_PACKED)
}

/// Maximum number of comet-head circles drawn at the leading tip of each curve.
pub const COMET_CIRCLE_COUNT: usize = 5;

/// Backward point stride between adjacent comet-head circles.
pub const COMET_CIRCLE_STEP: usize = 5;

/// Radii of the five comet-head circles from the leading point backward.
pub const COMET_CIRCLE_RADII: [f32; COMET_CIRCLE_COUNT] = [0.13, 0.12, 0.11, 0.10, 0.09];

/// `filled` flag passed to `CanvasItem::draw_circle` for comet-head circles.
pub const COMET_FILLED: bool = true;

/// `width` argument passed to `CanvasItem::draw_circle` for comet-head circles.
pub const COMET_WIDTH: f32 = -1.0;

/// `antialiased` flag passed to `CanvasItem::draw_circle` for comet-head circles.
pub const COMET_ANTIALIASED: bool = false;

/// Yields `(point_index, radius)` pairs for up to five comet-head circles stepping backward from the last point.
pub fn comet_head_samples(count: usize) -> impl Iterator<Item = (usize, f32)> {
    COMET_CIRCLE_RADII
        .into_iter()
        .enumerate()
        .map_while(move |(i, radius)| {
            let index = count.checked_sub(1 + COMET_CIRCLE_STEP * i)?;
            Some((index, radius))
        })
}

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/function_drawer_model.rs");

#[cfg(feature = "gdext-bindings")]
use godot::{
    classes::{line_2d::LineJointMode, Control, Line2D},
    prelude::*,
};
#[cfg(feature = "gdext-bindings")]
use std::collections::HashMap;

#[cfg(feature = "gdext-bindings")]
/// Joint style applied to every trajectory `Line2D`.
pub const LINE_JOINT_MODE: LineJointMode = LineJointMode::ROUND;

#[cfg(feature = "gdext-bindings")]
struct FunctionData {
    line: Gd<Line2D>,
    color: Color,
    written: usize,
}

#[cfg(feature = "gdext-bindings")]
/// Per-soldier trajectory renderer attached to a `GraphwarPlane` control.
pub struct FunctionDrawer {
    lines: HashMap<u32, FunctionData>,
    parent: Gd<Control>,
    pub(crate) line_z_index: i32,
}

#[cfg(feature = "gdext-bindings")]
/// Unpacks the low 24 bits of `packed` (R in low byte, G in mid byte, B in high byte) into an opaque `Color`.
fn color_from_packed(packed: i64) -> Color {
    let bits = packed as u64;
    let r = (bits & 0xff) as f32 / 255.0;
    let g = ((bits >> 8) & 0xff) as f32 / 255.0;
    let b = ((bits >> 16) & 0xff) as f32 / 255.0;
    Color::from_rgba(r, g, b, 1.0)
}

#[cfg(all(feature = "gdext-bindings", target_pointer_width = "64"))]
const _: () = {
    use std::mem::{offset_of, size_of};
    let handle = size_of::<Gd<Line2D>>();
    assert!(size_of::<FunctionData>() == handle + 24);
    if handle == 16 {
        assert!(offset_of!(FunctionData, line) == 0);
        assert!(offset_of!(FunctionData, color) == 16);
        assert!(offset_of!(FunctionData, written) == 32);
    }
    assert!(offset_of!(FunctionDrawer, lines) == 0);
    assert!(offset_of!(FunctionDrawer, parent) == 48);
    assert!(offset_of!(FunctionDrawer, line_z_index) == 48 + size_of::<Gd<Control>>());
};

#[cfg(feature = "gdext-bindings")]
impl FunctionDrawer {
    pub(crate) fn new(parent: Gd<Control>, line_z_index: i32) -> Self {
        Self {
            lines: HashMap::new(),
            parent,
            line_z_index,
        }
    }

    pub(crate) fn get_all_functions(&self) -> Vec<u32> {
        self.lines.keys().map(|key| *key).collect()
    }

    /// Creates the soldier's `Line2D` on first sight and appends newly revealed points from `points[written..new_len]`.
    pub(crate) fn update_function(
        &mut self,
        id: u32,
        points: &[(f64, f64)],
        new_len: usize,
        color: u32,
    ) -> usize {
        let curve = self.lines.entry(id).or_insert_with(|| {
            let color = color_from_packed(i64::from(color));
            let mut line = Line2D::new_alloc();
            line.set_default_color(color);
            line.set_z_index(self.line_z_index);
            self.parent.add_child(&line);
            FunctionData {
                line,
                color,
                written: 0,
            }
        });
        let Some(window) = append_window(curve.written, new_len) else {
            return 0;
        };
        let slice = &points[window];
        for &(x, y) in slice {
            curve
                .line
                .add_point_ex(Vector2::new(x as f32, y as f32))
                .index(ADD_POINT_INDEX)
                .done();
        }
        curve.written = new_len;
        slice.len()
    }

    /// Removes a curve from the table and queues its `Line2D` node for deletion.
    pub(crate) fn remove_function(&mut self, id: u32) -> bool {
        if let Some(mut curve) = self.lines.remove(&id) {
            curve.line.queue_free();
            true
        } else {
            false
        }
    }

    /// Updates position, stroke width, scale, and joint mode on all active `Line2D` nodes.
    pub(crate) fn update_transform(&mut self, x: f32, y: f32, scale: f32, flip: bool) -> i64 {
        let position = Vector2::new(x, y);
        let scale = Vector2::new(if flip { -scale } else { scale }, -scale);
        for curve in self.lines.values_mut() {
            curve.line.set_position(position);
            curve.line.set_width(LINE_WIDTH);
            curve.line.set_scale(scale);
            curve.line.set_joint_mode(LINE_JOINT_MODE);
        }
        self.lines.len() as i64
    }

    /// Updates the curve's alpha channel so both the `Line2D` and comet-head circles share the faded color.
    pub(crate) fn update_function_fade(&mut self, id: u32, alpha: f64) -> Option<f64> {
        let curve = self.lines.get_mut(&id)?;
        curve.color.a = alpha as f32;
        curve.line.set_default_color(curve.color);
        Some(f64::from(curve.color.a))
    }

    /// Draws comet-head circles on `plane` using `plane`'s active `CanvasItem` transform.
    pub(crate) fn draw(&self, plane: &mut Control) {
        for curve in self.lines.values() {
            let count = curve.line.get_point_count();
            for (index, radius) in comet_head_samples(count as usize) {
                let pos = curve.line.get_point_position(index as i32);
                plane
                    .draw_circle_ex(pos, radius, curve.color)
                    .filled(COMET_FILLED)
                    .width(COMET_WIDTH)
                    .antialiased(COMET_ANTIALIASED)
                    .done();
            }
        }
    }

    /// Frees all `Line2D` children and clears the curve map.
    pub(crate) fn clear_functions(&mut self) {
        for curve in self.lines.values_mut() {
            curve.line.queue_free();
        }
        self.lines.clear();
    }
}

#[cfg(all(test, feature = "gdext-bindings", not(feature = "player-build")))]
mod tests {
    use crate::function_drawer;
    include!("../re/scaffold/unit_tests/function_drawer__d1_tests.rs");
}

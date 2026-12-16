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

/// Deterministic model tracking how many points have been appended per curve ID.
#[derive(Debug, Default, Clone)]
pub struct CurveStore {
    written: std::collections::BTreeMap<i32, usize>,
}

impl CurveStore {
    /// Creates an empty curve store.
    pub fn new() -> Self {
        Self::default()
    }

    /// Returns how many points a call to `update_function` would append for `player_id`.
    pub fn points_to_append(&self, player_id: i32, new_len: usize) -> usize {
        let written = self.written.get(&player_id).copied().unwrap_or(0);
        append_window(written, new_len).map(|r| r.len()).unwrap_or(0)
    }

    /// Commits an `update_function` step, advancing `written` only when `new_len > written`.
    pub fn commit(&mut self, player_id: i32, new_len: usize) -> Option<std::ops::Range<usize>> {
        let written = self.written.get(&player_id).copied().unwrap_or(0);
        let w = append_window(written, new_len)?;
        self.written.insert(player_id, new_len);
        Some(w)
    }

    /// Returns the number of points written so far for `player_id`.
    pub fn written(&self, player_id: i32) -> Option<usize> {
        self.written.get(&player_id).copied()
    }

    /// Returns the number of active curves.
    pub fn len(&self) -> usize {
        self.written.len()
    }

    /// Returns `true` if no curves are tracked.
    pub fn is_empty(&self) -> bool {
        self.written.is_empty()
    }
}

/// Width passed to `Line2D::set_width` in world units.
pub const LINE_WIDTH: f32 = 0.125;

/// Joint mode passed to `Line2D::set_joint_mode` (`2` = `LineJointMode::ROUND`).
pub const LINE_JOINT_MODE_ROUND: i32 = 2;

/// Initial `z_index` assigned to `FunctionDrawer` before `GraphwarPlane::init` sets `plane_z + 1`.
pub const DEFAULT_Z_INDEX: i32 = 1;

/// Trajectory reveal rate in points per simulation tick.
pub const REVEAL_POINTS_PER_TICK: f64 = 30.0;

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

/// Unpacks a 24-bit packed RGB value (low byte R, mid byte G, high byte B) into normalized RGBA with alpha `1.0`.
#[inline]
pub fn unpack_rgb_color(packed: u32) -> [f32; 4] {
    [
        (packed & 255) as f32 / 255.0,
        ((packed >> 8) & 255) as f32 / 255.0,
        ((packed >> 16) & 255) as f32 / 255.0,
        1.0,
    ]
}

/// Computes the number of trajectory points revealed at `fractional_tick`: `min(total_points, trunc((fractional_tick - active_tick) * 30.0))`.
#[inline]
pub fn revealed_point_count(
    fractional_tick: f64,
    active_tick: u32,
    total_points: usize,
) -> usize {
    let elapsed = fractional_tick - active_tick as f64;
    let raw = if elapsed.is_finite() && elapsed > 0.0 {
        (elapsed * REVEAL_POINTS_PER_TICK) as usize
    } else {
        0
    };
    raw.min(total_points)
}

/// Single comet-head circle primitive drawn at the tip of a trajectory.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct CometCircle {
    pub pos: (f32, f32),
    pub radius: f32,
    pub color: [f32; 4],
}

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

/// Builds comet-head circle primitives for `points`, inheriting the curve's current RGBA (including fade alpha).
pub fn comet_head_circles(points: &[(f32, f32)], color: [f32; 4]) -> Vec<CometCircle> {
    comet_head_samples(points.len())
        .map(|(index, radius)| CometCircle {
            pos: points[index],
            radius,
            color,
        })
        .collect()
}

/// Rendering backend receiving `Line2D` and `CanvasItem` operations from [`FunctionDrawerCore`].
pub trait FunctionDrawerHost {
    /// Creates a `Line2D` child on the board with `color` and `z_index`, returning its handle.
    fn create_line(&mut self, color: [f32; 4], z_index: i32) -> u64;
    /// Appends a point to `line_handle` (`index` is always [`ADD_POINT_INDEX`]).
    fn add_line_point(&mut self, line_handle: u64, pos: (f32, f32), index: i32);
    /// Updates the default color (including fade alpha) of `line_handle`.
    fn set_line_default_color(&mut self, line_handle: u64, color: [f32; 4]);
    /// Updates the `z_index` of `line_handle`.
    fn set_line_z_index(&mut self, line_handle: u64, z_index: i32);
    /// Updates position, stroke width, scale, and joint mode on `line_handle`.
    fn set_line_transform(
        &mut self,
        line_handle: u64,
        position: (f32, f32),
        width: f32,
        scale: (f32, f32),
        joint_mode: i32,
    );
    /// Queues `line_handle` for deletion (`queue_free`).
    fn queue_free_line(&mut self, line_handle: u64);
    /// Draws a comet-head circle on the parent board canvas.
    fn draw_circle(
        &mut self,
        pos: (f32, f32),
        radius: f32,
        color: [f32; 4],
        filled: bool,
        width: f32,
        antialiased: bool,
    );
}

#[derive(Clone, Debug)]
struct FunctionLineEntry {
    handle: u64,
    color: [f32; 4],
    points: Vec<(f32, f32)>,
    written: usize,
}

/// Engine-agnostic core state for `FunctionDrawer`, tracking per-entity `Line2D` handles, fade colors, and point cursors.
#[derive(Clone, Debug)]
pub struct FunctionDrawerCore {
    lines: std::collections::HashMap<u32, FunctionLineEntry>,
    z_index: i32,
}

impl Default for FunctionDrawerCore {
    fn default() -> Self {
        Self::new()
    }
}

impl FunctionDrawerCore {
    /// Creates an empty `FunctionDrawerCore` with `z_index = 1`.
    pub fn new() -> Self {
        Self {
            lines: std::collections::HashMap::new(),
            z_index: DEFAULT_Z_INDEX,
        }
    }

    /// Returns the configured `z_index` for trajectory lines.
    pub fn z_index(&self) -> i32 {
        self.z_index
    }

    /// Sets `z_index` and updates all existing `Line2D` children.
    pub fn set_z_index(&mut self, z_index: i32, host: &mut dyn FunctionDrawerHost) {
        self.z_index = z_index;
        for entry in self.lines.values() {
            host.set_line_z_index(entry.handle, z_index);
        }
    }

    /// Returns all currently tracked entity IDs in ascending order.
    pub fn get_all_functions(&self) -> Vec<u32> {
        let mut ids: Vec<_> = self.lines.keys().copied().collect();
        ids.sort_unstable();
        ids
    }

    /// Returns the number of active `Line2D` curves.
    pub fn line_count(&self) -> usize {
        self.lines.len()
    }

    /// Returns the number of points appended so far for `entity_id`.
    pub fn written_points(&self, entity_id: u32) -> Option<usize> {
        self.lines.get(&entity_id).map(|e| e.written)
    }

    /// Returns the current RGBA color (including fade alpha) for `entity_id`.
    pub fn color_of(&self, entity_id: u32) -> Option<[f32; 4]> {
        self.lines.get(&entity_id).map(|e| e.color)
    }

    /// Incrementally appends `points[written..new_len]` to the curve for `entity_id`.
    ///
    /// Panics if `new_len > points.len()`.
    pub fn update_function(
        &mut self,
        entity_id: u32,
        points: &[(f64, f64)],
        new_len: usize,
        packed_color: u32,
        host: &mut dyn FunctionDrawerHost,
    ) -> usize {
        if !self.lines.contains_key(&entity_id) {
            let color = unpack_rgb_color(packed_color);
            let handle = host.create_line(color, self.z_index);
            self.lines.insert(
                entity_id,
                FunctionLineEntry {
                    handle,
                    color,
                    points: Vec::new(),
                    written: 0,
                },
            );
        }

        let entry = self.lines.get_mut(&entity_id).expect("line entry ensured");
        let Some(window) = append_window(entry.written, new_len) else {
            return 0;
        };

        let slice = &points[window];
        for &(x, y) in slice {
            let pt = (x as f32, y as f32);
            entry.points.push(pt);
            host.add_line_point(entry.handle, pt, ADD_POINT_INDEX);
        }
        entry.written = new_len;
        slice.len()
    }

    /// Updates the alpha channel of `entity_id`'s cached color and applies it to its `Line2D`.
    pub fn update_function_fade(
        &mut self,
        entity_id: u32,
        alpha: f64,
        host: &mut dyn FunctionDrawerHost,
    ) -> bool {
        let Some(entry) = self.lines.get_mut(&entity_id) else {
            return false;
        };
        entry.color[3] = alpha as f32;
        host.set_line_default_color(entry.handle, entry.color);
        true
    }

    /// Removes and frees a single curve by `entity_id`.
    pub fn remove_function(
        &mut self,
        entity_id: u32,
        host: &mut dyn FunctionDrawerHost,
    ) -> bool {
        let Some(entry) = self.lines.remove(&entity_id) else {
            return false;
        };
        host.queue_free_line(entry.handle);
        true
    }

    /// Removes and frees all curves.
    pub fn clear_functions(&mut self, host: &mut dyn FunctionDrawerHost) -> usize {
        let count = self.lines.len();
        for entry in self.lines.values() {
            host.queue_free_line(entry.handle);
        }
        self.lines.clear();
        count
    }

    /// Applies the board transform (center `(cx, cy)`, width `0.125`, scale `(±scale, -scale)`, round joints) to all curves.
    pub fn update_transform(
        &self,
        cx: f32,
        cy: f32,
        scale: f32,
        flip_x: bool,
        host: &mut dyn FunctionDrawerHost,
    ) -> usize {
        let sx = if flip_x { -scale } else { scale };
        let sy = -scale;
        for entry in self.lines.values() {
            host.set_line_transform(
                entry.handle,
                (cx, cy),
                LINE_WIDTH,
                (sx, sy),
                LINE_JOINT_MODE_ROUND,
            );
        }
        self.lines.len()
    }

    /// Draws up to five diminishing comet-head circles at the tip of each curve.
    pub fn draw(&self, host: &mut dyn FunctionDrawerHost) -> usize {
        let mut total = 0;
        for entry in self.lines.values() {
            for circle in comet_head_circles(&entry.points, entry.color) {
                host.draw_circle(
                    circle.pos,
                    circle.radius,
                    circle.color,
                    COMET_FILLED,
                    COMET_WIDTH,
                    COMET_ANTIALIASED,
                );
                total += 1;
            }
        }
        total
    }

    /// Synchronizes active curves, revealed points, and fade alpha from `GraphwarFunctionManager`.
    pub fn sync_from_function_manager(
        &mut self,
        func_mgr: &crate::graphwar_function_manager::GraphwarFunctionManager,
        soldiers: &crate::graphwar_soldier_manager::SoldierTable,
        colors: &crate::graphwar_color_manager::GraphwarColorManager,
        tick: u32,
        fractional_tick: f64,
        host: &mut dyn FunctionDrawerHost,
    ) -> usize {
        let active = func_mgr.get_active_functions_on_tick(tick);
        let existing = self.get_all_functions();
        for id in existing {
            if !active.contains(&id) {
                self.remove_function(id, host);
            }
        }

        let mut appended = 0;
        for id in active {
            let data = func_mgr.data.lock().expect("function data mutex poisoned");
            let (Some(points), Some(active_tick)) = (
                data.get_function_points(id),
                data.get_function_active_tick(id),
            ) else {
                continue;
            };
            let new_len = revealed_point_count(fractional_tick, active_tick, points.len());
            let packed_color = function_color(id, soldiers, colors);
            appended += self.update_function(id, points, new_len, packed_color, host);
            let fade = data.get_function_fade_on_tick(id, tick);
            self.update_function_fade(id, fade, host);
        }
        appended
    }
}

#[cfg(feature = "gdext-bindings")]
mod live {
    //! Godot `Line2D`-backed `FunctionDrawer` embedded inside `GraphwarPlane`.

    use std::collections::HashMap;

    use godot::classes::line_2d::LineJointMode;
    use godot::classes::{Control, Line2D};
    use godot::prelude::*;

    use crate::function_drawer::{self, ADD_POINT_INDEX, LINE_WIDTH};

    /// Joint style applied to every trajectory `Line2D`.
    pub const LINE_JOINT_MODE: LineJointMode = LineJointMode::ROUND;

    struct Curve {
        line: Gd<Line2D>,
        color: Color,
        written: usize,
    }

    /// Per-soldier trajectory renderer attached to a `GraphwarPlane` control.
    pub struct FunctionDrawer {
        lines: HashMap<i32, Curve>,
        parent: Gd<Control>,
        line_z_index: i32,
    }

    /// Unpacks the low 24 bits of `packed` (R in low byte, G in mid byte, B in high byte) into an opaque `Color`.
    fn color_from_packed(packed: i64) -> Color {
        let bits = packed as u64;
        let r = (bits & 0xff) as f32 / 255.0;
        let g = ((bits >> 8) & 0xff) as f32 / 255.0;
        let b = ((bits >> 16) & 0xff) as f32 / 255.0;
        Color::from_rgba(r, g, b, 1.0)
    }

    impl FunctionDrawer {
        pub(crate) fn new(parent: Gd<Control>, line_z_index: i32) -> Self {
            Self {
                lines: HashMap::new(),
                parent,
                line_z_index,
            }
        }

        pub(crate) fn get_all_functions(&self) -> Vec<i32> {
            self.lines.keys().copied().collect()
        }

        /// Creates the soldier's `Line2D` on first sight and appends newly revealed points from `points[written..new_len]`.
        pub(crate) fn update_function(
            &mut self,
            id: i32,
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
                Curve {
                    line,
                    color,
                    written: 0,
                }
            });
            let Some(window) = function_drawer::append_window(curve.written, new_len) else {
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
        pub(crate) fn remove_function(&mut self, id: i32) -> bool {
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
        pub(crate) fn update_function_fade(&mut self, id: i32, alpha: f64) -> Option<f64> {
            let curve = self.lines.get_mut(&id)?;
            curve.color.a = alpha as f32;
            curve.line.set_default_color(curve.color);
            Some(f64::from(curve.color.a))
        }

        /// Draws comet-head circles on `plane` using `plane`'s active `CanvasItem` transform.
        pub(crate) fn draw(&self, plane: &mut Control) {
            for curve in self.lines.values() {
                let count = curve.line.get_point_count();
                for (index, radius) in function_drawer::comet_head_samples(count as usize) {
                    let pos = curve.line.get_point_position(index as i32);
                    plane
                        .draw_circle_ex(pos, radius, curve.color)
                        .filled(function_drawer::COMET_FILLED)
                        .width(function_drawer::COMET_WIDTH)
                        .antialiased(function_drawer::COMET_ANTIALIASED)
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

        pub(crate) fn line(&self, id: i32) -> Option<&Gd<Line2D>> {
            self.lines.get(&id).map(|curve| &curve.line)
        }

        pub(crate) fn written(&self, id: i32) -> Option<usize> {
            self.lines.get(&id).map(|curve| curve.written)
        }

        pub(crate) fn alpha(&self, id: i32) -> Option<f32> {
            self.lines.get(&id).map(|curve| curve.color.a)
        }

        pub(crate) fn line_count(&self) -> usize {
            self.lines.len()
        }
    }

    #[cfg(all(test, not(feature = "player-build")))]
    mod tests {
        include!("../re/scaffold/unit_tests/function_drawer__d1_tests.rs");
    }
}

#[cfg(feature = "gdext-bindings")]
pub use live::*;

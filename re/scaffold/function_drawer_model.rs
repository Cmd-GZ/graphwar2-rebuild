// Engine-free curve, draw-call and append tests.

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

/// Joint mode passed to `Line2D::set_joint_mode` (`2` = `LineJointMode::ROUND`).
pub const LINE_JOINT_MODE_ROUND: i32 = 2;

/// Initial `z_index` assigned to `FunctionDrawer` before `GraphwarPlane::init` sets `plane_z + 1`.
pub const DEFAULT_Z_INDEX: i32 = 1;

/// Trajectory reveal rate in points per simulation tick.
pub const REVEAL_POINTS_PER_TICK: f64 = 30.0;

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

    /// Returns current entity IDs in this table's bucket order.
    pub fn get_all_functions(&self) -> Vec<u32> {
        self.lines.keys().copied().collect()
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
        points: &[impl Copy + Into<(f64, f64)>],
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
        for &point in slice {
            let (x, y) = point.into();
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

    /// Queues the cached line for deletion, then removes it from the table.
    pub fn remove_function(
        &mut self,
        entity_id: u32,
        host: &mut dyn FunctionDrawerHost,
    ) -> bool {
        if let Some(entry) = self.lines.get(&entity_id) {
            host.queue_free_line(entry.handle);
        }
        self.lines.remove(&entity_id).is_some()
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
            let Some(points) = data.get_function_points(id) else {
                continue;
            };
            let active_tick = data.get_function_active_tick(id).unwrap();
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
impl FunctionDrawer {
    pub(crate) fn line(&self, id: u32) -> Option<&Gd<Line2D>> {
        self.lines.get(&id).map(|curve| &curve.line)
    }

    pub(crate) fn written(&self, id: u32) -> Option<usize> {
        self.lines.get(&id).map(|curve| curve.written)
    }

    pub(crate) fn appended_since(&self, id: u32, before: Option<usize>) -> usize {
        self.written(id)
            .unwrap_or(0)
            .saturating_sub(before.unwrap_or(0))
    }

    pub(crate) fn alpha(&self, id: u32) -> Option<f32> {
        self.lines.get(&id).map(|curve| curve.color.a)
    }

    pub(crate) fn line_count(&self) -> usize {
        self.lines.len()
    }
}

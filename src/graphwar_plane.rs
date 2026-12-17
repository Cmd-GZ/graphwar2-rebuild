//! Battlefield plane `Control` node (`GraphwarPlane`) and board-to-pixel geometry.
//! Orchestrates the child `AxisDrawer`, `EntityDrawer`, and `EffectDrawer` controls alongside inline `ObstacleDrawer` and `FunctionDrawer` layers.

use crate::graphwar_event as ge;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_plane::*;

/// Registered Godot class name for the plane control.
pub const CLASS_NAME: &str = "GraphwarPlane";

/// Obstacle bitmap width in pixels.
pub const CANVAS_W: u32 = crate::plane::CANVAS_W;

/// Obstacle bitmap height in pixels.
pub const CANVAS_H: u32 = crate::plane::CANVAS_H;

/// Board width in world units (`x` spans `[-25.0, 25.0]`).
pub const BOARD_W: f64 = crate::plane::BOARD_W;

/// Board height in world units (`y` spans `[-15.0, 15.0]`).
pub const BOARD_H: f64 = crate::plane::BOARD_H;

/// Pixels per world unit (`1000.0 / 50.0 = 20.0`).
pub const PX_PER_UNIT: f64 = CANVAS_W as f64 / BOARD_W;

/// Horizontal scale numerator used in board-to-pixel conversion.
pub const X_SCALE_MUL: f64 = 1000.0;
/// Horizontal scale denominator used in board-to-pixel conversion.
pub const X_SCALE_DIV: f64 = 50.0;
/// Pixel origin offset corresponding to board center `(0.0, 0.0)`.
pub const PIXEL_OFFSET: (f64, f64) = (500.0, 300.0);

/// Converts board world coordinates `(x, y)` to obstacle bitmap pixel coordinates.
/// Multiplies by `1000.0` before dividing by `50.0` to preserve floating-point rounding order,
/// then performs a saturating toward-zero conversion (`NaN` maps to `0`).
#[inline]
pub fn to_pixel(x: f64, y: f64) -> (i32, i32) {
    let px = x * X_SCALE_MUL / X_SCALE_DIV + PIXEL_OFFSET.0;
    let py = y * X_SCALE_MUL / X_SCALE_DIV + PIXEL_OFFSET.1;
    (px as i32, py as i32)
}

/// Dirty rectangle in pixel space stored as corner coordinates `(min_x, min_y, max_x, max_y)`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct PixelRect {
    pub min_x: i32,
    pub min_y: i32,
    pub max_x: i32,
    pub max_y: i32,
}

impl PixelRect {
    /// Width in pixels.
    pub const fn width(self) -> i32 {
        self.max_x.wrapping_sub(self.min_x)
    }
    /// Height in pixels.
    pub const fn height(self) -> i32 {
        self.max_y.wrapping_sub(self.min_y)
    }
}

/// Wire discriminant for `AddObstacleEvent`.
pub const ENTITY_TAG_A: u32 = 0x28;
/// Wire discriminant for `DestroyObstacleEvent`.
pub const ENTITY_TAG_B: u32 = 0x29;

/// Returns `true` if `tag` is an obstacle add or destroy event discriminant.
#[inline]
pub fn is_partial_update_tag(tag: u32) -> bool {
    tag == ENTITY_TAG_A || tag == ENTITY_TAG_B
}

pub use obstacle_partial_update_rect as obstacle_rect;

/// Computes and appends an obstacle dirty rectangle for `tag`, panicking on any non-obstacle tag.
pub fn obstacle_partial_update_event(
    rects: &mut Vec<PixelRect>,
    tag: u32,
    x: f64,
    y: f64,
    size: f64,
) -> PixelRect {
    if !is_partial_update_tag(tag) {
        panic!();
    }
    let rect = obstacle_rect(x, y, size);
    rects.push(rect);
    rect
}

/// Extracts the pixel dirty rectangle from an `AddObstacle` or `DestroyObstacle` event.
pub fn queued_obstacle_rect(event: &crate::graphwar_event::GraphwarEvent) -> PixelRect {
    use crate::graphwar_event::GraphwarEvent::{AddObstacle, DestroyObstacle};
    match *event {
        AddObstacle(ge::AddObstacleEvent {
            pos_x,
            pos_y,
            radius,
        })
        | DestroyObstacle(ge::DestroyObstacleEvent {
            pos_x,
            pos_y,
            radius,
        }) => obstacle_partial_update_rect(pos_x, pos_y, radius),
        _ => panic!(),
    }
}

/// Flushes queued obstacle dirty rectangles through `update` if non-empty and clears the queue while preserving capacity.
pub fn flush_obstacle_updates<T>(
    rects: &mut Vec<PixelRect>,
    resolve: impl FnOnce() -> Option<(T, bool)>,
    mut update: impl FnMut(&mut T, PixelRect, bool),
) -> usize {
    if rects.is_empty() {
        return 0;
    }
    let mut count = 0;
    if let Some((mut target, flip)) = resolve() {
        for &rect in rects.iter() {
            update(&mut target, rect, flip);
        }
        count = rects.len();
    }
    rects.clear();
    count
}

/// Clears `rects` without releasing capacity and pushes a single full-canvas dirty rectangle.
pub fn reset_partial_updates(rects: &mut Vec<PixelRect>) {
    rects.clear();
    rects.push(FULL_CANVAS_RECT);
}

/// Board border rectangle `(x, y, width, height)` in world coordinates.
pub const BOARD_RECT: (f32, f32, f32, f32) = (-25.0, -15.0, 50.0, 30.0);

/// Solid black border color `(r, g, b, a)`.
pub const BOARD_COLOR: (f32, f32, f32, f32) = (0.0, 0.0, 0.0, 1.0);

/// Stroke width of the board border in world units.
pub const BOARD_WIDTH: f32 = 0.2;

/// Whether the board border rectangle is filled (`false` = hollow outline).
pub const BOARD_FILLED: bool = false;

/// Whether antialiasing is enabled when drawing the board border.
pub const BOARD_ANTIALIASED: bool = false;

/// Godot signal connected during `ready`.
pub const RESIZED_SIGNAL: &str = "resized";
/// Handler method bound to `RESIZED_SIGNAL`.
pub const RESIZED_HANDLER: &str = "on_resized";

/// Opaque handle representing a child node instance in engine-independent models.
pub type NodeRef = u64;

/// Engine-independent state model for `GraphwarPlane` dirty rectangles and lifecycle flags.
#[derive(Clone, Debug, Default)]
pub struct PlaneIntent {
    /// Queued obstacle dirty rectangles awaiting texture upload.
    pub partial_updates: Vec<PixelRect>,
    /// Whether `ready_plan` has been executed.
    pub ready: bool,
    /// Bound `EntityDrawer` instance handle, if any.
    pub entity_drawer: Option<NodeRef>,
    /// Total number of `update_entities` calls recorded.
    pub entity_update_requests: u32,
}

impl PlaneIntent {
    pub fn new() -> Self {
        Self::default()
    }

    /// Marks the plane ready and returns `((signal, handler), subscribed_events)`.
    pub fn ready_plan(&mut self) -> ((&'static str, &'static str), Vec<&'static str>) {
        self.ready = true;
        (
            (RESIZED_SIGNAL, RESIZED_HANDLER),
            PLANE_READY_EVENTS.to_vec(),
        )
    }

    /// Returns `(pending_rect_count, needs_team_overview)` for the current frame.
    pub fn process_plan(&self) -> (usize, bool) {
        (self.partial_updates.len(), !self.partial_updates.is_empty())
    }

    /// Pushes an obstacle dirty rectangle into `partial_updates`.
    pub fn on_obstacle_partial_update(&mut self, tag: u32, x: f64, y: f64, size: f64) -> PixelRect {
        obstacle_partial_update_event(&mut self.partial_updates, tag, x, y, size)
    }

    /// Marks the bound `EntityDrawer` dirty for the next frame and returns its handle.
    pub fn update_entities(&mut self) -> Option<NodeRef> {
        self.entity_update_requests += 1;
        self.entity_drawer
    }
}

/// Full-canvas dirty rectangle `(0, 0, 1000, 600)` pushed on initialization, resize, and state reset.
pub const FULL_CANVAS_RECT: PixelRect = PixelRect {
    min_x: 0,
    min_y: 0,
    max_x: CANVAS_W as i32,
    max_y: CANVAS_H as i32,
};

/// Child `Control` drawer classes added in order by `GraphwarPlane::init`.
pub const PLANE_CHILD_CLASSES: [&str; 3] = ["AxisDrawer", "EntityDrawer", "EffectDrawer"];

/// Backend obstacle event names subscribed in order by `GraphwarPlane::ready`.
pub const PLANE_READY_EVENTS: [&str; 3] = [
    "add_obstacle_event",
    "destroy_obstacle_event",
    "clear_obstacles_event",
];

/// Relative `z_index` offset for `AxisDrawer` (`z - 1`).
pub const Z_OFFSET_AXIS: i32 = -1;
/// Relative `z_index` offset for `ObstacleDrawer` (`z`).
pub const Z_OFFSET_OBSTACLE: i32 = 0;
/// Relative `z_index` offset for `FunctionDrawer` lines (`z + 1`).
pub const Z_OFFSET_FUNCTION: i32 = 1;
/// Relative `z_index` offset for `EntityDrawer` (`z + 2`).
pub const Z_OFFSET_ENTITY: i32 = 2;
/// Relative `z_index` offset for `EffectDrawer` (`z + 3`).
pub const Z_OFFSET_EFFECT: i32 = 3;

/// Computes the pixel dirty rectangle for an obstacle modification by ceiling `size` in world units first.
pub fn obstacle_partial_update_rect(x: f64, y: f64, size: f64) -> PixelRect {
    let (px, py) = to_pixel(x, y);
    let r = (size.ceil() * X_SCALE_MUL / X_SCALE_DIV) as i32;
    PixelRect {
        min_x: px.wrapping_sub(r),
        min_y: py.wrapping_sub(r),
        max_x: px.wrapping_add(r),
        max_y: py.wrapping_add(r),
    }
}

/// Live client managers queried during `GraphwarPlaneCore::draw`.
pub struct PlaneDrawContext<'a> {
    pub functions: &'a crate::graphwar_function_manager::GraphwarFunctionManager,
    pub soldiers: &'a crate::graphwar_soldier_manager::SoldierTable,
    pub colors: &'a crate::graphwar_color_manager::GraphwarColorManager,
    pub modes: &'a crate::graphwar_mode_manager::GraphwarModeManager,
    pub tick_handler: &'a crate::graphwar_tick_handler::GraphwarTickHandler,
}

/// Engine host interface abstracting scene-tree and canvas operations for `GraphwarPlaneCore`.
pub trait PlaneHost {
    fn add_child_drawer(&mut self, class_name: &'static str) -> u64;
    fn set_clip_contents(&mut self, clip: bool);
    fn set_child_z_index(&mut self, child_handle: u64, z_index: i32);
    fn set_child_size(&mut self, child_handle: u64, size: (f32, f32));
    fn connect_signal(&mut self, signal: &'static str, handler: &'static str);
    fn subscribe_event(&mut self, event_name: &'static str);
    fn queue_redraw(&mut self);
    fn draw_set_transform(&mut self, position: (f32, f32), rotation: f32, scale: (f32, f32));
    fn draw_rect(
        &mut self,
        rect: (f32, f32, f32, f32),
        color: (f32, f32, f32, f32),
        filled: bool,
        width: f32,
        antialiased: bool,
    );
    fn obstacle_host(&mut self) -> &mut dyn crate::obstacle_drawer::ObstacleDrawerHost;
    fn function_host(&mut self) -> &mut dyn crate::function_drawer::FunctionDrawerHost;
    fn mark_entity_drawer_dirty(&mut self);
    fn clear_effect_drawer_effects(&mut self);
    fn set_axis_drawer_mode(&mut self, mode: crate::axis_drawer::AxisMode);
}

/// Pure Rust core driving `GraphwarPlane` lifecycle, obstacle updates, and trajectory rendering.
#[derive(Clone, Debug)]
pub struct GraphwarPlaneCore {
    pub obstacle_drawer: crate::obstacle_drawer::ObstacleDrawerCore,
    pub partial_updates: Vec<PixelRect>,
    pub function_drawer: crate::function_drawer::FunctionDrawerCore,
    pub axis_drawer: crate::axis_drawer::AxisDrawerCore,
    pub axis_drawer_handle: u64,
    pub entity_drawer_handle: u64,
    pub effect_drawer_handle: u64,
    pub plane_z_index: i32,
}

impl GraphwarPlaneCore {
    /// Mounts child drawers, enables content clipping, assigns relative z-indices, and seeds a full-canvas update.
    pub fn init(plane_z_index: i32, host: &mut dyn PlaneHost) -> Self {
        let axis_drawer_handle = host.add_child_drawer(PLANE_CHILD_CLASSES[0]);
        let entity_drawer_handle = host.add_child_drawer(PLANE_CHILD_CLASSES[1]);
        let effect_drawer_handle = host.add_child_drawer(PLANE_CHILD_CLASSES[2]);

        host.set_clip_contents(true);

        host.set_child_z_index(axis_drawer_handle, plane_z_index + Z_OFFSET_AXIS);
        let mut function_drawer = crate::function_drawer::FunctionDrawerCore::new();
        function_drawer.set_z_index(plane_z_index + Z_OFFSET_FUNCTION, host.function_host());
        host.set_child_z_index(entity_drawer_handle, plane_z_index + Z_OFFSET_ENTITY);
        host.set_child_z_index(effect_drawer_handle, plane_z_index + Z_OFFSET_EFFECT);

        Self {
            obstacle_drawer: crate::obstacle_drawer::ObstacleDrawerCore::new(),
            partial_updates: vec![FULL_CANVAS_RECT],
            function_drawer,
            axis_drawer: crate::axis_drawer::AxisDrawerCore::new(),
            axis_drawer_handle,
            entity_drawer_handle,
            effect_drawer_handle,
            plane_z_index,
        }
    }

    /// Connects `resized` to `on_resized`, performs an initial resize sync, and subscribes to obstacle events.
    pub fn ready(&mut self, size: (f32, f32), host: &mut dyn PlaneHost) {
        host.connect_signal(RESIZED_SIGNAL, RESIZED_HANDLER);
        self.on_resized(size, host);
        for event_name in PLANE_READY_EVENTS {
            host.subscribe_event(event_name);
        }
    }

    /// Synchronizes child control sizes and resets `partial_updates` to the full canvas.
    pub fn on_resized(&mut self, size: (f32, f32), host: &mut dyn PlaneHost) {
        host.set_child_size(self.axis_drawer_handle, size);
        host.set_child_size(self.entity_drawer_handle, size);
        host.set_child_size(self.effect_drawer_handle, size);
        reset_partial_updates(&mut self.partial_updates);
    }

    /// Marks entities dirty, clears active visual effects and function curves, and resets obstacle dirty regions.
    pub fn clear_state(&mut self, host: &mut dyn PlaneHost) {
        host.mark_entity_drawer_dirty();
        host.clear_effect_drawer_effects();
        self.function_drawer.clear_functions(host.function_host());
        reset_partial_updates(&mut self.partial_updates);
    }

    /// Flags `EntityDrawer` to rebuild its entity nodes on the next frame.
    pub fn update_entities(&mut self, host: &mut dyn PlaneHost) {
        host.mark_entity_drawer_dirty();
    }

    /// Appends a dirty rectangle for an `AddObstacle` or `DestroyObstacle` event.
    pub fn on_obstacle_partial_update_event(
        &mut self,
        tag: u32,
        x: f64,
        y: f64,
        size: f64,
    ) -> PixelRect {
        obstacle_partial_update_event(&mut self.partial_updates, tag, x, y, size)
    }

    /// Resets `partial_updates` to the full canvas on `clear_obstacles_event`.
    pub fn on_clear_obstacles_event(&mut self) {
        reset_partial_updates(&mut self.partial_updates);
    }

    /// Queues a redraw and flushes pending obstacle dirty rectangles into `ObstacleDrawer` when connected.
    pub fn process(
        &mut self,
        size: (f32, f32),
        team_overview: u32,
        obstacle_table: Option<&crate::graphwar_obstacle_manager::GraphwarObstacleManager>,
        host: &mut dyn PlaneHost,
    ) -> usize {
        host.queue_redraw();
        flush_obstacle_updates(
            &mut self.partial_updates,
            || {
                obstacle_table
                    .map(|table| (table, crate::entity_drawer::team_mirror(team_overview)))
            },
            |table, rect, flip| {
                self.obstacle_drawer
                    .update_from_table(size, table, rect, flip, host.obstacle_host());
            },
        )
    }

    /// Applies the board canvas transform, clears curves if disconnected, or renders the border,
    /// active function trajectories, comet heads, and axis mode when connected.
    pub fn draw(
        &mut self,
        size: (f32, f32),
        team_overview: u32,
        live: Option<&PlaneDrawContext<'_>>,
        host: &mut dyn PlaneHost,
    ) -> usize {
        let scale = size.0 / (X_SCALE_DIV as f32);
        let flip_x = crate::entity_drawer::team_mirror(team_overview);
        let cx = size.0 * 0.5;
        let cy = size.1 * 0.5;
        let sx = if flip_x { -scale } else { scale };

        host.draw_set_transform((cx, cy), 0.0, (sx, -scale));
        self.function_drawer
            .update_transform(cx, cy, scale, flip_x, host.function_host());

        let Some(ctx) = live else {
            self.function_drawer.clear_functions(host.function_host());
            return 0;
        };

        host.draw_rect(
            BOARD_RECT,
            BOARD_COLOR,
            BOARD_FILLED,
            BOARD_WIDTH,
            BOARD_ANTIALIASED,
        );

        let tick = ctx.tick_handler.current_tick;
        let ftick = ctx.tick_handler.get_fractional_tick();
        let appended = self.function_drawer.sync_from_function_manager(
            ctx.functions,
            ctx.soldiers,
            ctx.colors,
            tick,
            ftick,
            host.function_host(),
        );
        self.function_drawer.draw(host.function_host());

        let mode = self.axis_drawer.sync_from_mode_manager(ctx.modes);
        host.set_axis_drawer_mode(mode);

        appended
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_plane__tests.rs"]
mod tests;

#[cfg(feature = "gdext-bindings")]
mod node_class {
    //! Godot `Control` node implementation for `GraphwarPlane`.

    use crate::axis_drawer::AxisDrawer;
    use crate::effect_drawer::EffectDrawer;
    use crate::entity_drawer::EntityDrawer;
    use crate::function_drawer::FunctionDrawer;
    use crate::graphwar_backend::GraphwarBackend;
    use crate::graphwar_color_manager::GraphwarColorManager;
    use crate::graphwar_function_manager::GraphwarFunctionManager;
    use crate::graphwar_module_container::GraphwarModuleContainer;
    use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
    use crate::graphwar_plane::{self as gp, PixelRect};
    use crate::graphwar_soldier_manager::SoldierTable;
    use crate::graphwar_tick_handler::GraphwarTickHandler;
    use crate::obstacle_drawer::ObstacleDrawer;
    use godot::classes::{Control, IControl};
    use godot::prelude::*;
    use std::cell::RefCell;
    use std::rc::Rc;

    /// Fallback pixels-per-unit scale when the control has not yet received a non-zero layout size.
    const DEFAULT_BOARD_SCALE: f64 = gp::PX_PER_UNIT;

    /// Board width in world units.
    pub const BOARD_WIDTH_UNITS: f32 = 50.0;

    /// Board height in world units.
    pub const BOARD_HEIGHT_UNITS: f32 = 30.0;

    /// Half-extent multiplier for computing the board center from control size.
    pub const HALF: f32 = 0.5;

    /// Determines horizontal mirroring from the packed 4-byte `get_team_overview` flags.
    pub fn flip_from_overview_bits(flags: u32) -> bool {
        let a = flags >= 0x0100_0000 && (flags & 0x0001_0000) == 0;
        let b = (flags & 0x0000_0101) == 0x0000_0100;
        a || b
    }

    /// Computes `((center_x, center_y), scalar_scale)` from the plane control's pixel `size`.
    pub fn board_transform_args(size: Vector2) -> ((f32, f32), f32) {
        let (w, h) = (size.x, size.y);
        let s = if w > 0.0 { w / BOARD_WIDTH_UNITS } else { 0.0 };
        ((w * HALF, h * HALF), s)
    }

    /// Computes `(scale_x, scale_y)` from scalar `s`, horizontal mirror flag `flip`, and `flip_y`.
    pub fn board_scale_xy(s: f32, flip: bool, flip_y: bool) -> (f32, f32) {
        let sx = if flip { -s } else { s };
        let sy = if flip_y { -s } else { s };
        (sx, sy)
    }

    /// Optional diagnostic fill color matching `AxisDrawer::draw`'s white background.
    pub const BOARD_FILL_COLOR: (f32, f32, f32, f32) = (1.0, 1.0, 1.0, 1.0);

    /// Width argument passed for a filled `CanvasItem::draw_rect`.
    pub const BOARD_FILL_WIDTH: f32 = -1.0;

    /// Number of trajectory sample points revealed per simulation tick.
    pub const REVEAL_POINTS_PER_TICK: f64 =
        crate::graphwar_function_manager::REVEAL_POINTS_PER_TICK as f64;

    /// Extra point-equivalent window (`1800` points = `60` ticks) during which a finished curve fades out.
    pub const ACTIVE_TAIL_POINTS: usize =
        crate::graphwar_function_manager::ACTIVE_TAIL_POINTS as usize;

    /// Computes how many points of a trajectory of length `total` should be revealed at `fractional_tick`.
    pub fn revealed_points(fractional_tick: f64, active_tick: i64, total: usize) -> usize {
        let d = (fractional_tick - active_tick as f64) * REVEAL_POINTS_PER_TICK;
        let n = d as u64;
        (n.min(usize::MAX as u64) as usize).min(total)
    }

    /// Returns `true` if a trajectory starting at `active_tick` with `total` points is visible on `integer_tick`.
    pub fn is_active_function(integer_tick: i64, active_tick: i64, total: usize) -> bool {
        let (Ok(tick), Ok(active)) = (u32::try_from(integer_tick), u32::try_from(active_tick))
        else {
            return false;
        };
        crate::graphwar_function_manager::is_active_on_tick(tick, active, total)
    }

    /// Fixed-step 60 Hz accumulator helper returning `(ticks_to_advance, remaining_nanos)`,
    /// clamped to `max_catchup` ticks per frame.
    pub fn ticks_for_frame(accum_nanos: u64, delta_seconds: f64, max_catchup: u32) -> (u32, u64) {
        let step = crate::graphwar_tick_handler::NANOS_PER_TICK as u64;
        let add = if delta_seconds.is_finite() {
            (delta_seconds.clamp(0.0, 3600.0)
                * crate::graphwar_tick_handler::NANOS_PER_SECOND as f64)
                .round()
                .max(0.0) as u64
        } else {
            0
        };
        let mut acc = accum_nanos.saturating_add(add);
        let mut n = 0u32;
        while acc >= step && n < max_catchup {
            acc -= step;
            n += 1;
        }
        if n == max_catchup && max_catchup > 0 {
            acc = 0;
        }
        (n, acc)
    }

    /// Godot `Control` node hosting the battlefield axes, obstacles, trajectories, entities, and effects.
    #[repr(C)]
    #[derive(GodotClass)]
    #[class(base = Control)]
    pub struct GraphwarPlane {
        pub(crate) obstacle_drawer: ObstacleDrawer,
        partial_updates: Vec<PixelRect>,
        base: Base<Control>,
        pub(crate) function_drawer: FunctionDrawer,
        axis_drawer: Gd<AxisDrawer>,
        entity_drawer: Gd<EntityDrawer>,
        effect_drawer: Gd<EffectDrawer>,
        #[cfg(not(feature = "player-build"))]
        #[export]
        #[var(get = diag_get_board_scale, set = diag_set_board_scale)]
        board_scale: PhantomVar<f64>,
        #[cfg(not(feature = "player-build"))]
        #[export]
        #[var(get = diag_get_flip_y, set = diag_set_flip_y)]
        flip_y: PhantomVar<bool>,
        #[cfg(not(feature = "player-build"))]
        #[export]
        #[var(get = diag_get_mirror_x, set = diag_set_mirror_x)]
        mirror_x: PhantomVar<bool>,
        #[cfg(not(feature = "player-build"))]
        #[export]
        #[var(get = diag_get_board_fill, set = diag_set_board_fill)]
        board_fill: PhantomVar<bool>,
        #[cfg(not(feature = "player-build"))]
        #[export]
        #[var(get = diag_get_game_client_present, set = diag_set_game_client_present)]
        game_client_present: PhantomVar<bool>,
    }

    #[cfg(target_pointer_width = "64")]
    const _: () = {
        use std::mem::{offset_of, size_of};
        let extra = size_of::<Gd<Control>>() - 16;
        assert!(extra == 0 || extra == 8);
        let obs = size_of::<ObstacleDrawer>();
        let base = size_of::<Base<Control>>();
        let func = size_of::<FunctionDrawer>();
        let user_gd = size_of::<Gd<AxisDrawer>>();
        assert!(obs == 0x50 + 3 * extra);
        assert!(base == 0x18 + extra);
        assert!(func == 0x48 + extra);
        assert!(user_gd == 0x18 + extra);
        assert!(offset_of!(GraphwarPlane, obstacle_drawer) == 0);
        assert!(offset_of!(GraphwarPlane, partial_updates) == obs);
        assert!(offset_of!(GraphwarPlane, base) == obs + 0x18);
        assert!(offset_of!(GraphwarPlane, function_drawer) == obs + 0x18 + base);
        assert!(offset_of!(GraphwarPlane, axis_drawer) == obs + 0x18 + base + func);
        assert!(offset_of!(GraphwarPlane, entity_drawer) == obs + 0x18 + base + func + user_gd);
        assert!(
            offset_of!(GraphwarPlane, effect_drawer) == obs + 0x18 + base + func + 2 * user_gd
        );
        assert!(size_of::<GraphwarPlane>() == 0x110 + 8 * extra);
    };

    impl GraphwarPlane {
        fn obstacle_partial_update_event(&mut self, event: &crate::graphwar_event::GraphwarEvent) {
            self.partial_updates.push(gp::queued_obstacle_rect(event));
        }

        #[cfg(not(feature = "player-build"))]
        pub(crate) fn diag_key(&self) -> usize {
            self as *const Self as usize
        }

        fn scene_root(&self) -> Option<Gd<crate::graphwar_root_node::GraphwarRootNode>> {
            use crate::graphwar_nodes::GraphwarNodes;
            use crate::graphwar_root_node::GraphwarRootNode;

            let node = self.to_gd().upcast::<godot::classes::Node>();
            if !node.is_inside_tree() {
                return None;
            }
            node.get_owner()?;
            GraphwarNodes::get_node_by_name::<GraphwarRootNode>(node.clone(), "GraphwarRootNode")
                .filter(|root| root.is_ancestor_of(&node))
        }

        fn live_backend(&self) -> Option<Rc<RefCell<GraphwarBackend>>> {
            let root = self.scene_root()?;
            let backend = root.bind().get_graphwar_backend();
            Some(backend)
        }

        fn modules_from(
            backend: Option<&Rc<RefCell<GraphwarBackend>>>,
        ) -> Option<Rc<RefCell<GraphwarModuleContainer>>> {
            let backend = backend?.borrow();
            Some(Rc::clone(&backend.client.as_ref()?.modules))
        }

        fn obstacle_manager_from(
            &self,
            backend: Option<&Rc<RefCell<GraphwarBackend>>>,
        ) -> Option<Rc<RefCell<GraphwarObstacleManager>>> {
            if backend.is_none() {
                #[cfg(not(feature = "player-build"))]
                return crate::_scaffold::plane_probes::manager(self.diag_key())
                    .filter(|_| self.diag_get_game_client_present());
                #[cfg(feature = "player-build")]
                return None;
            }
            let modules = Self::modules_from(backend)?;
            let manager = modules.borrow().get_module::<GraphwarObstacleManager>();
            manager
        }

        #[cfg(not(feature = "player-build"))]
        pub(crate) fn obstacle_manager(&self) -> Option<Rc<RefCell<GraphwarObstacleManager>>> {
            let backend = self.live_backend();
            self.obstacle_manager_from(backend.as_ref())
        }

        fn effective_mirror_x_from(&self, backend: Option<&Rc<RefCell<GraphwarBackend>>>) -> bool {
            if let Some(backend) = backend {
                if let Some(client) = backend.borrow().client.as_ref() {
                    let overview = crate::graphwar_draw_util::GraphwarDrawUtil::get_team_overview(
                        Some(client),
                    )
                    .packed();
                    return crate::entity_drawer::team_mirror(overview);
                }
            }
            #[cfg(not(feature = "player-build"))]
            {
                self.diag_get_mirror_x()
            }
            #[cfg(feature = "player-build")]
            {
                false
            }
        }
    }

    #[godot_api]
    impl GraphwarPlane {
        /// Configures mouse-filter pass-through and vertical flip on the mounted child drawers.
        pub fn mount_live_drawers(&mut self) -> bool {
            use godot::classes::control::MouseFilter;
            self.axis_drawer.set_mouse_filter(MouseFilter::IGNORE);
            self.entity_drawer.set_mouse_filter(MouseFilter::IGNORE);
            self.effect_drawer.set_mouse_filter(MouseFilter::IGNORE);
            self.effect_drawer.bind_mut().set_flip_y(true);
            self.sync_live_drawer_sizes();
            self.live_drawers_ready()
        }

        pub fn live_drawers_ready(&self) -> bool {
            self.axis_drawer.is_instance_valid()
                && self.entity_drawer.is_instance_valid()
                && self.effect_drawer.is_instance_valid()
        }

        pub fn entity_drawer(&self) -> Gd<EntityDrawer> {
            self.entity_drawer.clone()
        }

        /// Updates the grid display mode on `AxisDrawer` and requests a redraw.
        pub fn set_axis_mode(&mut self, mode: i64) {
            self.axis_drawer.bind_mut().axis_mode = mode.clamp(0, 255) as u8;
            self.axis_drawer.queue_redraw();
        }

        /// Synchronizes board transform immediately and queues a redraw so active curves feed on draw.
        pub fn feed_and_sync_transform(&mut self) -> i64 {
            let size = self.base().get_size();
            if size.x > 1.0 {
                let ((x, y), s) = board_transform_args(size);
                #[cfg(not(feature = "player-build"))]
                let fallback_scale = self.diag_get_board_scale();
                #[cfg(feature = "player-build")]
                let fallback_scale = DEFAULT_BOARD_SCALE;
                let s = if s > 0.0 { s } else { fallback_scale as f32 };
                #[cfg(not(feature = "player-build"))]
                let flip = self.diag_get_mirror_x();
                #[cfg(feature = "player-build")]
                let flip = false;
                self.apply_update_transform((x, y), s, flip);
            }
            self.base_mut().queue_redraw();
            0
        }

        pub(crate) fn begin_live_frame(&mut self, mirror_x: bool) {
            #[cfg(not(feature = "player-build"))]
            self.diag_begin_live_frame(mirror_x);
            #[cfg(feature = "player-build")]
            let _ = mirror_x;
        }

        fn read_ticks(&self, clock: &GraphwarTickHandler) -> (u32, f64) {
            #[cfg(not(feature = "player-build"))]
            if let Some(ftick) = self.diag_probe_fractional_tick() {
                return (clock.current_tick(), ftick);
            }
            (clock.current_tick(), clock.get_fractional_tick())
        }

        #[cfg(not(feature = "player-build"))]
        fn frame_ticks(&self) -> (u32, f64) {
            if let Some(modules) = self.live_modules() {
                let clock = modules
                    .borrow()
                    .get_module::<GraphwarTickHandler>()
                    .unwrap();
                return self.read_ticks(&clock.borrow());
            }
            self.diag_standalone_ticks()
        }

        /// Resolves the active client's module container dynamically via the scene root.
        #[cfg(not(feature = "player-build"))]
        fn live_modules(&self) -> Option<Rc<RefCell<GraphwarModuleContainer>>> {
            let backend = self.live_backend()?;
            Self::modules_from(Some(&backend))
        }

        #[cfg(not(feature = "player-build"))]
        fn function_manager(&self) -> Option<Rc<RefCell<GraphwarFunctionManager>>> {
            self.live_modules()?
                .borrow()
                .get_module::<GraphwarFunctionManager>()
        }

        #[cfg(not(feature = "player-build"))]
        fn visible_ids_from(
            &self,
            backend: Option<&Rc<RefCell<GraphwarBackend>>>,
            tick: u32,
        ) -> Vec<i32> {
            if let Some(manager) = Self::modules_from(backend)
                .and_then(|modules| modules.borrow().get_module::<GraphwarFunctionManager>())
            {
                return manager
                    .borrow()
                    .get_active_functions_on_tick(tick)
                    .into_iter()
                    .map(|id| id as i32)
                    .collect();
            }
            self.diag_probe_visible_ids(tick)
        }

        #[cfg(not(feature = "player-build"))]
        fn visible_ids(&self, tick: u32) -> Vec<i32> {
            let backend = self.live_backend();
            self.visible_ids_from(backend.as_ref(), tick)
        }

        /// Removes any `Line2D` curves in `FunctionDrawer` whose owner IDs are no longer active.
        fn retain_lines(&mut self, active: &[i32]) {
            for id in self.function_drawer.get_all_functions() {
                if !active.contains(&id) && self.function_drawer.remove_function(id) {
                    #[cfg(not(feature = "player-build"))]
                    self.diag_inc_removed_function();
                }
            }
        }

        /// Records a pre-jump tick so curves inactive before a replay seek are pruned on the next draw.
        #[cfg(not(feature = "player-build"))]
        pub(crate) fn reconcile_replay_seek(&mut self, previous_tick: u32) {
            self.diag_defer_reconcile_tick(previous_tick);
            self.base_mut().queue_redraw();
        }

        /// Prunes inactive curves and feeds revealed points and fade alphas into `FunctionDrawer`.
        #[cfg(not(feature = "player-build"))]
        fn feed_functions(&mut self) -> i64 {
            let backend = self.live_backend();
            self.feed_functions_from(backend.as_ref())
        }

        fn feed_functions_from(&mut self, backend: Option<&Rc<RefCell<GraphwarBackend>>>) -> i64 {
            let mut appended = 0;
            if let Some(modules) = Self::modules_from(backend) {
                let modules = modules.borrow();
                let functions = modules.get_module::<GraphwarFunctionManager>().unwrap();
                let soldiers = modules.get_module::<SoldierTable>().unwrap();
                let colors = modules.get_module::<GraphwarColorManager>().unwrap();
                let clock = modules.get_module::<GraphwarTickHandler>().unwrap();
                drop(modules);
                let (tick, ftick) = self.read_ticks(&clock.borrow());
                let functions = functions.borrow();
                let active: Vec<_> = functions
                    .get_active_functions_on_tick(tick)
                    .into_iter()
                    .map(|id| id as i32)
                    .collect();
                self.retain_lines(&active);
                let soldiers = soldiers.borrow();
                let colors = colors.borrow();
                for id in active {
                    let data = functions.data.lock().expect("function data mutex poisoned");
                    let (Some(points), Some(start)) = (
                        data.get_function_points(id as u32),
                        data.get_function_active_tick(id as u32),
                    ) else {
                        continue;
                    };
                    let count = revealed_points(ftick, i64::from(start), points.len());
                    let color =
                        crate::function_drawer::function_color(id as u32, &soldiers, &colors);
                    appended += self
                        .function_drawer
                        .update_function(id, points, count, color);
                    let alpha = data.get_function_fade_on_tick(id as u32, tick);
                    let faded = self
                        .function_drawer
                        .update_function_fade(id, alpha)
                        .expect("updated line missing");
                    #[cfg(not(feature = "player-build"))]
                    self.diag_record_function_update(faded);
                    #[cfg(feature = "player-build")]
                    let _ = faded;
                }
            } else {
                #[cfg(not(feature = "player-build"))]
                {
                    appended += self.diag_feed_probe_functions();
                }
            }
            #[cfg(not(feature = "player-build"))]
            self.diag_add_function_points(appended as i64);
            appended as i64
        }

        /// Handles `resized` by syncing child drawer sizes and resetting obstacle dirty updates to the full canvas.
        #[func]
        fn on_resized(&mut self) {
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_resized_calls();
            self.sync_live_drawer_sizes();
            gp::reset_partial_updates(&mut self.partial_updates);
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_get_board_scale(&self) -> f64 {
            self.diag_read_board_scale()
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_set_board_scale(&mut self, value: f64) {
            self.diag_write_board_scale(value);
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_get_flip_y(&self) -> bool {
            self.diag_read_flip_y()
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_set_flip_y(&mut self, value: bool) {
            self.diag_write_flip_y(value);
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_get_mirror_x(&self) -> bool {
            self.diag_read_mirror_x()
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_set_mirror_x(&mut self, value: bool) {
            self.diag_write_mirror_x(value);
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_get_board_fill(&self) -> bool {
            self.diag_read_board_fill()
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_set_board_fill(&mut self, value: bool) {
            self.diag_write_board_fill(value);
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_get_game_client_present(&self) -> bool {
            self.diag_read_game_client_present()
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_set_game_client_present(&mut self, value: bool) {
            self.diag_write_game_client_present(value);
        }
    }

    #[godot_api]
    impl IControl for GraphwarPlane {
        fn init(base: Base<Control>) -> Self {
            let mut axis_drawer = AxisDrawer::new_alloc();
            let mut entity_drawer = EntityDrawer::new_alloc();
            let mut effect_drawer = EffectDrawer::new_alloc();
            let mut parent = base.to_init_gd();
            parent.add_child(&axis_drawer);
            parent.add_child(&entity_drawer);
            parent.add_child(&effect_drawer);
            parent.set_clip_contents(true);
            axis_drawer.set_z_index(parent.get_z_index() + gp::Z_OFFSET_AXIS);
            let line_z = parent.get_z_index() + gp::Z_OFFSET_FUNCTION;
            entity_drawer.set_z_index(parent.get_z_index() + gp::Z_OFFSET_ENTITY);
            effect_drawer.set_z_index(parent.get_z_index() + gp::Z_OFFSET_EFFECT);
            let function_drawer = FunctionDrawer::new(parent, line_z);
            let obstacle_drawer = ObstacleDrawer::new();
            let mut partial_updates = Vec::new();
            gp::reset_partial_updates(&mut partial_updates);
            Self {
                obstacle_drawer,
                partial_updates,
                base,
                function_drawer,
                axis_drawer,
                entity_drawer,
                effect_drawer,
                #[cfg(not(feature = "player-build"))]
                board_scale: PhantomVar::default(),
                #[cfg(not(feature = "player-build"))]
                flip_y: PhantomVar::default(),
                #[cfg(not(feature = "player-build"))]
                mirror_x: PhantomVar::default(),
                #[cfg(not(feature = "player-build"))]
                board_fill: PhantomVar::default(),
                #[cfg(not(feature = "player-build"))]
                game_client_present: PhantomVar::default(),
            }
        }

        /// Connects `resized`, performs initial child sizing, and subscribes to backend obstacle events.
        fn ready(&mut self) {
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_ready_calls();
            let callable = self.to_gd().callable(gp::RESIZED_HANDLER);
            let err = self.base_mut().connect(gp::RESIZED_SIGNAL, &callable);
            if err != godot::global::Error::OK {
                godot_warn!("GraphwarPlane::ready failed to connect {}: {err:?}", gp::RESIZED_SIGNAL);
            }
            self.on_resized();

            let Some(backend) = self.live_backend() else {
                return;
            };
            let mut backend = backend.borrow_mut();
            let mut add = self.to_gd();
            backend.subscribe_to_event(gp::PLANE_READY_EVENTS[0], move |event| {
                add.bind_mut().obstacle_partial_update_event(event);
            });
            let mut destroy = self.to_gd();
            backend.subscribe_to_event(gp::PLANE_READY_EVENTS[1], move |event| {
                destroy.bind_mut().obstacle_partial_update_event(event);
            });
            let mut clear = self.to_gd();
            backend.subscribe_to_event(gp::PLANE_READY_EVENTS[2], move |_| {
                gp::reset_partial_updates(&mut clear.bind_mut().partial_updates);
            });
        }

        /// Requests a canvas redraw every frame and flushes pending obstacle dirty rectangles into `ObstacleDrawer`.
        fn process(&mut self, _delta: f64) {
            #[cfg(not(feature = "player-build"))]
            {
                self.diag_inc_process_calls();
                if self.has_revealing_function() {
                    self.diag_inc_reveal_redraws();
                }
                crate::_scaffold::plane_probes::begin_frame(self.diag_key());
            }
            self.base_mut().queue_redraw();
            let count = self.partial_updates.len();
            if count == 0 {
                return;
            }
            let backend = self.live_backend();
            let manager = self.obstacle_manager_from(backend.as_ref());
            let flip = self.effective_mirror_x_from(backend.as_ref());
            let mut parent = self.to_gd().upcast::<Control>();
            #[cfg(not(feature = "player-build"))]
            let key = self.diag_key();
            let updated = gp::flush_obstacle_updates(
                &mut self.partial_updates,
                || Some((manager?, flip)),
                |manager, rect, flip| {
                    let ok =
                        self.obstacle_drawer
                            .update(&mut parent, &manager.borrow(), rect, flip);
                    #[cfg(not(feature = "player-build"))]
                    crate::_scaffold::plane_probes::record_upload(key, ok);
                    #[cfg(feature = "player-build")]
                    let _ = ok;
                },
            );
            #[cfg(not(feature = "player-build"))]
            self.diag_record_flush(updated as i64, count as i64);
            #[cfg(feature = "player-build")]
            let _ = updated;
        }

        /// Sets the board canvas transform, updates `FunctionDrawer` transform, draws the hollow board frame,
        /// and synchronizes active function trajectories when a client session is active.
        fn draw(&mut self) {
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_draw_calls();

            let backend = self.live_backend();
            let size = self.base().get_size();
            let ((x, y), s) = board_transform_args(size);
            #[cfg(not(feature = "player-build"))]
            let (fallback_scale, flip_y, draw_fill, standalone_present) =
                self.diag_draw_config();
            #[cfg(feature = "player-build")]
            let (fallback_scale, flip_y, draw_fill, standalone_present) =
                (DEFAULT_BOARD_SCALE, true, false, false);
            let s = if s > 0.0 { s } else { fallback_scale as f32 };
            let flip = self.effective_mirror_x_from(backend.as_ref());
            let (sx, sy) = board_scale_xy(s, flip, flip_y);
            let draw_frame = match &backend {
                Some(backend) => backend.borrow().client.is_some(),
                None => standalone_present,
            };
            #[cfg(not(feature = "player-build"))]
            let mut extra_rects = 0i64;

            {
                let mut base = self.to_gd().upcast::<Control>();
                base.draw_set_transform_ex(Vector2::new(x, y))
                    .rotation(0.0)
                    .scale(Vector2::new(sx, sy))
                    .done();

                if draw_frame {
                    let rect = Rect2::new(
                        Vector2::new(gp::BOARD_RECT.0, gp::BOARD_RECT.1),
                        Vector2::new(gp::BOARD_RECT.2, gp::BOARD_RECT.3),
                    );
                    let color = Color::from_rgba(
                        gp::BOARD_COLOR.0,
                        gp::BOARD_COLOR.1,
                        gp::BOARD_COLOR.2,
                        gp::BOARD_COLOR.3,
                    );
                    base.draw_rect_ex(rect, color)
                        .filled(gp::BOARD_FILLED)
                        .width(gp::BOARD_WIDTH)
                        .antialiased(gp::BOARD_ANTIALIASED)
                        .done();
                }

                if draw_fill {
                    let fill = Rect2::new(
                        Vector2::new(gp::BOARD_RECT.0, gp::BOARD_RECT.1),
                        Vector2::new(gp::BOARD_RECT.2, gp::BOARD_RECT.3),
                    );
                    let c = Color::from_rgba(
                        BOARD_FILL_COLOR.0,
                        BOARD_FILL_COLOR.1,
                        BOARD_FILL_COLOR.2,
                        BOARD_FILL_COLOR.3,
                    );
                    base.draw_rect_ex(fill, c)
                        .filled(true)
                        .width(BOARD_FILL_WIDTH)
                        .antialiased(false)
                        .done();
                    #[cfg(not(feature = "player-build"))]
                    {
                        extra_rects += 1;
                    }
                }
            }
            #[cfg(not(feature = "player-build"))]
            {
                let frame_rects: i64 = if draw_frame { 1 } else { 0 };
                self.diag_add_rects(frame_rects + extra_rects);
            }
            if draw_frame {
                #[cfg(not(feature = "player-build"))]
                for previous_tick in self.diag_take_pending_reconcile_ticks() {
                    let active = self.visible_ids_from(backend.as_ref(), previous_tick);
                    self.retain_lines(&active);
                }
                self.feed_functions_from(backend.as_ref());
                self.apply_update_transform((x, y), s, flip);
                let mut canvas = self.to_gd().upcast::<Control>();
                self.function_drawer.draw(&mut canvas);
            } else {
                self.apply_update_transform((x, y), s, flip);
                self.function_drawer.clear_functions();
            }
        }
    }

    #[cfg(not(feature = "player-build"))]
    include!("../re/scaffold/graphwar_plane_diagnostics.rs");

    impl GraphwarPlane {
        /// Marks `EntityDrawer` dirty so entity visuals rebuild on the next frame.
        pub fn update_entities(&mut self) {
            self.entity_drawer.bind_mut().kernel_dirty = true;
        }

        /// Resets entities, active effect groups, function curves, and obstacle dirty regions.
        pub fn clear_state(&mut self) {
            self.update_entities();
            self.effect_drawer.bind_mut().runtime.groups = std::collections::HashMap::new();
            self.function_drawer.clear_functions();
            #[cfg(not(feature = "player-build"))]
            self.diag_clear_probe_functions();
            gp::reset_partial_updates(&mut self.partial_updates);
        }

        fn apply_update_transform(&mut self, (x, y): (f32, f32), s: f32, flip: bool) -> i64 {
            #[cfg(not(feature = "player-build"))]
            self.diag_record_transform((x as f64, y as f64, s as f64, flip));
            self.function_drawer.update_transform(x, y, s, flip)
        }

        fn sync_live_drawer_sizes(&mut self) {
            let size = self.base().get_size();
            self.axis_drawer.set_size(size);
            self.entity_drawer.set_size(size);
            self.effect_drawer.set_size(size);
        }
    }

    #[cfg(all(test, not(feature = "player-build")))]
    mod tests {
        include!("../re/scaffold/unit_tests/graphwar_plane__d1_tests.rs");
    }
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;

#[cfg(all(test, not(feature = "player-build"), feature = "gdext-bindings"))]
#[path = "../re/scaffold/unit_tests/graphwar_plane__tick_outbox_tests.rs"]
mod tick_outbox_tests;

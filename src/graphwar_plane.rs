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

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/graphwar_plane_model.rs");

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
    use crate::graphwar_game_client::GraphwarGameClient;
    use crate::graphwar_mode_manager::GraphwarModeManager;
    #[cfg(not(feature = "player-build"))]
    use crate::graphwar_module_container::GraphwarModuleContainer;
    #[cfg(not(feature = "player-build"))]
    use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
    use crate::graphwar_plane::{self as gp, PixelRect};
    use crate::graphwar_soldier_manager::SoldierTable;
    use crate::graphwar_tick_handler::GraphwarTickHandler;
    use crate::obstacle_drawer::ObstacleDrawer;
    use godot::classes::{Control, IControl};
    use godot::prelude::*;
    use std::cell::RefCell;
    use std::rc::Rc;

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
        let s = w / BOARD_WIDTH_UNITS;
        ((w * HALF, h * HALF), s)
    }

    /// Computes `(scale_x, scale_y)` from scalar `s`, horizontal mirror flag `flip`, and `flip_y`.
    pub fn board_scale_xy(s: f32, flip: bool, flip_y: bool) -> (f32, f32) {
        let sx = if flip { -s } else { s };
        let sy = if flip_y { -s } else { s };
        (sx, sy)
    }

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

        fn live_backend(&self) -> Option<Rc<RefCell<GraphwarBackend>>> {
            use crate::graphwar_nodes::GraphwarNodes;
            use crate::graphwar_root_node::GraphwarRootNode;

            let node = self.to_gd().upcast::<godot::classes::Node>();
            #[cfg(not(feature = "player-build"))]
            if !node.is_inside_tree() {
                return None;
            }
            let root = GraphwarNodes::get_node_by_name::<GraphwarRootNode>(node, "GraphwarRootNode");
            #[cfg(not(feature = "player-build"))]
            let root = root?;
            #[cfg(feature = "player-build")]
            let root = root.unwrap();
            let backend = root.bind().get_graphwar_backend();
            Some(backend)
        }

        fn transform_args(&self, client: Option<&GraphwarGameClient>) -> ((f32, f32), f32, bool) {
            let (center, scale) = board_transform_args(self.base().get_size());
            let mirror = Self::mirror_x_for(client);
            (center, scale, mirror)
        }

        fn mirror_x_for(client: Option<&GraphwarGameClient>) -> bool {
            let overview = crate::graphwar_draw_util::GraphwarDrawUtil::get_team_overview(client);
            crate::entity_drawer::team_mirror(overview.packed())
        }
    }

    #[godot_api]
    impl GraphwarPlane {
        pub fn entity_drawer(&self) -> Gd<EntityDrawer> {
            self.entity_drawer.clone()
        }

        fn read_ticks(&self, clock: &GraphwarTickHandler) -> (u32, f64) {
            #[cfg(not(feature = "player-build"))]
            if let Some(ftick) = self.diag_probe_fractional_tick() {
                return (clock.current_tick(), ftick);
            }
            (clock.current_tick(), clock.get_fractional_tick())
        }

        /// Removes any `Line2D` curves in `FunctionDrawer` whose owner IDs are no longer active.
        fn retain_lines(&mut self, active: &[u32]) {
            for id in self.function_drawer.get_all_functions() {
                if !active.contains(&id) && self.function_drawer.remove_function(id) {
                    #[cfg(not(feature = "player-build"))]
                    self.diag_inc_removed_function();
                }
            }
        }

        fn feed_functions_from(
            &mut self,
            client: &GraphwarGameClient,
            canvas: Option<&mut Gd<Control>>,
        ) -> usize {
            let functions = client.get_module::<GraphwarFunctionManager>();
            let functions = functions.borrow();
            let soldiers = client.get_module::<SoldierTable>();
            let soldiers = soldiers.borrow();
            let colors = client.get_module::<GraphwarColorManager>();
            let colors = colors.borrow();
            let clock = client.get_module::<GraphwarTickHandler>();
            let clock = clock.borrow();
            let (tick, ftick) = self.read_ticks(&clock);
            let active = functions.get_active_functions_on_tick(tick);
            self.retain_lines(&active);

            let mut appended = 0;
            for id in active {
                let data = functions.data.lock().expect("function data mutex poisoned");
                let (Some(points), Some(start)) = (
                    data.get_function_points(id),
                    data.get_function_active_tick(id),
                ) else {
                    continue;
                };
                let count = revealed_points(ftick, i64::from(start), points.len());
                let color = crate::function_drawer::function_color(id, &soldiers, &colors);
                appended += self.function_drawer.update_function(id, points, count, color);
                let alpha = data.get_function_fade_on_tick(id, tick);
                let faded = self
                    .function_drawer
                    .update_function_fade(id, alpha)
                    .expect("updated line missing");
                #[cfg(not(feature = "player-build"))]
                self.diag_record_function_update(faded);
                #[cfg(feature = "player-build")]
                let _ = faded;
            }
            if let Some(canvas) = canvas {
                self.function_drawer.draw(canvas);
            }
            #[cfg(not(feature = "player-build"))]
            self.diag_add_function_points(appended as i64);
            appended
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
            let _ = self.base_mut().connect(gp::RESIZED_SIGNAL, &callable);
            self.on_resized();

            let Some(backend) = self.live_backend() else {
                return;
            };
            let mut add = self.to_gd();
            backend.borrow_mut().subscribe_to_event(gp::PLANE_READY_EVENTS[0], move |event| {
                add.bind_mut().obstacle_partial_update_event(event);
            });
            let mut destroy = self.to_gd();
            backend.borrow_mut().subscribe_to_event(gp::PLANE_READY_EVENTS[1], move |event| {
                destroy.bind_mut().obstacle_partial_update_event(event);
            });
            let mut clear = self.to_gd();
            backend.borrow_mut().subscribe_to_event(gp::PLANE_READY_EVENTS[2], move |_| {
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
            if self.partial_updates.is_empty() {
                return;
            }
            let backend = self.live_backend();
            #[cfg(not(feature = "player-build"))]
            if backend.is_none() {
                return self.diag_flush_obstacles();
            }
            let backend = backend.unwrap();
            let backend = backend.borrow();
            let client = backend.client.as_ref();
            let flip = Self::mirror_x_for(client);
            if let Some(client) = client {
                let mut parent = self.to_gd().upcast::<Control>();
                for &rect in &self.partial_updates {
                    let _uploaded = self.obstacle_drawer.update(&mut parent, client, rect, flip);
                    #[cfg(not(feature = "player-build"))]
                    crate::_scaffold::plane_probes::record_upload(self.diag_key(), _uploaded);
                }
            }
            #[cfg(not(feature = "player-build"))]
            {
                let count = self.partial_updates.len() as i64;
                self.diag_record_flush(if client.is_some() { count } else { 0 }, count);
            }
            self.partial_updates.clear();
        }

        fn draw(&mut self) {
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_draw_calls();
            let backend = self.live_backend();
            #[cfg(not(feature = "player-build"))]
            if backend.is_none() {
                return self.diag_draw_standalone();
            }
            let backend = backend.unwrap();
            let mut backend = backend.borrow_mut();
            let client = backend.client.as_mut();

            let ((x, y), scale, flip) = self.transform_args(client.as_deref());
            let (sx, sy) = board_scale_xy(scale, flip, true);
            let mut canvas = self.to_gd().upcast::<Control>();
            canvas.draw_set_transform_ex(Vector2::new(x, y))
                .rotation(0.0)
                .scale(Vector2::new(sx, sy))
                .done();

            // Only lines that existed before this draw get the board transform.
            let (center, scale, flip) = self.transform_args(client.as_deref());
            self.apply_update_transform(center, scale, flip);
            let Some(client) = client else {
                self.function_drawer.clear_functions();
                return;
            };
            Self::draw_border(&mut canvas);
            #[cfg(not(feature = "player-build"))]
            {
                self.diag_add_rects(1);
                self.diag_reconcile_lines(Some(client));
            }
            self.feed_functions_from(client, Some(&mut canvas));
            let modes = client.get_module::<GraphwarModeManager>();
            let axis_mode = modes.borrow().axis_mode;
            self.axis_drawer.bind_mut().axis_mode = axis_mode.as_u8();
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

        fn draw_border(canvas: &mut Control) {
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
            canvas.draw_rect_ex(rect, color)
                .filled(gp::BOARD_FILLED)
                .width(gp::BOARD_WIDTH)
                .antialiased(gp::BOARD_ANTIALIASED)
                .done();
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

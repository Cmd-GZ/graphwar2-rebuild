use crate::_scaffold::axis_drawer_model::AxisDrawerCore;
use crate::_scaffold::obstacle_drawer_model::{ObstacleDrawerCore, ObstacleDrawerHost};
use crate::_scaffold::function_drawer_model::{FunctionDrawerCore, FunctionDrawerHost};
use crate::graphwar_plane::{
    BOARD_ANTIALIASED, BOARD_COLOR, BOARD_FILLED, BOARD_RECT, BOARD_WIDTH, FULL_CANVAS_RECT,
    PLANE_CHILD_CLASSES, PLANE_READY_EVENTS, RESIZED_HANDLER, RESIZED_SIGNAL, X_SCALE_DIV,
    Z_OFFSET_AXIS, Z_OFFSET_EFFECT, Z_OFFSET_ENTITY, Z_OFFSET_FUNCTION, reset_partial_updates,
};
pub use crate::graphwar_plane::obstacle_partial_update_rect as obstacle_rect;
pub use crate::obstacle_drawer::ObstacleUpdateData as PixelRect;

// Engine-free plane lifecycle and drawing tests.

/// Wire discriminant for `AddObstacleEvent`.
pub const ENTITY_TAG_A: u32 = 0x28;
/// Wire discriminant for `DestroyObstacleEvent`.
pub const ENTITY_TAG_B: u32 = 0x29;

/// Returns `true` if `tag` is an obstacle add or destroy event discriminant.
#[inline]
pub fn is_partial_update_tag(tag: u32) -> bool {
    tag == ENTITY_TAG_A || tag == ENTITY_TAG_B
}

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

/// Flushes queued obstacle dirty rectangles through `update` if non-empty and clears the queue while preserving capacity.
pub fn flush_obstacle_updates<T>(
    rects: &mut Vec<PixelRect>,
    resolve: impl FnOnce() -> Option<(T, bool)>,
    mut update: impl FnMut(&mut T, &PixelRect, bool),
) -> usize {
    if rects.is_empty() {
        return 0;
    }
    let mut count = 0;
    if let Some((mut target, flip)) = resolve() {
        for rect in rects.iter() {
            update(&mut target, rect, flip);
        }
        count = rects.len();
    }
    rects.clear();
    count
}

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
    fn obstacle_host(&mut self) -> &mut dyn ObstacleDrawerHost;
    fn function_host(&mut self) -> &mut dyn FunctionDrawerHost;
    fn mark_entity_drawer_dirty(&mut self);
    fn clear_effect_drawer_effects(&mut self);
    fn set_axis_drawer_mode(&mut self, mode: crate::axis_drawer::AxisMode);
}

/// Pure Rust core driving `GraphwarPlane` lifecycle, obstacle updates, and trajectory rendering.
#[derive(Clone, Debug)]
pub struct GraphwarPlaneCore {
    pub obstacle_drawer: ObstacleDrawerCore,
    pub partial_updates: Vec<PixelRect>,
    pub function_drawer: FunctionDrawerCore,
    pub axis_drawer: AxisDrawerCore,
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
        let mut function_drawer = FunctionDrawerCore::new();
        function_drawer.set_z_index(plane_z_index + Z_OFFSET_FUNCTION, host.function_host());
        host.set_child_z_index(entity_drawer_handle, plane_z_index + Z_OFFSET_ENTITY);
        host.set_child_z_index(effect_drawer_handle, plane_z_index + Z_OFFSET_EFFECT);

        Self {
            obstacle_drawer: ObstacleDrawerCore::new(),
            partial_updates: vec![FULL_CANVAS_RECT],
            function_drawer,
            axis_drawer: AxisDrawerCore::new(),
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
                    .update_from_table(size, table, *rect, flip, host.obstacle_host());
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

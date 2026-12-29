// 开发版 Godot 自测接口。通过 include! 与节点共用模块和私有字段。
use crate::_scaffold::graphwar_plane_model as model;
use crate::graphwar_color_manager::{GraphwarColor, TEAM1_COLORS, TEAM2_COLORS, TEAM_POOL_LEN};
use crate::graphwar_tick_handler::{NANOS_PER_SECOND, NANOS_PER_TICK};
use std::collections::{BTreeMap, HashMap};

/// Board height in world units.
pub const BOARD_HEIGHT_UNITS: f32 = 30.0;

/// Extra point-equivalent window (`1800` points = `60` ticks) during which a finished curve fades out.
pub const ACTIVE_TAIL_POINTS: usize = crate::graphwar_function_manager::ACTIVE_TAIL_POINTS as usize;

/// Determines horizontal mirroring from the packed 4-byte `get_team_overview` flags.
pub fn flip_from_overview_bits(flags: u32) -> bool {
    crate::entity_drawer::team_mirror(flags)
}

/// Returns `true` if a trajectory starting at `active_tick` with `total` points is visible on `integer_tick`.
pub fn is_active_function(integer_tick: i64, active_tick: i64, total: usize) -> bool {
    let (Ok(tick), Ok(active)) = (u32::try_from(integer_tick), u32::try_from(active_tick)) else {
        return false;
    };
    crate::graphwar_function_manager::is_active_on_tick(tick, active, total)
}

/// Fixed-step 60 Hz accumulator helper returning `(ticks_to_advance, remaining_nanos)`,
/// clamped to `max_catchup` ticks per frame.
pub fn ticks_for_frame(accum_nanos: u64, delta_seconds: f64, max_catchup: u32) -> (u32, u64) {
    let step = crate::graphwar_tick_handler::NANOS_PER_TICK as u64;
    let add = if delta_seconds.is_finite() {
        (delta_seconds.clamp(0.0, 3600.0) * crate::graphwar_tick_handler::NANOS_PER_SECOND as f64)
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

const DEFAULT_BOARD_SCALE: f64 = gp::PX_PER_UNIT;
pub const BOARD_FILL_COLOR: (f32, f32, f32, f32) = (1.0, 1.0, 1.0, 1.0);
pub const BOARD_FILL_WIDTH: f32 = -1.0;

/// Standalone trajectory entry used by isolated single-node diagnostic probes.
#[derive(Debug, Clone)]
struct FunctionEntry {
    points: Vec<vector2d::Vector2D<f64>>,
    active_tick: i64,
    /// Packed 24-bit BGR curve color.
    color: u32,
    active_tick_writes: u32,
}

/// Packs the update bounds in `[min_x, min_y, max_x, max_y]` order.
fn pixels_of(r: ObstacleUpdateData) -> PackedInt32Array {
    let mut out = PackedInt32Array::new();
    out.push(r.min_x);
    out.push(r.min_y);
    out.push(r.max_x);
    out.push(r.max_y);
    out
}

struct PlaneDiagnostics {
    board_scale: f64,
    flip_y: bool,
    mirror_x: bool,
    board_fill: bool,
    game_client_present: bool,
    draw_calls: i64,
    rect_total: i64,
    process_calls: i64,
    obstacle_update_total: i64,
    ready_calls: i64,
    resized_calls: i64,
    flushed_total: i64,
    dirty_redraws: i64,
    probe_functions: Option<BTreeMap<u32, FunctionEntry>>,
    tick_source: GraphwarTickHandler,
    probe_time: bool,
    transform_total: i64,
    last_transform: (f64, f64, f64, bool),
    function_write_total: i64,
    function_fade_total: i64,
    last_fade_alpha: f64,
    frame_sub_nanos: u64,
    frame_drive_total: i64,
    frame_tick_total: i64,
    function_point_total: i64,
    removed_function_total: i64,
    reveal_redraws: i64,
    frame_tick_requests: i64,
    tick_requests_total: i64,
    tick_events_total: i64,
    pending_reconcile_ticks: Vec<u32>,
}

impl Default for PlaneDiagnostics {
    fn default() -> Self {
        Self {
            board_scale: DEFAULT_BOARD_SCALE,
            flip_y: true,
            mirror_x: false,
            board_fill: false,
            game_client_present: true,
            draw_calls: 0,
            rect_total: 0,
            process_calls: 0,
            obstacle_update_total: 0,
            ready_calls: 0,
            resized_calls: 0,
            flushed_total: 0,
            dirty_redraws: 0,
            probe_functions: None,
            tick_source: GraphwarTickHandler::default(),
            probe_time: false,
            transform_total: 0,
            last_transform: (0.0, 0.0, 0.0, false),
            function_write_total: 0,
            function_fade_total: 0,
            last_fade_alpha: 1.0,
            frame_sub_nanos: 0,
            frame_drive_total: 0,
            frame_tick_total: 0,
            function_point_total: 0,
            removed_function_total: 0,
            reveal_redraws: 0,
            frame_tick_requests: 0,
            tick_requests_total: 0,
            tick_events_total: 0,
            pending_reconcile_ticks: Vec::new(),
        }
    }
}

thread_local! {
    static PLANE_DIAG: RefCell<HashMap<usize, PlaneDiagnostics>> = RefCell::new(HashMap::new());
}

impl Drop for GraphwarPlane {
    fn drop(&mut self) {
        let key = self.diag_key();
        let _ = PLANE_DIAG.try_with(|map| {
            map.borrow_mut().remove(&key);
        });
        crate::_scaffold::plane_probes::remove(key);
    }
}

impl GraphwarPlane {
    fn diag_inc_draw_calls(&self) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().draw_calls += 1;
        });
    }

    fn diag_draw_config(&self) -> (f64, bool, bool, bool) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .map_or((DEFAULT_BOARD_SCALE, true, false, true), |d| {
                    (d.board_scale, d.flip_y, d.board_fill, d.game_client_present)
                })
        })
    }

    fn diag_reconcile_lines(&mut self, client: Option<&GraphwarGameClient>) {
        for tick in self.diag_take_pending_reconcile_ticks() {
            let active = if let Some(client) = client {
                client.get_module::<GraphwarFunctionManager>()
                    .borrow()
                    .get_active_functions_on_tick(tick)
            } else {
                self.diag_probe_visible_ids(tick)
            };
            self.retain_lines(&active);
        }
    }

    fn diag_draw_standalone(&mut self) {
        let ((x, y), s) = board_transform_args(self.base().get_size());
        let (fallback, flip_y, fill, present) = self.diag_draw_config();
        let s = if s > 0.0 { s } else { fallback as f32 };
        let flip = self.diag_get_mirror_x();
        let (sx, sy) = board_scale_xy(s, flip, flip_y);
        let mut canvas = self.to_gd().upcast::<Control>();
        canvas.draw_set_transform_ex(Vector2::new(x, y))
            .rotation(0.0)
            .scale(Vector2::new(sx, sy))
            .done();
        self.apply_update_transform((x, y), s, flip);
        if present {
            Self::draw_border(&mut canvas);
        }
        if fill {
            let rect = Rect2::new(
                Vector2::new(gp::BOARD_RECT.0, gp::BOARD_RECT.1),
                Vector2::new(gp::BOARD_RECT.2, gp::BOARD_RECT.3),
            );
            let (r, g, b, a) = BOARD_FILL_COLOR;
            canvas.draw_rect_ex(rect, Color::from_rgba(r, g, b, a))
                .filled(true)
                .width(BOARD_FILL_WIDTH)
                .antialiased(false)
                .done();
        }
        self.diag_add_rects(i64::from(present) + i64::from(fill));
        if present {
            self.diag_reconcile_lines(None);
            self.diag_feed_probe_functions();
            self.function_drawer.draw(&mut canvas);
        } else {
            self.function_drawer.clear_functions();
        }
    }

    fn diag_flush_obstacles(&mut self) {
        let key = self.diag_key();
        let count = self.partial_updates.len();
        let client = crate::_scaffold::plane_probes::client(key)
            .filter(|_| self.diag_get_game_client_present());
        let flip = self.diag_get_mirror_x();
        let parent = self.to_gd().upcast::<Control>();
        let updated = model::flush_obstacle_updates(
            &mut self.partial_updates,
            || Some((client?, flip)),
            |client, rect, flip| {
                self.obstacle_drawer.update(parent.clone(), client, rect, flip);
                crate::_scaffold::plane_probes::record_upload(key, &self.obstacle_drawer);
            },
        );
        self.diag_record_flush(updated as i64, count as i64);
    }

    fn diag_add_rects(&self, count: i64) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().rect_total += count;
        });
    }

    fn diag_inc_ready_calls(&self) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().ready_calls += 1;
        });
    }

    fn diag_inc_process_calls(&self) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().process_calls += 1;
        });
    }

    fn diag_inc_reveal_redraws(&self) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().reveal_redraws += 1;
        });
    }

    fn diag_record_flush(&self, updated: i64, flushed: i64) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.obstacle_update_total += updated;
            diag.flushed_total += flushed;
            diag.dirty_redraws += 1;
        });
    }

    fn diag_inc_resized_calls(&self) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().resized_calls += 1;
        });
    }

    fn live_modules(&self) -> Option<Rc<RefCell<GraphwarModuleContainer>>> {
        let backend = self.live_backend()?;
        let backend = backend.borrow();
        Some(Rc::clone(&backend.client.as_ref()?.modules))
    }

    pub(crate) fn obstacle_manager(&self) -> Option<Rc<RefCell<GraphwarObstacleManager>>> {
        if let Some(backend) = self.live_backend() {
            return Some(backend.borrow().client.as_ref()?.get_module::<GraphwarObstacleManager>());
        }
        crate::_scaffold::plane_probes::client(self.diag_key())
            .filter(|_| self.diag_get_game_client_present())
            .map(|client| client.get_module::<GraphwarObstacleManager>())
    }

    fn visible_ids(&self, tick: u32) -> Vec<u32> {
        let Some(manager) = self.function_manager() else {
            return self.diag_probe_visible_ids(tick);
        };
        let manager = manager.borrow();
        manager.get_active_functions_on_tick(tick)
    }

    fn feed_functions(&mut self) -> i64 {
        let backend = self.live_backend();
        let borrowed = backend.as_ref().map(|b| b.borrow());
        let before = self.function_point_total();
        if let Some(client) = borrowed.as_ref().and_then(|b| b.client.as_ref()) {
            self.feed_functions_from(client, false);
        } else {
            self.diag_feed_probe_functions();
        }
        self.function_point_total() - before
    }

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

    fn function_manager(&self) -> Option<Rc<RefCell<GraphwarFunctionManager>>> {
        self.live_modules()?
            .borrow()
            .get_module::<GraphwarFunctionManager>()
    }

    /// Records a pre-jump tick so curves inactive before a replay seek are pruned on the next draw.
    pub(crate) fn reconcile_replay_seek(&mut self, previous_tick: u32) {
        self.diag_defer_reconcile_tick(previous_tick);
        self.base_mut().queue_redraw();
    }

    pub(crate) fn diag_begin_live_frame(&self, mirror_x: bool) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.mirror_x = mirror_x;
            diag.probe_time = false;
        });
    }

    fn diag_probe_fractional_tick(&self) -> Option<f64> {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .filter(|d| d.probe_time)
                .map(|d| d.tick_source.get_fractional_tick())
        })
    }

    fn diag_standalone_ticks(&self) -> (u32, f64) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            (
                diag.tick_source.current_tick(),
                diag.tick_source.get_fractional_tick(),
            )
        })
    }

    fn diag_probe_visible_ids(&self, tick: u32) -> Vec<u32> {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .and_then(|d| d.probe_functions.as_ref())
                .map(|table| {
                    table
                        .iter()
                        .filter_map(|(&id, entry)| {
                            is_active_function(i64::from(tick), entry.active_tick, entry.points.len())
                                .then_some(id)
                        })
                        .collect()
                })
                .unwrap_or_default()
        })
    }

    fn diag_inc_removed_function(&self) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().removed_function_total += 1;
        });
    }

    fn diag_record_function_update(&self, id: u32, before: Option<usize>) {
        let key = self.diag_key();
        let appended = self.function_drawer.appended_since(id, before);
        let alpha = self.function_drawer.alpha(id);
        PLANE_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.function_write_total += 1;
            diag.function_point_total += appended as i64;
            if let Some(alpha) = alpha {
                diag.last_fade_alpha = f64::from(alpha);
                diag.function_fade_total += 1;
            }
        });
    }

    fn diag_feed_probe_functions(&mut self) {
        let key = self.diag_key();
        let has_probes = PLANE_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .is_some_and(|d| d.probe_functions.is_some())
        });
        if !has_probes {
            return;
        }
        let (tick, ftick) = self.frame_ticks();
        let active = self.visible_ids(tick);
        self.retain_lines(&active);
        let entries: Vec<(u32, FunctionEntry)> = PLANE_DIAG.with(|map| {
            let map = map.borrow();
            let Some(table) = map.get(&key).and_then(|d| d.probe_functions.as_ref()) else {
                return Vec::new();
            };
            active
                .iter()
                .filter_map(|id| table.get(id).map(|e| (*id, e.clone())))
                .collect()
        });
        for (id, entry) in entries {
            let Ok(start) = u32::try_from(entry.active_tick) else {
                continue;
            };
            let count = revealed_points(ftick, start, entry.points.len());
            let before = self.function_drawer.written(id);
            self.function_drawer
                .update_function(id, &entry.points, count, entry.color);
            let alpha = crate::graphwar_function_manager::function_fade_on_tick(
                tick,
                start,
                entry.points.len(),
            );
            self.function_drawer.update_function_fade(id, alpha);
            self.diag_record_function_update(id, before);
        }
    }

    fn diag_clear_probe_functions(&self) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            if let Some(diag) = map.borrow_mut().get_mut(&key) {
                diag.probe_functions = None;
                diag.pending_reconcile_ticks.clear();
            }
        });
    }

    fn diag_defer_reconcile_tick(&self, previous_tick: u32) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut()
                .entry(key)
                .or_default()
                .pending_reconcile_ticks
                .push(previous_tick);
        });
    }

    fn diag_take_pending_reconcile_ticks(&self) -> Vec<u32> {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut()
                .get_mut(&key)
                .map(|d| std::mem::take(&mut d.pending_reconcile_ticks))
                .unwrap_or_default()
        })
    }

    fn diag_record_transform(&self, params: (f64, f64, f64, bool)) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.transform_total += 1;
            diag.last_transform = params;
        });
    }

    fn has_revealing_function(&self) -> bool {
        let (tick, ftick) = self.frame_ticks();
        let pending = |id: u32, start: u32, len| {
            let written = self.function_drawer.written(id).unwrap_or(0);
            crate::graphwar_function_manager::is_active_on_tick(tick, start, len)
                && revealed_points(ftick, start, len) > written
        };
        if let Some(manager) = self.function_manager() {
            let functions = manager.borrow();
            let data = functions.data.lock().expect("function data mutex poisoned");
            return data.functions.iter().any(|(&id, state)| {
                matches!((state.active_tick, &state.points), (Some(start), Some(points))
                    if pending(id, start, points.len()))
            });
        }
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .and_then(|d| d.probe_functions.as_ref())
                .is_some_and(|table| {
                    table
                        .iter()
                        .any(|(&id, e)| {
                            u32::try_from(e.active_tick)
                                .is_ok_and(|start| pending(id, start, e.points.len()))
                        })
                })
        })
    }
    fn diag_read_board_scale(&self) -> f64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .map_or(DEFAULT_BOARD_SCALE, |d| d.board_scale)
        })
    }

    fn diag_write_board_scale(&mut self, value: f64) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().board_scale = value;
        });
    }

    fn diag_read_flip_y(&self) -> bool {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(true, |d| d.flip_y))
    }

    fn diag_write_flip_y(&mut self, value: bool) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().flip_y = value;
        });
    }

    fn diag_read_mirror_x(&self) -> bool {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).is_some_and(|d| d.mirror_x))
    }

    fn diag_write_mirror_x(&mut self, value: bool) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().mirror_x = value;
        });
    }

    fn diag_read_board_fill(&self) -> bool {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).is_some_and(|d| d.board_fill))
    }

    fn diag_write_board_fill(&mut self, value: bool) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().board_fill = value;
        });
    }

    fn diag_read_game_client_present(&self) -> bool {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .map_or(true, |d| d.game_client_present)
        })
    }

    fn diag_write_game_client_present(&mut self, value: bool) {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().game_client_present = value;
        });
    }
}

#[godot_api(secondary)]
impl GraphwarPlane {

    #[func]
    pub fn axis_drawer(&self) -> Gd<AxisDrawer> {
        self.axis_drawer.clone()
    }

    #[func]
    pub fn effect_drawer(&self) -> Gd<EffectDrawer> {
        self.effect_drawer.clone()
    }

    /// 兼容已导出的诊断入口。原版调用者直接调用 `clear_state`。
    #[func]
    pub fn clear_live_state(&mut self) {
        self.clear_state();
    }

    /// 返回指定玩家在主曲线绘制层中已落点的数量。
    #[func]
    pub fn curve_point_count(&self, player_id: i64) -> i64 {
        self.point_count(player_id).max(0)
    }

    #[func]
    pub fn curve_points(&self, player_id: i64) -> PackedVector2Array {
        u32::try_from(player_id)
            .ok()
            .and_then(|id| self.function_drawer.line(id))
            .map(|line| line.get_points())
            .unwrap_or_default()
    }

    /// 棋盘坐标 → 像素（`graphwar_plane::to_pixel`：`x*1000/50 + 500`、`y*1000/50 + 300`）。
    #[func]
    fn to_pixel(&self, x: f64, y: f64) -> Vector2i {
        let (px, py) = gp::to_pixel(x, y);
        Vector2i::new(px, py)
    }

    /// 收一个脏矩形：`obstacle_partial_update_event` 的纯数据版。
    #[func]
    fn on_obstacle_partial_update(
        &mut self,
        tag: i64,
        x: f64,
        y: f64,
        size: f64,
    ) -> PackedInt32Array {
        let tag = tag.clamp(0, u32::MAX as i64) as u32;
        if !model::is_partial_update_tag(tag) {
            godot_warn!(
                "GraphwarPlane::on_obstacle_partial_update 坏 tag {tag}（原版在这里 panic!）"
            );
            return PackedInt32Array::new();
        }
        pixels_of(model::obstacle_partial_update_event(
            &mut self.partial_updates,
            tag,
            x,
            y,
            size,
        ))
    }

    /// 脏矩形队列现在有几个。
    #[func]
    fn partial_update_count(&self) -> i64 {
        self.partial_updates.len() as i64
    }

    /// 把本类的**虚拟时钟**摆到 `get_fractional_tick() == tick` 的那一刻（**我方接线口**）。
    #[func]
    fn set_fractional_tick(&mut self, tick: f64) -> f64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.probe_time = true;
            let t = if tick.is_finite() { tick.max(0.0) } else { 0.0 };
            let n = t.trunc();
            let sub = t - n;
            let n_u32 = n.min(u32::MAX as f64) as u32;
            diag.tick_source.current_tick = n_u32;
            diag.tick_source.elapsed =
                std::time::Duration::from_nanos(n_u32 as u64 * NANOS_PER_TICK as u64);
            let sub_nanos = (sub
                * crate::graphwar_tick_handler::tick_seconds()
                * NANOS_PER_SECOND as f64)
                .round()
                .max(0.0) as u64;
            diag.tick_source.set_elapsed_time(
                diag.tick_source.elapsed + std::time::Duration::from_nanos(sub_nanos),
            );
            diag.frame_sub_nanos = 0;
        });
        self.fractional_tick()
    }

    /// 现在的 tick = **原版 `GraphwarTickHandler::get_fractional_tick`（`0x519530`）的读数**。
    #[func]
    fn fractional_tick(&self) -> f64 {
        self.frame_ticks().1
    }

    /// **每帧推进时钟**（原版 `GraphwarGameClient::process` 每帧一次的那条驱动链）。
    #[func]
    fn drive_frame(&mut self, delta: f64) -> f64 {
        const MAX_CATCHUP_TICKS: u32 = 600;
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            let (n, acc) = ticks_for_frame(diag.frame_sub_nanos, delta, MAX_CATCHUP_TICKS);
            for _ in 0..n {
                diag.tick_source.tick();
            }
            diag.frame_sub_nanos = acc;
            diag.frame_drive_total += 1;
            diag.frame_tick_total += n as i64;
            diag.tick_source.set_elapsed_time(
                diag.tick_source.elapsed + std::time::Duration::from_nanos(diag.frame_sub_nanos),
            );
            diag.frame_tick_requests = 0;
            for e in diag.tick_source.take_outbox() {
                match e {
                    crate::_scaffold::events::Event::TickRequest => {
                        diag.frame_tick_requests += 1;
                        diag.tick_requests_total += 1;
                    }
                    crate::_scaffold::events::Event::TickEvent => diag.tick_events_total += 1,
                    _ => {}
                }
            }
        });
        self.fractional_tick()
    }

    /// 取走本帧的 `TickRequest` 条数（`drive_frame` 之后调；取走后清零）。
    #[func]
    fn take_tick_requests(&mut self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let Some(diag) = map.get_mut(&key) else {
                return 0;
            };
            let n = diag.frame_tick_requests;
            diag.frame_tick_requests = 0;
            n
        })
    }

    /// 累计发出过几条 `TickRequest`（自检/取证用；与 `take_tick_requests()` 的总和一致）。
    #[func]
    fn tick_requests_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.tick_requests_total))
    }

    /// 累计发件箱里出现过几条 `TickEvent`（每 tick 一条；自检/取证用）。
    #[func]
    fn tick_events_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.tick_events_total))
    }

    /// 连上服务器那一下：`GraphwarTickHandler::handle_connected_to_server_event`。
    #[func]
    fn tick_connected(&mut self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let diag = map.entry(key).or_default();
            diag.tick_source.handle_connected_to_server_event(
                &ge::GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 0 }),
            );
            diag.frame_tick_requests = 0;
            for e in diag.tick_source.take_outbox() {
                if matches!(e, crate::_scaffold::events::Event::TickRequest) {
                    diag.frame_tick_requests += 1;
                    diag.tick_requests_total += 1;
                } else if matches!(e, crate::_scaffold::events::Event::TickEvent) {
                    diag.tick_events_total += 1;
                }
            }
            let n = diag.frame_tick_requests;
            diag.frame_tick_requests = 0;
            n
        })
    }

    /// 累计调过几次 [`GraphwarPlane::drive_frame`]（**我方计数**，验收用）。
    #[func]
    fn frame_drive_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.frame_drive_total))
    }

    /// 累计被 [`GraphwarPlane::drive_frame`] 推进过几个 tick（**我方计数**，验收用）。
    #[func]
    fn frame_tick_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.frame_tick_total))
    }

    /// 原版 `draw` 里那个 u32 tick（`0x4b6317` 的 `mov 0x58(%rbp),%ebx` = `M+0x40`）。
    #[func]
    fn integer_tick_now(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .map_or(0, |d| d.tick_source.current_tick as i64)
        })
    }

    /// 累计调过几次 `update_transform`（原版 `0x4b6147`）。
    #[func]
    fn transform_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.transform_total))
    }

    /// 上一次 `update_transform` 的实参：`{x, y, s, flip}`（**我方计数**，验收用）。
    #[func]
    fn last_transform(&self) -> VarDictionary {
        let key = self.diag_key();
        let ((x, y, s, flip), flip_y) = PLANE_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .map_or(((0.0, 0.0, 0.0, false), true), |d| {
                    (d.last_transform, d.flip_y)
                })
        });
        let mut d = VarDictionary::new();
        d.set("x", x);
        d.set("y", y);
        d.set("s", s);
        d.set("flip", flip);
        d.set("flip_y", flip_y);
        let (sx, sy) = board_scale_xy(s as f32, flip, flip_y);
        d.set("scale_x", sx as f64);
        d.set("scale_y", sy as f64);
        d
    }

    /// `get_team_overview`（`0x4be6e0`）→ `flip`：把纯函数 [`flip_from_overview_bits`] 暴露出来。
    #[func]
    fn flip_from_overview_bits(&self, flags: i64) -> bool {
        flip_from_overview_bits(flags as u32)
    }

    /// 队色池（**逐位**）：`init_team_colors`（x86 `0x465070` / arm64 `0x49c660`）里的两张 6 色表。
    #[func]
    fn team_color_pool(&self, team: i64) -> PackedColorArray {
        let pool: &[GraphwarColor; TEAM_POOL_LEN] = match team {
            0 => &TEAM1_COLORS,
            1 => &TEAM2_COLORS,
            _ => return PackedColorArray::new(),
        };
        let mut out = PackedColorArray::new();
        for c in pool {
            let (r, g, b) = c.triple();
            out.push(Color::from_rgba(
                r as f32 / 255.0,
                g as f32 / 255.0,
                b as f32 / 255.0,
                1.0,
            ));
        }
        out
    }

    /// 注入一条函数的采样点。
    #[func]
    fn set_function_points(
        &mut self,
        player_id: i64,
        points: PackedFloat64Array,
        active_tick: i64,
        color: i64,
    ) -> i64 {
        let Ok(id) = u32::try_from(player_id) else {
            godot_warn!("GraphwarPlane::set_function_points player_id {player_id} 超出 u32");
            return -1;
        };
        let flat = points.as_slice();
        let mut pts = Vec::with_capacity(flat.len() / 2);
        let mut i = 0;
        while i + 1 < flat.len() {
            pts.push(vector2d::Vector2D::new(flat[i], flat[i + 1]));
            i += 2;
        }
        let len = pts.len() as i64;
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut()
                .entry(key)
                .or_default()
                .probe_functions
                .get_or_insert_with(Default::default)
                .insert(
                    id,
                    FunctionEntry {
                        points: pts,
                        active_tick,
                        color: (color as u32) & 0x00ff_ffff,
                        active_tick_writes: 0,
                    },
                );
        });
        len
    }

    /// 原版 `GraphwarFunctionManager::set_function_active_tick`（x86 **`0x456b80`**）。
    #[func]
    fn set_function_active_tick(&mut self, player_id: i64, active_tick: i64) -> i64 {
        let Ok(id) = u32::try_from(player_id) else {
            godot_warn!("GraphwarPlane::set_function_active_tick player_id {player_id} 超出 u32");
            return -1;
        };
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            match map
                .get_mut(&key)
                .and_then(|d| d.probe_functions.as_mut())
                .and_then(|table| table.get_mut(&id))
            {
                Some(entry) => {
                    entry.active_tick = active_tick.max(0);
                    entry.active_tick_writes += 1;
                    1
                }
                None => 0,
            }
        })
    }

    /// 清掉所有函数（下次 `draw` 会把对应的 `Line2D` 也删掉）。
    #[func]
    fn clear_function_points(&mut self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            let mut map = map.borrow_mut();
            let Some(table) = map.get_mut(&key).and_then(|d| d.probe_functions.as_mut()) else {
                return 0;
            };
            let n = table.len() as i64;
            table.clear();
            n
        })
    }

    #[func]
    fn active_function_ids(&self) -> PackedInt64Array {
        self.visible_ids(self.frame_ticks().0)
            .into_iter()
            .map(i64::from)
            .collect()
    }

    /// 存着几条函数。
    #[func]
    fn function_count(&self) -> i64 {
        if let Some(manager) = self.function_manager() {
            let functions = manager.borrow();
            let data = functions.data.lock().expect("function data mutex poisoned");
            return data.functions.values().filter(|e| e.points.is_some()).count() as i64;
        }
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .and_then(|d| d.probe_functions.as_ref())
                .map_or(0, |table| table.len() as i64)
        })
    }

    /// 某条函数现在存了几个点（没有这个 id ⇒ `-1`）。
    #[func]
    fn function_point_count(&self, player_id: i64) -> i64 {
        if let Some(manager) = self.function_manager() {
            let functions = manager.borrow();
            let data = functions.data.lock().expect("function data mutex poisoned");
            return u32::try_from(player_id)
                .ok()
                .and_then(|id| data.get_function_points(id))
                .map_or(-1, |points| points.len() as i64);
        }
        let Ok(id) = u32::try_from(player_id) else {
            return -1;
        };
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .and_then(|d| d.probe_functions.as_ref()?.get(&id))
                .map_or(-1, |e| e.points.len() as i64)
        })
    }

    /// 累计调了几次 `FunctionDrawer::update_function`（**我方计数**）。
    #[func]
    fn function_write_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.function_write_total))
    }

    /// 累计调了几次 `FunctionDrawer::update_function_fade`（`0x4b6a0e`；**我方计数**）。
    #[func]
    fn function_fade_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.function_fade_total))
    }

    /// 上一次交给 `update_function_fade` 的 alpha（= `get_function_fade_on_tick` 的返回值）。
    #[func]
    fn last_fade_alpha(&self) -> f64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(1.0, |d| d.last_fade_alpha))
    }

    /// 某条函数的 `active_tick` 被 `set_function_active_tick` 改过几次。
    #[func]
    fn function_active_tick_writes(&self, player_id: i64) -> i64 {
        let Ok(id) = u32::try_from(player_id) else {
            return -1;
        };
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .and_then(|d| d.probe_functions.as_ref()?.get(&id))
                .map_or(-1, |e| e.active_tick_writes as i64)
        })
    }

    /// 某条函数当前的起飞 tick（原版 `value+0x74`；没有这个 id ⇒ `-1`）。
    #[func]
    fn function_active_tick_of(&self, player_id: i64) -> i64 {
        if let Some(manager) = self.function_manager() {
            return u32::try_from(player_id)
                .ok()
                .and_then(|id| manager.borrow().get_function_active_tick(id))
                .map_or(-1, i64::from);
        }
        let Ok(id) = u32::try_from(player_id) else {
            return -1;
        };
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .and_then(|d| d.probe_functions.as_ref()?.get(&id))
                .map_or(-1, |e| e.active_tick)
        })
    }

    /// 累计追加了几个点（**我方计数**，应与 `FunctionDrawer::add_point_total()` 相等）。
    #[func]
    pub(crate) fn function_point_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.function_point_total))
    }

    /// 累计因为"不在场"而删掉几条线（`0x4b6418`）。
    #[func]
    fn removed_function_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow()
                .get(&key)
                .map_or(0, |d| d.removed_function_total)
        })
    }

    /// 因为"有曲线正在揭示"而请求重画的次数（`_process`）。
    #[func]
    fn reveal_redraw_count(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.reveal_redraws))
    }

    /// 冲刷脏矩形队列，返回冲掉几个（`_process` 每帧也会自动冲一次）。
    #[func]
    fn drain_partial_updates(&mut self) -> i64 {
        let n = self.partial_updates.len() as i64;
        self.partial_updates.clear();
        let key = self.diag_key();
        PLANE_DIAG.with(|map| {
            map.borrow_mut().entry(key).or_default().flushed_total += n;
        });
        n
    }

    /// 实机经客户端订阅的三个障碍事件名，顺序见 `0x4b7a70`。
    #[func]
    fn ready_event_names(&self) -> PackedStringArray {
        let mut out = PackedStringArray::new();
        for (name, _slot) in crate::_scaffold::re_meta::graphwar_plane::READY_EVENTS {
            out.push(&GString::from(name));
        }
        out
    }

    /// `_draw` 被引擎调用过几次。
    #[func]
    fn draw_call_count(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.draw_calls))
    }

    /// 累计发出过几条 `draw_rect`。
    #[func]
    fn drawn_rect_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.rect_total))
    }

    /// `_process` 被引擎调用过几次。
    #[func]
    fn process_call_count(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.process_calls))
    }

    /// 实际调用障碍绘制器的累计次数。
    #[func]
    fn obstacle_update_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.obstacle_update_total))
    }

    /// `_ready` 被引擎调用过几次。
    #[func]
    fn ready_call_count(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.ready_calls))
    }

    /// `on_resized` 被调到过几次。
    #[func]
    fn resized_call_count(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.resized_calls))
    }

    /// 累计从脏矩形队列里冲掉过几个框。
    #[func]
    fn flushed_total(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.flushed_total))
    }

    /// 因为脏矩形而请求重画的次数。
    #[func]
    fn dirty_redraw_count(&self) -> i64 {
        let key = self.diag_key();
        PLANE_DIAG.with(|map| map.borrow().get(&key).map_or(0, |d| d.dirty_redraws))
    }

    #[func(rename = feed_functions)]
    fn inspect_feed_functions(&mut self) -> i64 {
        self.feed_functions()
    }

    /// Configures mouse-filter pass-through and vertical flip on the mounted child drawers.
    pub(crate) fn mount_live_drawers(&mut self) -> bool {
        use godot::classes::control::MouseFilter;
        self.axis_drawer.set_mouse_filter(MouseFilter::IGNORE);
        self.entity_drawer.set_mouse_filter(MouseFilter::IGNORE);
        self.effect_drawer.set_mouse_filter(MouseFilter::IGNORE);
        self.effect_drawer.bind_mut().diag_set_flip_y(true);
        self.sync_live_drawer_sizes();
        self.live_drawers_ready()
    }

    fn live_drawers_ready(&self) -> bool {
        self.axis_drawer.is_instance_valid()
            && self.entity_drawer.is_instance_valid()
            && self.effect_drawer.is_instance_valid()
    }

    #[func(rename = mount_live_drawers)]
    fn inspect_mount_live_drawers(&mut self) -> bool {
        self.mount_live_drawers()
    }

    #[func(rename = entity_drawer)]
    fn inspect_entity_drawer(&self) -> Gd<EntityDrawer> {
        self.entity_drawer()
    }

    #[func]
    pub(crate) fn set_axis_mode(&mut self, mode: i64) {
        self.axis_drawer.bind_mut().axis_mode = mode.clamp(0, 255) as u8;
        self.axis_drawer.queue_redraw();
    }

    #[func(rename = feed_and_sync_transform)]
    fn inspect_feed_and_sync_transform(&mut self) -> i64 {
        let appended = self.feed_functions();
        let size = self.base().get_size();
        if size.x > 1.0 {
            let (center, scale) = board_transform_args(size);
            self.apply_update_transform(center, scale, self.diag_get_mirror_x());
        }
        self.base_mut().queue_redraw();
        appended
    }

    #[func(rename = live_drawers_ready)]
    fn inspect_live_drawers_ready(&self) -> bool {
        self.live_drawers_ready()
    }
}

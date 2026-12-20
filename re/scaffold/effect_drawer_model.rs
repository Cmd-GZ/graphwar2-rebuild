// Standalone particle simulation and primitive collectors for offline checks.

/// Rendering host seam for [`EffectDrawerCore`].
pub trait EffectDrawerHost {
    fn queue_redraw(&mut self);
    fn draw_set_transform(&mut self, transform: Transform);
    fn draw_circle(
        &mut self,
        center: (f32, f32),
        radius: f32,
        color: Color,
        filled: bool,
        width: f32,
        antialiased: bool,
    );
    fn draw_line(
        &mut self,
        from: (f32, f32),
        to: (f32, f32),
        color: Color,
        width: f32,
        antialiased: bool,
    );
    fn draw_polygon(&mut self, points: &[(f32, f32)], colors: &[Color]);
}

/// Pure-Rust effect drawer state shared by standalone harnesses and headless tests.
#[derive(Clone, Debug, Default)]
pub struct EffectDrawerCore {
    pub effects: std::collections::HashMap<u32, EffectData>,
    /// Queued effect IDs pushed by `effect_info_event` and instantiated once `now >= start_tick`.
    pub pending_effects: Vec<u32>,
}

impl EffectDrawerCore {
    pub fn new() -> Self {
        Self::default()
    }

    /// Enqueues `effect_id` after verifying `tag` matches `EffectInfo`.
    pub fn on_effect_info_event(&mut self, tag: u16, effect_id: u32) {
        assert_eq!(
            tag,
            crate::events::Event::EffectInfo.wire_tag(),
            "EffectDrawer::effect_info_event expects EffectInfo tag"
        );
        self.pending_effects.push(effect_id);
    }

    /// Advances all active particle groups by one tick (`1/60` s).
    pub fn on_tick_event<F>(&mut self, now_tick: u32, mut is_obstacle: F)
    where
        F: FnMut(Vec2D) -> bool,
    {
        for group in self.effects.values_mut() {
            group.step_effect(now_tick, TICK_DELTA_SECONDS, &mut is_obstacle);
        }
    }

    /// Advances all active particle groups by an explicit `delta_seconds`.
    pub fn step_groups<F>(&mut self, now_tick: u32, delta_seconds: f64, mut is_obstacle: F)
    where
        F: FnMut(Vec2D) -> bool,
    {
        for group in self.effects.values_mut() {
            group.step_effect(now_tick, delta_seconds, &mut is_obstacle);
        }
    }

    /// Resets active effect groups while retaining queued pending IDs.
    pub fn clear(&mut self) {
        self.effects = std::collections::HashMap::new();
    }

    /// Runs one `EffectDrawer::process` cycle: clears state when disconnected, spawns due effects,
    /// prunes expired groups while unpaused, and requests a canvas redraw.
    pub fn process<R>(
        &mut self,
        client_connected: bool,
        effect_mgr: Option<&crate::graphwar_effect_manager::GraphwarEffectManager>,
        obstacle_table: Option<&crate::graphwar_obstacle_manager::GraphwarObstacleManager>,
        tick_handler: Option<&crate::graphwar_tick_handler::GraphwarTickHandler>,
        uniform: R,
        host: &mut dyn EffectDrawerHost,
    ) where
        R: FnMut() -> f64,
    {
        if !client_connected {
            self.effects.clear();
            host.queue_redraw();
            return;
        }
        let (Some(effect_mgr), Some(obstacle_table), Some(tick_handler)) =
            (effect_mgr, obstacle_table, tick_handler)
        else {
            host.queue_redraw();
            return;
        };

        EffectDrawer::add_new_effects(
            &mut self.pending_effects,
            &mut self.effects,
            effect_mgr,
            obstacle_table,
            tick_handler.current_tick(),
            uniform,
        );
        EffectDrawer::remove_expired_effects(&mut self.effects, tick_handler);
        host.queue_redraw();
    }

    /// Emits the board transform followed by all live particle primitives, returning the primitive count.
    pub fn draw(
        &self,
        size: (f32, f32),
        team_overview: u32,
        now_tick: u32,
        host: &mut dyn EffectDrawerHost,
    ) -> usize {
        host.draw_set_transform(board_draw_transform(size.0, size.1, team_overview));
        let mut emitted = 0usize;
        for group in self.effects.values() {
            for prim in group.primitives(now_tick) {
                match prim {
                    Primitive::SetTransform(t) => host.draw_set_transform(t),
                    Primitive::Circle {
                        center,
                        radius,
                        color,
                        filled,
                        width,
                        antialiased,
                    } => {
                        host.draw_circle(center, radius, color, filled, width, antialiased);
                        emitted += 1;
                    }
                    Primitive::Line {
                        from,
                        to,
                        color,
                        width,
                        antialiased,
                    } => {
                        host.draw_line(from, to, color, width, antialiased);
                        emitted += 1;
                    }
                    Primitive::Polygon { points, colors } => {
                        host.draw_polygon(&points, &colors);
                        emitted += 1;
                    }
                }
            }
        }
        emitted
    }
}

#[cfg(not(feature = "gdext-bindings"))]
pub type EffectDrawer = EffectDrawerCore;

/// Builds a standalone canvas transform with optional Y-axis flip; live matches use [`board_draw_transform`].
pub fn draw_transform(size_w: f32, size_h: f32, flip_y: bool) -> Transform {
    let unit = size_w / SCALE_DIVISOR;
    Transform {
        position: (size_w * HALF, size_h * HALF),
        rotation: 0.0,
        scale: (unit, if flip_y { -unit } else { unit }),
    }
}

/// Computes a single particle's primitive relative to the origin (standalone helper).
pub fn effect_primitive(
    e: &Particle,
    now_tick: u32,
    _flip_y: bool,
    _size: (f32, f32),
) -> Option<Primitive> {
    particles::primitive(Vec2D::ZERO, e, now_tick)
}

/// Builds a full-frame primitive list (one transform plus one primitive per live particle).
pub fn frame_primitives(
    effects: &[Particle],
    now_tick: u32,
    flip_y: bool,
    size: (f32, f32),
) -> Vec<Primitive> {
    let mut out = vec![Primitive::SetTransform(draw_transform(
        size.0, size.1, flip_y,
    ))];
    for e in effects {
        if let Some(p) = effect_primitive(e, now_tick, flip_y, size) {
            out.push(p);
        }
    }
    out
}

impl EffectData {
    /// Emits primitives for all live particles in insertion order.
    pub fn primitives(&self, now_tick: u32) -> Vec<Primitive> {
        self.particles
            .iter()
            .filter_map(|p| self.particle_primitive(p, now_tick))
            .collect()
    }
}

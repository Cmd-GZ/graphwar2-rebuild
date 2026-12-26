//! Particle effect simulation and canvas rendering (`EffectDrawer` and `EffectData`).

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::effect_drawer::*;

/// Backend event names subscribed to during `EffectDrawer::ready`.
pub const SUBSCRIBED_EVENTS: [&str; 2] = ["effect_info_event", "tick_event"];

/// Simulation ticks per second (`60.0`).
pub const TICKS_PER_SECOND: f64 = 60.0;

/// Fixed integration substep duration in seconds (`1/600`, or 10 substeps per tick).
pub const FIXED_STEP_SECONDS: f64 = 0.001_666_666_666_666_666_8;

/// Tick offset added when transitioning non-terminal particle phases (`600` ticks).
pub const PHASE_TICKS: u32 = 660_u32 - 60;

/// Bitmask of terminal particle phases (`{0, 1, 3, 4, 6}`) that do not transition during integration.
pub const STATE_TERMINAL_MASK: u32 = 0x5b;

/// Fixed time delta passed to `step_effect` on each `tick_event` (`1/60` s).
pub const TICK_DELTA_SECONDS: f64 = 0.016_666_666_666_666_666;

/// Peak alpha multiplier for small circle and polygon particles.
pub const ALPHA_GAIN: f32 = 0.9;

/// Circle radius for phase 0 (`CircleSmall`).
pub const RADIUS_SMALL: f32 = 0.05;
/// Circle radius for phases 2, 3, and 6 (`CircleLargeA`, `CircleLargeB`, `CircleDark`).
pub const RADIUS_LARGE: f32 = 0.06;
/// Line/circle width parameter passed to Godot `CanvasItem::draw_*` (`-1.0` = default/filled).
pub const WIDTH_UNUSED: f32 = -1.0;
/// Antialiasing flag passed to all `CanvasItem::draw_*` calls.
pub const ANTIALIASED: bool = false;
/// Board width in world units used to compute the canvas transform scale (`size.x / 50.0`).
pub const SCALE_DIVISOR: f32 = 50.0;
/// Centering factor (`0.5`) for positioning the canvas origin at the control midpoint.
pub const HALF: f32 = 0.5;
/// Negative zero used to flip the Y-axis sign.
pub const Y_FLIP: f32 = -0.0;

/// Double-precision 2D vector used for particle positions and velocities.
#[derive(Clone, Copy, Debug, PartialEq)]
#[repr(C)]
pub struct Vec2D {
    pub x: f64,
    pub y: f64,
}

impl Vec2D {
    pub const ZERO: Vec2D = Vec2D { x: 0.0, y: 0.0 };
    pub const fn new(x: f64, y: f64) -> Self {
        Self { x, y }
    }
    pub fn scale(self, k: f64) -> Self {
        Self {
            x: self.x * k,
            y: self.y * k,
        }
    }
    pub fn add(self, o: Vec2D) -> Self {
        Self {
            x: self.x + o.x,
            y: self.y + o.y,
        }
    }
}

/// Normalized RGBA color matching Godot's single-precision `Color`.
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
    pub fn with_alpha(self, a: f32) -> Color {
        Color { a, ..self }
    }
}

pub const COLOR_PHASE0: Color = Color::new(0.6, 0.2, 0.1, 1.0);
pub const COLOR_POLYGON_TIP: Color = Color::new(1.0, 0.8, 0.0, 1.0);
pub const COLOR_POLYGON_BASE: Color = Color::new(1.0, 0.3, 0.0, 1.0);
pub const COLOR_PHASE23: Color = Color::new(0.7, 0.0, 0.0, 1.0);
pub const COLOR_PHASE45: Color = Color::new(0.9, 0.6, 0.1, 1.0);
pub const COLOR_PHASE6: Color = Color::new(0.1, 0.1, 0.1, 1.0);
/// Initial alpha multiplier for large circle phases (2, 3, and 6).
pub const ALPHA_PHASE6: f32 = 0.7;

/// Visual and lifecycle phase of a single particle (`0..=6`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum Phase {
    CircleSmall = 0,
    Polygon = 1,
    CircleLargeA = 2,
    CircleLargeB = 3,
    LineA = 4,
    LineB = 5,
    CircleDark = 6,
}

impl Phase {
    pub const COUNT: usize = 7;

    /// Converts a raw byte into a [`Phase`], returning `None` if out of range (`>= 7`).
    pub fn from_byte(v: u8) -> Option<Phase> {
        const ALL: [Phase; Phase::COUNT] = [
            Phase::CircleSmall,
            Phase::Polygon,
            Phase::CircleLargeA,
            Phase::CircleLargeB,
            Phase::LineA,
            Phase::LineB,
            Phase::CircleDark,
        ];
        ALL.iter().copied().find(|p| *p as u8 == v)
    }

    /// Returns `true` if this phase does not advance to another phase in `step_effect`.
    pub fn is_terminal(self) -> bool {
        (STATE_TERMINAL_MASK >> (self as u8)) & 1 != 0
    }

    /// Circle radius for circular phases, or `None` for polygon and line phases.
    pub fn circle_radius(self) -> Option<f32> {
        match self {
            Phase::CircleSmall => Some(RADIUS_SMALL),
            Phase::CircleLargeA | Phase::CircleLargeB | Phase::CircleDark => Some(RADIUS_LARGE),
            Phase::Polygon | Phase::LineA | Phase::LineB => None,
        }
    }

    /// Base color of the phase (polygon tip color for `Phase::Polygon`; base vertices use [`COLOR_POLYGON_BASE`]).
    pub fn base_color(self) -> Color {
        match self {
            Phase::CircleSmall => COLOR_PHASE0,
            Phase::Polygon => COLOR_POLYGON_TIP,
            Phase::CircleLargeA | Phase::CircleLargeB => COLOR_PHASE23,
            Phase::LineA | Phase::LineB => COLOR_PHASE45,
            Phase::CircleDark => COLOR_PHASE6,
        }
    }
}

pub use particles::{EffectData, EffectGroup, Particle};

/// Computes linear fade alpha for phases 0 and 1 at `now_tick`.
pub fn alpha_at(now_tick: u32, start_tick: u32, duration_ticks: u32) -> f32 {
    if now_tick <= start_tick {
        return ALPHA_GAIN;
    }
    polygon_alpha((now_tick - start_tick) as f32 / duration_ticks as f32)
}

/// Scales remaining normalized lifetime `1.0 - t` by [`ALPHA_GAIN`], clamped below at `0.0`.
pub fn polygon_alpha(t: f32) -> f32 {
    ((1.0 - t) * ALPHA_GAIN).max(0.0)
}

/// Converts a time delta in seconds to integer ticks (`clamp(60.0 * delta, 0, u32::MAX)` truncated).
pub fn ticks_for_delta(delta_seconds: f64) -> u32 {
    let t = TICKS_PER_SECOND * delta_seconds;
    let t = t.max(0.0);
    let t = if t > u32::MAX as f64 {
        u32::MAX as f64
    } else {
        t
    };
    t as u32
}

/// Integrates a slice of particles directly with obstacle collision checks enabled.
pub fn step_effects(
    effects: &mut [Particle],
    now_tick: u32,
    delta_seconds: f64,
    is_obstacle: impl FnMut(Vec2D) -> bool,
) {
    particles::integrate(effects, now_tick, delta_seconds, true, is_obstacle);
}

#[cfg(not(feature = "player-build"))]
include!("../re/scaffold/effect_drawer_model.rs");

/// Builds the board-to-control canvas transform, mirroring X when `team_overview` favors Team 2.
pub fn board_draw_transform(size_w: f32, size_h: f32, team_overview: u32) -> Transform {
    let unit = size_w / SCALE_DIVISOR;
    let sx = if crate::entity_drawer::team_mirror(team_overview) {
        -unit
    } else {
        unit
    };
    Transform {
        position: (size_w * HALF, size_h * HALF),
        rotation: 0.0,
        scale: (sx, -unit),
    }
}

/// Parameters for `CanvasItem::draw_set_transform`.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Transform {
    pub position: (f32, f32),
    pub rotation: f32,
    pub scale: (f32, f32),
}

/// Canvas drawing primitives emitted by `EffectDrawer::draw`.
#[derive(Clone, Debug, PartialEq)]
pub enum Primitive {
    SetTransform(Transform),
    Circle {
        center: (f32, f32),
        radius: f32,
        color: Color,
        filled: bool,
        width: f32,
        antialiased: bool,
    },
    Line {
        from: (f32, f32),
        to: (f32, f32),
        color: Color,
        width: f32,
        antialiased: bool,
    },
    Polygon {
        points: [(f32, f32); 3],
        colors: [Color; 3],
    },
}

#[cfg(feature = "gdext-bindings")]
mod node_class {
    //! Godot `Control` subclass implementing `EffectDrawer`.

    use crate::effect_drawer::runtime::{Clock, Groups, Obstacles};
    #[cfg(not(feature = "player-build"))]
    use crate::effect_drawer::{self, EffectGroup, Particle, Phase, Vec2D};
    use crate::effect_drawer::{Color as FxColor, Primitive};
    use crate::graphwar_backend::GraphwarBackend;
    use godot::classes::{Control, IControl};
    use godot::prelude::*;
    use std::{cell::RefCell, rc::Rc};

    fn color_of(c: FxColor) -> Color {
        Color::from_rgba(c.r, c.g, c.b, c.a)
    }

    fn v2(p: (f32, f32)) -> Vector2 {
        Vector2::new(p.0, p.1)
    }

    /// Particle groups and queued effects for the current battle.
    #[derive(GodotClass)]
    #[class(base = Control)]
    pub struct EffectDrawer {
        base: Base<Control>,
        groups: Groups,
        pending_effects: Vec<u32>,
        obstacles: Obstacles,
        clock: Clock,
        #[cfg(not(feature = "player-build"))]
        #[export]
        #[var(get = diag_get_flip_y, set = diag_set_flip_y)]
        flip_y: PhantomVar<bool>,
    }

    #[cfg(target_pointer_width = "64")]
    const _: () = {
        use std::mem::{offset_of, size_of};
        let base = size_of::<Base<Control>>();
        assert!(matches!(base, 24 | 32));
        assert!(offset_of!(EffectDrawer, pending_effects) == 0);
        assert!(offset_of!(EffectDrawer, base) == 0x18);
        assert!(offset_of!(EffectDrawer, groups) == 0x18 + base);
        assert!(offset_of!(EffectDrawer, obstacles) == 0x48 + base);
        assert!(offset_of!(EffectDrawer, clock) == 0x50 + base);
        assert!(size_of::<EffectDrawer>() == 0x58 + base);
    };

    #[godot_api]
    impl IControl for EffectDrawer {
        fn init(base: Base<Control>) -> Self {
            Self {
                base,
                groups: Groups::new(),
                pending_effects: Vec::new(),
                obstacles: None,
                clock: None,
                #[cfg(not(feature = "player-build"))]
                flip_y: PhantomVar::default(),
            }
        }

        /// Subscribes to `effect_info_event` followed by `tick_event` on the root backend.
        fn ready(&mut self) {
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_ready_calls();
            let Some(backend) = self.live_backend() else {
                return;
            };
            let mut info = self.to_gd();
            let mut tick = self.to_gd();
            Self::subscribe(
                &mut self.obstacles,
                &mut self.clock,
                &mut backend.borrow_mut(),
                move |event| {
                    info.bind_mut().effect_info_event(event);
                },
                move |_| {
                    let mut drawer = tick.bind_mut();
                    if drawer.on_tick().is_some() {
                        #[cfg(not(feature = "player-build"))]
                        drawer.diag_inc_actual_tick_steps();
                    }
                },
            );
        }

        /// Spawns ready pending effects, prunes expired groups while unpaused, and queues a redraw.
        fn process(&mut self, delta: f64) {
            let _probe = crate::time_probe::TimeProbe::new("src/effect_drawer.rs:507", false);
            let link = self.live_backend();
            let backend = link.as_ref().map(|b| b.borrow());
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_process_calls();
            #[cfg(feature = "player-build")]
            let _ = delta;
            if let Some(ref backend) = backend {
                Self::process_groups(
                    &mut self.groups,
                    &mut self.obstacles,
                    &mut self.clock,
                    &mut self.pending_effects,
                    backend.client.as_ref(),
                    rand::random::<f64>,
                );
            } else {
                #[cfg(not(feature = "player-build"))]
                {
                    self.step(delta);
                    let now = self.now_tick() as u32;
                    self.groups.retain(|_, group| group.is_retained_at(now));
                }
            }
            #[cfg(not(feature = "player-build"))]
            {
                let started = self.diag_advance_scheduled(self.now_tick() as u32);
                for id in started {
                    self.signals().effect_started().emit(id);
                }
            }
            self.base_mut().queue_redraw();
        }

        /// Queries the active client for team orientation and integer tick, then issues canvas primitives.
        fn draw(&mut self) {
            #[cfg(not(feature = "player-build"))]
            self.diag_inc_draw_calls();
            let size = || {
                let size = self.base().get_size();
                (size.x, size.y)
            };
            #[cfg(not(feature = "player-build"))]
            let (mut transform, mut circle, mut polygon, mut line) = (0i64, 0i64, 0i64, 0i64);

            let mut base = self.to_gd().upcast::<Control>();
            let mut emit = |prim: Primitive| match &prim {
                Primitive::SetTransform(t) => {
                    #[cfg(not(feature = "player-build"))]
                    {
                        transform += 1;
                    }
                    base.draw_set_transform_ex(v2(t.position))
                        .rotation(t.rotation)
                        .scale(v2(t.scale))
                        .done();
                }
                Primitive::Circle {
                    center,
                    radius,
                    color,
                    filled,
                    width,
                    antialiased,
                } => {
                    #[cfg(not(feature = "player-build"))]
                    {
                        circle += 1;
                    }
                    base.draw_circle_ex(v2(*center), *radius, color_of(*color))
                        .filled(*filled)
                        .width(*width)
                        .antialiased(*antialiased)
                        .done();
                }
                Primitive::Line {
                    from,
                    to,
                    color,
                    width,
                    antialiased,
                } => {
                    #[cfg(not(feature = "player-build"))]
                    {
                        line += 1;
                    }
                    base.draw_line_ex(v2(*from), v2(*to), color_of(*color))
                        .width(*width)
                        .antialiased(*antialiased)
                        .done();
                }
                Primitive::Polygon { points, colors } => {
                    #[cfg(not(feature = "player-build"))]
                    {
                        polygon += 1;
                    }
                    let mut pts = PackedVector2Array::new();
                    for &point in points {
                        pts.push(v2(point));
                    }
                    let mut cols = PackedColorArray::new();
                    for &color in colors {
                        cols.push(color_of(color));
                    }
                    base.draw_polygon(&pts, &cols);
                }
            };

            if let Some(backend) = self.live_backend() {
                let backend = backend.borrow();
                let Some(_now) =
                    Self::draw_frame(&self.groups, backend.client.as_ref(), size, &mut emit)
                else {
                    return;
                };
                #[cfg(not(feature = "player-build"))]
                self.diag_emit_standalone(_now, &mut emit);
            } else {
                #[cfg(not(feature = "player-build"))]
                {
                    let now = self.now_tick() as u32;
                    let (w, h) = size();
                    let t = effect_drawer::draw_transform(w, h, self.diag_get_flip_y());
                    emit(Primitive::SetTransform(t));
                    Self::draw_groups(&self.groups, now, &mut emit);
                    self.diag_emit_standalone(now, &mut emit);
                }
            }
            #[cfg(not(feature = "player-build"))]
            self.diag_add_draw_totals(transform, circle, polygon, line);
        }
    }

    impl EffectDrawer {
        pub fn effect_info_event(&mut self, event: &crate::graphwar_event::GraphwarEvent) {
            self.pending_effects.push(Self::effect_id(event));
        }

        fn on_tick(&mut self) -> Option<usize> {
            Self::step_cached_groups(&mut self.groups, &self.obstacles, &self.clock)
        }

        fn live_backend(&self) -> Option<Rc<RefCell<GraphwarBackend>>> {
            use crate::graphwar_nodes::GraphwarNodes;
            use crate::graphwar_root_node::GraphwarRootNode;

            let node = self.to_gd().upcast::<godot::classes::Node>();
            #[cfg(not(feature = "player-build"))]
            if !node.is_inside_tree() {
                return None;
            }
            let root =
                GraphwarNodes::get_node_by_name::<GraphwarRootNode>(node, "GraphwarRootNode");
            #[cfg(not(feature = "player-build"))]
            let root = root?;
            #[cfg(feature = "player-build")]
            let root = root.unwrap();
            let backend = root.bind().get_graphwar_backend();
            Some(backend)
        }

        /// Discard active groups without cancelling queued effect IDs.
        pub(crate) fn clear_state(&mut self) {
            self.groups = Groups::new();
        }
    }

    #[godot_api]
    impl EffectDrawer {
        #[cfg(not(feature = "player-build"))]
        #[signal]
        fn effect_started(effect_id: i64);

        #[cfg(not(feature = "player-build"))]
        #[func]
        fn diag_get_flip_y(&self) -> bool {
            self.diag_read_flip_y()
        }

        #[cfg(not(feature = "player-build"))]
        #[func]
        pub(crate) fn diag_set_flip_y(&mut self, value: bool) {
            self.diag_write_flip_y(value);
        }
    }

    #[cfg(not(feature = "player-build"))]
    include!("../re/scaffold/effect_drawer_diagnostics.rs");

    #[cfg(all(test, not(feature = "player-build")))]
    mod tests {
        include!("../re/scaffold/unit_tests/effect_drawer__d1_tests.rs");
    }
}

#[cfg(feature = "gdext-bindings")]
pub use node_class::*;

impl EffectDrawer {
    /// Steps a particle group over `delta_seconds`, enabling obstacle collision checks when `source_start_tick < now_tick`.
    pub fn step_effect(
        group: &mut EffectData,
        obstacles: &crate::graphwar_obstacle_manager::GraphwarObstacleManager,
        now_tick: u32,
        delta_seconds: f64,
    ) {
        let collision_path = group.source_start_tick < now_tick;
        particles::integrate(
            &mut group.particles,
            now_tick,
            delta_seconds,
            collision_path,
            |p| obstacles.is_obstacle([p.x, p.y]),
        );
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/effect_drawer__denom_step_effect_tests.rs"]
mod denom_step_effect_tests;

/// Particle group construction, fixed-substep integration, and primitive geometry.
pub mod particles {
    //! 56-byte particle group (`EffectData`) and 48-byte particle (`Particle`) implementation.

    use super::{
        Phase, Primitive, Vec2D, ALPHA_GAIN, ALPHA_PHASE6, ANTIALIASED, COLOR_PHASE45,
        COLOR_POLYGON_BASE, COLOR_POLYGON_TIP, WIDTH_UNUSED,
    };
    use crate::{_scaffold::function_math::sin_cos_turn, graphwar_effect_manager::EffectType};

    pub const TICK_DELTA_SECONDS: f64 = 0.016_666_666_666_666_666;
    pub const FIXED_STEP_SECONDS: f64 = 0.001_666_666_666_666_666_8;

    /// Single 48-byte particle record within an [`EffectData`] group.
    #[derive(Clone, Copy, Debug, PartialEq)]
    #[repr(C)]
    pub struct Particle {
        pub pos: Vec2D,
        pub vel: Vec2D,
        /// Motion cutoff/transition tick and draw fade origin.
        pub start_tick: u32,
        /// Draw duration in ticks; never read during physics integration.
        pub duration_ticks: u32,
        pub phase: Phase,
    }

    impl Particle {
        pub fn new(pos: Vec2D, start_tick: u32, duration_ticks: u32, phase: Phase) -> Self {
            Self {
                pos,
                vel: Vec2D::ZERO,
                start_tick,
                duration_ticks,
                phase,
            }
        }

        /// Unsigned wrapped deadline comparison shared across all seven draw branches.
        pub fn is_alive_at(&self, now_tick: u32) -> bool {
            self.start_tick.wrapping_add(self.duration_ticks) >= now_tick
        }

        /// Normalized draw progress `(now - start) / duration` clamped to `[0, 1]`.
        pub fn progress(&self, now_tick: u32) -> f32 {
            if self.duration_ticks == 0 {
                return 1.0;
            }
            let elapsed = now_tick.saturating_sub(self.start_tick) as f32;
            (elapsed / self.duration_ticks as f32).clamp(0.0, 1.0)
        }

        fn transition(&mut self) {
            self.phase = match self.phase {
                Phase::CircleLargeA => Phase::CircleLargeB,
                Phase::LineB => Phase::CircleDark,
                _ => return,
            };
            self.start_tick = self.start_tick.wrapping_add(600);
        }

        fn has_motion_cutoff(&self) -> bool {
            matches!(
                self.phase,
                Phase::Polygon | Phase::CircleLargeA | Phase::LineB
            )
        }
    }

    /// 56-byte particle effect group (`EffectData`).
    #[derive(Clone, Debug, PartialEq)]
    #[repr(C)]
    pub struct EffectData {
        pub particles: Vec<Particle>,
        pub center: Vec2D,
        pub source_start_tick: u32,
        pub raw_group_2c: u32,
        pub raw_group_30: u32,
    }

    pub use EffectData as EffectGroup;

    impl EffectData {
        pub const GROUP_SIZE_BYTES: usize = 56;
        pub const PARTICLE_STRIDE_BYTES: usize = 48;

        /// Constructs a group containing a single particle for diagnostic harnesses and unit tests.
        pub fn single_particle(
            center: Vec2D,
            particle: Particle,
            source_start_tick: u32,
            fade_start_delay: u32,
            fade_duration: u32,
        ) -> Self {
            Self {
                particles: vec![particle],
                center,
                source_start_tick,
                raw_group_2c: fade_start_delay,
                raw_group_30: fade_duration,
            }
        }

        pub fn fade_start_delay(&self) -> u32 {
            self.raw_group_2c
        }

        pub fn fade_duration(&self) -> u32 {
            self.raw_group_30
        }

        /// Generates a particle group for `kind` at `center`, sampling `uniform` in `[0, 1)` for angles, speeds, and spark jitter.
        pub fn new(
            center: Vec2D,
            kind: EffectType,
            source_start_tick: u32,
            mut uniform: impl FnMut() -> f64,
        ) -> Self {
            let (count, delay, duration, raw_group_2c, raw_group_30) = match kind {
                EffectType::Explosion => (80, 10, 15, 10, 15),
                EffectType::Death | EffectType::Ash => (64, 8, 60, 610, 60),
                EffectType::Spark => (96, 20, 30, 15, 30),
            };
            let mut particles = Vec::new();
            for index in 0..count {
                let angle_draw = uniform();
                let theta = (angle_draw + angle_draw) * core::f64::consts::PI;
                let speed_draw = uniform();
                let (speed, phase) = match kind {
                    EffectType::Explosion if index < 64 => (speed_draw * 7.5, Phase::Polygon),
                    EffectType::Explosion => (speed_draw * 3.0, Phase::CircleSmall),
                    EffectType::Death | EffectType::Ash => {
                        let summed = speed_draw + uniform();
                        let averaged = summed * 0.5;
                        let scaled = averaged * 5.0;
                        (
                            scaled + 1.0,
                            if kind == EffectType::Death {
                                Phase::CircleLargeA
                            } else {
                                Phase::LineB
                            },
                        )
                    }
                    EffectType::Spark => {
                        let doubled = speed_draw + speed_draw;
                        (doubled + 2.0, Phase::LineA)
                    }
                };
                let (sin, cos) = sin_cos_turn(theta);
                let vel = Vec2D::new(sin * speed, cos * speed);
                let pos = if kind == EffectType::Spark {
                    let x = jitter(uniform());
                    let y = jitter(uniform());
                    Vec2D::new(x + center.x, y + center.y)
                } else {
                    center
                };
                particles.push(Particle {
                    pos,
                    vel,
                    start_tick: source_start_tick.wrapping_add(delay),
                    duration_ticks: duration,
                    phase,
                });
            }
            Self {
                particles,
                center,
                source_start_tick,
                raw_group_2c,
                raw_group_30,
            }
        }

        /// Group retention predicate (`source_start_tick + raw_group_2c + raw_group_30 > now_tick`).
        pub fn is_retained_at(&self, now_tick: u32) -> bool {
            self.raw_group_2c
                .wrapping_add(self.source_start_tick)
                .wrapping_add(self.raw_group_30)
                > now_tick
        }

        /// Integrates all particles in the group; obstacle hits zero velocity after advancing position when `source_start_tick < now_tick`.
        pub fn step_effect(
            &mut self,
            now_tick: u32,
            delta_seconds: f64,
            is_obstacle: impl FnMut(Vec2D) -> bool,
        ) {
            let collision_path = self.source_start_tick < now_tick;
            integrate(
                &mut self.particles,
                now_tick,
                delta_seconds,
                collision_path,
                is_obstacle,
            );
        }

        pub fn particle_primitive(&self, p: &Particle, now_tick: u32) -> Option<Primitive> {
            primitive(self.center, p, now_tick)
        }
    }

    pub(super) fn integrate(
        particles: &mut [Particle],
        now_tick: u32,
        delta_seconds: f64,
        collision_path: bool,
        mut is_obstacle: impl FnMut(Vec2D) -> bool,
    ) {
        if particles.is_empty() {
            return;
        }
        // Rust's saturating float cast matches the clamped truncation behavior, including NaN -> 0.
        let before = now_tick.saturating_sub((60.0 * delta_seconds) as u32);
        for p in particles {
            if !(delta_seconds > 0.0) {
                if p.start_tick <= before {
                    p.transition();
                }
                continue;
            }
            if matches!(p.phase, Phase::CircleLargeB | Phase::CircleDark) {
                continue;
            }
            if p.has_motion_cutoff() && p.start_tick <= before {
                p.transition();
                continue;
            }
            let free_step = p.vel.scale(FIXED_STEP_SECONDS);
            let mut acc = 0.0;
            loop {
                if collision_path {
                    p.pos = p.vel.scale(FIXED_STEP_SECONDS).add(p.pos);
                    if is_obstacle(p.pos) {
                        p.vel = Vec2D::ZERO;
                    }
                } else {
                    p.pos = p.pos.add(free_step);
                }
                acc += FIXED_STEP_SECONDS;
                let remaining_ticks = ((delta_seconds - acc) * 60.0) as u32;
                let at = now_tick.saturating_sub(remaining_ticks);
                if p.has_motion_cutoff() && p.start_tick <= at {
                    p.transition();
                    break;
                }
                if !(delta_seconds > acc) {
                    break;
                }
            }
        }
    }

    /// Computes a particle's canvas primitive in `f64` before narrowing vertex coordinates to `f32`.
    pub(super) fn primitive(center: Vec2D, p: &Particle, now_tick: u32) -> Option<Primitive> {
        if !p.is_alive_at(now_tick) {
            return None;
        }
        let position = narrow(p.pos);
        let primitive = match p.phase {
            Phase::Polygon => {
                let dx = p.pos.x - center.x;
                let dy = p.pos.y - center.y;
                let left = normalise(Vec2D::new(sign_flip(dy), dx)).scale(0.2);
                let right = normalise(Vec2D::new(dy, sign_flip(dx))).scale(0.2);
                let a = fade(p, now_tick, ALPHA_GAIN);
                let base = COLOR_POLYGON_BASE.with_alpha(a);
                Primitive::Polygon {
                    points: [
                        position,
                        narrow(left.add(center)),
                        narrow(center.add(right)),
                    ],
                    colors: [COLOR_POLYGON_TIP.with_alpha(a), base, base],
                }
            }
            Phase::LineA | Phase::LineB => {
                let dx = p.pos.x - center.x;
                let dy = p.pos.y - center.y;
                let distance2 = dy * dy + dx * dx;
                // Fade out by squared distance from group center (`f64` threshold, `f32` subtraction).
                let a = if distance2 > f64::from_bits(0x3ff0_0000_1000_0000) {
                    maxss_zero(2.0 - distance2 as f32)
                } else {
                    1.0
                };
                let offset = normalise(p.vel).scale(0.2);
                Primitive::Line {
                    from: position,
                    to: narrow(offset.add(p.pos)),
                    color: COLOR_PHASE45.with_alpha(a),
                    width: WIDTH_UNUSED,
                    antialiased: ANTIALIASED,
                }
            }
            phase => {
                let gain = if phase == Phase::CircleSmall {
                    ALPHA_GAIN
                } else {
                    ALPHA_PHASE6
                };
                Primitive::Circle {
                    center: position,
                    radius: phase.circle_radius().unwrap(),
                    color: phase.base_color().with_alpha(fade(p, now_tick, gain)),
                    filled: true,
                    width: WIDTH_UNUSED,
                    antialiased: ANTIALIASED,
                }
            }
        };
        Some(primitive)
    }

    fn jitter(draw: f64) -> f64 {
        let centered = draw + (-0.5);
        let doubled = centered + centered;
        let half = doubled * 0.5;
        half * 0.5
    }

    fn narrow(p: Vec2D) -> (f32, f32) {
        (p.x as f32, p.y as f32)
    }
    fn sign_flip(value: f64) -> f64 {
        f64::from_bits(value.to_bits() ^ (1 << 63))
    }
    fn maxss_zero(value: f32) -> f32 {
        if value > 0.0 {
            value
        } else {
            0.0
        }
    }

    fn fade(p: &Particle, now: u32, gain: f32) -> f32 {
        if now <= p.start_tick {
            return gain;
        }
        let fraction = (now - p.start_tick) as f32 / p.duration_ticks as f32;
        let remaining = 1.0 - fraction;
        maxss_zero(remaining * gain)
    }

    /// Normalizes `v` in `f64`, preserving zero/subnormal input bits when squared length underflows to `0.0`.
    fn normalise(v: Vec2D) -> Vec2D {
        let xx = v.x * v.x;
        let yy = v.y * v.y;
        let q = yy + xx;
        let magnitude = q.sqrt();
        let divided = Vec2D::new(v.x / magnitude, v.y / magnitude);
        if q == 0.0 {
            v
        } else {
            divided
        }
    }
}

pub mod runtime {
    //! Active particle-group map and cached module handles for `EffectDrawer`.

    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::rc::Rc;

    use super::{
        EffectData, EffectDrawer, Vec2D, SUBSCRIBED_EVENTS, TICKS_PER_SECOND, TICK_DELTA_SECONDS,
    };
    use crate::graphwar_backend::GraphwarBackend;
    use crate::graphwar_effect_manager::GraphwarEffectManager;
    use crate::graphwar_event::{self as ge, GraphwarEvent};
    use crate::graphwar_game_client::GraphwarGameClient;
    use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
    use crate::graphwar_tick_handler::GraphwarTickHandler;

    pub(super) type Groups = HashMap<u32, EffectData>;
    pub(super) type Obstacles = Option<Rc<RefCell<GraphwarObstacleManager>>>;
    pub(super) type Clock = Option<Rc<RefCell<GraphwarTickHandler>>>;

    #[cfg(not(feature = "player-build"))]
    include!("../re/scaffold/effect_runtime.rs");

    impl EffectDrawer {
        fn refresh(obstacles: &mut Obstacles, clock: &mut Clock, client: &GraphwarGameClient) {
            *obstacles = Some(client.get_module());
            *clock = Some(client.get_module());
        }

        /// Caches client modules if connected and registers `effect_info_event` and `tick_event` callbacks.
        pub(super) fn subscribe(
            obstacles: &mut Obstacles,
            clock: &mut Clock,
            backend: &mut GraphwarBackend,
            info: impl FnMut(&GraphwarEvent) + 'static,
            tick: impl FnMut(&GraphwarEvent) + 'static,
        ) {
            if let Some(client) = &backend.client {
                Self::refresh(obstacles, clock, client);
            }
            backend.subscribe_to_event(SUBSCRIBED_EVENTS[0], info);
            backend.subscribe_to_event(SUBSCRIBED_EVENTS[1], tick);
        }

        pub(super) fn effect_id(event: &GraphwarEvent) -> u32 {
            let GraphwarEvent::EffectInfo(ge::EffectInfoEvent { effect_id, .. }) = event else {
                panic!()
            };
            *effect_id
        }

        /// Steps active groups using the cached modules.
        pub(super) fn step_cached_groups(
            groups: &mut Groups,
            obstacles: &Obstacles,
            clock: &Clock,
        ) -> Option<usize> {
            let obstacles = obstacles.as_ref()?;
            let clock = clock.as_ref()?;
            let obstacles = obstacles.borrow();
            let clock = clock.borrow();
            let now = clock.current_tick();
            for group in groups.values_mut() {
                Self::step_effect(group, &obstacles, now, TICK_DELTA_SECONDS);
            }
            Some(groups.len())
        }

        /// Set the canvas transform before reading the clock, even with no particles.
        pub(super) fn draw_frame(
            groups: &Groups,
            client: Option<&GraphwarGameClient>,
            size: impl FnOnce() -> (f32, f32),
            mut emit: impl FnMut(super::Primitive),
        ) -> Option<u32> {
            let client = client?;
            let (width, height) = size();
            let team = crate::graphwar_draw_util::GraphwarDrawUtil::get_team_overview(Some(client));
            let transform = super::board_draw_transform(width, height, team.packed());
            emit(super::Primitive::SetTransform(transform));

            let clock = client.get_module::<GraphwarTickHandler>();
            let time = clock.borrow();
            let now = time.current_tick();
            Self::draw_groups(groups, now, &mut emit);
            Some(now)
        }

        pub(super) fn draw_groups(
            groups: &Groups,
            now: u32,
            mut emit: impl FnMut(super::Primitive),
        ) {
            for group in groups.values() {
                for particle in &group.particles {
                    if let Some(primitive) = group.particle_primitive(particle, now) {
                        emit(primitive);
                    }
                }
            }
        }

        /// Spawns due pending effects (fast-forwarding elapsed ticks) and prunes expired groups while unpaused.
        pub(super) fn process_groups(
            groups: &mut Groups,
            obstacles: &mut Obstacles,
            clock: &mut Clock,
            pending: &mut Vec<u32>,
            client: Option<&GraphwarGameClient>,
            uniform: impl FnMut() -> f64,
        ) -> usize {
            let Some(client) = client else {
                groups.clear();
                return 0;
            };
            Self::refresh(obstacles, clock, client);
            let built = {
                let manager = client.get_module::<GraphwarEffectManager>();
                let effects = manager.borrow();
                let obstacles = client.get_module::<GraphwarObstacleManager>();
                let table = obstacles.borrow();
                let clock = client.get_module::<GraphwarTickHandler>();
                let time = clock.borrow();
                EffectDrawer::add_new_effects(
                    pending,
                    groups,
                    &effects,
                    &table,
                    time.current_tick(),
                    uniform,
                )
            };
            let clock = client.get_module::<GraphwarTickHandler>();
            Self::remove_expired_effects(groups, &clock.borrow());
            built
        }

        /// Instantiates and fast-forwards pending effect IDs whose `start_tick <= now`.
        pub(super) fn add_new_effects(
            pending: &mut Vec<u32>,
            groups: &mut HashMap<u32, EffectData>,
            manager: &GraphwarEffectManager,
            obstacles: &GraphwarObstacleManager,
            now: u32,
            mut uniform: impl FnMut() -> f64,
        ) -> usize {
            let queued = pending.len();
            pending.retain(|&id| {
                let Some(info) = manager.get_effect(id) else {
                    return true;
                };
                if now < info.start_tick {
                    return true;
                }
                let mut group = EffectData::new(
                    Vec2D::new(info.pos_x, info.pos_y),
                    info.effect_type,
                    info.start_tick,
                    &mut uniform,
                );
                let elapsed = f64::from(now - info.start_tick) / TICKS_PER_SECOND;
                Self::step_effect(&mut group, obstacles, now, elapsed);
                groups.insert(id, group);
                false
            });
            queued - pending.len()
        }

        /// Removes expired particle groups whenever the match clock is not paused.
        pub(super) fn remove_expired_effects(
            groups: &mut HashMap<u32, EffectData>,
            clock: &GraphwarTickHandler,
        ) {
            if !clock.is_paused() {
                let now = clock.current_tick();
                groups.retain(|_, group| group.is_retained_at(now));
            }
        }
    }
}

#[cfg(all(test, not(feature = "player-build"), target_pointer_width = "64"))]
#[path = "../re/scaffold/unit_tests/effect_drawer__layout_tests.rs"]
mod layout_tests;

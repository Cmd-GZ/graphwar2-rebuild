//! Windows `effect_drawer` semantics, from `windows_effect_construction.json`.
//! Original `EffectData::new` (RVA 0xc7400) constructs the 56-byte GROUP;
//! the previous parent's 48-byte `EffectData` helper was misnamed. Here the group
//! is `EffectGroup` and its elements are `Particle` (original element name unknown).
//! These are semantic Rust types, with no ABI/layout claim. Constructor goldens
//! use controlled original native inputs; draw is static instruction recovery.
//! Original RNG seed, HashMap storage order and renderer pixels remain unknown.

use super::{Color, Phase, Primitive, Vec2D};
use crate::{_scaffold::windows_math, graphwar_effect_manager::EffectType};

/// Windows tick caller RVA 0xbfe0b; substep constant RVA 0x14d4620.
pub const TICK_DELTA_SECONDS: f64 = 0.016_666_666_666_666_666;
pub const FIXED_STEP_SECONDS: f64 = 0.001_666_666_666_666_666_8;

/// Defined fields of a stride-48 particle; trailing bytes have no established name.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Particle {
    pub pos: Vec2D,
    pub vel: Vec2D,
    /// T: motion cutoff/transition tick and draw reference, not a birth gate.
    pub start_tick: u32,
    /// D: draw duration only; step never reads this field.
    pub duration_ticks: u32,
    pub phase: Phase,
}

impl Particle {
    /// All seven draw branches use an unsigned, wrapped absolute deadline.
    pub fn is_alive_at(&self, now_tick: u32) -> bool {
        self.start_tick.wrapping_add(self.duration_ticks) >= now_tick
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
        matches!(self.phase, Phase::Polygon | Phase::CircleLargeA | Phase::LineB)
    }
}

/// Original group fields, retaining raw names where independent meanings are unknown.
#[derive(Clone, Debug, PartialEq)]
pub struct EffectGroup {
    pub particles: Vec<Particle>,
    pub center: Vec2D,
    pub source_start_tick: u32,
    pub raw_group_2c: u32,
    pub raw_group_30: u32,
}

impl EffectGroup {
    /// Original four construction branches. `uniform` draws from the caller's
    /// shared RNG, in original per-particle order; it supplies Standard<f64> [0,1).
    pub fn new(center: Vec2D, kind: EffectType, source_start_tick: u32, mut uniform: impl FnMut() -> f64) -> Self {
        let (count, delay, duration, raw_group_2c, raw_group_30) = match kind {
            EffectType::Explosion => (80, 10, 15, 10, 15),
            EffectType::Death | EffectType::Ash => (64, 8, 60, 610, 60),
            EffectType::Spark => (96, 20, 30, 15, 30),
        };
        let mut particles = Vec::with_capacity(count);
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
                    (scaled + 1.0, if kind == EffectType::Death { Phase::CircleLargeA } else { Phase::LineB })
                }
                EffectType::Spark => {
                    let doubled = speed_draw + speed_draw;
                    (doubled + 2.0, Phase::LineA)
                }
            };
            let vel = Vec2D::new(windows_math::sin(theta) * speed, windows_math::cos(theta) * speed);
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
        Self { particles, center, source_start_tick, raw_group_2c, raw_group_30 }
    }

    /// Retain predicate RVA 0xf81ac. Equality removes even a nonempty group.
    /// The caller applies the original provider+0x40 process gate separately.
    pub fn is_retained_at(&self, now_tick: u32) -> bool {
        self.raw_group_2c.wrapping_add(self.source_start_tick).wrapping_add(self.raw_group_30) > now_tick
    }

    /// Original step RVA 0xc7f80. Obstacle queries occur AFTER each full h move
    /// only when source S<now; a hit clears V to +0 and keeps the advanced P.
    pub fn step_effect(&mut self, now_tick: u32, delta_seconds: f64, mut is_obstacle: impl FnMut(Vec2D) -> bool) {
        if self.particles.is_empty() {
            return;
        }
        // Rust's saturating float cast matches the recorded clamp/truncate values,
        // including NaN -> 0 (the x86 invalid sentinel's low 32 bits).
        let before = now_tick.saturating_sub((60.0 * delta_seconds) as u32);
        let collision_path = self.source_start_tick < now_tick;
        for p in &mut self.particles {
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

    /// Particle append order only; the caller supplies the HashMap group order
    /// and the single draw transform. No separate center-flash exists in this draw.
    pub fn primitives(&self, now_tick: u32) -> Vec<Primitive> {
        self.particles.iter().filter_map(|p| self.particle_primitive(p, now_tick)).collect()
    }

    pub fn particle_primitive(&self, p: &Particle, now_tick: u32) -> Option<Primitive> {
        if !p.is_alive_at(now_tick) {
            return None;
        }
        let position = narrow(p.pos);
        let primitive = match p.phase {
            Phase::Polygon => {
                // RVAs 0xbe9e9..0xbeacc: the base is at GROUP center C.
                let dx = p.pos.x - self.center.x;
                let dy = p.pos.y - self.center.y;
                let left = normalise(Vec2D::new(sign_flip(dy), dx)).scale(0.2);
                let right = normalise(Vec2D::new(dy, sign_flip(dx))).scale(0.2);
                let a = fade(p, now_tick, 0.9);
                Primitive::Polygon {
                    points: vec![position, narrow(left.add(self.center)), narrow(self.center.add(right))],
                    colors: vec![
                        Color::new(1.0, 0.8, 0.0, a),
                        Color::new(1.0, 0.3, 0.0, a),
                        Color::new(1.0, 0.3, 0.0, a),
                    ],
                }
            }
            Phase::LineA | Phase::LineB => {
                let dx = p.pos.x - self.center.x;
                let dy = p.pos.y - self.center.y;
                let xx = dx * dx;
                let yy = dy * dy;
                let distance2 = yy + xx;
                let a = if distance2 > f64::from_bits(0x3ff0_0000_1000_0000) {
                    maxss_zero(2.0 - distance2 as f32)
                } else {
                    1.0
                };
                let offset = normalise(p.vel).scale(0.2);
                Primitive::Line {
                    from: position,
                    to: narrow(offset.add(p.pos)),
                    color: Color::new(0.9, 0.6, 0.1, a),
                    width: -1.0,
                    antialiased: false,
                }
            }
            phase => {
                // Windows RVAs 0xbe8c0/0xbed80/0xbee50/0xbf180; constants
                // 0x14d4400=(.6,.2), 0x14d4360=.7, 0x14d4370=(.1,.1).
                // MOVSS XMM10,[.7] at 0xbe7fa clears its green lane to zero.
                // Phase6 also fades with gain .7, rather than constant alpha.
                let (radius, rgb, gain) = match phase {
                    Phase::CircleSmall => (0.05, (0.6, 0.2, 0.1), 0.9),
                    Phase::CircleLargeA | Phase::CircleLargeB => (0.06, (0.7, 0.0, 0.0), 0.7),
                    Phase::CircleDark => (0.06, (0.1, 0.1, 0.1), 0.7),
                    _ => unreachable!(),
                };
                Primitive::Circle {
                    center: position,
                    radius,
                    color: Color::new(rgb.0, rgb.1, rgb.2, fade(p, now_tick, gain)),
                    filled: true,
                    width: -1.0,
                    antialiased: false,
                }
            }
        };
        Some(primitive)
    }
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

/// Original Vector2D<f64>::normalise RVA 0x624d00. Keep zero/subnormal
/// input bits when squared length underflows, and narrow only AFTER geometry.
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

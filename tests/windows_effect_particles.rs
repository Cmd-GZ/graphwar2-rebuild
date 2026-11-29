//! Native controlled constructor/step fields are the golden source, not this
//! implementation. Draw assertions below are static Windows instruction checks,
//! not native renderer/pixel measurements. No RNG seed or ABI identity is claimed.
use gw2_rebuild::effect_drawer::{
    particles::{EffectGroup, Particle},
    Color, Phase, Primitive, Vec2D,
};
use gw2_rebuild::graphwar_effect_manager::EffectType;
use serde_json::Value;

fn hex(value: &Value) -> u64 {
    u64::from_str_radix(value.as_str().unwrap(), 16).unwrap()
}
fn number(value: &Value) -> u32 {
    value.as_u64().unwrap() as u32
}
fn particle(row: &Value) -> Particle {
    Particle {
        pos: Vec2D::new(f64::from_bits(hex(&row["x_bits"])), f64::from_bits(hex(&row["y_bits"]))),
        vel: Vec2D::new(f64::from_bits(hex(&row["vx_bits"])), f64::from_bits(hex(&row["vy_bits"]))),
        start_tick: number(&row["start_tick"]),
        duration_ticks: number(&row["duration_ticks"]),
        phase: Phase::from_byte(number(&row["phase"]) as u8).unwrap(),
    }
}
fn assert_particle(actual: &Particle, expected: &Value) {
    for (name, value) in
        [("x_bits", actual.pos.x), ("y_bits", actual.pos.y), ("vx_bits", actual.vel.x), ("vy_bits", actual.vel.y)]
    {
        assert_eq!(value.to_bits(), hex(&expected[name]), "{name}");
    }
    assert_eq!(actual.start_tick, number(&expected["start_tick"]));
    assert_eq!(actual.duration_ticks, number(&expected["duration_ticks"]));
    assert_eq!(actual.phase as u32, number(&expected["phase"]));
}
fn group(particles: Vec<Particle>, source_start_tick: u32) -> EffectGroup {
    EffectGroup { particles, center: Vec2D::ZERO, source_start_tick, raw_group_2c: 10, raw_group_30: 15 }
}
fn sample(phase: Phase) -> Particle {
    Particle { pos: Vec2D::new(3.0, 4.0), vel: Vec2D::new(3.0, 4.0), start_tick: 10, duration_ticks: 10, phase }
}
fn assert_metadata(group: &EffectGroup, metadata: &Value) {
    assert_eq!(group.particles.len(), number(&metadata["particle_count"]) as usize);
    assert_eq!(group.center.x.to_bits(), hex(&metadata["center_x_bits"]));
    assert_eq!(group.center.y.to_bits(), hex(&metadata["center_y_bits"]));
    assert_eq!(group.source_start_tick, number(&metadata["source_tick"]));
    assert_eq!(group.raw_group_2c, number(&metadata["raw_group_2c"]));
    assert_eq!(group.raw_group_30, number(&metadata["raw_group_30"]));
}

#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
#[test]
fn fixed_uniform_construction_matches_every_original_particle_field() {
    let fixture: Value = serde_json::from_str(include_str!("../fixtures/windows_effect_construction.json")).unwrap();
    for row in fixture["native_constructor_probe"]["controlled_uniform_cases"].as_array().unwrap() {
        let kind = EffectType::from_code(number(&row["kind"]) as u8).unwrap();
        let mut draws = 0;
        let actual = EffectGroup::new(Vec2D::new(1.25, -2.5), kind, 1000, || {
            draws += 1;
            row["uniform"].as_f64().unwrap()
        });
        assert_metadata(&actual, &row["metadata"]);
        assert_eq!(draws, [160, 192, 384, 192][kind as usize]);
        let segments = row["first_particle_per_group"].as_array().unwrap();
        for (index, segment) in segments.iter().enumerate() {
            let start = number(&segment["index"]) as usize;
            let end =
                segments.get(index + 1).map(|next| number(&next["index"]) as usize).unwrap_or(actual.particles.len());
            for p in &actual.particles[start..end] {
                assert_particle(p, &segment["particle"]);
            }
        }
    }
}

#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
#[test]
fn mixed_uniform_draw_order_matches_original_cycle_fields() {
    let fixture: Value =
        serde_json::from_str(include_str!("../fixtures/windows_effect_mixed_uniform_truth.json")).unwrap();
    for worker in fixture["workers"].as_array().unwrap() {
        for row in worker["cases"].as_array().unwrap() {
            let sequence = row["uniform_sequence"].as_array().unwrap();
            let mut draws = 0;
            let actual = EffectGroup::new(
                Vec2D::new(1.25, -2.5),
                EffectType::from_code(number(&row["kind"]) as u8).unwrap(),
                1000,
                || {
                    let value = sequence[draws % sequence.len()].as_f64().unwrap();
                    draws += 1;
                    value
                },
            );
            assert_metadata(&actual, &row["metadata"]);
            assert_eq!(draws, number(&row["draw_calls"]) as usize);
            // The controlled cycle repeats within each four recorded particles.
            for segment in row["first_particles_per_group"].as_array().unwrap() {
                let start = number(&segment["first_particle_index"]) as usize;
                let count = number(&segment["count"]) as usize;
                let first = segment["first_four_particles"].as_array().unwrap();
                for offset in 0..count {
                    assert_particle(&actual.particles[start + offset], &first[offset % first.len()]["particle"]);
                }
            }
        }
    }
}

#[test]
fn step_matches_native_unit_records_and_obstacle_query_boundaries() {
    let fixture: Value = serde_json::from_str(include_str!("../fixtures/windows_effect_step_truth.json")).unwrap();
    for row in fixture["cases"].as_array().unwrap() {
        let mut actual = group(
            row["input_particles"].as_array().unwrap().iter().map(particle).collect(),
            number(&row["source_tick"]),
        );
        let mut queried = Vec::new();
        let hit = row["case"].as_str().unwrap().starts_with("normal_fixed_true/");
        actual.step_effect(number(&row["now"]), f64::from_bits(hex(&row["delta_f64_bits"])), |pos| {
            queried.push([pos.x.to_bits(), pos.y.to_bits()]);
            hit
        });
        for (p, expected) in actual.particles.iter().zip(row["native_output_particles"].as_array().unwrap()) {
            assert_particle(p, expected);
        }
        let trace = &row["native_obstacle_trace"];
        if trace.is_null() {
            assert!(queried.is_empty(), "{}", row["case"]);
        } else {
            assert_eq!(queried.len(), number(&trace["count"]) as usize, "{}", row["case"]);
            if !queried.is_empty() {
                for (actual, key) in
                    [(queried.first().unwrap(), "first_position_bits"), (queried.last().unwrap(), "last_position_bits")]
                {
                    assert_eq!(*actual, [hex(&trace[key][0]), hex(&trace[key][1])], "{}", row["case"]);
                }
            }
        }
    }
}

#[test]
fn triangle_is_center_based_with_three_vertex_colors_and_single_fade_division() {
    // drawing_appendix phase1: N(-dy,dx), N(dy,-dx), .2f64, then f32.
    let p = sample(Phase::Polygon);
    let g = group(vec![p], 0);
    let Primitive::Polygon { points, colors } = g.particle_primitive(&p, 15).unwrap() else { panic!() };
    assert_eq!(points, vec![(3.0, 4.0), (-0.16, 0.12), (0.16, -0.12)]);
    assert_eq!(
        colors,
        vec![Color::new(1.0, 0.8, 0.0, 0.45), Color::new(1.0, 0.3, 0.0, 0.45), Color::new(1.0, 0.3, 0.0, 0.45)]
    );
    assert!(g.particle_primitive(&p, 20).is_some());
    assert!(g.particle_primitive(&p, 21).is_none());
    let at_center = Particle { pos: Vec2D::ZERO, ..p };
    let Primitive::Polygon { points, colors } = g.particle_primitive(&at_center, 0).unwrap() else { panic!() };
    assert_eq!(points, vec![(0.0, 0.0); 3]);
    assert!(colors.iter().all(|c| c.a.to_bits() == 0x3f66_6666));
}

#[test]
fn lines_use_f64_normalised_velocity_and_squared_distance_alpha() {
    // drawing_appendix phase4/5, including future T, NaN ordered comparison,
    // signed zeros and endpoint narrowing after f64 offset/add.
    let g = group(vec![], 0);
    for phase in [Phase::LineA, Phase::LineB] {
        let p = Particle { pos: Vec2D::new(1.25, 0.0), ..sample(phase) };
        let Primitive::Line { from, to, color, width, antialiased } = g.particle_primitive(&p, 0).unwrap() else {
            panic!()
        };
        assert_eq!(from, (1.25, 0.0));
        assert_eq!(to, (1.37, 0.16));
        assert_eq!(color, Color::new(0.9, 0.6, 0.1, 0.4375));
        assert_eq!(width.to_bits(), 0xbf80_0000);
        assert!(!antialiased);
        let unordered = Particle { pos: Vec2D::new(f64::NAN, 0.0), ..p };
        let Primitive::Line { color, .. } = g.particle_primitive(&unordered, 0).unwrap() else { panic!() };
        assert_eq!(color.a, 1.0);
        let zero = Particle { pos: Vec2D::new(-0.0, -0.0), vel: Vec2D::new(-0.0, 0.0), ..p };
        let Primitive::Line { from, to, .. } = g.particle_primitive(&zero, 0).unwrap() else { panic!() };
        assert_eq!([from.0.to_bits(), from.1.to_bits()], [0x8000_0000; 2]);
        assert_eq!([to.0.to_bits(), to.1.to_bits()], [0x8000_0000, 0]);
    }
}

#[test]
fn windows_circle_colors_and_time_gains_follow_original_instructions() {
    // Direct original Windows bytes: phase0 at0xbe950, phase2/3 at0xbee07/
    // 0xbeed7, phase6 at0xbf207. Gain .7 loads at0xbe7f1; phase6 fades too.
    let g = group(vec![], 0);
    for (phase, radius, rgb, alpha) in [
        (Phase::CircleSmall, 0.05, (0.6, 0.2, 0.1), 0.45),
        (Phase::CircleLargeA, 0.06, (0.7, 0.0, 0.0), 0.35),
        (Phase::CircleLargeB, 0.06, (0.7, 0.0, 0.0), 0.35),
        (Phase::CircleDark, 0.06, (0.1, 0.1, 0.1), 0.35),
    ] {
        let p = sample(phase);
        let Primitive::Circle { radius: actual_radius, color, filled, width, antialiased, .. } =
            g.particle_primitive(&p, 15).unwrap()
        else {
            panic!()
        };
        assert_eq!(actual_radius, radius);
        assert_eq!(color, Color::new(rgb.0, rgb.1, rgb.2, alpha));
        assert!(filled);
        assert_eq!(width, -1.0);
        assert!(!antialiased);
    }
}

#[test]
fn retention_and_nonpositive_step_preserve_wrapping_unsigned_contracts() {
    // RVA0xf81ac group deadline excludes equality and never reads Vec length.
    let mut g = group(vec![], 1000);
    assert!(g.is_retained_at(1024));
    assert!(!g.is_retained_at(1025));
    g.source_start_tick = u32::MAX - 10;
    assert!(g.is_retained_at(13));
    assert!(!g.is_retained_at(14));
    let p = Particle { start_tick: u32::MAX - 1, duration_ticks: 3, ..sample(Phase::Polygon) };
    assert!(p.is_alive_at(1));
    assert!(!p.is_alive_at(2));
    // step_appendix nonpositive/NaN: only2->3 and5->6; T+=600 wraps.
    for delta in [-1.0, f64::NAN] {
        let mut g = group(
            (0..7).map(|phase| Particle { start_tick: u32::MAX, ..sample(Phase::from_byte(phase).unwrap()) }).collect(),
            0,
        );
        g.step_effect(u32::MAX, delta, |_| panic!("nonpositive delta queried obstacles"));
        for (index, p) in g.particles.iter().enumerate() {
            assert_eq!(p.pos, Vec2D::new(3.0, 4.0));
            assert_eq!(p.phase as usize, [0, 1, 3, 3, 4, 6, 6][index]);
            assert_eq!(p.start_tick, if index == 2 || index == 5 { 599 } else { u32::MAX });
        }
    }
}

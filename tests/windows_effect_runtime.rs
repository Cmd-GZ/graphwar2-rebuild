//! Runtime lifecycle checks against the original Windows pending/retain/tick
//! contracts. Native particle bits come only from frozen constructor/step truth;
//! the explicitly labeled catchup arithmetic assertion is a static derivation.
use gw2_rebuild::effect_drawer::{
    particles::{EffectGroup, Particle},
    runtime::{EffectRuntime, GroupEntry},
    Phase, Vec2D,
};
use gw2_rebuild::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
use serde_json::Value;

fn bits(value: &Value) -> u64 {
    u64::from_str_radix(value.as_str().unwrap(), 16).unwrap()
}
fn integer(value: &Value) -> u32 {
    value.as_u64().unwrap() as u32
}
fn native_particle(row: &Value) -> Particle {
    Particle {
        pos: Vec2D::new(f64::from_bits(bits(&row["x_bits"])), f64::from_bits(bits(&row["y_bits"]))),
        vel: Vec2D::new(f64::from_bits(bits(&row["vx_bits"])), f64::from_bits(bits(&row["vy_bits"]))),
        start_tick: integer(&row["start_tick"]),
        duration_ticks: integer(&row["duration_ticks"]),
        phase: Phase::from_byte(integer(&row["phase"]) as u8).unwrap(),
    }
}
fn assert_native(actual: &Particle, expected: &Value) {
    let expected = native_particle(expected);
    assert_eq!(
        [actual.pos.x.to_bits(), actual.pos.y.to_bits(), actual.vel.x.to_bits(), actual.vel.y.to_bits()],
        [expected.pos.x.to_bits(), expected.pos.y.to_bits(), expected.vel.x.to_bits(), expected.vel.y.to_bits()]
    );
    assert_eq!(
        (actual.start_tick, actual.duration_ticks, actual.phase),
        (expected.start_tick, expected.duration_ticks, expected.phase)
    );
}

#[test]
fn absent_manager_records_remain_pending_and_future_records_do_not_draw_randomness() {
    // Original predicate0x1266db retains missing IDs;0x1266ef retains now<S.
    let mut manager = GraphwarEffectManager::new();
    manager.add_effect(9, (1.25, -2.5), EffectType::Spark, 1000);
    let mut runtime = EffectRuntime::default();
    for id in [77, 9, 88] {
        runtime.enqueue(id, 1000);
    }
    runtime.process(
        999,
        false,
        &manager,
        |_| panic!("future event queried obstacle"),
        || panic!("missing/future event sampled randomness"),
    );
    assert_eq!(runtime.pending, [77, 9, 88]);
    assert!(runtime.groups.is_empty());
    let mut draws = 0;
    runtime.process(
        1000,
        false,
        &manager,
        |_| panic!("delta0 queried obstacle"),
        || {
            draws += 1;
            0.25
        },
    );
    assert_eq!(runtime.pending, [77, 88]);
    assert_eq!(runtime.groups[&9].data.particles.len(), 96);
    assert_eq!(draws, 384);
}

#[test]
fn duplicate_pending_ids_consume_in_vec_order_with_last_group_replacing_the_first() {
    // Original consumer appends to Vec, constructs for each retained ID, then
    // HashMap::insert replaces the same key. Do not dedup/sort before RNG draws.
    let mut manager = GraphwarEffectManager::new();
    for id in [90, 2] {
        manager.add_effect(id, (1.25, -2.5), EffectType::Explosion, 1000);
    }
    let mut runtime = EffectRuntime::default();
    for id in [90, 2, 90] {
        runtime.enqueue(id, 1000);
    }
    let mut draws = 0;
    runtime.process(
        1000,
        false,
        &manager,
        |_| panic!("source equality integrated"),
        || {
            let value = [0.125, 0.375, 0.875][draws / 160];
            draws += 1;
            value
        },
    );
    assert_eq!(draws, 480);
    assert!(runtime.pending.is_empty());
    assert_eq!(runtime.groups.len(), 2);
    // Last theta=.875*2PI moves left; ID2 gets draw block .375, not .125
    // (which sorting first would give it, reducing vx from about1.99 to .66).
    assert!(runtime.groups[&90].data.particles[0].vel.x < 0.0);
    assert!(runtime.groups[&2].data.particles[0].vel.x > 1.5);
    assert_eq!(runtime.take_started(999), Vec::<u32>::new());
    assert_eq!(runtime.take_started(1000), [90, 2, 90]);
    assert!(runtime.take_started(1000).is_empty());
}

#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
#[test]
fn source_equality_constructs_exact_native_fields_and_late_receipt_catches_up_once() {
    let fixture: Value = serde_json::from_str(include_str!("../fixtures/windows_effect_construction.json")).unwrap();
    for row in fixture["native_constructor_probe"]["controlled_uniform_cases"].as_array().unwrap() {
        let mut manager = GraphwarEffectManager::new();
        manager.add_effect(7, (1.25, -2.5), EffectType::from_code(integer(&row["kind"]) as u8).unwrap(), 1000);
        let mut runtime = EffectRuntime::default();
        runtime.enqueue(7, 1000);
        runtime.process(
            1000,
            false,
            &manager,
            |_| panic!("source equality queried obstacle"),
            || row["uniform"].as_f64().unwrap(),
        );
        for segment in row["first_particle_per_group"].as_array().unwrap() {
            assert_native(
                &runtime.groups[&7].data.particles[integer(&segment["index"]) as usize],
                &segment["particle"],
            );
        }
    }
    let mut manager = GraphwarEffectManager::new();
    manager.add_effect(7, (1.25, -2.5), EffectType::Explosion, 1000);
    let mut runtime = EffectRuntime::default();
    runtime.enqueue(7, 1000);
    let mut queries = 0;
    runtime.process(
        1001,
        false,
        &manager,
        |_| {
            queries += 1;
            false
        },
        || 0.25,
    );
    assert_eq!(queries, 800); // All80 particles have T1010>now;10 full microsteps.
    let data = &runtime.groups[&7].data;
    // Static arithmetic from native fixed-U constructor velocities1.875/.75:
    // ten separate V*h+P additions, h bits3f5b4e81b4e81b4f. NOT native catchup output.
    assert_eq!(data.particles[0].pos.x.to_bits(), 0x3ff4_8000_0000_0002);
    assert_eq!(data.particles[64].pos.x.to_bits(), 0x3ff4_3333_3333_3332);
    let before = data.clone();
    runtime.process(
        1001,
        false,
        &manager,
        |_| panic!("process stepped existing group"),
        || panic!("consumed ID constructed twice"),
    );
    assert_eq!(runtime.groups[&7].data, before);
    assert_eq!(runtime.actual_tick_steps, 0);
}

#[test]
fn group_retention_is_strict_paused_hold_and_audio_deadline_survives_visual_cull() {
    let mut manager = GraphwarEffectManager::new();
    manager.add_effect(3, (0.0, 0.0), EffectType::Explosion, 1000);
    let mut runtime = EffectRuntime::default();
    runtime.enqueue(3, 1000);
    runtime.process(1000, false, &manager, |_| false, || 0.25);
    runtime.process(1024, false, &manager, |_| panic!(), || panic!());
    assert!(runtime.groups.contains_key(&3));
    runtime.process(1025, true, &manager, |_| panic!(), || panic!());
    assert!(runtime.groups.contains_key(&3));
    runtime.process(1025, false, &manager, |_| panic!(), || panic!());
    assert!(runtime.groups.is_empty());
    assert_eq!(runtime.take_started(1025), [3]);
    assert!(runtime.take_started(1026).is_empty());
    runtime.enqueue(99, 2000);
    runtime.clear();
    assert!(runtime.pending.is_empty());
    assert!(runtime.take_started(u32::MAX).is_empty());
}

#[test]
fn each_actual_tick_call_matches_native_tick_delta_even_when_counter_moves_back() {
    let fixture: Value = serde_json::from_str(include_str!("../fixtures/windows_effect_step_truth.json")).unwrap();
    for row in fixture["cases"].as_array().unwrap().iter().filter(|row| row["delta_name"] == "tick") {
        let mut runtime = EffectRuntime::default();
        runtime.shared_clock = true;
        runtime.groups.insert(
            1,
            GroupEntry {
                kind: EffectType::Explosion,
                data: EffectGroup {
                    particles: row["input_particles"].as_array().unwrap().iter().map(native_particle).collect(),
                    center: Vec2D::ZERO,
                    source_start_tick: integer(&row["source_tick"]),
                    raw_group_2c: 10,
                    raw_group_30: 15,
                },
            },
        );
        let mut queries = 0;
        let hit = row["case"].as_str().unwrap().starts_with("normal_fixed_true/");
        runtime.on_tick(integer(&row["now"]), |_| {
            queries += 1;
            hit
        });
        assert_eq!(runtime.actual_tick_steps, 1);
        for (actual, expected) in
            runtime.groups[&1].data.particles.iter().zip(row["native_output_particles"].as_array().unwrap())
        {
            assert_native(actual, expected);
        }
        assert_eq!(queries, row["native_obstacle_trace"]["count"].as_u64().unwrap_or(0));
    }
    let mut runtime = EffectRuntime::default();
    runtime.on_tick(100, |_| panic!());
    assert_eq!(runtime.actual_tick_steps, 0); // Explicit standalone mode ignores shared events.
    runtime.shared_clock = true;
    for now in [100, 100, 7, u32::MAX, 0] {
        runtime.on_tick(now, |_| panic!());
    }
    assert_eq!(runtime.actual_tick_steps, 5); // Count actual calls, not differences/ranges.
}

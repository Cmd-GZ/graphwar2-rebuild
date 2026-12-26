use super::{runtime::EffectRuntime, EffectData, EffectParticle, Vec2D};
use std::mem::{offset_of, size_of};

#[test]
fn linux_particle_group_and_module_cache_layout() {
    assert_eq!(size_of::<Vec2D>(), 16);
    assert_eq!([offset_of!(Vec2D, x), offset_of!(Vec2D, y)], [0, 8]);
    assert_eq!(size_of::<EffectParticle>(), 48);
    assert_eq!(
        [
            offset_of!(EffectParticle, pos),
            offset_of!(EffectParticle, vel),
            offset_of!(EffectParticle, start_tick),
            offset_of!(EffectParticle, duration_ticks),
            offset_of!(EffectParticle, phase)
        ],
        [0, 16, 32, 36, 40]
    );
    assert_eq!(size_of::<EffectData>(), 56);
    assert_eq!(
        [
            offset_of!(EffectData, particles),
            offset_of!(EffectData, center),
            offset_of!(EffectData, source_start_tick),
            offset_of!(EffectData, raw_group_2c),
            offset_of!(EffectData, raw_group_30)
        ],
        [0, 24, 40, 44, 48]
    );
    assert_eq!(size_of::<EffectRuntime>(), 64);
    assert_eq!(
        [
            offset_of!(EffectRuntime, groups),
            offset_of!(EffectRuntime, obstacles),
            offset_of!(EffectRuntime, clock)
        ],
        [0, 48, 56]
    );
}

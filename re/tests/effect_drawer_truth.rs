//! Linux 0x4e25b0 → 0x4e2d50 / 0x4e2a30 → 0x4e2f80.
//! The Linux process imports glibc sincos. Windows has separate constructor cases.
#![cfg(all(target_os = "linux", target_env = "gnu", target_arch = "x86_64"))]

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use gw2_rebuild::_scaffold::replaydiff::gz::crc32;
use gw2_rebuild::effect_drawer::runtime::EffectRuntime;
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
use gw2_rebuild::graphwar_event::{EffectInfoEvent, GraphwarEvent};
use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;
use gw2_rebuild::graphwar_remote_event_handler::ModuleContainerRemoteHost;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use serde::Deserialize;

#[test]
fn disconnected_process_clears_in_place_without_resetting_the_drawer() {
    use gw2_rebuild::effect_drawer::{EffectData, Vec2D};
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;

    // The disconnect branch in v3_gap_b2_effect_drawer.tsv keeps the table allocation.
    let mut drawer = EffectRuntime::default();
    let mut pending = Vec::new();
    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    drawer.process(&mut pending, Some(&client), || unreachable!());
    let clock = drawer.clock.clone().unwrap();
    let obstacles = drawer.obstacles.clone().unwrap();
    drawer.groups.insert(
        441,
        EffectData::new(Vec2D::new(2.0, -1.0), EffectType::Explosion, 16, || 0.5),
    );
    let capacity = drawer.groups.capacity();
    assert!(capacity > 0);
    pending.extend([442, 443]);
    drop(client);
    assert_eq!(drawer.process(&mut pending, None, || unreachable!()), 0);
    assert!(drawer.groups.is_empty());
    assert_eq!(drawer.groups.capacity(), capacity);
    assert_eq!(pending, [442, 443]);
    assert!(Rc::ptr_eq(&clock, drawer.clock.as_ref().unwrap()));
    assert!(Rc::ptr_eq(&obstacles, drawer.obstacles.as_ref().unwrap()));
}

#[test]
fn missing_cached_clock_skips_the_obstacle_borrow() {
    let client = gw2_rebuild::graphwar_game_client::GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let obstacles = client.get_module::<GraphwarObstacleManager>();
    let mut drawer = EffectRuntime {
        obstacles: Some(obstacles.clone()),
        ..Default::default()
    };
    let _exclusive = obstacles.borrow_mut();
    assert_eq!(drawer.on_tick(), None);
}

#[derive(Deserialize)]
struct Step {
    session: u32,
    op: String,
    arg: u32,
    start: u32,
    kind: u8,
    pending: Vec<u32>,
    cached: usize,
    now: Option<u32>,
    paused: Option<bool>,
    groups: Vec<(u32, usize, u32, u32, u32)>,
    crc: u32,
    redraw: usize,
    words: usize,
    built: usize,
    stepped: usize,
}

#[derive(Default)]
struct Drawer {
    pending: Vec<u32>,
    runtime: EffectRuntime,
    steps: usize,
}

#[test]
fn linux_backend_callbacks_cache_expiry_and_all_particles() {
    let expected = std::env::var_os("GW2_PARTICLE_BYTES").map(|p| std::fs::read(p).unwrap());
    let mut offset = 0;
    let mut session = None;
    let mut backend = GraphwarBackend::default();
    let mut drawer = Rc::new(RefCell::new(Drawer::default()));
    let mut clocks: Vec<Weak<RefCell<GraphwarTickHandler>>> = vec![];
    let mut obstacles: Vec<Weak<RefCell<GraphwarObstacleManager>>> = vec![];
    let (mut seed, mut words, mut frames) = (0u64, 0, 0);
    for (n, line) in include_str!("../fixtures/effect_drawer_truth.jsonl")
        .lines()
        .enumerate()
    {
        let s: Step = serde_json::from_str(line).unwrap();
        let ctx = format!("row {n} {}", s.op);
        if session != Some(s.session) {
            session = Some(s.session);
            backend = GraphwarBackend::default();
            drawer = Rc::new(RefCell::new(Drawer::default()));
            clocks.clear();
            obstacles.clear();
            (seed, words, frames) = (0x9e3779b97f4a7c15, 0, 0);
        }
        let mut built = 0;
        drawer.borrow_mut().steps = 0;
        match s.op.as_str() {
            "ready" => {
                let info = drawer.clone();
                let tick = drawer.clone();
                drawer.borrow_mut().runtime.subscribe(
                    &mut backend,
                    move |event| info.borrow_mut().pending.push(EffectRuntime::effect_id(event)),
                    move |_| {
                        let mut d = tick.borrow_mut();
                        d.steps += d.runtime.on_tick().unwrap_or_default();
                    },
                );
            }
            "open" => {
                backend.start_client_to_replay(
                    vec![],
                    #[cfg(not(feature = "player-build"))]
                    |_| (),
                );
                let modules = backend.client.as_ref().unwrap().modules.borrow();
                let clock = modules.get_module::<GraphwarTickHandler>().unwrap();
                // Empty replay opens its first checkpoint paused.
                clock.borrow_mut().pause();
                clocks.push(Rc::downgrade(&clock));
                obstacles.push(Rc::downgrade(&modules.get_module().unwrap()));
            }
            "frame" => {
                let mut d = drawer.borrow_mut();
                let Drawer {
                    pending, runtime, ..
                } = &mut *d;
                // Linux 0x3cb080 reads the three manager borrows acquired for
                // add_new_effects. The cached clock and obstacle Rc stay present.
                let manager = backend.client.as_ref().map(|c| {
                    Rc::downgrade(&c.get_module::<GraphwarEffectManager>())
                });
                let mut inspected = false;
                built = runtime.process(pending, backend.client.as_ref(), || {
                    if !inspected {
                        inspected = true;
                        let obstacles = obstacles.last().unwrap();
                        let clock = clocks.last().unwrap();
                        let manager = manager.as_ref().unwrap();
                        assert_eq!(
                            (obstacles.strong_count(), clock.strong_count(), manager.strong_count()),
                            (3, 3, 2),
                            "{ctx} constructor"
                        );
                        assert!(manager.upgrade().unwrap().try_borrow_mut().is_err());
                        assert!(obstacles.upgrade().unwrap().try_borrow_mut().is_err());
                        assert!(clock.upgrade().unwrap().try_borrow_mut().is_err());
                    }
                    words += 1;
                    seed = seed
                        .wrapping_mul(6364136223846793005)
                        .wrapping_add(1442695040888963407);
                    (seed >> 11) as f64 * (1.0 / (1u64 << 53) as f64)
                });
                assert_eq!(inspected, built > 0, "{ctx} inspected");
                if let Some(manager) = manager {
                    assert_eq!(manager.strong_count(), 1, "{ctx} released");
                    assert_eq!(obstacles.last().unwrap().strong_count(), 2, "{ctx} cached");
                    assert_eq!(clocks.last().unwrap().strong_count(), 2, "{ctx} cached");
                }
                frames += 1;
            }
            "stop" => {
                backend.stop_client();
            }
            command => {
                let client = backend.client.as_mut().unwrap();
                let clock = clocks.last().unwrap().upgrade().unwrap();
                match command {
                    "clock" => clock.borrow_mut().set_tick(s.arg),
                    "toggle" => clock.borrow_mut().toggle_pause(),
                    "tick" => {
                        for _ in 0..s.arg {
                            client.tick();
                            client.event_handler.process_events();
                        }
                    }
                    "effect" => {
                        let mut remote = ModuleContainerRemoteHost::new(
                            client.event_queue.clone(),
                            Rc::downgrade(&client.modules),
                        );
                        remote.dispatch_graphwar_event(GraphwarEvent::EffectInfo(
                            EffectInfoEvent {
                                effect_id: s.arg,
                                effect_type: EffectType::from_code(s.kind).unwrap(),
                                start_tick: s.start,
                                pos_x: -2.5,
                                pos_y: 4.0,
                            },
                        ));
                        client.event_handler.process_events();
                    }
                    "missing" => {
                        client
                            .event_queue
                            .borrow_mut()
                            .add_event(GraphwarEvent::EffectInfo(EffectInfoEvent {
                                effect_id: s.arg,
                                effect_type: EffectType::Explosion,
                                start_tick: 9,
                                pos_x: -2.5,
                                pos_y: 4.0,
                            }));
                        client.event_handler.process_events();
                    }
                    "wall" => {
                        obstacles
                            .last()
                            .unwrap()
                            .upgrade()
                            .unwrap()
                            .borrow()
                            .add_obstacle([-2.5, 4.0], 0.5);
                        client.event_handler.process_events();
                    }
                    _ => panic!("{ctx}"),
                }
            }
        }
        let d = drawer.borrow();
        let rt = &d.runtime;
        assert_eq!(d.pending, s.pending, "{ctx}");
        assert_eq!(built, s.built, "{ctx}");
        assert_eq!(d.steps + built, s.stepped, "{ctx}");
        assert_eq!(rt.now(), s.now, "{ctx}");
        assert_eq!(
            rt.clock.as_ref().map(|t| t.borrow().is_paused()),
            s.paused,
            "{ctx}"
        );
        if s.cached == 0 {
            assert!(rt.clock.is_none() && rt.obstacles.is_none(), "{ctx}");
        } else {
            assert!(
                Rc::ptr_eq(
                    rt.clock.as_ref().unwrap(),
                    &clocks[s.cached - 1].upgrade().unwrap()
                ),
                "{ctx}"
            );
            assert!(
                Rc::ptr_eq(
                    rt.obstacles.as_ref().unwrap(),
                    &obstacles[s.cached - 1].upgrade().unwrap()
                ),
                "{ctx}"
            );
        }
        assert_eq!((words, frames), (s.words, s.redraw), "{ctx}");
        assert_eq!(rt.groups.len(), s.groups.len(), "{ctx}");
        let mut bytes = Vec::new();
        for (id, count, source, delay, duration) in s.groups {
            let g = &rt.groups[&id];
            assert_eq!(
                (
                    g.particles.len(),
                    g.source_start_tick,
                    g.fade_start_delay(),
                    g.fade_duration()
                ),
                (count, source, delay, duration),
                "{ctx} group {id}"
            );
            bytes.extend(id.to_le_bytes());
            bytes.extend(g.center.x.to_le_bytes());
            bytes.extend(g.center.y.to_le_bytes());
            bytes.extend(g.source_start_tick.to_le_bytes());
            bytes.extend(g.raw_group_2c.to_le_bytes());
            bytes.extend(g.raw_group_30.to_le_bytes());
            for p in &g.particles {
                for x in [p.pos.x, p.pos.y, p.vel.x, p.vel.y] {
                    bytes.extend(x.to_le_bytes());
                }
                bytes.extend(p.start_tick.to_le_bytes());
                bytes.extend(p.duration_ticks.to_le_bytes());
                bytes.push(p.phase as u8);
            }
        }
        if let Some(data) = &expected {
            for (i, &byte) in bytes.iter().enumerate() {
                assert_eq!(
                    byte,
                    data[offset + i],
                    "{ctx} byte {i} file offset {}",
                    offset + i
                );
            }
        }
        offset += bytes.len();
        assert_eq!(crc32(&bytes), s.crc, "{ctx}");
    }
    if let Some(data) = expected {
        assert_eq!(offset, data.len());
    }
}

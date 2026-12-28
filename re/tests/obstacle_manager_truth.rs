//! Play the same operations as tools/obstacle_manager_oracle.py through a
//! single live manager, including its subscribed weak tick callback.
//! The last two rows use injected RNG words in research builds. Players receive
//! the original terrain broadcasts instead, without changing the game RNG.

use std::cell::RefCell;
use std::process::Command;
use std::rc::{Rc, Weak};

use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_obstacle_manager::{GraphwarObstacleData, GraphwarObstacleManager};
use serde_json::{json, Value};

const ROWS: &str = include_str!("../fixtures/obstacle_manager_truth.jsonl");

fn payload(event: &GraphwarEvent) -> Value {
    let tag = event.event().wire_tag();
    match event {
        GraphwarEvent::Tick(ge::TickEvent { current_tick }) => json!([tag, current_tick]),
        GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}) => json!([tag]),
        GraphwarEvent::AddObstacle(ge::AddObstacleEvent {
            pos_x,
            pos_y,
            radius,
        })
        | GraphwarEvent::DestroyObstacle(ge::DestroyObstacleEvent {
            pos_x,
            pos_y,
            radius,
        }) => {
            json!([tag, pos_x.to_bits(), pos_y.to_bits(), radius.to_bits()])
        }
        GraphwarEvent::QueueDestroyObstacle(ge::QueueDestroyObstacleEvent {
            pos_x,
            pos_y,
            radius,
            tick,
        }) => {
            json!([
                tag,
                pos_x.to_bits(),
                pos_y.to_bits(),
                radius.to_bits(),
                tick
            ])
        }
        _ => panic!("unexpected event {tag}"),
    }
}

#[cfg(not(feature = "player-build"))]
#[test]
fn linux_grid_pending_buckets_and_event_stream() {
    check_grid();
}

#[cfg(feature = "player-build")]
#[test]
fn linux_grid_pending_buckets_and_received_terrain() {
    check_grid();
}

fn check_grid() {
    assert_eq!(ROWS.lines().count(), 42);
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    let m = GraphwarObstacleManager::new(&mut handler, queue.clone(), Rc::downgrade(&modules));
    modules.borrow_mut().add_module(m.clone());
    let observed = Rc::new(RefCell::new(Vec::new()));
    for name in [
        "tick_event",
        "clear_obstacles_event",
        "add_obstacle_event",
        "destroy_obstacle_event",
        "queue_destroy_obstacle_event",
    ] {
        let observed = observed.clone();
        handler.subscribe_to_event(name, Box::new(move |ev| {
            observed.borrow_mut().push(payload(ev));
        }));
    }

    // With the local reference ELF, also compare all bytes of every image.
    // No original binary or raster data is needed by the ordinary offline gate.
    let masks = std::env::var_os("GW2_ORACLE_PYTHON").map(|python| {
        let output = Command::new(python)
            .args(["tools/obstacle_manager_oracle.py", "--masks"])
            .output()
            .expect("start the pinned Linux oracle");
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        assert_eq!(output.stdout.len(), ROWS.lines().count() * 600_000);
        output.stdout
    });
    for (index, line) in ROWS.lines().enumerate() {
        let row: Value = serde_json::from_str(line).unwrap();
        let op = &row["do"];
        assert_eq!(op[0] == "generate", index >= 40, "{op}");
        let pos = || [op[1].as_f64().unwrap(), op[2].as_f64().unwrap()];
        let radius = || op[3].as_f64().unwrap();
        match op[0].as_str().unwrap() {
            "init" => (),
            "add" => m.borrow().add_obstacle(pos(), radius()),
            "destroy" => m.borrow().destroy_obstacle(pos(), radius()),
            "clear" => m.borrow().clear_obstacles(),
            "draw" => {
                let [x, y] = pos();
                GraphwarObstacleData::draw_circle(
                    &mut m.borrow().data.lock().unwrap().cells,
                    x,
                    y,
                    radius(),
                    op[4].as_u64().unwrap() as u8,
                );
            }
            "queue" => {
                m.borrow_mut().queue_destroy_obstacle(
                    pos(),
                    radius(),
                    op[4].as_u64().unwrap() as u32,
                );
                assert!(m.borrow().is_destruction_queued(pos(), radius()));
            }
            "tick" => queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent {
                current_tick: op[1].as_u64().unwrap() as u32,
            })),
            "query" => assert_eq!(m.borrow().is_obstacle(&pos().into()), row["hit"], "{op}"),
            #[cfg(not(feature = "player-build"))]
            "generate" => {
                use gw2_rebuild::_scaffold::server_scope::ServerScope;
                use gw2_rebuild::graphwar_level_generator::GraphwarLevelGenerator;

                let mut words = op[2]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|v| v.as_u64().unwrap())
                    .collect::<Vec<_>>()
                    .into_iter();
                let n = words.len();
                let scope = ServerScope::with_level_words(&queue, move || {
                    words.next().expect("excess RNG consumption")
                });
                scope.during(|| GraphwarLevelGenerator::generate_terrain(
                    Rc::downgrade(&modules),
                    op[1].as_i64().unwrap() as i32,
                ));
                assert_eq!(scope.level_draws().iter().sum::<usize>(), n, "{op}");
            }
            #[cfg(feature = "player-build")]
            "generate" => {
                use gw2_rebuild::graphwar_remote_event_handler::GraphwarRemoteEventHandler;

                // These are inputs to the client. Only the research path above
                // tests the generator's choice of count, position and radius.
                let events = row["events"].as_array().unwrap();
                assert_eq!(events.first(), Some(&json!([39])));
                for item in events {
                    let value = |i: usize| f64::from_bits(item[i].as_u64().unwrap());
                    let event = match item[0].as_u64().unwrap() {
                        39 => GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}),
                        40 => GraphwarEvent::AddObstacle(ge::AddObstacleEvent {
                            pos_x: value(1),
                            pos_y: value(2),
                            radius: value(3),
                        }),
                        _ => panic!("unexpected terrain event {item}"),
                    };
                    GraphwarRemoteEventHandler::handle_server_remote_event(
                        event,
                        &queue,
                        &Rc::downgrade(&modules),
                    );
                }
            }
            _ => panic!("unknown case {op}"),
        }
        #[cfg(feature = "player-build")]
        handler.process_events();
        #[cfg(not(feature = "player-build"))]
        let delivered = handler.process_observed();
        let events = observed.take();
        #[cfg(not(feature = "player-build"))]
        assert_eq!(delivered.len(), events.len());
        assert_eq!(json!(events), row["events"], "{op}");
        assert!(queue.borrow().is_empty());
        let m = m.borrow();
        let mut pending: Vec<_> = m
            .pending_destroy
            .iter()
            .map(|(&tick, entries)| {
                (
                    tick,
                    entries
                        .iter()
                        .map(|(p, r)| [p.x.to_bits(), p.y.to_bits(), r.to_bits()])
                        .collect::<Vec<_>>(),
                )
            })
            .collect();
        pending.sort_unstable_by_key(|(tick, _)| *tick);
        assert_eq!(json!(pending), row["pending"], "{op}");
        let data = m.data.lock().unwrap();
        let cells = &data.cells;
        assert_eq!(cells.len(), 600_000);
        if let Some(masks) = &masks {
            let want = &masks[index * cells.len()..(index + 1) * cells.len()];
            if let Some(i) = cells.iter().zip(want).position(|(got, want)| got != want) {
                panic!(
                    "{op} pixel ({}, {}) got {} expected {}",
                    i % 1000,
                    i / 1000,
                    cells[i],
                    want[i]
                );
            }
        }
        let mut hash = 0xcbf29ce484222325u64;
        let mut occupied = 0usize;
        for &b in cells {
            hash = (hash ^ u64::from(b)).wrapping_mul(0x100000001b3);
            occupied += usize::from(b != 255);
        }
        assert_eq!(occupied, row["cells"], "{op}");
        assert_eq!(format!("{hash:016x}"), row["fnv"], "{op}");
    }
}

#[test]
fn queued_match_checks_all_three_floats_with_ordered_equality() {
    // Windows 2.0.60 0x1801044ff / 0x18010450e / 0x18010451d.
    let q = Rc::default();
    let mut handler = GraphwarEventHandler::new(Rc::clone(&q));
    let m = GraphwarObstacleManager::new(&mut handler, q, Weak::new());
    let mut m = m.borrow_mut();
    m.queue_destroy_obstacle([0.0, 0.5], 0.5, 1);
    m.queue_destroy_obstacle([0.0, 0.5], f64::NAN, 3);
    m.queue_destroy_obstacle([-0.0, 0.25], 1.0, 9);
    assert!(m.is_destruction_queued([-0.0, 0.5], 0.5));
    assert!(m.is_destruction_queued([0.0, 0.25], 1.0));
    assert!(!m.is_destruction_queued([0.0, 0.25], 0.5));
    assert!(!m.is_destruction_queued([0.0, 0.5], 0.5 + f64::EPSILON));
    assert!(!m.is_destruction_queued([0.0, 0.5], f64::NAN));
}

#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
#[path = "support/windows_image.rs"]
mod windows_image;

#[cfg(all(target_os = "windows", target_arch = "x86_64"))]
#[test]
#[ignore = "requires the pinned Windows 2.0.60 DLL"]
fn resident_windows_dll_and_player_paint_the_same_full_masks() {
    type Draw = unsafe extern "system" fn(*mut u8, usize, f64, f64, f64, u8);
    // SAFETY: the image loader checks the exact DLL before applying its x64 RVA.
    let original: Draw = unsafe { std::mem::transmute(windows_image::image().add(0x103320)) };
    let mut expected = vec![0u8; 600_000];
    let mut actual = expected.clone();
    let mut paint = |mask: &mut [u8], x, y, radius, fill| {
        expected.copy_from_slice(mask);
        // SAFETY: the DLL writes only to this full-size slice and retains no pointer.
        unsafe { original(expected.as_mut_ptr(), expected.len(), x, y, radius, fill) };
        GraphwarObstacleData::draw_circle(mask, x, y, radius, fill);
        if let Some(i) = expected.iter().zip(&*mask).position(|(a, b)| a != b) {
            panic!("circle ({x}, {y}, {radius}) fill={fill} byte {i}: {} != {}", mask[i], expected[i]);
        }
    };
    let rows = include_str!("../fixtures/obstacle_raster_inputs.tsv");
    assert_eq!(rows.lines().count(), 17);
    for row in rows.lines().skip(1) {
        let mut values = row.split('\t').map(|v| v.parse::<f64>().unwrap());
        let [x, y, radius] = std::array::from_fn(|_| values.next().unwrap());
        assert_eq!(values.next(), None);
        actual.fill(255);
        paint(&mut actual, x, y, radius, 0);
        actual.fill(0);
        paint(&mut actual, x, y, radius, 255);
        for (i, pixel) in actual.iter_mut().enumerate() {
            *pixel = i as u8;
        }
        paint(&mut actual, x, y, radius, 55);
    }
    actual.fill(255);
    paint(&mut actual, 0.0, 0.0, 0.25, 0);
    paint(&mut actual, 0.0, 0.0, 0.25, 255);
    assert_eq!(actual[302505], 194);
}

/// Seeds 38 and 54 in shot_settlement_order.py produce both orders at the same deadline.
#[test]
fn same_tick_life_and_holes_keep_each_subscriber_together() {
    use gw2_rebuild::graphwar_life_manager::GraphwarLifeManager;
    use GraphwarEvent::{DestroyObstacle, LifeInfo, LifeQueuedDeath, QueueDestroyObstacle, Tick};

    let q = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(q.clone());
    let life = GraphwarLifeManager::new(&mut handler, q.clone());
    let field = GraphwarObstacleManager::new(&mut handler, q.clone(), Weak::new());
    let seen = Rc::new(RefCell::new(Vec::new()));
    for name in ["life_info_event", "destroy_obstacle_event"] {
        let seen = seen.clone();
        handler.subscribe_to_event(name, Box::new(move |e| seen.borrow_mut().push(e.clone())));
    }
    let hits = [91, 95];
    let holes = [
        [-16.00155641360044, 0.21496887172799123],
        [11.854305849052803, 0.8410861169810561],
    ];
    for id in hits {
        life.borrow_mut().set_alive(id, true, None);
    }
    handler.process_events();
    seen.borrow_mut().clear();

    for pos in holes {
        field.borrow_mut().queue_destroy_obstacle(pos, 0.5, 169);
    }
    for id in hits {
        life.borrow_mut().set_queued_death(id, 169);
    }
    for [x, y] in holes {
        let Some(QueueDestroyObstacle(ev)) = q.borrow_mut().get_event() else {
            panic!()
        };
        assert_eq!((ev.pos_x, ev.pos_y, ev.radius, ev.tick), (x, y, 0.5, 169));
    }
    for id in hits {
        let Some(LifeQueuedDeath(ev)) = q.borrow_mut().get_event() else {
            panic!()
        };
        assert_eq!((ev.entity_id, ev.tick), (id, 169));
    }
    assert!(q.borrow().is_empty());
    for current_tick in [168, 169, 169, 170] {
        q.borrow_mut()
            .add_event(Tick(ge::TickEvent { current_tick }));
        handler.process_events();
        for id in hits {
            assert_eq!(life.borrow().get_alive(id), Some(current_tick < 169));
        }
        assert_eq!(seen.borrow().len(), if current_tick < 169 { 0 } else { 4 });
    }
    let seen = seen.borrow();
    let (deaths, digs) = match &seen[..] {
        [LifeInfo(a), LifeInfo(b), DestroyObstacle(c), DestroyObstacle(d)]
        | [DestroyObstacle(c), DestroyObstacle(d), LifeInfo(a), LifeInfo(b)] => ([a, b], [c, d]),
        _ => panic!("interleaved death and obstacle callbacks"),
    };
    for (id, e) in hits.into_iter().zip(deaths) {
        assert_eq!((e.entity_id, e.alive), (id, false));
        assert_eq!(life.borrow().get_death_tick(id), Some(169));
    }
    for ([x, y], e) in holes.into_iter().zip(digs) {
        assert_eq!((e.pos_x, e.pos_y, e.radius), (x, y, 0.5));
    }
}

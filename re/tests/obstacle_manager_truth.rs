//! Play the same operations as tools/obstacle_manager_oracle.py through a
//! single live manager, including its subscribed weak tick callback.

use std::cell::RefCell;
use std::process::Command;
use std::rc::{Rc, Weak};

use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::_scaffold::server_scope::ServerScope;
use gw2_rebuild::graphwar_level_generator::GraphwarLevelGenerator;
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_obstacle_manager::{GraphwarObstacleData, GraphwarObstacleManager};
use serde_json::{json, Value};

const ROWS: &str = include_str!("../fixtures/obstacle_manager_truth.jsonl");

fn payload(event: &GraphwarEvent) -> Value {
    let tag = event.wire_tag();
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

#[test]
fn linux_grid_pending_buckets_and_event_stream() {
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
            "generate" => {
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
            _ => panic!("unknown case {op}"),
        }
        let delivered = handler.process_observed();
        let events = observed.take();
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

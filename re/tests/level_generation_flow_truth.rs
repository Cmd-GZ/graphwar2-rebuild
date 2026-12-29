//! Linux 0x466d20 via tools/level_generator_oracle.py. One case uses both
//! native callbacks. Three supply only an acceptance sequence.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;

use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_level_generator::GraphwarLevelGenerator;
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;
use gw2_rebuild::graphwar_path_calculator::GraphwarPathCalculator;
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
use gw2_rebuild::_scaffold::server_scope::ServerScope;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use serde::Deserialize;

#[derive(Deserialize)]
struct Flow {
    accept_on: Option<usize>,
    words: Vec<u64>,
    staged: Vec<usize>,
    paths: Vec<(u32, Vec<u32>)>,
    events: Vec<Vec<u64>>,
}

fn payload(event: GraphwarEvent) -> Vec<u64> {
    let tag = u64::from(event.wire_tag());
    match event {
        GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}) => vec![tag],
        GraphwarEvent::AddObstacle(ge::AddObstacleEvent {
            pos_x,
            pos_y,
            radius,
        }) => {
            vec![tag, pos_x.to_bits(), pos_y.to_bits(), radius.to_bits()]
        }
        GraphwarEvent::PosInfo(ge::PosInfoEvent {
            entity_id,
            pos_x,
            pos_y,
            radius,
        }) => {
            vec![
                tag,
                entity_id.into(),
                pos_x.to_bits(),
                pos_y.to_bits(),
                radius.to_bits(),
            ]
        }
        _ => panic!("unexpected generation tag {tag}"),
    }
}

#[test]
fn linux_generation_both_callbacks_and_buffered_retries() {
    let mut attempts = Vec::new();
    for row in include_str!("../fixtures/level_generation_flow_truth.jsonl").lines() {
        let flow: Flow = serde_json::from_str(row).unwrap();
        attempts.push(flow.accept_on);
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let generator = GraphwarLevelGenerator {
            modules: Rc::downgrade(&modules),
            event_queue: queue.clone(),
        };
        let mut teams = GraphwarTeamManager::default();
        teams.add_to_team(7, GraphwarTeam::Team1);
        teams.add_to_team(19, GraphwarTeam::Team2);
        let mut soldiers = SoldierTable::default();
        soldiers.set_silent(7, 12);
        let mut targets = GraphwarTargetManager::default();
        targets.add_target(19);
        let obstacles =
            GraphwarObstacleManager::new(&mut handler, queue.clone(), Rc::downgrade(&modules));
        obstacles.borrow().clear_obstacles();
        {
            let mut m = modules.borrow_mut();
            m.add_module(Rc::new(RefCell::new(teams)));
            m.add_module(Rc::new(RefCell::new(soldiers)));
            m.add_module(Rc::new(RefCell::new(targets)));
            m.add_module(GraphwarPlanePosManager::with_queue(queue.clone()));
            m.add_module(obstacles);
        }
        let mut words = flow.words.into_iter();
        let n = words.len();
        let scope = ServerScope::with_level_words(&queue, move || {
            words.next().expect("extra RNG draw during generation")
        });
        if let Some(accept_on) = flow.accept_on {
            let mut checkpoints = Vec::new();
            scope.during(|| generator.generate_level_custom(
                Box::new(|| GraphwarLevelGenerator::generate_terrain(generator.modules.clone(), 5)),
                Box::new(|| {
                    let q = queue.borrow();
                    assert!(q.is_buffering());
                    assert_eq!(q.len(), 1);
                    checkpoints.push(q.staged_len());
                    checkpoints.len() == accept_on
                }),
            ));
            assert_eq!(checkpoints, flow.staged);
        } else {
            scope.during(|| generator.generate_level());
            let actual = GraphwarPathCalculator { modules: generator.modules.clone() }.calculate_paths();
            assert_eq!(actual, flow.paths.into_iter().collect::<HashMap<_, _>>());
            assert_eq!(flow.staged, [flow.events.len() - 1]);
        }
        assert_eq!(scope.level_draws(), vec![1; n]);
        assert!(!queue.borrow().is_buffering());
        assert_eq!(queue.borrow().staged_len(), 0);
        let events: Vec<_> = queue
            .borrow_mut()
            .drain_entries()
            .into_iter()
            .map(payload)
            .collect();
        assert_eq!(events, flow.events);
    }
    assert_eq!(attempts, [None, Some(3), Some(6), Some(26)]);
}

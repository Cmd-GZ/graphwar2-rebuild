//! tools/manager_callbacks.py drives both original slots, including a deliberately
//! misrouted send. Here the registered path is used for every normal event.
use gw2_rebuild::graphwar_effect_manager::EffectType;
use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
use serde::Deserialize;
use std::cell::RefCell;
use std::rc::Rc;

#[derive(Deserialize)]
struct Case {
    owner: String,
    keys: Vec<u32>,
    steps: Vec<Step>,
}

#[derive(Deserialize)]
struct Step {
    mode: String,
    tag: u8,
    entity: u32,
    length: usize,
    emitted: Vec<Vec<u32>>,
}

#[test]
fn resend_and_removal_preserve_every_defined_event_field() {
    for line in include_str!("../fixtures/manager_callback_truth.jsonl").lines() {
        let case: Case = serde_json::from_str(line).unwrap();
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::with_queue(queue.clone());
        let targets = GraphwarTargetManager::new(&mut handler, queue.clone(), Default::default());
        let effects =
            GraphwarEntityEffectManager::new(&mut handler, queue.clone(), Default::default());
        for (i, &id) in case.keys.iter().enumerate() {
            match case.owner.as_str() {
                "GraphwarTargetManager" => targets.borrow_mut().add_target(id),
                "GraphwarEntityEffectManager" => effects
                    .borrow_mut()
                    .set_entity_effect(id, EffectType::from_code((i % 4) as u8).unwrap()),
                _ => panic!("unknown owner"),
            }
        }
        queue.borrow_mut().drain_entries();
        for mut step in case.steps {
            if step.mode.starts_with("send") && step.tag == 14 {
                // call_0 never passes the misrouted tag to the target method.
                if case.owner == "GraphwarTargetManager" {
                    targets.borrow_mut().send_all_info_events();
                } else {
                    effects.borrow_mut().send_all_info_events();
                }
            } else {
                queue.borrow_mut().add_event(match step.tag {
                    5 => GraphwarEvent::NewConnection(ge::NewConnectionEvent {
                        connection_id: step.entity,
                    }),
                    14 => GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
                        entity_id: step.entity,
                    }),
                    tag => panic!("unexpected tag {tag}"),
                });
                assert!(handler.process_next_event().unwrap().1);
            }
            assert_eq!(targets.borrow().len() + effects.borrow().len(), step.length);
            let mut observed: Vec<_> = queue
                .borrow_mut()
                .drain_entries()
                .into_iter()
                .map(|entry| match entry {
                    GraphwarEvent::TargetInfo(ge::TargetInfoEvent { target_id }) => vec![23, target_id],
                    GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent {
                        entity_id,
                        effect_type,
                    }) => vec![56, entity_id, u32::from(effect_type.code())],
                    other => panic!("unexpected payload {other:?}"),
                })
                .collect();
            // RandomState chooses a fresh bucket order on the Rust side.
            observed.sort_unstable();
            step.emitted.sort_unstable();
            assert_eq!(observed, step.emitted, "{} {}", case.owner, step.mode);
        }
    }
}

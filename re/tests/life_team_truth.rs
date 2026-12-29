//! Linux 0x454790 / 0x3c1fc0, via the real 0x3d3630 event pump.
//! Rebuild the trace with tools/life_team_oracle.py --write.
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_life_manager::GraphwarLifeManager;
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::_scaffold::re_meta::graphwar_team_manager::MISSING_TEAM_BYTE;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use serde::Deserialize;
use std::cell::RefCell;
use std::rc::Rc;

#[derive(Debug, Deserialize)]
struct Step {
    case: String,
    op: String,
    args: Vec<u32>,
    emit: Vec<Vec<u32>>,
    ids: Vec<u32>,
    states: Vec<(u32, u8, u8, Option<u32>)>,
    pending: Vec<(u32, Vec<u32>)>,
    pick: u8,
}

fn output(event: &GraphwarEvent) -> Vec<u32> {
    use GraphwarEvent::*;
    match *event {
        TeamInfo(ge::TeamInfoEvent { entity_id, team }) => vec![24, entity_id, u32::from(team.as_byte())],
        RemoveTeam(ge::RemoveTeamEvent { entity_id }) => vec![25, entity_id],
        LifeInfo(ge::LifeInfoEvent { entity_id, alive }) => vec![27, entity_id, u32::from(alive)],
        LifeQueuedDeath(ge::LifeQueuedDeathEvent { entity_id, tick }) => vec![28, entity_id, tick],
        _ => panic!("{event:?}"),
    }
}

#[test]
fn typed_manager_subscriptions_match_linux_per_operation() {
    let rows: Vec<Step> = include_str!("../fixtures/life_team_truth.jsonl")
        .lines()
        .map(|row| serde_json::from_str(row).unwrap())
        .collect();
    for case in rows.chunk_by(|a, b| a.case == b.case) {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let teams = GraphwarTeamManager::new(&mut handler, queue.clone(), Rc::downgrade(&modules));
        let life = GraphwarLifeManager::new(&mut handler, queue.clone());
        assert_eq!((Rc::weak_count(&teams), Rc::weak_count(&life)), (3, 4));
        assert_eq!(handler.subscriber_count("new_connection_event"), 2);
        assert_eq!(handler.subscriber_count("entity_removed_event"), 2);
        assert_eq!(handler.subscriber_count("tick_event"), 1);
        let emitted = Rc::new(RefCell::new(Vec::new()));
        for name in [
            "team_info_event",
            "remove_team_event",
            "life_info_event",
            "life_queued_death_event",
        ] {
            let sink = emitted.clone();
            handler.subscribe_to_event(name, Box::new(move |event| sink.borrow_mut().push(output(event))));
        }
        for step in case {
            let args = &step.args;
            let id = args[0];
            match step.op.as_str() {
                "connect" => queue
                    .borrow_mut()
                    .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: id })),
                "remove" => queue
                    .borrow_mut()
                    .add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: id })),
                "tick" => queue
                    .borrow_mut()
                    .add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: id })),
                "team" => {
                    teams
                        .borrow_mut()
                        .add_to_team(id, GraphwarTeam::from_byte(args[1] as u8).unwrap());
                }
                "leave" => {
                    teams.borrow_mut().remove_from_team(id);
                }
                "set" => {
                    life.borrow_mut()
                        .set_alive(id, args[1] != 0, (args[2] == 1).then_some(args[3]))
                }
                "queue" => life.borrow_mut().set_queued_death(id, args[1]),
                op => panic!("{op}"),
            }
            handler.process_events();
            let mut actual = emitted.take();
            let mut expected = step.emit.clone();
            if step.op == "connect" {
                // Subscriber and table order depend on per-process hash keys.
                // Each callback emits one contiguous block. Never sort Tick output.
                assert!(actual.windows(2).filter(|p| p[0][0] != p[1][0]).count() <= 1);
                actual.sort_unstable();
                expected.sort_unstable();
            }
            assert_eq!(actual, expected, "{step:?}");
            let life = life.borrow();
            let teams = teams.borrow();
            let mut ids = life.get_all_entities();
            ids.sort_unstable();
            assert_eq!(ids, step.ids, "{step:?}");
            let mut pending: Vec<_> = life
                .pending_deaths
                .iter()
                .map(|(&tick, ids)| (tick, ids.clone()))
                .collect();
            pending.sort_by_key(|p| p.0);
            assert_eq!(pending, step.pending, "{step:?}");
            for &(id, team, alive, tick) in &step.states {
                let team_byte = teams
                    .get_team(id)
                    .map_or(MISSING_TEAM_BYTE, GraphwarTeam::as_byte);
                assert_eq!(
                    (team_byte, life.get_alive(id).map_or(2, u8::from), life.get_death_tick(id)),
                    (team, alive, tick),
                    "{id} {step:?}"
                );
                assert_eq!(
                    life.is_death_queued(id),
                    step.pending.iter().any(|(_, ids)| ids.contains(&id))
                );
            }
            assert_eq!(teams.get_most_empty_team().as_byte(), step.pick, "{step:?}");
        }
        // Neither subscriber keeps the manager alive. A stale weak callback is inert.
        let weak_life = Rc::downgrade(&life);
        let weak_team = Rc::downgrade(&teams);
        drop((life, teams));
        assert!(weak_team.upgrade().is_none() && weak_life.upgrade().is_none());
        queue
            .borrow_mut()
            .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 0 }));
        handler.process_events();
        assert!(emitted.borrow().is_empty());
    }
}

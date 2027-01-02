//! tools/owner_sync.py. Keep rows and event payloads distinct, including f64 bits.
use gw2_rebuild::{
    graphwar_event_handler::GraphwarEventHandler,
    graphwar_event::{self as ge, GraphwarEvent},
    graphwar_event_queue::GraphwarEventQueue,
    graphwar_plane_pos_manager::GraphwarPlanePosManager,
    graphwar_player_manager::GraphwarPlayerManager,
    graphwar_soldier_manager::GraphwarSoldierManager,
    graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager},
};
use serde::Deserialize;
use std::{
    cell::RefCell,
    panic::{catch_unwind, AssertUnwindSafe},
    rc::Rc,
};

#[derive(Deserialize)]
struct Case {
    owner: String,
    initial: Vec<Vec<u64>>,
    steps: Vec<Step>,
}

#[derive(Deserialize)]
struct Step {
    op: String,
    key: u32,
    args: Vec<u64>,
    rows: Vec<Vec<u64>>,
    out: Vec<Vec<u64>>,
    #[serde(default)]
    lookup: Vec<u8>,
}

fn fields(event: GraphwarEvent) -> Vec<u64> {
    use GraphwarEvent::*;
    let tag = u64::from(event.event().wire_tag());
    match event {
        PlayerInfo(ge::PlayerInfoEvent {
            player_id,
            connection_id,
        }) => vec![tag, player_id.into(), connection_id.into()],
        SoldierInfo(ge::SoldierInfoEvent {
            soldier_id,
            player_id,
        }) => vec![tag, soldier_id.into(), player_id.into()],
        EntityRemoved(ge::EntityRemovedEvent { entity_id }) | RemoveTeam(ge::RemoveTeamEvent { entity_id }) => vec![tag, entity_id.into()],
        TeamInfo(ge::TeamInfoEvent { entity_id, team }) => vec![tag, entity_id.into(), team.as_byte().into()],
        PosInfo(ge::PosInfoEvent {
            entity_id,
            pos_x,
            pos_y,
            radius,
        }) => vec![
            tag,
            entity_id.into(),
            pos_x.to_bits(),
            pos_y.to_bits(),
            radius.to_bits(),
        ],
        ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id,
            reason: None,
        }) => vec![tag, connection_id.into()],
        _ => panic!("unexpected event {event:?}"),
    }
}

#[test]
fn owner_snapshots_and_notifications() {
    for line in include_str!("../fixtures/owner_sync_truth.jsonl").lines() {
        let case: Case = serde_json::from_str(line).unwrap();
        let q = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        // Keep publications pending. The player handler only supports pumping to empty.
        #[cfg(feature = "player-build")]
        let incoming = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        #[cfg(not(feature = "player-build"))]
        let incoming = q.clone();
        let mut handler = GraphwarEventHandler::new(incoming.clone());
        let players = GraphwarPlayerManager::new(&mut handler, q.clone(), Default::default());
        let soldiers = GraphwarSoldierManager::new(&mut handler, q.clone(), Default::default());
        let teams = GraphwarTeamManager::new(&mut handler, q.clone(), Default::default());
        let positions = GraphwarPlanePosManager::new(&mut handler, q.clone());
        #[cfg(feature = "player-build")]
        let observed = {
            assert_eq!(Rc::weak_count(&players), 3);
            assert_eq!(Rc::weak_count(&soldiers), 3);
            assert_eq!(Rc::weak_count(&teams), 3);
            assert_eq!(Rc::weak_count(&positions), 3);
            let observed = Rc::new(RefCell::new(Vec::new()));
            for name in ["new_connection_event", "entity_removed_event"] {
                let seen = observed.clone();
                handler.subscribe_to_event(
                    name,
                    Box::new(move |event| seen.borrow_mut().push(event.clone())),
                );
            }
            observed
        };
        let update = |id: u32, args: &[u64]| match case.owner.as_str() {
            "Player" => players
                .borrow_mut()
                .add_player(id, args[0].try_into().unwrap()),
            "Soldier" => soldiers
                .borrow_mut()
                .add_soldier(id, args[0].try_into().unwrap()),
            "Team" => teams.borrow_mut().add_to_team(
                id,
                GraphwarTeam::from_byte(args[0].try_into().unwrap()).unwrap(),
            ),
            "PlanePos" => positions
                .borrow()
                .set_position(id, <[u64; 3]>::try_from(args).unwrap().map(f64::from_bits).into()),
            _ => unreachable!(),
        };
        for row in &case.initial {
            update(row[0].try_into().unwrap(), &row[1..]);
        }
        while q.borrow_mut().get_event().is_some() {}
        for step in case.steps {
            let Step {
                op,
                key,
                args,
                rows,
                mut out,
                lookup,
            } = step;
            let label = format!("{} {op} {key}", case.owner);
            match op.as_str() {
                "add" => update(key, &args),
                "remove" | "send" => {
                    let input = if op == "remove" {
                        GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: key })
                    } else {
                        GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: key })
                    };
                    incoming.borrow_mut().add_event(input.clone());
                    #[cfg(not(feature = "player-build"))]
                    assert_eq!(handler.process_next_event(), Some((input, true)));
                    #[cfg(feature = "player-build")]
                    {
                        handler.process_events();
                        assert_eq!(observed.take(), [input]);
                        assert!(incoming.borrow().is_empty());
                    }
                }
                _ => panic!("{label}"),
            }
            // Check the next queue state before any resulting event is dispatched.
            let mut actual: Vec<_> = std::iter::from_fn(|| q.borrow_mut().get_event())
                .map(fields)
                .collect();
            actual.sort_unstable();
            out.sort_unstable();
            assert_eq!(actual, out, "{label}");
            let size = match case.owner.as_str() {
                "Player" => players.borrow().len(),
                "Soldier" => soldiers.borrow().len(),
                "Team" => {
                    let manager = teams.borrow();
                    let keys = [0, 7, 9, 12, 42, 0x80000000, u32::MAX];
                    let bytes =
                        keys.map(|id| manager.get_team(id).map_or(2, GraphwarTeam::as_byte));
                    assert_eq!(lookup, bytes, "{label}");
                    manager.get_data().lock().unwrap().teams.len()
                }
                "PlanePos" => positions.borrow().get_all_positions().len(),
                _ => unreachable!(),
            };
            assert_eq!(size, rows.len(), "{label}");
            for row in rows {
                let id = row[0].try_into().unwrap();
                let value = match case.owner.as_str() {
                    "Player" => vec![u64::from(players.borrow().get_player_connection_id(id).unwrap())],
                    "Soldier" => vec![u64::from(soldiers.borrow().get_soldier_owner(id).unwrap())],
                    "Team" => vec![u64::from(teams.borrow().get_team(id).unwrap().as_byte())],
                    "PlanePos" => <[f64; 3]>::from(positions.borrow().get_position(id).unwrap())
                        .map(f64::to_bits)
                        .to_vec(),
                    _ => unreachable!(),
                };
                assert_eq!(value, row[1..], "{label}");
            }
        }
    }
}

#[test]
fn team_lock_covers_publication_but_position_lock_ends_before_it() {
    let q = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(q.clone());
    let teams = GraphwarTeamManager::new(&mut handler, q.clone(), Default::default());
    let positions = GraphwarPlanePosManager::new(&mut handler, q.clone());
    let read = q.borrow();
    assert!(catch_unwind(AssertUnwindSafe(|| teams
        .borrow_mut()
        .add_to_team(9, GraphwarTeam::Team2)))
    .is_err());
    assert!(teams.borrow().data.is_poisoned());
    assert_eq!(
        teams
            .borrow()
            .data
            .lock()
            .unwrap_err()
            .into_inner()
            .get_team(9),
        Some(GraphwarTeam::Team2)
    );
    let pos = [7., 3., 2.];
    assert!(catch_unwind(AssertUnwindSafe(|| positions.borrow().set_position(9, pos.into()))).is_err());
    assert_eq!(positions.borrow().get_position(9), Some(pos.into()));
    assert!(read.is_empty());
}

#[test]
fn checked_removal_methods_reject_other_events() {
    const WRONG: GraphwarEvent = GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 0 });
    for f in [
        (|| {
            let q = Rc::default();
            let mut h = GraphwarEventHandler::new(Rc::clone(&q));
            let players = GraphwarPlayerManager::new(&mut h, q, Default::default());
            players.borrow_mut().handle_entity_removed_event(&WRONG);
        }) as fn(),
        || GraphwarSoldierManager::default().handle_entity_removed_event(&WRONG),
        || {
            let q = Rc::default();
            let mut h = GraphwarEventHandler::new(Rc::clone(&q));
            let teams = GraphwarTeamManager::new(&mut h, q, Default::default());
            teams.borrow_mut().handle_entity_removed_event(&WRONG);
        },
        || {
            let q = Rc::default();
            let mut h = GraphwarEventHandler::new(Rc::clone(&q));
            let positions = GraphwarPlanePosManager::new(&mut h, q);
            positions.borrow_mut().handle_entity_removed_event(&WRONG);
        },
    ] {
        assert!(catch_unwind(f).is_err());
    }
}

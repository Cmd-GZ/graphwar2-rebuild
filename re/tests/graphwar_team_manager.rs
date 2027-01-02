//! 分队规则见 10-campaign.md §6.1。原版操作对照见 owner_sync.py 与 team_queue_pair.py。

use gw2_rebuild::graphwar_event::{self as ge, Event, GraphwarEvent};
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use std::cell::RefCell;
use std::rc::Rc;

type Queue = Rc<RefCell<GraphwarEventQueue>>;

fn bound() -> (Rc<RefCell<GraphwarTeamManager>>, GraphwarEventHandler, Queue) {
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let manager = GraphwarTeamManager::new(&mut handler, queue.clone(), Default::default());
    (manager, handler, queue)
}

fn counts(table: &GraphwarTeamManager) -> (usize, usize) {
    let data = table.get_data();
    let rows = data.lock().unwrap();
    let first = rows.teams.values().filter(|&&team| team == GraphwarTeam::Team1).count();
    (first, rows.teams.len() - first)
}

fn take(queue: &Queue) -> Vec<GraphwarEvent> {
    let mut queue = queue.borrow_mut();
    std::iter::from_fn(|| queue.get_event()).collect()
}

/// Linux 0x3c1b40 对两队分别累加，人数相同返回 Team1。
#[test]
fn pick_team_is_the_fewer_side() {
    let (manager, _handler, queue) = bound();
    let table = manager.borrow();
    let data = table.get_data();
    for team1 in 0u8..12 {
        for team2 in 0u8..12 {
            let mut bytes = Vec::new();
            bytes.extend(std::iter::repeat(0u8).take(team1 as usize));
            bytes.extend(std::iter::repeat(1u8).take(team2 as usize));
            {
                let mut rows = data.lock().unwrap();
                rows.teams.clear();
                for (index, &side) in bytes.iter().enumerate() {
                    rows.teams.insert(10 + index as u32, GraphwarTeam::from_byte(side).unwrap());
                }
            }
            let want = if team2 < team1 {
                GraphwarTeam::Team2
            } else {
                GraphwarTeam::Team1
            };
            assert_eq!(table.get_most_empty_team(), want, "Team1={team1} Team2={team2}");
            assert_eq!(counts(&table), (usize::from(team1), usize::from(team2)));
            assert!(data.try_lock().is_ok());
            assert!(take(&queue).is_empty());
            #[cfg(not(feature = "player-build"))]
            assert_eq!(
                GraphwarTeamManager::pick_team_from(bytes),
                want,
                "Team1={team1} Team2={team2}"
            );
        }
    }
}

#[test]
fn poisoned_team_data_stops_before_selection() {
    use std::panic::{catch_unwind, AssertUnwindSafe};
    let (manager, _handler, queue) = bound();
    let data = manager.borrow().get_data();
    assert!(catch_unwind(|| {
        let _guard = data.lock().unwrap();
        panic!("poison the team table");
    }).is_err());
    assert!(data.is_poisoned());
    assert!(catch_unwind(AssertUnwindSafe(|| manager.borrow().get_most_empty_team())).is_err());
    assert!(take(&queue).is_empty());
}

#[test]
fn first_player_is_team1() {
    let (manager, _handler, _queue) = bound();
    let mut table = manager.borrow_mut();
    let mut order = Vec::new();
    for player in 1..=10u32 {
        let team = table.get_most_empty_team();
        order.push(team);
        table.add_to_team(player, team);
        let (c1, c2) = counts(&table);
        assert!(c1.abs_diff(c2) <= 1, "10 人上限内两队人数差不超过 1：{c1} vs {c2}");
    }
    assert_eq!(order[0], GraphwarTeam::Team1, "第一个人一定进 Team1");
    assert_eq!(counts(&table), (5, 5), "满房 10 人 = 5v5，是这条规则的结果");
}

/// Linux 0x3c1a08。只有真删掉了才发 RemoveTeam。
#[test]
fn remove_only_broadcasts_when_it_removed() {
    let (manager, _handler, queue) = bound();
    let mut table = manager.borrow_mut();
    table.add_to_team(9, GraphwarTeam::Team2);
    assert_eq!(
        take(&queue),
        [GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
            entity_id: 9,
            team: GraphwarTeam::Team2,
        })]
    );
    table.remove_from_team(9);
    table.remove_from_team(9);
    table.remove_from_team(404);
    assert_eq!(
        take(&queue),
        [GraphwarEvent::RemoveTeam(ge::RemoveTeamEvent { entity_id: 9 })]
    );
}

#[test]
fn entity_removed_is_remove_from_team() {
    let (manager, mut handler, queue) = bound();
    manager.borrow_mut().add_to_team(3, GraphwarTeam::Team1);
    assert_eq!(take(&queue).len(), 1);
    let delivered = Rc::new(RefCell::new(Vec::new()));
    let seen = delivered.clone();
    handler.subscribe_to_event("remove_team_event", Box::new(move |event| {
        seen.borrow_mut().push(event.clone());
    }));
    queue.borrow_mut().add_event(GraphwarEvent::EntityRemoved(
        ge::EntityRemovedEvent { entity_id: 3 },
    ));
    handler.process_events();
    assert_eq!(
        delivered.take(),
        [GraphwarEvent::RemoveTeam(ge::RemoveTeamEvent { entity_id: 3 })]
    );
    assert_eq!(manager.borrow().get_team(3), None);
    assert_eq!(manager.borrow().get_data().lock().unwrap().teams.len(), 0);
    assert!(queue.borrow().is_empty());
}

#[test]
fn events_match_the_project_event_table() {
    let (manager, _handler, queue) = bound();
    let mut table = manager.borrow_mut();
    table.add_to_team(1, GraphwarTeam::Team2);
    table.remove_from_team(1);
    let events = take(&queue);
    let [GraphwarEvent::TeamInfo(info), GraphwarEvent::RemoveTeam(gone)] = events.as_slice() else {
        panic!("{events:?}")
    };
    assert_eq!((info.entity_id, info.team, gone.entity_id), (1, GraphwarTeam::Team2, 1));
    assert_eq!(events[0].event().wire_tag(), 24);
    assert_eq!(events[1].event().wire_tag(), 25);
    assert_eq!(Event::EntityRemoved.wire_tag(), 14);
    // 只合计字段字节，排除结构体对齐填充。
    assert_eq!(size_of_val(&info.entity_id) + size_of_val(&info.team), 5);
    assert_eq!(size_of_val(&gone.entity_id), 4);
    #[cfg(not(feature = "player-build"))]
    {
        use gw2_rebuild::_scaffold::re_meta::graphwar_team_manager::{TeamEvent, EVENT_ENTITY_REMOVED};
        let info = TeamEvent::TeamInfo {
            player_id: 1,
            team: GraphwarTeam::Team2,
        };
        let gone = TeamEvent::RemoveTeam { player_id: 1 };
        assert_eq!(info.discriminant_low(), 24, "team_info_event");
        assert_eq!(gone.discriminant_low(), 25, "remove_team_event");
        assert_eq!(info.tag(), 0x8000_0000_0000_0018);
        assert_eq!(gone.tag(), 0x8000_0000_0000_0019);
        assert_eq!(EVENT_ENTITY_REMOVED, 14, "entity_removed_event");
        assert_eq!(info.payload_len(), 5, "{{player_id:u32, team:u8}}");
        assert_eq!(gone.payload_len(), 4);
    }
}

#[test]
fn subscription_names_are_self_consistent() {
    let (manager, mut handler, queue) = bound();
    assert_eq!(Rc::weak_count(&manager), 3);
    #[cfg(not(feature = "player-build"))]
    {
        let subscriptions = handler.subscribers();
        assert_eq!(
            subscriptions,
            [("entity_removed_event", 1), ("new_connection_event", 1)]
        );
        for (name, _) in subscriptions {
            assert_eq!(name.len(), 20);
        }
    }
    #[cfg(feature = "player-build")]
    {
        manager.borrow_mut().add_to_team(77, GraphwarTeam::Team2);
        let _ = take(&queue);
        let seen = Rc::new(RefCell::new(Vec::new()));
        let seen_clone = seen.clone();
        handler.subscribe_to_event(
            "team_info_event",
            Box::new(move |ev| seen_clone.borrow_mut().push(ev.clone())),
        );
        queue
            .borrow_mut()
            .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent {
                connection_id: 1,
            }));
        handler.process_events();
        assert_eq!(
            seen.take(),
            [GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
                entity_id: 77,
                team: GraphwarTeam::Team2,
            })]
        );
        queue
            .borrow_mut()
            .add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
                entity_id: 77,
            }));
        handler.process_events();
        assert_eq!(manager.borrow().get_team(77), None);
    }
    let _ = (&mut handler, &queue);
    let weak = Rc::downgrade(&manager);
    drop(manager);
    assert!(weak.upgrade().is_none());
    #[cfg(not(feature = "player-build"))]
    {
        use gw2_rebuild::_scaffold::re_meta::graphwar_team_manager::SUBSCRIBED_EVENTS;
        assert_eq!(SUBSCRIBED_EVENTS.len(), 2);
        for (name, len) in SUBSCRIBED_EVENTS {
            assert_eq!(name.len(), len, "{name}");
        }
    }
}

#[test]
fn new_connection_replays_but_does_not_reassign() {
    let (manager, mut handler, queue) = bound();
    manager.borrow_mut().add_to_team(1, GraphwarTeam::Team1);
    manager.borrow_mut().add_to_team(2, GraphwarTeam::Team2);
    #[cfg(not(feature = "player-build"))]
    {
        use std::panic::{catch_unwind, AssertUnwindSafe};
        assert!(catch_unwind(AssertUnwindSafe(|| manager.borrow_mut().take_outbox())).is_err());
        assert_eq!(queue.borrow().len(), 2);
    }
    let initial = take(&queue);
    let delivered = Rc::new(RefCell::new(Vec::new()));
    let seen = delivered.clone();
    handler.subscribe_to_event("team_info_event", Box::new(move |event| {
        seen.borrow_mut().push(event.clone());
    }));
    let mut replay = |connection_id| {
        queue.borrow_mut().add_event(GraphwarEvent::NewConnection(
            ge::NewConnectionEvent { connection_id },
        ));
        handler.process_events();
        assert!(queue.borrow().is_empty());
        delivered.take()
    };
    let before = replay(7);
    let after = replay(8);
    assert_eq!(before.len(), 2);
    assert_eq!(before, after, "两次重发内容相同 ⇒ 没有重新分配");
    // 各次重发都来自同一张表，桶序无需等于初次入队的先后。
    assert_eq!(initial.len(), 2);
    for entry in initial {
        assert!(before.contains(&entry));
    }
    assert_eq!(counts(&manager.borrow()), (1, 1));
}

// The stored team and the discriminant written to the palette hasher differ in width.
#[test]
fn palette_keys_follow_the_texture_enum_encoding() {
    use gw2_rebuild::graphwar_mode_manager::FunctionMode;
    use gw2_rebuild::graphwar_play_screen_control::ViewFunctionMode;
    use gw2_rebuild::graphwar_turn_manager::TurnMode;
    use std::hash::{Hash, Hasher};

    #[derive(Default)]
    struct Input(Vec<u8>);
    impl Hasher for Input {
        fn write(&mut self, bytes: &[u8]) {
            self.0.extend_from_slice(bytes);
        }
        fn finish(&self) -> u64 {
            unreachable!("only the bytes passed to Hash are checked")
        }
    }
    fn input(key: impl Hash) -> Vec<u8> {
        let mut state = Input::default();
        key.hash(&mut state);
        state.0
    }

    assert_eq!(size_of::<GraphwarTeam>(), 1);
    for (i, team, mode, turns, view) in [
        (
            0isize,
            GraphwarTeam::Team1,
            FunctionMode::NormalFunction,
            TurnMode::SequentialTurns,
            ViewFunctionMode::Recent,
        ),
        (
            1isize,
            GraphwarTeam::Team2,
            FunctionMode::DiffEqFunction,
            TurnMode::SimultaneousTurns,
            ViewFunctionMode::All,
        ),
    ] {
        assert_eq!(team.as_byte(), i as u8);
        let bytes = i.to_ne_bytes();
        assert_eq!(input(team), bytes);
        assert_eq!(input(mode), bytes);
        assert_eq!(input(turns), bytes);
        assert_eq!(input(view), bytes);
    }
}

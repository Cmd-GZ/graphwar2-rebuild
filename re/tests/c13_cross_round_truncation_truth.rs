//! Synthetic C-13 regressions. OfflineMatch supplies JSON and a reconstructed
//! client consumes it at controlled ticks. The file system, room and final transition
//! are test inputs. These tests do not read or score historical matches.

use gw2_rebuild::_scaffold::offline_match::OfflineMatch;
use gw2_rebuild::_scaffold::replay_reader_model::load_game;
use gw2_rebuild::_scaffold::replay_store::{with_storage, ReplayStorage};
use gw2_rebuild::_scaffold::replaydiff::{Inputs, Msg, Replay};
use gw2_rebuild::graphwar_effect_manager::EffectType;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent as Event};
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient as Client;
use gw2_rebuild::graphwar_game_recorder::{EventInfo, GraphwarGameRecorder};
use gw2_rebuild::graphwar_game_state_manager::{
    GraphwarGameResult, GraphwarGameState as State, GraphwarGameStateManager,
};
use gw2_rebuild::graphwar_life_manager::GraphwarLifeManager;
use gw2_rebuild::graphwar_obstacle_manager::{GraphwarObstacleData, GraphwarObstacleManager};
use gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use serde_json::json;
use std::cell::RefCell;
use std::net::Ipv6Addr;
use std::rc::Rc;

const START: u32 = 100;
const RADIUS: f64 = 0.20;
const TEAM1: Option<GraphwarGameResult> = Some(GraphwarGameResult::Team1);

#[derive(Clone, Default)]
struct Capture(Rc<RefCell<Option<Vec<u8>>>>);

impl ReplayStorage for Capture {
    type File = ();
    fn make_directory(&self, path: &str) {
        assert_eq!(path, "user://replays/");
    }
    fn unix_seconds(&self) -> u64 {
        1_790_000_000
    }
    fn open_write(&self, path: &str) -> Option<()> {
        assert_eq!(path, "user://replays/1790000000");
        Some(())
    }
    fn store(&self, _: &mut (), bytes: Vec<u8>) {
        assert!(self.0.replace(Some(bytes)).is_none());
    }
    fn close(&self, _: &mut ()) {}
}

fn new_client() -> Client {
    Client::new((Ipv6Addr::LOCALHOST, 0).into(), None)
}

fn state(s: State) -> Event {
    Event::GameStateInfo(ge::GameStateInfoEvent { game_state: s })
}

fn inject(client: &mut Client, tick: u32, event: Event) {
    let clock = client.get_module::<GraphwarTickHandler>();
    assert!(clock.borrow().current_tick() <= tick, "time went backwards");
    clock.borrow_mut().set_tick(tick);
    client.inject_event(event);
    client.process_events();
}

fn save(client: &mut Client, ending: Option<u32>) -> Vec<EventInfo> {
    let fs = Capture::default();
    let rec = client.get_module::<GraphwarGameRecorder>();
    let n = rec.borrow().len();
    with_storage(&rec, fs.clone(), || {
        if let Some(t) = ending {
            inject(client, t, state(State::EndingGame));
        } else {
            rec.borrow_mut().save_game();
        }
    });
    assert!(rec.borrow().is_empty());
    let bytes = fs.0.take().expect("expected a recording");
    assert!(bytes.starts_with(b"\x1f\x8b"));
    let events = load_game("capture", &bytes);
    assert_eq!(events.len(), n + usize::from(ending.is_some()));
    assert!(events.windows(2).all(|w| w[0].tick <= w[1].tick));
    if let Some(t) = ending {
        assert_eq!(
            events.last(),
            Some(&EventInfo {
                tick: t,
                event: state(State::EndingGame)
            })
        );
    }
    events
}

fn decode(wire: &str) -> Event {
    Event::deserialize(wire.as_bytes()).unwrap()
}

fn solid(client: &Client) -> bool {
    let i = GraphwarObstacleData::index_of(0.0, 0.0).unwrap();
    let data = client
        .get_module::<GraphwarObstacleManager>()
        .borrow()
        .get_data();
    let value = data.lock().unwrap().get_send_data()[i];
    value != 255
}

fn setup(obstacle: bool) -> (OfflineMatch, Client) {
    let mut client = new_client();
    client.start_game_recorder();
    inject(&mut client, 10, state(State::Setup));

    let mut roster = vec![];
    if obstacle {
        roster.push(json!({"AddObstacle":{"pos_x":0.0,"pos_y":0.0,"radius":RADIUS}}));
    }
    for (id, player, conn, team, x) in [
        (101, 10, 1, "Team1", -10.0),
        (201, 20, 2, "Team2", 4.0),
        (202, 21, 3, "Team2", 12.0),
    ] {
        inject(
            &mut client,
            10,
            Event::PlayerInfo(ge::PlayerInfoEvent {
                player_id: player,
                connection_id: conn,
            }),
        );
        roster.extend([
            json!({"SoldierInfo":{"soldier_id":id,"player_id":player}}),
            json!({"TeamInfo":{"entity_id":id,"team":team}}),
            json!({"PosInfo":{"entity_id":id,"pos_x":x,"pos_y":0.0,"radius":0.6}}),
            json!({"LifeInfo":{"entity_id":id,"alive":true}}),
        ]);
    }
    let msgs = roster
        .iter()
        .map(|row| {
            let wire = row.to_string();
            inject(&mut client, 10, decode(&wire));
            let mut m = Msg::parse_wire(&wire).unwrap();
            m.tick = i64::from(START);
            m
        })
        .collect();
    inject(&mut client, 10, state(State::WaitingForFunctions));
    assert_eq!(solid(&client), obstacle);
    let r = Replay {
        msgs,
        gzipped: false,
        plain_bytes: 0,
    };
    (
        Inputs::scan(&r, r.msgs.len()).offline_match(i64::from(START)),
        client,
    )
}

fn fire(room: &mut OfflineMatch, ms: i64) -> Vec<Event> {
    room.fire(101, "0", -10.0, 0.0, false, ms)
        .iter()
        .map(|m| decode(m))
        .collect()
}

// Run local notifications first, then deliver the server confirmation on the same tick.
fn advance(room: &mut OfflineMatch, client: &mut Client, tick: u32) -> Vec<Event> {
    client.tick();
    client.process_events();
    assert_eq!(
        client
            .get_module::<GraphwarTickHandler>()
            .borrow()
            .current_tick(),
        tick
    );
    let due: Vec<_> = room
        .handle_tick(i64::from(tick))
        .iter()
        .map(|m| decode(m))
        .collect();
    for event in &due {
        inject(client, tick, event.clone());
    }
    due
}

fn expect_state(client: &Client, phase: State, winner: Option<GraphwarGameResult>) {
    let state = client.get_module::<GraphwarGameStateManager>();
    assert_eq!(state.borrow().game_state(), phase);
    assert_eq!(state.borrow().winner, winner);
}

fn explosion_checkpoint(rows: &[EventInfo]) -> u32 {
    rows.iter()
        .find_map(|e| match &e.event {
            Event::EffectInfo(f) if f.effect_type == EffectType::Explosion => {
                Some(f.start_tick + 9)
            }
            _ => None,
        })
        .unwrap()
}

// Each navigation starts from a fresh client. Check the clock and cursor
// again after trying to advance past the final checkpoint.
fn playback(rows: &[EventInfo], jump: bool, first_solid: bool, until: u32) -> Client {
    let mut c = new_client();
    let mut p = GraphwarReplayPlayer::new(rows.to_vec());
    assert_eq!(p.checkpoints.last(), Some(&until));
    p.go_to_first_checkpoint(&mut c);
    p.process(&mut c);
    c.process_events();
    assert_eq!(solid(&c), first_solid);
    while p.tick < until {
        let prev = p.tick;
        if jump {
            p.go_to_next_checkpoint(&mut c);
        } else {
            p.go_to_next_tick(&mut c);
        }
        p.process(&mut c);
        c.process_events();
        if jump {
            assert!(p.tick > prev);
        } else {
            assert_eq!(p.tick, prev + 1);
        }
    }
    assert_eq!(p.tick, until);
    assert_eq!(p.cursor, Some(rows.len() - 1));
    p.go_to_next_checkpoint(&mut c);
    p.process(&mut c);
    c.process_events();
    assert_eq!(p.tick, until);
    assert_eq!(p.cursor, Some(rows.len() - 1));
    c
}

fn schedule(client: &mut Client, tick: u32, shot: Vec<Event>) -> Vec<(u32, u32)> {
    let mut deaths = Vec::new();
    for event in shot {
        if let Event::LifeQueuedDeath(q) = &event {
            assert!(q.tick > tick + 60);
            deaths.push((q.entity_id, q.tick));
        }
        inject(client, tick, event);
    }
    deaths
}

fn settle(
    room: &mut OfflineMatch,
    client: &mut Client,
    from: u32,
    until: u32,
    queued: &[(u32, u32)],
) {
    let mut confirmed = Vec::new();
    for t in (from + 1)..until {
        for ev in advance(room, client, t) {
            let Event::LifeInfo(ge::LifeInfoEvent {
                entity_id,
                alive: false,
            }) = ev
            else {
                panic!("unexpected confirmation {ev:?}");
            };
            confirmed.push((entity_id, t));
        }
    }
    assert_eq!(confirmed, queued);
}

fn check_deaths(rows: &[EventInfo], queued: &[(u32, u32)]) {
    let deaths: Vec<_> = rows
        .iter()
        .filter_map(|e| match &e.event {
            Event::LifeInfo(l) if !l.alive => Some((l.entity_id, e.tick)),
            _ => None,
        })
        .collect();
    // Our controlled sequence includes both the local event and its confirmation.
    let expected: Vec<_> = queued.iter().flat_map(|&death| [death, death]).collect();
    assert_eq!(deaths, expected);
}

#[test]
fn cross_round_removal_changes_round2_settlement_and_roundtrips_through_replay_player() {
    for remove in [true, false] {
        let (mut room, mut c) = setup(true);
        let shot = fire(&mut room, 0);
        let hole = shot
            .iter()
            .find_map(|event| match event {
                Event::QueueDestroyObstacle(h) => Some(h.clone()),
                _ => None,
            })
            .unwrap();
        assert_eq!(hole.radius, 0.50);
        assert!(hole.pos_x.abs() <= RADIUS);
        assert!(START < hole.tick && hole.tick < 361);
        assert!(schedule(&mut c, START, shot).is_empty());
        let crater = Event::DestroyObstacle(ge::DestroyObstacleEvent {
            pos_x: hole.pos_x,
            pos_y: hole.pos_y,
            radius: hole.radius,
        });
        let removed = Event::EntityRemoved(ge::EntityRemovedEvent { entity_id: 201 });
        let unteam = Event::RemoveTeam(ge::RemoveTeamEvent { entity_id: 201 });
        for t in (START + 1)..=400 {
            let due = advance(&mut room, &mut c, t);
            if t == hole.tick {
                assert_eq!(due, [crater.clone()]);
                assert!(!solid(&c));
            } else {
                assert!(due.is_empty());
            }
            if t == 361 {
                inject(&mut c, t, state(State::WaitingForFunctions));
            }
            if t == 380 && remove {
                room.handle_entity_removed(201);
                inject(&mut c, t, removed.clone());
                inject(&mut c, t, unteam.clone());
            }
        }
        let queued = schedule(&mut c, 400, fire(&mut room, 5000));
        let ids: Vec<_> = queued.iter().map(|x| x.0).collect();
        assert_eq!(ids, if remove { vec![202] } else { vec![201, 202] });
        settle(&mut room, &mut c, 400, 801, &queued);
        let rows = save(&mut c, Some(801));
        check_deaths(&rows, &queued);
        let holes: Vec<_> = rows
            .iter()
            .filter(|e| matches!(e.event, Event::DestroyObstacle(_)))
            .collect();
        assert_eq!(holes.len(), 2);
        assert_eq!(holes[0], holes[1]);
        assert_eq!(holes[0].tick, hole.tick);
        assert_eq!(holes[0].event, crater);
        let at_removal: Vec<_> = rows
            .iter()
            .filter(|e| matches!(e.event, Event::EntityRemoved(_) | Event::RemoveTeam(_)))
            .map(|e| (e.tick, e.event.clone()))
            .collect();
        assert_eq!(
            at_removal,
            if remove {
                vec![(380, removed), (380, unteam)]
            } else {
                vec![]
            }
        );
        for jump in [false, true] {
            let client = playback(&rows, jump, true, 801);
            let life = client.get_module::<GraphwarLifeManager>();
            assert_eq!(life.borrow().get_alive(101), Some(true));
            assert_eq!(
                life.borrow().get_alive(201),
                if remove { None } else { Some(false) }
            );
            assert_eq!(life.borrow().get_alive(202), Some(false));
            let team = client.get_module::<GraphwarTeamManager>();
            assert_eq!(
                team.borrow().get_team(201),
                if remove {
                    None
                } else {
                    Some(GraphwarTeam::Team2)
                }
            );
            assert!(!solid(&client));
            expect_state(&client, State::EndingGame, TEAM1);
        }
    }
}

fn sync_recording(cut: bool) -> Vec<EventInfo> {
    let (mut room, mut c) = setup(true);
    let mut reached_sync = false;
    for ev in fire(&mut room, 0) {
        let tick = if reached_sync { START + 2 } else { START };
        let last = ev == state(State::SynchronizingResults);
        inject(&mut c, tick, ev);
        if last {
            reached_sync = true;
            if cut {
                break;
            }
        }
    }
    assert!(reached_sync);
    save(&mut c, None)
}

#[test]
fn sync_tail_truncation_preserves_points_without_activation_or_winner() {
    let cut = sync_recording(true);
    let continued = sync_recording(false);
    assert!(continued.starts_with(&cut));
    assert_eq!(
        cut.last().unwrap().event,
        state(State::SynchronizingResults)
    );
    assert!(!cut
        .iter()
        .any(|e| matches!(e.event, Event::FunctionActive(_))));
    assert_eq!(
        cut.iter()
            .filter(|r| matches!(r.event, Event::FunctionPoints(_)))
            .count(),
        1
    );
    assert_eq!(continued.last().unwrap().tick, START + 2);
    let mut expected = None;
    for (rows, until, active, phase) in [
        (&cut, START, None, State::SynchronizingResults),
        (
            &continued,
            explosion_checkpoint(&continued),
            Some(START + 60),
            State::ExecutingResults,
        ),
    ] {
        for jump in [false, true] {
            let c = playback(rows, jump, true, until);
            expect_state(&c, phase, None);
            let fm = c.get_module::<GraphwarFunctionManager>();
            let data = fm.borrow().get_data();
            let data = data.lock().unwrap();
            let points = data.get_function_points(101).unwrap();
            let bits: Vec<_> = points
                .iter()
                .map(|p| (p.x.to_bits(), p.y.to_bits()))
                .collect();
            assert!(points.len() > 100 && points.last().unwrap().x.abs() <= RADIUS);
            assert_eq!(data.get_function_active_tick(101), active);
            drop(data);
            if let Some(reference) = &expected {
                assert_eq!(reference, &bits);
            } else {
                expected = Some(bits);
            }
            let ids = if active.is_some() { vec![101] } else { vec![] };
            assert_eq!(fm.borrow().get_active_functions_on_tick(START + 61), ids);
            assert_eq!(
                fm.borrow().get_active_functions_on_tick_no_fade(START + 61),
                ids
            );
        }
    }
}

fn execution_recording(cut: bool) -> (Vec<EventInfo>, Vec<(u32, u32)>) {
    let (mut room, mut c) = setup(false);
    let deaths = schedule(&mut c, START, fire(&mut room, 0));
    assert_eq!(deaths.iter().map(|x| x.0).collect::<Vec<_>>(), [201, 202]);
    let end = deaths[0].1 + 121;
    if cut {
        (save(&mut c, None), deaths)
    } else {
        settle(&mut room, &mut c, START, end, &deaths);
        (save(&mut c, Some(end)), deaths)
    }
}

#[test]
fn execution_tail_truncation_stops_cleanly_before_queued_death_and_ending() {
    let (cut, deaths) = execution_recording(true);
    let (full, other) = execution_recording(false);
    assert_eq!(deaths, other);
    assert!(full.starts_with(&cut));
    assert_eq!(cut.last().unwrap().event, state(State::ExecutingResults));
    assert_eq!(cut.last().unwrap().tick, START);
    assert!(!cut.iter().any(
        |e| matches!(e.event, Event::LifeQueuedDeath(_)) || e.event == state(State::EndingGame)
    ));
    check_deaths(&cut, &[]);
    check_deaths(&full, &deaths);
    let end = explosion_checkpoint(&cut);
    assert!(end > deaths[1].1);
    let player = GraphwarReplayPlayer::new(cut.clone());
    assert_eq!(player.checkpoints, [START, end]);
    assert_eq!(player.clip_checkpoints, [10, START]);
    for jump in [false, true] {
        let c = playback(&cut, jump, false, end);
        expect_state(&c, State::ExecutingResults, None);
        let life = c.get_module::<GraphwarLifeManager>();
        for id in [201, 202] {
            assert_eq!(life.borrow().get_alive(id), Some(true));
            assert_eq!(life.borrow().get_death_tick(id), None);
        }
        let c = playback(&full, jump, false, full.last().unwrap().tick);
        expect_state(&c, State::EndingGame, TEAM1);
        let life = c.get_module::<GraphwarLifeManager>();
        for id in [201, 202] {
            assert_eq!(life.borrow().get_alive(id), Some(false));
        }
    }
}

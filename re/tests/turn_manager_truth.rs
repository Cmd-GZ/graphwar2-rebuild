//! Native turn observations from turn_manager_oracle.py, turn_lists.py and turn_shuffle.py.

use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_life_manager::LifeState;
use gw2_rebuild::graphwar_mode_manager::{GraphwarModeManager, TimeMode};
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_team_manager::GraphwarTeam;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::{GraphwarTurnData, GraphwarTurnManager, TurnMode};
use serde::Deserialize;
use std::{cell::RefCell, collections::BTreeMap, rc::Rc};

type Shared<T> = Rc<RefCell<T>>;
type Events = Vec<Vec<u32>>;

#[derive(Deserialize)]
struct State {
    order: Vec<u32>,
    current: usize,
    entries: Vec<(u32, Vec<u32>, usize)>,
}

impl State {
    fn verify(&self, data: &GraphwarTurnData) {
        assert_eq!(data.rotation.ids, self.order);
        assert_eq!(data.rotation.current, self.current);
        assert_eq!(data.players.len(), self.entries.len());
        for (pid, soldiers, index) in &self.entries {
            let entry = &data.players[pid];
            assert_eq!(entry.ids, *soldiers);
            assert_eq!(entry.current, *index);
        }
    }

    // RandomState changes bucket order. Preserve the entire search sequence for each player.
    fn per_player(&self, ids: &[u32]) -> BTreeMap<u32, Vec<u32>> {
        let mut result = BTreeMap::new();
        for &id in ids {
            let owner = self
                .entries
                .iter()
                .find(|(_, s, _)| s.contains(&id))
                .unwrap()
                .0;
            result.entry(owner).or_insert_with(Vec::new).push(id);
        }
        result
    }
}

#[derive(Deserialize)]
struct Step {
    tick: u32,
    time: usize,
    before: State,
    checks: Vec<u32>,
    events: Events,
    after: State,
    current: [Vec<u32>; 2],
    timer: [u32; 2],
    #[serde(default)]
    words: Vec<u32>,
    #[serde(default)]
    reads: Option<[Vec<u32>; 2]>,
}

#[derive(Deserialize)]
#[serde(untagged)]
enum Case {
    Connection {
        mode: u8,
        orders: Vec<Events>,
    },
    Deadline {
        flag: u32,
        tick: u32,
        events: Events,
    },
    Rotation {
        mode: u8,
        roster: Vec<(u32, u32)>,
        alive: Vec<u32>,
        dead: Vec<u32>,
        removed: Vec<u32>,
        connect: Events,
        steps: Vec<Step>,
    },
}

#[derive(Deserialize)]
struct Opening {
    players: Vec<u32>,
    teams: Vec<(u32, u8)>,
    soldiers: Vec<(u32, u32)>,
    soldier_ids: Vec<u32>,
    mode: u8,
    steps: Vec<Step>,
}

fn payload(e: &GraphwarEvent) -> Vec<u32> {
    use GraphwarEvent::*;
    match e {
        TurnInfo(ge::TurnInfoEvent {
            player_id,
            soldier_id,
        }) => vec![43, *player_id, *soldier_id],
        AxisModeInfo(ge::AxisModeInfoEvent { axis_mode }) => vec![45, *axis_mode as u32],
        FunctionModeInfo(ge::FunctionModeInfoEvent { function_mode }) => {
            vec![46, *function_mode as u32]
        }
        TurnModeInfo(ge::TurnModeInfoEvent { turn_mode }) => vec![47, *turn_mode as u32],
        TimeModeInfo(ge::TimeModeInfoEvent { time_mode }) => vec![48, *time_mode as u32],
        EndOfTurnInfo(ge::EndOfTurnInfoEvent {
            end_of_turn_tick,
            time_mode,
        }) => vec![
            49,
            *end_of_turn_tick,
            *time_mode as u32,
        ],
        _ => vec![u32::from(e.wire_tag())],
    }
}

struct Rig {
    container: Shared<GraphwarModuleContainer>,
    handler: GraphwarEventHandler,
    queue: Shared<GraphwarEventQueue>,
    turns: Shared<GraphwarTurnManager>,
    modes: Shared<GraphwarModeManager>,
    life: Shared<LifeState>,
    tick: Shared<GraphwarTickHandler>,
}

impl Rig {
    fn new() -> Self {
        let container = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let turns =
            GraphwarTurnManager::new(&mut handler, queue.clone(), Rc::downgrade(&container));
        let modes =
            GraphwarModeManager::new(&mut handler, queue.clone(), Rc::downgrade(&container));
        let life = Rc::new(RefCell::new(LifeState::default()));
        let tick = Rc::new(RefCell::new(GraphwarTickHandler::default()));
        container.borrow_mut().add_module(modes.clone());
        container.borrow_mut().add_module(turns.clone());
        container.borrow_mut().add_module(life.clone());
        container.borrow_mut().add_module(tick.clone());
        Self {
            container,
            handler,
            queue,
            turns,
            modes,
            life,
            tick,
        }
    }

    fn drain(&self) -> Events {
        self.queue
            .borrow_mut()
            .drain_entries()
            .iter()
            .map(payload)
            .collect()
    }

    fn connect(&mut self) -> Events {
        let seen = Rc::new(RefCell::new(Vec::new()));
        for event in [
            "new_connection_event",
            "turn_mode_info_event",
            "axis_mode_info_event",
            "function_mode_info_event",
            "time_mode_info_event",
            "turn_info_event",
            "end_of_turn_info_event",
        ] {
            let out = seen.clone();
            self.handler.subscribe_to_event(
                event,
                Box::new(move |e| out.borrow_mut().push(payload(e))),
            );
        }
        self.queue
            .borrow_mut()
            .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 501 }));
        self.handler.process_events();
        Rc::unwrap_or_clone(seen).into_inner()
    }

    fn advance(&self, step: &Step) {
        self.tick.borrow_mut().current_tick = step.tick;
        self.modes
            .borrow_mut()
            .set_time_mode(TimeMode::ALL[step.time]);
        assert_eq!(self.drain(), [vec![48, step.time as u32]]);
        let mut turns = self.turns.borrow_mut();
        let (bucket_order, simultaneous) = {
            let data = turns.data.lock().unwrap();
            step.before.verify(&data);
            let mut probe = GraphwarTurnData {
                rotation: data.rotation.clone(),
                mode: data.mode,
                players: data.players.clone(),
                ..Default::default()
            };
            let mut checks = Vec::new();
            probe.rotate(
                |sid| {
                    checks.push(sid);
                    self.life.borrow().get_alive(sid) == Some(true)
                },
                |_, _| {},
            );
            let simultaneous = data.mode == TurnMode::SimultaneousTurns;
            if simultaneous {
                assert_eq!(
                    step.before.per_player(&checks),
                    step.before.per_player(&step.checks)
                );
            } else {
                assert_eq!(checks, step.checks);
            }
            (
                data.players.keys().copied().collect::<Vec<_>>(),
                simultaneous,
            )
        };

        turns.next_turn();
        let mut actual = self.drain();
        let mut expected: Vec<_> = step
            .events
            .iter()
            .filter(|e| matches!(e[0], 43 | 49))
            .cloned()
            .collect();
        let mut pids = turns.get_current_turn_players();
        let mut sids = turns.get_current_turn_soldiers();
        let [mut ref_pids, mut ref_sids] = step.current.clone();
        let data = turns.data.lock().unwrap();
        step.after.verify(&data);
        assert_eq!([data.end_of_turn_tick.flag, data.end_of_turn_tick.tick], step.timer);
        if simultaneous {
            let ids: Vec<_> = actual.iter().filter(|e| e[0] == 43).map(|e| e[1]).collect();
            assert_eq!(ids, bucket_order);
            let len = ids.len();
            assert_eq!(actual.last().unwrap()[0], 49);
            assert_eq!(expected.last().unwrap()[0], 49);
            actual[..len].sort();
            expected[..len].sort();
            assert_eq!(pids, data.players.keys().copied().collect::<Vec<_>>());
            let sort_pairs = |p: &mut Vec<u32>, s: &mut Vec<u32>| {
                assert_eq!(p.len(), s.len());
                let mut pairs = p.iter().copied().zip(s.iter().copied()).collect::<Vec<_>>();
                pairs.sort_unstable();
                (*p, *s) = pairs.into_iter().unzip();
            };
            sort_pairs(&mut pids, &mut sids);
            sort_pairs(&mut ref_pids, &mut ref_sids);
        }
        assert_eq!(actual, expected);
        assert_eq!([pids, sids], [ref_pids, ref_sids]);
    }
}

#[test]
fn turn_lists_keep_empty_players_and_skip_their_soldiers() {
    use gw2_rebuild::graphwar_turn_manager::TurnHolder;

    #[derive(Deserialize)]
    struct Lists {
        players: (usize, Vec<u32>),
        soldiers: (usize, Vec<u32>),
    }
    #[derive(Deserialize)]
    struct Case {
        state: State,
        results: [Lists; 2],
    }

    let rows = include_str!("../fixtures/turn_lists_truth.jsonl");
    assert_eq!(rows.lines().count(), 28);
    for (index, line) in rows.lines().enumerate() {
        let Case { state, results } = serde_json::from_str(line).unwrap();
        let rig = Rig::new();
        let turns = rig.turns.borrow();
        let mut data = GraphwarTurnData::new();
        for &(pid, _, _) in &state.entries {
            data.players.insert(pid, TurnHolder::default());
        }
        // Relabel players in native bucket order without sorting either result.
        let players: BTreeMap<_, _> = state
            .entries
            .iter()
            .map(|e| e.0)
            .zip(data.players.keys().copied())
            .collect();
        let rename = |id: &u32| players.get(id).copied().unwrap_or(*id);
        data.rotation.ids = state.order.iter().map(rename).collect();
        data.rotation.current = state.current;
        for (id, soldiers, current) in state.entries {
            *data.players.get_mut(&rename(&id)).unwrap() = TurnHolder { ids: soldiers, current };
        }
        *turns.data.lock().unwrap() = data;
        for (mode, lists) in results.into_iter().enumerate() {
            turns.data.lock().unwrap().mode = TurnMode::from_byte(mode as u8);
            let pids = turns.get_current_turn_players();
            let sids = turns.get_current_turn_soldiers();
            let expected: Vec<_> = lists.players.1.iter().map(rename).collect();
            assert_eq!(pids, expected, "players {index}/{mode}");
            assert_eq!(sids, lists.soldiers.1, "soldiers {index}/{mode}");
            assert_eq!(pids.capacity(), lists.players.0, "players {index}/{mode}");
            assert_eq!(sids.capacity(), lists.soldiers.0, "soldiers {index}/{mode}");
        }
    }
}

#[test]
fn linux_turn_events_and_timer_words() {
    for line in include_str!("../fixtures/turn_manager_truth.jsonl").lines() {
        let mut rig = Rig::new();
        match serde_json::from_str::<Case>(line).unwrap() {
            Case::Connection { mode, orders } => {
                rig.turns
                    .borrow_mut()
                    .set_turn_mode(TurnMode::from_byte(mode));
                rig.drain();
                assert!(orders.contains(&rig.connect()));
            }
            Case::Deadline { flag, tick, events } => {
                rig.turns.borrow_mut().set_end_of_turn_tick((flag, tick).into());
                let tm = rig.turns.borrow();
                let data = tm.data.lock().unwrap();
                assert_eq!([data.end_of_turn_tick.flag, data.end_of_turn_tick.tick], [flag, tick]);
                assert_eq!(rig.drain(), events);
            }
            Case::Rotation {
                mode,
                roster,
                alive,
                dead,
                removed,
                connect,
                steps,
            } => {
                let mut expected = Vec::new();
                for (pid, sid) in roster {
                    rig.turns.borrow_mut().set_turn(pid, sid);
                    expected.push(vec![43, pid, sid]);
                }
                rig.turns
                    .borrow_mut()
                    .set_turn_mode(TurnMode::from_byte(mode));
                expected.push(vec![47, u32::from(mode)]);
                assert_eq!(rig.drain(), expected);
                for sid in alive {
                    rig.life.borrow_mut().set_alive(sid, true, None);
                }
                for sid in dead {
                    rig.life.borrow_mut().set_alive(sid, false, None);
                }
                for entity_id in removed {
                    // The same event reaches LifeManager in the original container. Removing a
                    // soldier clears its life entry without erasing that id from the rotation.
                    rig.life.borrow_mut().handle_entity_removed_event(
                        &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }),
                    );

                    rig.queue
                        .borrow_mut()
                        .add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }));
                    rig.handler.process_events();
                }
                // Subscription maps use a per-process key. Ignore only inter-manager order and
                // the separate LifeInfo replay. Both legal callback orders are checked above.
                let normalize = |events: Events| {
                    let mut filtered: Events = events.into_iter().filter(|e| e[0] != 27).collect();
                    if filtered.last().unwrap()[0] == 47 {
                        filtered[1..].rotate_right(1);
                    }
                    filtered
                };
                assert_eq!(normalize(rig.connect()), normalize(connect));
                for step in steps {
                    rig.advance(&step);
                }
            }
        }
    }
}

// A fresh Rust RandomState changes both managers' bucket orders. Relabel the
// fixture's IDs by rank in those two orders before the first call. Do not
// reorder the expected turns, move the soldier cursors or rewrite RNG draws.
fn relabel(step: &mut Step, players: &BTreeMap<u32, u32>, soldiers: &BTreeMap<u32, u32>) {
    for state in [&mut step.before, &mut step.after] {
        for pid in &mut state.order {
            *pid = players[pid];
        }
        for (pid, sids, _) in &mut state.entries {
            *pid = players[pid];
            for sid in sids {
                *sid = soldiers[sid];
            }
        }
    }
    for pid in &mut step.current[0] {
        *pid = players[pid];
    }
    for sid in step.current[1].iter_mut().chain(&mut step.checks) {
        *sid = soldiers[sid];
    }
    for e in &mut step.events {
        if e[0] == 43 {
            e[1] = players[&e[1]];
            if e[2] != 0 {
                e[2] = soldiers[&e[2]];
            }
        }
    }
}

#[test]
fn linux_opening_rounds_with_original_bucket_order_and_random_words() {
    use gw2_rebuild::_scaffold::server_scope::ServerScope;
    use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
    use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
    use gw2_rebuild::graphwar_team_manager::GraphwarTeamManager;

    let openings = include_str!("../fixtures/turn_start_truth.jsonl")
        .lines()
        .chain(include_str!("../fixtures/turn_initialization_truth.jsonl").lines())
        .chain(include_str!("../fixtures/turn_empty_start_truth.jsonl").lines())
        .chain(include_str!("../fixtures/turn_shuffle_truth.jsonl").lines());
    let mut swaps = 0;
    for line in openings {
        let case: Opening = serde_json::from_str(line).unwrap();
        let rig = Rig::new();
        let mut pm = GraphwarPlayerManager::default();
        pm.players
            .extend(case.players.iter().map(|&id| (id, id + 20)));
        let mut players: BTreeMap<_, _> = case
            .players
            .iter()
            .copied()
            .zip(pm.players.keys().copied())
            .collect();
        let pm = Rc::new(RefCell::new(pm));
        let mut teams = GraphwarTeamManager::default();
        for &(pid, team) in &case.teams {
            teams.add_to_team(
                players[&pid],
                match team {
                    0 => GraphwarTeam::Team1,
                    1 => GraphwarTeam::Team2,
                    _ => unreachable!(),
                },
            );
        }
        let mut owners = SoldierTable::default();
        for &sid in &case.soldier_ids {
            owners.set_silent(sid, 0);
            rig.life.borrow_mut().set_alive(sid, true, None);
        }
        let soldiers: BTreeMap<_, _> = case
            .soldier_ids
            .iter()
            .copied()
            .zip(owners.get_soldiers_from_owner(0))
            .collect();
        for &(sid, pid) in &case.soldiers {
            // The controlled replacement can introduce a previously absent owner.
            let owner = *players.entry(pid).or_insert(pid);
            owners.set_silent(soldiers[&sid], owner);
        }
        {
            let mut modules = rig.container.borrow_mut();
            modules.add_module(pm.clone());
            modules.add_module(Rc::new(RefCell::new(teams)));
            modules.add_module(Rc::new(RefCell::new(owners)));
        }
        rig.turns
            .borrow_mut()
            .set_turn_mode(TurnMode::from_byte(case.mode));
        assert_eq!(rig.drain(), [vec![47, case.mode as u32]]);
        for mut step in case.steps {
            relabel(&mut step, &players, &soldiers);
            let source = Rc::new(RefCell::new(step.words.clone().into_iter()));
            let words = source.clone();
            let mut turns = rig.turns.borrow_mut();
            let data = turns.data.clone();
            let observed = pm.clone();
            let scope = ServerScope::with_turn_words(&rig.queue, move || {
                assert!(observed.try_borrow_mut().is_ok());
                let mut words = words.borrow_mut();
                // Only the last two words, which encode the rotation, are drawn under lock.
                assert_eq!(data.try_lock().is_ok(), words.len() > 2);
                words.next().expect("RNG overrun")
            });
            scope.during(|| turns.initialize_players_turns());
            assert_eq!(source.borrow_mut().next(), None, "RNG underrun");
            if let Some([first, second]) = &step.reads {
                assert_eq!(*first, case.players);
                if first != second {
                    swaps += 1;
                    let mut pm = pm.borrow_mut();
                    pm.players.clear();
                    for pid in second {
                        pm.players.insert(players[pid], players[pid] + 20);
                    }
                }
            }
            turns.initialize_soldiers_turns();
            drop(turns);
            rig.advance(&step);
        }
    }
    assert_eq!(swaps, 2);
}

#[test]
fn nested_turn_draws_do_not_replace_the_enclosing_room_stream() {
    use gw2_rebuild::_scaffold::{rng::ChaCha12, server_scope::ServerScope};
    use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
    use gw2_rebuild::graphwar_team_manager::GraphwarTeamManager;

    let rig = Rig::new();
    let pm = Rc::new(RefCell::new(GraphwarPlayerManager::default()));
    pm.borrow_mut().players.extend([(1, 21), (2, 22)]);
    let mut teams = GraphwarTeamManager::default();
    teams.add_to_team(1, GraphwarTeam::Team1);
    teams.add_to_team(2, GraphwarTeam::Team2);
    rig.container.borrow_mut().add_module(pm.clone());
    rig.container.borrow_mut().add_module(Rc::new(RefCell::new(teams)));

    let rng = Rc::new(RefCell::new(ChaCha12::from_seed(&[7; 32])));
    let mut expected = ChaCha12::from_seed(&[7; 32]);
    ServerScope::new(&rig.queue, rng.clone()).during(|| {
        // Missing team assignments are checked by the bounded instruction probe.
        let mut turns = rig.turns.borrow_mut();
        ServerScope::with_turn_words(&rig.queue, || 0).during(|| turns.initialize_players_turns());
        assert_eq!(turns.data.lock().unwrap().rotation.ids, [1, 2]);
        pm.borrow_mut().players.remove(&1);
        turns.initialize_players_turns();
        expected.next_u64();
        assert_eq!(rng.borrow_mut().next_u32(), expected.next_u32());
    });
}

#[test]
fn server_start_publishes_native_prefix_once_without_flushing_the_callers_buffer() {
    use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
    use gw2_rebuild::_scaffold::remote::ModuleContainerClientRemoteHost;
    use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
    use gw2_rebuild::graphwar_team_manager::GraphwarTeamManager;

    let case = include_str!("../fixtures/turn_start_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str::<Opening>(line).unwrap())
        .find(|case| case.players == [121] && case.soldier_ids == [9001])
        .unwrap();
    let (container, mut host) = ModuleContainerClientRemoteHost::with_live_server_modules();
    let modules = container.borrow();
    let q = host.event_queue().clone();
    modules
        .get_module::<GraphwarPlayerManager>()
        .unwrap()
        .borrow_mut()
        .add_player(121, 141);
    modules
        .get_module::<GraphwarTeamManager>()
        .unwrap()
        .borrow_mut()
        .add_to_team(121, GraphwarTeam::Team2);
    modules
        .get_module::<SoldierTable>()
        .unwrap()
        .borrow_mut()
        .add_soldier(9001, 121);
    for (i, step) in case.steps.iter().enumerate() {
        modules
            .get_module::<GraphwarTickHandler>()
            .unwrap()
            .borrow_mut()
            .current_tick = step.tick;
        modules
            .get_module::<GraphwarModeManager>()
            .unwrap()
            .borrow_mut()
            .set_time_mode(TimeMode::ALL[step.time]);
        q.borrow_mut().drain_entries();
        let staged = i == 1;
        q.borrow_mut().set_buffering(staged);
        if staged {
            q.borrow_mut().add_event(GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}));
        }
        host.execute_start_game();
        assert_eq!(host.game_state_manager().borrow().pending_fire, step.current[1]);
        let end = step.events.iter().position(|e| e[0] == 30).unwrap();
        // Events after GameStateInfo come from the native new-connection callbacks.
        if staged {
            assert!(q.borrow().is_buffering());
            assert_eq!(q.borrow().len(), 0);
            assert_eq!(q.borrow().staged_len(), end + 2);
            q.borrow_mut().send_buffer();
            assert_eq!(
                q.borrow_mut().get_event(),
                Some(GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}))
            );
        }
        let events = q.borrow_mut().drain_entries();
        assert_eq!(
            events.iter().map(payload).collect::<Events>(),
            step.events[..=end]
        );
        assert!(events.iter().all(|event| event.serialize().is_some()));
    }
}

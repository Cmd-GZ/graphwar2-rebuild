//! Native 0x499740 using a full room, through the last queued GameStateInfo.
//! Compare the already dispatched messages separately from events that are
//! still pending when the original call returns.

#[path = "support/server_io.rs"]
mod server_io;

use gw2_rebuild::_scaffold::{id_probe::IdProbe, rng::ChaCha12};
use gw2_rebuild::graphwar_effect_manager::EffectType;
use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use gw2_rebuild::graphwar_event_queue::QueuedEvent;
use gw2_rebuild::graphwar_game_server::GameServerData;
use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
use gw2_rebuild::graphwar_level_manager::{GraphwarLevelManager, SETUPS, LEVELS};
use gw2_rebuild::graphwar_life_manager::{LifeState, Status};
use gw2_rebuild::graphwar_mode_manager::{GraphwarModeManager, TimeMode};
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_remote_event_handler::queued_event_to_graphwar_event;
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, TeamTable};
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::TurnManager;
use gw2_rebuild::turnstate::GameState;
use serde_json::{Value, json};
use server_io::Listener;
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;

fn rows() -> impl Iterator<Item = Value> {
    include_str!("../fixtures/campaign_open_truth.jsonl")
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
}

fn number(v: &Value) -> u32 {
    v.as_u64().unwrap().try_into().unwrap()
}

struct Room {
    data: GameServerData,
    listener: Listener,
    rng: Rc<RefCell<ChaCha12>>,
    ids: IdProbe,
}

impl Room {
    fn empty() -> Self {
        let ids = IdProbe::install(1);
        let mut data = GameServerData::new(
            Rc::new(RefCell::new(GraphwarModuleContainer::new())),
            Default::default(),
            Default::default(),
        );
        data.default_name = "Graphwar Game".into();
        let listener = Listener::default();
        let seed = std::array::from_fn(|i| i as u8);
        let rng = Rc::new(RefCell::new(ChaCha12::from_seed(&seed)));
        data.assemble(listener.clone(), false, rng.clone(), Rc::default());
        data.event_handler.process_events();
        assert_eq!(ids.cursor(), 89);
        Self {
            data,
            listener,
            rng,
            ids,
        }
    }

    fn module<M: 'static>(&self) -> Rc<RefCell<M>> {
        self.data.modules.borrow().get_module().unwrap()
    }

    // Select a natural RandomState with the same sequence of teams as the
    // ELF. Use a clone before any player is added. Within each team the ID
    // order is normalized afterwards, so at most C(10,5) patterns matter.
    fn for_roster(row: &Value) -> Self {
        let Some(level) = row["level"].as_u64() else {
            return Self::empty();
        };
        let cfg = SETUPS[level as usize];
        let order: Vec<u32> = serde_json::from_value(row["roster"][0].clone()).unwrap();
        let bot = 91 + cfg.soldiers;
        for _ in 0..65536 {
            let room = Self::empty();
            let mut trial = room.module::<SoldierTable>().borrow().clone();
            for id in 91..91 + cfg.soldiers.max(2) {
                trial.set_silent(id, 0);
            }
            if cfg.bot.is_some() {
                for id in bot + 1..bot + 1 + cfg.soldiers {
                    trial.set_silent(id, 0);
                }
            }
            let trial = trial.get_soldiers_from_owner(0);
            let matches = if cfg.soldiers == 1 {
                trial[0] == order[0]
            } else {
                trial
                    .iter()
                    .map(|id| *id > bot)
                    .eq(order.iter().map(|id| *id > bot))
            };
            if matches {
                return room;
            }
        }
        panic!("no matching team order for level {level}")
    }

    fn receive(&mut self, current_tick: u32, request: &[u8]) {
        let mut data = (request.len() as u16).to_be_bytes().to_vec();
        data.extend_from_slice(request);
        self.listener
            .0
            .borrow_mut()
            .input
            .insert(8, Some(data.into()));
        self.module::<GraphwarTickHandler>()
            .borrow_mut()
            .set_tick(current_tick);
        self.data
            .event_queue
            .borrow_mut()
            .add_event(QueuedEvent::TickEvent { current_tick });
        self.data.event_handler.process_events();
        self.listener.0.borrow_mut().output.clear();
    }

    fn connect(&mut self, player: bool) {
        self.listener
            .0
            .borrow_mut()
            .accept
            .push_back((8, "192.0.2.1".parse().unwrap()));
        self.receive(
            1,
            br#"{"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}"#,
        );
        assert_eq!(self.ids.cursor(), 90);
        if player {
            self.receive(2, br#"{"NewPlayerRequest":{"connection_id":89}}"#);
            assert_eq!(self.ids.cursor(), 93);
        }
    }

    fn setup(&mut self, key: &str, owner: u32) -> bool {
        GraphwarLevelManager::setup_level(
            key,
            owner,
            &self.data.modules,
            &self.data.event_queue,
            &mut self.data.event_handler,
            &mut self.rng.borrow_mut(),
        )
    }

    fn written(&self) -> Vec<Value> {
        let io = self.listener.0.borrow();
        let mut buf = io.output.get(&8).map(Vec::as_slice).unwrap_or_default();
        let mut decoded = Vec::new();
        while !buf.is_empty() {
            let n = u16::from_be_bytes(buf[..2].try_into().unwrap()) as usize;
            decoded.push(serde_json::from_slice(&buf[2..2 + n]).unwrap());
            buf = &buf[2 + n..];
        }
        decoded
    }
}

fn check_room(room: &Room, row: &Value, index: usize) -> HashMap<u32, u32> {
    let cfg = SETUPS[index];
    let gsm = room.module::<GraphwarGameStateManager>();
    let gsm = gsm.borrow();
    assert_eq!(gsm.game_name, format!("Level {index}"));
    assert_eq!(gsm.game_state(), GameState::WaitingForFunctions);
    assert_eq!(gsm.reset_targets_on_partial_hit, row["reset"]);
    assert_eq!(gsm.turn_limit_opt(), cfg.turn_limit);
    let modes = room.module::<GraphwarModeManager>();
    let modes = modes.borrow();
    assert_eq!(modes.time_mode, TimeMode::TimerInf);
    assert_eq!(modes.axis_mode, LEVELS[index].modes.axis);
    assert_eq!(modes.function_mode, LEVELS[index].modes.function);
    assert_eq!(
        room.module::<TurnManager>().borrow().get_turn_mode(),
        LEVELS[index].modes.turns
    );

    let soldiers = room.module::<SoldierTable>();
    let soldiers = soldiers.borrow();
    let teams = room.module::<TeamTable>();
    let teams = teams.borrow();
    let life = room.module::<LifeState>();
    let life = life.borrow();
    let effects = room.module::<GraphwarEntityEffectManager>();
    let effects = effects.borrow();
    let players = room.module::<GraphwarPlayerManager>();
    let players = players.borrow();
    let mut map = HashMap::new();
    let bot = 91 + cfg.soldiers;
    assert_eq!(players.len(), 1 + usize::from(cfg.bot.is_some()));
    for (id, side) in [(90, GraphwarTeam::Team1), (bot, GraphwarTeam::Team2)] {
        if id == bot && cfg.bot.is_none() {
            continue;
        }
        assert_eq!(players.connection_of(id), Some(89));
        let ids = soldiers.get_soldiers_from_owner(id);
        assert_eq!(ids.len(), cfg.soldiers as usize);
        let expected = row["roster"][0]
            .as_array()
            .unwrap()
            .iter()
            .map(number)
            .filter(|&sid| (sid > bot) == (id == bot))
            .collect::<Vec<_>>();
        assert_eq!(ids.len(), expected.len());
        for (sid, expected) in ids.into_iter().zip(expected) {
            assert_eq!(teams.get_team(sid), Some(side));
            assert_eq!(life.status(sid), Some(Status::Alive));
            assert_eq!(effects.get_entity_effect(sid), Some(EffectType::Death));
            map.insert(sid, expected);
        }
    }
    let targets = room.module::<GraphwarTargetManager>();
    let targets = targets.borrow();
    assert_eq!(targets.len(), cfg.targets as usize);
    let expected = row["roster"][1].as_array().unwrap();
    assert_eq!(expected.len(), targets.len());
    for (tid, want) in targets.targets().zip(expected) {
        assert_eq!(teams.get_team(tid), Some(GraphwarTeam::Team2));
        assert_eq!(life.status(tid), Some(Status::Alive));
        assert_eq!(effects.get_entity_effect(tid), Some(EffectType::Spark));
        map.insert(tid, number(want));
    }
    map
}

fn payload(entry: &QueuedEvent, map: &HashMap<u32, u32>) -> Value {
    let bytes = queued_event_to_graphwar_event(entry)
        .unwrap()
        .serialize()
        .unwrap();
    let mut v: Value = serde_json::from_slice(&bytes).unwrap();
    for (tag, key) in [
        ("PosInfo", "entity_id"),
        ("LifeInfo", "entity_id"),
        ("FunctionInfo", "owner_id"),
        ("TurnInfo", "soldier_id"),
    ] {
        if let Some(body) = v.get_mut(tag) {
            body[key] = json!(map[&number(&body[key])]);
        }
    }
    v
}

#[test]
fn original_openings_preserve_all_batches_and_pending_state() {
    let mut count = 0;
    for row in rows().filter(|r| r.get("level").is_some()) {
        let level = number(&row["level"]) as usize;
        let key = format!("level_{level}");
        let mut room = Room::for_roster(&row);
        room.connect(true);
        for _ in 0..number(&row["skip"]) {
            room.rng.borrow_mut().next_u64();
        }
        assert!(room.setup(&key, 89));
        assert_eq!(
            room.rng.borrow_mut().next_u64(),
            row["next_word"].as_u64().unwrap(),
            "{key} RNG"
        );
        assert_eq!(room.ids.cursor(), row["next_id"], "{key} ids");
        assert_eq!(json!(room.written()), row["prepared"], "{key} flushed");
        let map = check_room(&room, &row, level);
        let queue = room.data.event_queue.borrow_mut().drain_entries();
        let mut expected = row["pending"].as_array().unwrap().clone();
        let mut actual = queue.iter().map(|e| payload(e, &map)).collect::<Vec<_>>();
        let starts = ["ClearObstacles", "NewConnection"]
            .map(|tag| actual.iter().position(|e| e.get(tag).is_some()).unwrap());
        assert_eq!(json!(starts), row["starts"], "{key} generator/start_game");
        if matches!(level, 11 | 14) {
            // 0x463fd0 两条同时回合消息按各自玩家表桶序发布。
            let published = actual
                .iter()
                .filter_map(|e| e.get("TurnInfo"))
                .map(|t| number(&t["player_id"]))
                .collect::<Vec<_>>();
            assert_eq!(
                published,
                room.module::<TurnManager>()
                    .borrow()
                    .get_current_turn_players()
            );
            for events in [&mut expected, &mut actual] {
                let i = events
                    .iter()
                    .position(|e| e.get("TurnInfo").is_some())
                    .unwrap();
                events[i..i + 2].sort_by_key(|e| number(&e["TurnInfo"]["player_id"]));
            }
        }
        for (i, (a, b)) in actual.iter().zip(&expected).enumerate() {
            assert_eq!(a, b, "{key} pending {i}");
        }
        assert_eq!(queue.len(), expected.len(), "{key} pending");
        count += 1;
    }
    assert_eq!(count, 22);
}

#[test]
fn absent_player_and_unknown_keys_do_nothing() {
    let mut count = 0;
    for row in rows().filter(|r| r.get("key").is_some()) {
        let mut room = Room::empty();
        room.connect(row["player"].as_bool().unwrap());
        assert!(!room.setup(row["key"].as_str().unwrap(), number(&row["owner"])));
        assert_eq!(room.ids.cursor(), row["next_id"]);
        assert!(room.written().is_empty());
        assert_eq!(room.data.event_queue.borrow().len(), 0);
        assert_eq!(
            room.module::<GraphwarGameStateManager>()
                .borrow()
                .game_state(),
            GameState::Setup
        );
        count += 1;
    }
    assert_eq!(count, 6);
}

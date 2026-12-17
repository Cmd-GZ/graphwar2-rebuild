//! A real room with a scripted stream and the deterministic ELF seed.
use super::server_io::Listener;
use gw2_rebuild::_scaffold::{id_probe::IdProbe, rng::ChaCha12, server_scope::ServerScope};
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_game_server::GameServerData;
use gw2_rebuild::_scaffold::level_catalog::SETUPS;
use gw2_rebuild::graphwar_level_manager::GraphwarLevelManager;
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use serde_json::Value;
use std::cell::RefCell;
use std::rc::Rc;

pub fn rows() -> impl Iterator<Item = Value> {
    include_str!("../../fixtures/campaign_open_truth.jsonl")
        .lines()
        .map(|s| serde_json::from_str(s).unwrap())
}

pub fn number(v: &Value) -> u32 {
    v.as_u64().unwrap().try_into().unwrap()
}

pub struct Room {
    pub data: GameServerData,
    pub listener: Listener,
    #[allow(dead_code)] // Only campaign_open_truth inspects the next word.
    pub rng: Rc<RefCell<ChaCha12>>,
    pub ids: IdProbe,
    scope: ServerScope,
}

impl Room {
    pub fn empty() -> Self {
        let ids = IdProbe::install(1);
        let mut data = GameServerData::new(
            Rc::new(RefCell::new(GraphwarModuleContainer::new())),
            Default::default(),
            Default::default(),
        );
        let listener = Listener::default();
        let seed = std::array::from_fn(|i| i as u8);
        let rng = Rc::new(RefCell::new(ChaCha12::from_seed(&seed)));
        let scope = ServerScope::new(&data.event_queue, rng.clone());
        data.assemble(listener.clone(), false);
        data.event_handler.process_events();
        assert_eq!(ids.cursor(), 89);
        Self {
            data,
            listener,
            rng,
            ids,
            scope,
        }
    }

    pub fn module<M: 'static>(&self) -> Rc<RefCell<M>> {
        self.data.modules.borrow().get_module().unwrap()
    }

    // Select a natural RandomState with the same sequence of teams as the
    // ELF. Use a clone before any player is added. Within each team the ID
    // order is normalized afterwards, so at most C(10,5) patterns matter.
    pub fn for_roster(row: &Value) -> Self {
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
            let matches = if cfg.bot.is_none() {
                // For single-soldier levels the second entry is removed.
                // For level_3 keep both soldiers in native order across turns.
                trial.starts_with(&order)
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
        self.step(current_tick, data);
        self.listener.0.borrow_mut().output.clear();
    }

    pub fn step(&mut self, current_tick: u32, data: Vec<u8>) {
        let mut io = self.listener.0.borrow_mut();
        io.output.clear();
        if !data.is_empty() {
            io.input.insert(8, Some(data.into()));
        }
        drop(io);
        self.module::<GraphwarTickHandler>()
            .borrow_mut()
            .set_tick(current_tick);
        self.data
            .event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick }));
        self.scope.during(|| self.data.event_handler.process_events());
    }

    pub fn connect(&mut self, player: bool) {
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

    pub fn setup(&mut self, key: &str, owner: u32) -> bool {
        self.scope.during(|| {
            GraphwarLevelManager::setup_level(
                key,
                owner,
                &self.data.modules,
                &self.data.event_queue,
                &mut self.data.event_handler,
            )
        })
    }

    pub fn written(&self) -> Vec<Value> {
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

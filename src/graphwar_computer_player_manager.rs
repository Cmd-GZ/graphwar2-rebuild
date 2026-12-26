//! Computer player (bot) lifecycle and background evolutionary search manager.
//! Registers bot profiles, launches worker threads on `TurnInfo`, and submits winning functions on `Tick`.

use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_function_evolutionator::{
    GraphwarFunctionEvolutionator, FunctionResult, Params, VarMode, Words,
};
use crate::graphwar_function_manager::{GraphwarFunctionData, GraphwarFunctionManager};
use crate::graphwar_life_manager::{GraphwarLifeData, LifeState};
use crate::graphwar_mode_manager::{FunctionMode, GraphwarModeManager};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_plane_pos_manager::{GraphwarPlanePosData, GraphwarPlanePosManager};
use crate::graphwar_team_manager::{GraphwarTeamData, GraphwarTeamManager};
use crate::graphwar_turn_manager::{GraphwarTurnData, GraphwarTurnManager};
use crate::weak_caller::WeakCaller;
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{
    mpsc::{self, Receiver, Sender},
    Arc, Mutex,
};
use std::thread::JoinHandle;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_computer_player_manager::*;

/// Event subscriptions registered by `GraphwarComputerPlayerManager::new` as `(name, byte_len)`.
pub const SUBSCRIBED_EVENTS: [(&str, usize); 3] = [
    ("tick_event", 10),
    ("turn_info_event", 15),
    ("entity_removed_event", 20),
];

/// State discriminant for an idle bot ready to accept a turn search task.
pub const BOT_STATE_READY: i32 = 3;

/// State discriminant for a bot whose background search thread is currently active.
pub const BOT_STATE_RUNNING: i32 = 1;

/// Number of individuals per elite slot (1 elite clone + 4 mutated offspring).
pub const PER_SLOT_INDIVIDUALS: u32 = 5;

/// Pool of 10 random display names assigned to newly created bots.
pub const BOT_NAMES: [&str; 10] = [
    "Deep Thought",
    "HAL",
    "Skynet",
    "Agent Smith",
    "Multivac",
    "Deep Blue",
    "Cleverbot",
    "Alpha Zordon",
    "Wolfram",
    "ChatGPT",
];

/// Default face asset identifier for bots.
pub const BOT_FACE: &str = "no_face";
/// Default hat asset identifier for bots.
pub const BOT_HAT: &str = "no_hat";

/// Inclusive upper generation bounds for the first five difficulty tiers.
pub const LEVEL_BOUNDS: [u32; 5] = [3, 10, 25, 100, 250];

/// Elite slot count (`population / 5`) for each of the six difficulty tiers.
pub const ELITE_PER_TIER: [u32; 6] = [10, 20, 30, 40, 50, 50];

/// Expression complexity limit for each of the six difficulty tiers.
pub const LIMIT_PER_TIER: [u32; 6] = [5, 5, 10, 15, 25, 200];

/// Bot skin identifier corresponding to each difficulty tier (`0..=5`).
pub const SKIN_PER_TIER: [&str; 6] = ["bot_0", "bot_1", "bot_2", "bot_3", "bot_4", "bot_5"];

/// Maps a generation `level` to difficulty tier `0..=5`.
pub const fn tier_for_level(level: u32) -> u8 {
    if level < 4 {
        0
    } else if level < 11 {
        1
    } else if level < 26 {
        2
    } else if level < 101 {
        3
    } else if level < 251 {
        4
    } else {
        5
    }
}

/// Returns the bot skin identifier for `level`.
pub const fn skin_for_level(level: u32) -> &'static str {
    SKIN_PER_TIER[tier_for_level(level) as usize]
}

/// Returns the elite count (`population / 5`) for `level`.
pub const fn elite_for_level(level: u32) -> u32 {
    if level < 4 {
        10
    } else if level < 11 {
        20
    } else if level < 26 {
        30
    } else if level < 101 {
        40
    } else {
        50
    }
}

/// Returns the expression complexity limit for `level`.
pub const fn limit_for_level(level: u32) -> u32 {
    LIMIT_PER_TIER[tier_for_level(level) as usize]
}

/// Selects a bot display name from `BOT_NAMES` modulo 10.
pub const fn bot_name(index: u64) -> &'static str {
    BOT_NAMES[(index % 10) as usize]
}

/// Immutable visual identity chosen when a bot is added.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BotProfile {
    pub name: &'static str,
    pub skin: &'static str,
    pub face: &'static str,
    pub hat: &'static str,
}

impl BotProfile {
    pub const fn new(level: u32, name_index: u64) -> Self {
        Self {
            name: bot_name(name_index),
            skin: skin_for_level(level),
            face: BOT_FACE,
            hat: BOT_HAT,
        }
    }
}

/// Five-argument parameter bundle passed to `add_computer_player`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct NewBot {
    pub player_id: u32,
    pub level: u32,
    pub elite_count: u32,
    pub per_slot_individuals: u32,
    pub limit: u32,
}

impl NewBot {
    /// Derives `elite_count`, `per_slot_individuals`, and `limit` from `level`.
    pub const fn from_level(player_id: u32, level: u32) -> Self {
        Self {
            player_id,
            level,
            elite_count: elite_for_level(level),
            per_slot_individuals: PER_SLOT_INDIVIDUALS,
            limit: limit_for_level(level),
        }
    }

    /// Constructs a `NewBot` with explicit evolutionary parameters.
    pub const fn with_params(
        player_id: u32,
        level: u32,
        elite_count: u32,
        per_slot_individuals: u32,
        limit: u32,
    ) -> Self {
        Self {
            player_id,
            level,
            elite_count,
            per_slot_individuals,
            limit,
        }
    }

    pub const fn tier(&self) -> u8 {
        tier_for_level(self.level)
    }
}

/// Outbound profile request event emitted when registering a bot.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BotEvent {
    NameRequest {
        player_id: u32,
        name: &'static str,
    },
    SkinGraphicsRequest {
        player_id: u32,
        graphics: &'static str,
    },
    FaceGraphicsRequest {
        player_id: u32,
        graphics: &'static str,
    },
    HatGraphicsRequest {
        player_id: u32,
        graphics: &'static str,
    },
    RankRequest {
        player_id: u32,
    },
}

impl BotEvent {
    pub const fn tag(&self) -> u64 {
        0x8000_0000_0000_0000
            | match self {
                BotEvent::NameRequest { .. } => 59,
                BotEvent::SkinGraphicsRequest { .. } => 50,
                BotEvent::FaceGraphicsRequest { .. } => 52,
                BotEvent::HatGraphicsRequest { .. } => 54,
                BotEvent::RankRequest { .. } => 66,
            }
    }

    pub const fn discriminant(&self) -> u8 {
        (self.tag() & 0xff) as u8
    }
}

/// Builds the 5 initial profile request events emitted by `add_computer_player` in exact dispatch order.
pub fn add_computer_player_events(player_id: u32, profile: &BotProfile) -> Vec<BotEvent> {
    vec![
        BotEvent::NameRequest {
            player_id,
            name: profile.name,
        },
        BotEvent::SkinGraphicsRequest {
            player_id,
            graphics: profile.skin,
        },
        BotEvent::FaceGraphicsRequest {
            player_id,
            graphics: profile.face,
        },
        BotEvent::HatGraphicsRequest {
            player_id,
            graphics: profile.hat,
        },
        BotEvent::RankRequest { player_id },
    ]
}

impl From<BotEvent> for GraphwarEvent {
    fn from(ev: BotEvent) -> Self {
        match ev {
            BotEvent::NameRequest { player_id, name } => {
                GraphwarEvent::NameRequest(ge::NameRequestEvent {
                    entity_id: player_id,
                    name: name.to_string(),
                })
            }
            BotEvent::SkinGraphicsRequest {
                player_id,
                graphics,
            } => GraphwarEvent::SkinGraphicsRequest(ge::SkinGraphicsRequestEvent {
                entity_id: player_id,
                graphics_str: graphics.to_string(),
            }),
            BotEvent::FaceGraphicsRequest {
                player_id,
                graphics,
            } => GraphwarEvent::FaceGraphicsRequest(ge::FaceGraphicsRequestEvent {
                entity_id: player_id,
                graphics_str: graphics.to_string(),
            }),
            BotEvent::HatGraphicsRequest {
                player_id,
                graphics,
            } => GraphwarEvent::HatGraphicsRequest(ge::HatGraphicsRequestEvent {
                entity_id: player_id,
                graphics_str: graphics.to_string(),
            }),
            BotEvent::RankRequest { player_id } => {
                GraphwarEvent::RankRequest(ge::RankRequestEvent {
                    entity_id: player_id,
                    rank: None,
                })
            }
        }
    }
}

/// Per-soldier evolutionary memory retained across turns for a bot.
#[repr(C)]
#[derive(Debug, Clone, PartialEq)]
pub struct SoldierBotData {
    pub winner: FunctionResult,
    pub population: Vec<FunctionResult>,
    pub through_obstacles: bool,
}

impl SoldierBotData {
    /// Initializes memory after a soldier's first completed search, storing only the best individual.
    pub(crate) fn first(winner: FunctionResult) -> Self {
        Self {
            winner,
            population: Vec::new(),
            through_obstacles: false,
        }
    }

    pub(crate) fn take_population(&mut self) -> (Vec<FunctionResult>, bool) {
        (std::mem::take(&mut self.population), self.through_obstacles)
    }

    /// Updates soldier memory with a newly evolved population and adjusts `through_obstacles`.
    /// Enables obstacle carving if the formatted winning expression repeats, and clears it only
    /// when a distinct winner achieves positive net hits with zero obstacle collisions.
    pub(crate) fn update(&mut self, population: Vec<FunctionResult>) {
        let winner = &population[0];
        let previous = self.winner.function.to_string();
        let current = winner.function.to_string();
        if previous == current {
            self.through_obstacles = true;
        } else if (winner.hits as i32) > 0 && winner.esi == 0 {
            self.through_obstacles = false;
        }
        self.winner = winner.clone();
        self.population = population;
    }
}

/// Active background search channel and thread handle for a single thinking bot.
#[repr(C)]
#[derive(Debug)]
pub struct ThreadData {
    receiver: Receiver<Vec<FunctionResult>>,
    handle: Option<JoinHandle<()>>,
    pub soldier_id: u32,
}

#[cfg(feature = "gdext-bindings")]
impl ThreadData {
    /// Checks whether the background worker thread is still running.
    pub(crate) fn worker_is_running(&self) -> bool {
        self.handle.as_ref().is_some_and(|h| !h.is_finished())
    }
}

// Retires abandoned worker handles through the global worker pool so the library outlives detached threads.
#[cfg(feature = "gdext-bindings")]
impl Drop for ThreadData {
    fn drop(&mut self) {
        if let Some(handle) = self.handle.take() {
            crate::_scaffold::bot_workers::WORKERS.retire(handle);
        }
    }
}

#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BotParams {
    pub level: u32,
    pub elite_count: u32,
    pub per_slot_individuals: u32,
    pub limit: u32,
}

impl BotParams {
    pub fn tier(&self) -> u8 {
        tier_for_level(self.level)
    }

    /// Computes evolutionator search parameters for the active function mode.
    /// `Normal` multiplies `elite_count * per_slot_individuals`, while `DiffEq` uses `elite_count` directly.
    pub fn search(&self, mode: VarMode) -> Params {
        let population = match mode {
            VarMode::Normal => self.elite_count.wrapping_mul(self.per_slot_individuals),
            VarMode::DiffEq => self.elite_count,
        };
        Params {
            generations: self.level,
            population,
            per_slot: self.per_slot_individuals,
            limit: self.limit,
        }
    }
}

#[repr(C)]
#[derive(Debug)]
pub struct BotData {
    pub thread: Option<ThreadData>,
    pub soldiers: HashMap<u32, SoldierBotData>,
    pub params: BotParams,
}

impl BotData {
    pub fn new(bot: NewBot) -> Self {
        let NewBot {
            level,
            elite_count,
            per_slot_individuals,
            limit,
            ..
        } = bot;
        Self {
            thread: None,
            soldiers: HashMap::new(),
            params: BotParams {
                level,
                elite_count,
                per_slot_individuals,
                limit,
            },
        }
    }

    pub fn can_think(&self) -> bool {
        self.thread.is_none()
    }

    pub fn state(&self) -> i32 {
        if self.can_think() {
            BOT_STATE_READY
        } else {
            BOT_STATE_RUNNING
        }
    }
}

#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TurnInfo {
    pub player_id: u32,
    pub soldier_id: u32,
}

/// Captured job payload moved into the background bot search thread.
pub struct ComputerFunctionThread {
    pub sender: Sender<Vec<FunctionResult>>,
    pub mask: Vec<u8>,
    positions: Arc<Mutex<GraphwarPlanePosData>>,
    life: Arc<Mutex<GraphwarLifeData>>,
    turn_data: Arc<Mutex<GraphwarTurnData>>,
    functions: Arc<Mutex<GraphwarFunctionData>>,
    teams: Arc<Mutex<GraphwarTeamData>>,
    pub population: Vec<FunctionResult>,
    pub turn: TurnInfo,
    pub params: BotParams,
    pub mode: VarMode,
    pub through_obstacles: bool,
}

/// Pluggable worker launcher allowing deterministic test harnesses to intercept spawned jobs.
pub type Worker = Box<dyn FnMut(ComputerFunctionThread) -> Option<JoinHandle<()>>>;

#[derive(Debug, Default)]
#[repr(C)]
pub struct GraphwarComputerPlayerManager {
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    bots: HashMap<u32, BotData>,
}

pub type ComputerPlayers = GraphwarComputerPlayerManager;

#[cfg(target_pointer_width = "64")]
const _: () = {
    use std::mem::{offset_of, size_of};
    assert!(size_of::<GraphwarComputerPlayerManager>() == 72);
    assert!(offset_of!(GraphwarComputerPlayerManager, bots) == 24);
    assert!(size_of::<BotData>() == 112);
    assert!(offset_of!(BotData, soldiers) == 48);
    assert!(offset_of!(BotData, params) == 96);
    assert!(offset_of!(ThreadData, soldier_id) == 40);
    assert!(size_of::<SoldierBotData>() == 80);
    assert!(offset_of!(SoldierBotData, through_obstacles) == 72);
    assert!(size_of::<ComputerFunctionThread>() == 136);
    assert!(offset_of!(ComputerFunctionThread, sender) == 0x00);
    assert!(offset_of!(ComputerFunctionThread, mask) == 0x10);
    assert!(offset_of!(ComputerFunctionThread, population) == 0x28);
    assert!(offset_of!(ComputerFunctionThread, positions) == 0x40);
    assert!(offset_of!(ComputerFunctionThread, life) == 0x48);
    assert!(offset_of!(ComputerFunctionThread, turn_data) == 0x50);
    assert!(offset_of!(ComputerFunctionThread, functions) == 0x58);
    assert!(offset_of!(ComputerFunctionThread, teams) == 0x60);
    assert!(offset_of!(ComputerFunctionThread, turn) == 0x68);
    assert!(offset_of!(ComputerFunctionThread, params) == 0x70);
    assert!(offset_of!(ComputerFunctionThread, mode) == 0x80);
    assert!(offset_of!(ComputerFunctionThread, through_obstacles) == 0x81);
};

impl GraphwarComputerPlayerManager {
    pub fn new(
        handler: &mut GraphwarEventHandler,
        queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        Self::register(handler, queue, container, |weak, event| {
            WeakCaller::call(weak, Self::handle_turn_info_event, event);
        })
    }

    /// Constructs a manager with a custom worker launcher (or `None` during replay playback).
    pub fn with_worker(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
        worker: Option<Worker>,
    ) -> Rc<RefCell<Self>> {
        let Some(mut launch) = worker else {
            return Self::register(handler, event_queue, container, |_, _| {});
        };
        Self::register(handler, event_queue, container, move |weak, event| {
            WeakCaller::call(
                weak,
                |manager, (event, launch)| manager.turn_with_worker(event, launch),
                (event, &mut launch),
            );
        })
    }

    fn register(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
        on_turn: impl FnMut(Weak<RefCell<Self>>, &GraphwarEvent) + 'static,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                container,
                bots: HashMap::new(),
            })
        });
        manager
            .borrow_mut()
            .subscribe_to_events_event_handler(handler, on_turn);
        manager
    }

    fn subscribe_to_events_event_handler(
        &mut self,
        handler: &mut GraphwarEventHandler,
        mut on_turn: impl FnMut(Weak<RefCell<Self>>, &GraphwarEvent) + 'static,
    ) {
        let tick = self.self_weak.clone();
        handler.subscribe_to_event(
            SUBSCRIBED_EVENTS[0].0,
            Box::new(move |event| {
                WeakCaller::call(tick.clone(), Self::handle_tick, event);
            }),
        );
        let turn = self.self_weak.clone();
        handler.subscribe_to_event(
            SUBSCRIBED_EVENTS[1].0,
            Box::new(move |event| {
                on_turn(turn.clone(), event);
            }),
        );
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(
            SUBSCRIBED_EVENTS[2].0,
            Box::new(move |event| {
                WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
            }),
        );
    }

    /// Registers a bot under `player_id` and queues its five profile request events with a random name.
    pub fn add_computer_player(
        &mut self,
        player_id: u32,
        level: u32,
        elite_count: u32,
        per_slot_individuals: u32,
        limit: u32,
    ) {
        let bot = NewBot::with_params(
            player_id,
            level,
            elite_count,
            per_slot_individuals,
            limit,
        );
        self.bots.insert(player_id, BotData::new(bot));
        #[cfg(not(feature = "player-build"))]
        let word = crate::_scaffold::remote::server_probe::name_word().unwrap_or_else(rand::random);
        #[cfg(feature = "player-build")]
        let word = rand::random::<u64>();
        self.publish_profile(player_id, BotProfile::new(level, word));
    }

    #[cfg(not(feature = "player-build"))]
    pub fn add_with_name_word(&mut self, bot: NewBot, word: u64) {
        self.bots.insert(bot.player_id, BotData::new(bot));
        self.publish_profile(bot.player_id, BotProfile::new(bot.level, word));
    }

    fn publish_profile(&self, player: u32, profile: BotProfile) {
        let mut queue = self.event_queue.borrow_mut();
        for event in add_computer_player_events(player, &profile) {
            queue.add_event(GraphwarEvent::from(event));
        }
    }

    pub fn is_computer_player(&self, player_id: u32) -> bool {
        self.bots.contains_key(&player_id)
    }

    /// Polls active bot workers on each tick, recording finished populations and queueing update and fire requests.
    pub fn handle_tick(&mut self, _event: &GraphwarEvent) {
        use std::collections::hash_map::Entry;

        for (&player_id, bot) in &mut self.bots {
            let Some(thread) = bot.thread.as_mut() else {
                continue;
            };
            if let Ok(population) = thread.receiver.try_recv() {
                let winner = population.first().unwrap();
                let function = winner.function.to_string();
                match bot.soldiers.entry(thread.soldier_id) {
                    Entry::Vacant(slot) => {
                        slot.insert(SoldierBotData::first(winner.clone()));
                    }
                    Entry::Occupied(mut slot) => slot.get_mut().update(population),
                }

                self.event_queue.borrow_mut().add_event(
                    GraphwarEvent::FunctionUpdateRequest(ge::FunctionUpdateRequestEvent {
                        player_id,
                        function,
                    }),
                );
                self.event_queue.borrow_mut().add_event(
                    GraphwarEvent::FunctionFireRequest(ge::FunctionFireRequestEvent { player_id }),
                );
                if let Some(handle) = thread.handle.take() {
                    handle.join().expect("Failed to join computer player thread.");
                }
            } else {
                continue;
            }
            bot.thread = None;
        }
    }

    pub fn get(&self, player_id: u32) -> Option<&BotData> {
        self.bots.get(&player_id)
    }

    pub fn iter(&self) -> impl Iterator<Item = (u32, &BotData)> {
        self.bots.iter().map(|(&id, data)| (id, data))
    }

    /// Launches a background search thread when an idle bot receives `TurnInfo`.
    fn handle_turn_info_event(&mut self, event: &GraphwarEvent) {
        self.turn_with_worker(event, &mut |job| {
            Some(std::thread::spawn(move || {
                Self::computer_function_thread(job, Words::thread(), &mut search_clock());
            }))
        });
    }

    fn turn_with_worker(
        &mut self,
        event: &GraphwarEvent,
        launch: &mut dyn FnMut(ComputerFunctionThread) -> Option<JoinHandle<()>>,
    ) {
        let GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
            player_id,
            soldier_id,
        }) = *event
        else {
            panic!()
        };
        let Some(bot) = self.bots.get_mut(&player_id).filter(|b| b.can_think()) else {
            return;
        };
        let (sender, receiver) = mpsc::channel();
        let obstacles = GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(
            &self.container,
        )
        .unwrap()
        .borrow()
        .get_data();
        let mask = obstacles.lock().unwrap().get_send_data();
        let positions = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(
            &self.container,
        )
        .unwrap()
        .borrow()
        .get_data();
        let life = GraphwarModuleContainer::get_module_wk::<LifeState>(&self.container)
            .unwrap()
            .borrow()
            .get_data();
        let turn_data = GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(&self.container)
            .unwrap()
            .borrow()
            .get_data();
        let functions = GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(
            &self.container,
        )
        .unwrap()
        .borrow()
        .get_data();
        let teams = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(&self.container)
            .unwrap()
            .borrow()
            .get_data();
        let mode = match GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(&self.container)
            .unwrap()
            .borrow()
            .get_function_mode()
        {
            FunctionMode::NormalFunction => VarMode::Normal,
            FunctionMode::DiffEqFunction => VarMode::DiffEq,
        };
        let (population, through_obstacles) = bot
            .soldiers
            .get_mut(&soldier_id)
            .map(SoldierBotData::take_population)
            .unwrap_or_default();
        let handle = launch(ComputerFunctionThread {
            sender,
            mask,
            positions,
            life,
            turn_data,
            functions,
            teams,
            population,
            turn: TurnInfo { player_id, soldier_id },
            params: bot.params,
            mode,
            through_obstacles,
        });
        bot.thread = Some(ThreadData {
            receiver,
            handle,
            soldier_id,
        });
    }

    #[cfg(not(feature = "player-build"))]
    /// Takes any existing population for `turn.soldier_id` (preserving `winner` for comparison) and starts a worker.
    pub fn start_turn(
        &mut self,
        turn: TurnInfo,
        launch: impl FnOnce(
            Sender<Vec<FunctionResult>>,
            BotParams,
            Vec<FunctionResult>,
            bool,
        ) -> Option<JoinHandle<()>>,
    ) -> bool {
        let Some(bot) = self.bots.get_mut(&turn.player_id).filter(|b| b.can_think()) else {
            return false;
        };
        let (sender, receiver) = mpsc::channel();
        let (population, through) = bot
            .soldiers
            .get_mut(&turn.soldier_id)
            .map(SoldierBotData::take_population)
            .unwrap_or_default();
        let handle = launch(sender, bot.params, population, through);
        bot.thread = Some(ThreadData {
            receiver,
            handle,
            soldier_id: turn.soldier_id,
        });
        true
    }

    /// Worker thread entry point that runs evolutionary function search and sends back the evolved population.
    pub fn computer_function_thread<'a>(
        job: ComputerFunctionThread,
        next: impl Into<Words<'a>>,
        now: &mut dyn FnMut() -> std::time::Duration,
    ) {
        let ComputerFunctionThread {
            sender,
            mask,
            positions,
            life,
            turn_data,
            functions,
            teams,
            population,
            turn,
            params,
            mode,
            through_obstacles,
        } = job;
        let mut ai = GraphwarFunctionEvolutionator::new(
            mask,
            positions,
            life,
            turn_data,
            functions,
            teams,
            mode,
            params.limit,
            through_obstacles,
        );
        let search = params.search(mode);
        let next = next.into();
        let result = match mode {
            VarMode::Normal => ai.calculate_functions(turn, population, &search, next, now),
            VarMode::DiffEq => ai.calculate_functions_old(turn, population, &search, next, now),
        };
        let _ = sender.send(result);
    }

    /// Removes a bot entry when its player entity is removed.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.bots.retain(|id, _| id != entity_id);
    }

    pub fn ready_count(&self) -> usize {
        self.bots.values().filter(|b| b.can_think()).count()
    }

    pub fn len(&self) -> usize {
        self.bots.len()
    }

    pub fn is_empty(&self) -> bool {
        self.bots.is_empty()
    }
}

#[cfg(not(feature = "gdext-bindings"))]
fn search_clock() -> impl FnMut() -> std::time::Duration {
    let mut start = None;
    move || {
        let now = std::time::Instant::now();
        now.duration_since(*start.get_or_insert(now))
    }
}

#[cfg(feature = "gdext-bindings")]
fn search_clock() -> impl FnMut() -> std::time::Duration {
    crate::_scaffold::bot_workers::WORKERS.clock()
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_computer_player_manager.rs"]
mod tests;

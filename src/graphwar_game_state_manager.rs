//! Match state machine, roster management, shot synchronization, and round settlement manager.
//! Coordinates lobby setup, turn deadlines, function calculation/synchronization, trajectory execution, and win/draw resolution.

use crate::events::Event;
#[cfg(test)]
use crate::game::Match;
use crate::graphwar_color_manager::GraphwarColorManager;
use crate::graphwar_effect_manager::{EffectInfo, EffectType, GraphwarEffectManager};
use crate::graphwar_entity_effect_manager::{GraphwarEntityEffectManager, BOT_SKIN_PREFIX};
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_function_manager::GraphwarFunctionManager;
use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
use crate::graphwar_life_manager::LifeState;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_shot_calculator::{GraphwarShotCalculator, ShotConfig};
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::{GraphwarTeam, TeamTable};
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::graphwar_turn_manager::{TurnManager, TurnMode};
use crate::weak_caller::WeakCaller;
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use self::GraphwarGameState as GameState;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_game_state_manager::*;
#[cfg(feature = "player-build")]
#[doc(hidden)]
#[path = "../re/scaffold/re_meta/graphwar_game_state_manager.rs"]
mod _re_meta_player_compat;
#[cfg(feature = "player-build")]
#[doc(hidden)]
pub use _re_meta_player_compat::SUBSCRIBED_EVENTS;

/// Eight-phase room and match lifecycle shared across server, client, and protocol events.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, serde::Serialize, serde::Deserialize)]
#[repr(u8)]
pub enum GraphwarGameState {
    Connecting,
    Setup,
    WaitingForFunctions,
    CalculatingResults,
    SynchronizingResults,
    ExecutingResults,
    EndingGame,
    Disconnected,
}

impl GraphwarGameState {
    /// Returns the raw state discriminant (`0..=7`).
    pub const fn as_u8(self) -> u8 {
        self as u8
    }

    /// All eight states in declaration and wire-serialization order.
    pub const VARIANTS: [Self; 8] = [
        Self::Connecting,
        Self::Setup,
        Self::WaitingForFunctions,
        Self::CalculatingResults,
        Self::SynchronizingResults,
        Self::ExecutingResults,
        Self::EndingGame,
        Self::Disconnected,
    ];

    pub const fn index(self) -> u8 {
        self.as_u8()
    }

    pub const fn from_u8(raw: u8) -> Option<Self> {
        if (raw as usize) < Self::VARIANTS.len() {
            Some(Self::VARIANTS[raw as usize])
        } else {
            None
        }
    }

    /// Returns `true` when a match is actively in progress (`WaitingForFunctions..=ExecutingResults`).
    pub const fn is_in_match(self) -> bool {
        matches!(
            self,
            Self::WaitingForFunctions
                | Self::CalculatingResults
                | Self::SynchronizingResults
                | Self::ExecutingResults
        )
    }

    /// Returns the wire protocol name for this state.
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Connecting => "Connecting",
            Self::Setup => "Setup",
            Self::WaitingForFunctions => "WaitingForFunctions",
            Self::CalculatingResults => "CalculatingResults",
            Self::SynchronizingResults => "SynchronizingResults",
            Self::ExecutingResults => "ExecutingResults",
            Self::EndingGame => "EndingGame",
            Self::Disconnected => "Disconnected",
        }
    }

    pub fn from_str(s: &str) -> Option<Self> {
        Self::VARIANTS.into_iter().find(|state| state.as_str() == s)
    }
}

/// Match outcome resolved when entering `EndingGame`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum GraphwarGameResult {
    Team1 = 0,
    Team2 = 1,
    Draw = 2,
}

impl GraphwarGameResult {
    /// Parses a decided outcome byte (`0..=2`), returning `None` for undecided sentinel values.
    pub const fn from_u8(raw: u8) -> Option<Self> {
        match raw {
            0 => Some(Self::Team1),
            1 => Some(Self::Team2),
            2 => Some(Self::Draw),
            _ => None,
        }
    }

    /// Resolves the match outcome from team survival flags and whether a turn limit is configured.
    /// When both teams still have living entities, a configured turn limit awards victory to `Team2`.
    pub const fn from_alive(team1: bool, team2: bool, limit_set: bool) -> Self {
        match (team1, team2) {
            (true, false) => Self::Team1,
            (false, true) => Self::Team2,
            (true, true) if limit_set => Self::Team2,
            _ => Self::Draw,
        }
    }
}

/// Delay in ticks (`300` ticks = `5.0` seconds at 60 Hz) before `EndingGame` automatically returns to `Setup`.
pub const ENDING_TO_SETUP_DELAY_TICKS: u32 = 300;

/// Maximum number of players allowed in a room.
pub const MAX_PLAYERS: usize = 10;

/// Maximum number of soldiers owned by a single player.
pub const MAX_SOLDIERS_PER_PLAYER: usize = 5;

/// Lead-in delay in ticks (`60` ticks = `1.0` second at 60 Hz) before fired trajectories and impacts activate.
pub const EXECUTION_LEAD_IN_TICKS: u32 = 60;

/// Base tick offset (`120` ticks = `60` lead-in + `60` fade-out) added when scheduling the end-of-turn trigger.
pub const EXECUTION_END_TURN_OFFSET_TICKS: u32 = 120;

/// Trajectory points revealed per simulation tick (`30` points/tick).
pub const EXECUTION_POINTS_PER_TICK: u32 = 30;

/// Crater radius in board units carved when a shot hits an obstacle.
pub const OBSTACLE_HOLE_RADIUS: f64 = 0.5;

/// Path sampling step in board units used by `GraphwarShotCalculator`.
pub const SHOT_STEP: f64 = 0.01;

/// Maps a `TimeMode` setting to its per-turn tick budget at 60 Hz (`None` for unlimited).
pub const fn time_mode_turn_ticks(mode: TimeMode) -> Option<u32> {
    match mode {
        TimeMode::Timer30s => Some(1800),
        TimeMode::Timer1m => Some(3600),
        TimeMode::Timer2m => Some(7200),
        TimeMode::Timer3m => Some(10800),
        TimeMode::Timer5m => Some(18000),
        TimeMode::TimerInf => None,
    }
}

pub use crate::graphwar_shot_calculator::GraphwarShotResult as ShotResult;

/// Scheduled callback invoked on a target simulation tick.
pub type TickTrigger = Box<dyn FnMut(&mut GraphwarGameStateManager)>;

pub use crate::_scaffold::offline_events::GsmEvents;

/// Authoritative or mirrored room and match state manager.
#[repr(C)]
pub struct GraphwarGameStateManager {
    pub game_name: String,
    /// Admitted connection IDs tracked for synchronization and `-skip` voting.
    pub players: Vec<u32>,
    /// Calculated shot outcomes buffered between `fire_functions` and `execute_results`.
    pub shot_results: Vec<ShotResult>,
    /// Active-turn soldier IDs that have not yet fired or finished point synchronization.
    pub pending_fire: Vec<u32>,
    /// Connection IDs still expected to confirm `FunctionsCalculated` during `SynchronizingResults`.
    pub sync_waiting: Vec<u32>,
    /// Entity IDs that have submitted `-skip` votes in the current match.
    pub skip_votes: Vec<u32>,
    /// Entity IDs queued for removal whose `EntityRemoved` event has not yet been processed.
    pub removed_entities: Vec<u32>,
    /// Optional reason string recorded when a connection is terminated.
    pub disconnection_reason: Option<String>,
    /// Target tick after which the server automatically transitions from `EndingGame` back to `Setup`.
    pub return_to_setup_tick: Option<u32>,
    pub turn_limit: Option<u32>,
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    pub pending_tick_triggers: HashMap<u32, Vec<TickTrigger>>,
    pub turn_count: u32,
    /// `true` on the authoritative server instance, `false` on client instances.
    pub is_server: bool,
    /// When `true`, revives all targets at end of turn if at least one target survived.
    pub reset_targets_on_partial_hit: bool,
    /// Whether the lobby is locked against new connections.
    pub lock: bool,
    /// Decided match result once `EndingGame` is entered.
    pub winner: Option<GraphwarGameResult>,
    pub state: GraphwarGameState,
}

const _: () = {
    use std::mem::{offset_of, size_of};
    type G = GraphwarGameStateManager;
    assert!(size_of::<G>() == 296);
    assert!(size_of::<ShotResult>() == 32);
    assert!(size_of::<TickTrigger>() == 16);
    assert!(size_of::<(u32, Vec<TickTrigger>)>() == 32);
    assert!(offset_of!(G, game_name) == 0);
    assert!(offset_of!(G, players) == 24);
    assert!(offset_of!(G, shot_results) == 48);
    assert!(offset_of!(G, pending_fire) == 72);
    assert!(offset_of!(G, sync_waiting) == 96);
    assert!(offset_of!(G, skip_votes) == 120);
    assert!(offset_of!(G, removed_entities) == 144);
    assert!(offset_of!(G, disconnection_reason) == 168);
    assert!(offset_of!(G, return_to_setup_tick) == 192);
    assert!(offset_of!(G, turn_limit) == 200);
    assert!(offset_of!(G, self_weak) == 208);
    assert!(offset_of!(G, event_queue) == 216);
    assert!(offset_of!(G, container) == 224);
    assert!(offset_of!(G, pending_tick_triggers) == 232);
    assert!(offset_of!(G, turn_count) == 280);
    assert!(offset_of!(G, is_server) == 284);
    assert!(offset_of!(G, reset_targets_on_partial_hit) == 285);
    assert!(offset_of!(G, lock) == 286);
    assert!(offset_of!(G, winner) == 287);
    assert!(offset_of!(G, state) == 288);
};

impl Default for GraphwarGameStateManager {
    /// Creates an unwired standalone instance for unit probes.
    fn default() -> Self {
        Self::initial(Rc::default(), Weak::new(), Weak::new(), false)
    }
}

impl GraphwarGameStateManager {
    fn initial(
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
        self_weak: Weak<RefCell<Self>>,
        is_server: bool,
    ) -> Self {
        Self {
            game_name: "Graphwar Game".to_owned(),
            players: Vec::new(),
            shot_results: Vec::new(),
            pending_fire: Vec::new(),
            sync_waiting: Vec::new(),
            skip_votes: Vec::new(),
            removed_entities: Vec::new(),
            disconnection_reason: None,
            return_to_setup_tick: None,
            turn_limit: None,
            self_weak,
            event_queue,
            container,
            pending_tick_triggers: HashMap::new(),
            turn_count: 0,
            is_server,
            reset_targets_on_partial_hit: false,
            lock: false,
            winner: None,
            state: if is_server {
                GameState::Setup
            } else {
                GameState::Connecting
            },
        }
    }

    /// Constructs the game state manager, registers its seven event subscriptions, and broadcasts the initial state.
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
        is_server: bool,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self::initial(
                event_queue,
                container,
                weak.clone(),
                is_server,
            ))
        });
        manager
            .borrow_mut()
            .subscribe_to_events_event_handler(handler);
        let state = manager.borrow().state;
        manager.borrow_mut().set_state(state);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        macro_rules! subscribe {
            ($name:literal, $method:ident) => {{
                let caller = self.self_weak.clone();
                handler.subscribe_to_event(
                    $name,
                    Box::new(move |event| {
                        WeakCaller::call(caller.clone(), Self::$method, event);
                    }),
                );
            }};
        }
        subscribe!("tick_event", handle_tick);
        subscribe!("new_connection_event", handle_new_connection_event);
        subscribe!("entity_removed_event", handle_entity_removed_event);
        subscribe!("connection_removed_event", handle_connection_removed_event);
        subscribe!("function_points_event", handle_function_points);
        subscribe!("skin_graphics_info_event", handle_graphics_info);
        subscribe!("chat_message_event", handle_chat_message);
    }

    fn current_tick(&self) -> u32 {
        self.get_module::<GraphwarTickHandler>()
            .borrow()
            .current_tick
    }

    /// Checks `LifeState` and `TeamTable` to determine whether `(Team1, Team2)` each have at least one living entity.
    /// Both soldiers and targets are tracked in `LifeState` and keep their assigned team alive.
    pub fn get_alive_teams(&self) -> (bool, bool) {
        let teams = self.get_module::<TeamTable>();
        let life = self.get_module::<LifeState>();
        let ids = life.borrow().get_all_entities();
        let mut alive = [false; 2];
        for id in ids {
            let life = life.borrow();
            if life.get_alive(id) == Some(true) {
                if let Some(team) = teams.borrow().get_team(id) {
                    alive[team.as_byte() as usize] = true;
                }
            }
        }
        (alive[0], alive[1])
    }

    /// Fires callbacks scheduled for `current_tick`, triggers server auto-fire on turn timeout,
    /// and returns the server from `EndingGame` to `Setup` once `return_to_setup_tick` elapses.
    pub fn handle_tick(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::Tick(ge::TickEvent { current_tick }) = event else {
            panic!()
        };
        if let Some(callbacks) = self.pending_tick_triggers.remove(&current_tick) {
            for mut callback in callbacks {
                callback(self);
            }
        }
        if self.state == GameState::WaitingForFunctions {
            let end = self.get_module::<TurnManager>().borrow().server_deadline();
            if end.is_some_and(|end| current_tick >= end) && self.is_server {
                self.fire_functions();
            }
        }
        if self.is_server
            && self
                .return_to_setup_tick
                .is_some_and(|end| current_tick > end)
        {
            self.return_to_setup_tick = None;
            self.set_state(GameState::Setup);
        }
    }

    /// Handles a lobby start request when currently in `Setup`.
    pub fn request_start_game(&mut self) {
        if self.state == GameState::Setup {
            self.setup_and_start_game();
        }
    }

    /// Generates a new random level and starts the match if both teams are populated and no removals are pending.
    pub fn setup_and_start_game(&mut self) {
        if !self.can_start() {
            return;
        }
        let generator = crate::graphwar_level_generator::GraphwarLevelGenerator {
            container: self.container.clone(),
            event_queue: self.event_queue.clone(),
        };
        generator.generate_level();
        self.start_game();
    }

    /// Resets entity life states, clears functions, initializes player and soldier turn queues, and enters `WaitingForFunctions`.
    pub fn start_game(&mut self) {
        let sync_connection_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        self.emit(GraphwarEvent::NewConnection(ge::NewConnectionEvent {
            connection_id: sync_connection_id,
        }));
        self.emit(GraphwarEvent::ConnectionRemoved(
            ge::ConnectionRemovedEvent {
                connection_id: sync_connection_id,
                reason: None,
            },
        ));

        self.skip_votes.clear();
        self.winner = None;
        self.set_all_alive();

        {
            let functions = self.get_module::<GraphwarFunctionManager>();
            let soldiers = self.get_module::<SoldierTable>();
            for &id in soldiers.borrow().get_all_soldiers() {
                functions.borrow_mut().set_function(id, "", None);
            }
        }
        self.set_turn_count(0);
        self.emit(GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent {
            game_name: self.game_name.clone(),
        }));

        let turns = self.get_module::<TurnManager>();
        {
            let mut turns = turns.borrow_mut();
            turns.initialize_players_turns();
            turns.initialize_soldiers_turns();
            turns.next_turn();
        }
        self.set_state(GameState::WaitingForFunctions);
    }

    pub fn fire_functions(&mut self) -> FireFunctionsPlan {
        self.fire_functions_on_container(
            self.current_tick(),
            &self.get_module::<TurnManager>().borrow(),
            &self.get_module::<TeamTable>().borrow(),
            &self.get_module::<GraphwarPlanePosManager>().borrow(),
            &mut self.get_module::<GraphwarObstacleManager>().borrow_mut(),
            &mut self.get_module::<LifeState>().borrow_mut(),
            &mut self.get_module::<GraphwarFunctionManager>().borrow_mut(),
            &self.get_module::<GraphwarModeManager>().borrow(),
            &self.get_module::<GraphwarEntityEffectManager>().borrow(),
            &mut self.get_module::<GraphwarEffectManager>().borrow_mut(),
        )
    }

    /// Records `FunctionsCalculated` confirmation from `connection_id` during `SynchronizingResults`,
    /// advancing to `execute_results` once all awaited connections have confirmed.
    pub fn set_function_calculated(&mut self, connection_id: u32) -> Option<ExecuteResultsPlan> {
        if self.state != GameState::SynchronizingResults {
            return None;
        }
        self.sync_waiting.retain(|&id| id != connection_id);
        self.sync_waiting.is_empty().then(|| self.execute_results())
    }

    pub fn execute_results(&mut self) -> ExecuteResultsPlan {
        self.execute_results_on_container(
            self.current_tick(),
            &mut self.get_module::<GraphwarFunctionManager>().borrow_mut(),
            &mut self.get_module::<GraphwarObstacleManager>().borrow_mut(),
            &mut self.get_module::<LifeState>().borrow_mut(),
            &self.get_module::<GraphwarPlanePosManager>().borrow(),
            &self.get_module::<GraphwarEntityEffectManager>().borrow(),
            &mut self.get_module::<GraphwarEffectManager>().borrow_mut(),
        )
    }

    fn get_module<M: 'static>(&self) -> Rc<RefCell<M>> {
        GraphwarModuleContainer::get_module_wk(&self.container)
            .expect("missing game-state dependency")
    }

    fn emit(&self, event: GraphwarEvent) {
        self.event_queue.borrow_mut().add_event(event);
    }

    pub fn take_outbox(&mut self) -> Vec<Event> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut().drain_tags()
    }

    pub fn disconnection_reason(&self) -> Option<&str> {
        self.disconnection_reason.as_deref()
    }

    pub fn set_disconnection_reason(&mut self, reason: Option<String>) {
        self.disconnection_reason = reason;
    }
}

/// Cyclic transition table for `request_axis_mode_change` (`EveryUnit -> NoAxis -> OnlyMain -> EveryFive -> EveryUnit`).
pub const AXIS_MODE_CHANGE: [AxisMode; 4] = [
    AxisMode::EveryUnit,
    AxisMode::NoAxis,
    AxisMode::OnlyMain,
    AxisMode::EveryFive,
];

/// Cyclic transition table for `request_time_mode_change` (`Timer30s -> Timer1m -> Timer2m -> Timer3m -> Timer5m -> TimerInf -> Timer30s`).
pub const TIME_MODE_CHANGE: [TimeMode; 6] = [
    TimeMode::Timer1m,
    TimeMode::Timer2m,
    TimeMode::Timer3m,
    TimeMode::Timer5m,
    TimeMode::TimerInf,
    TimeMode::Timer30s,
];

/// Result of evaluating a chat message for `-skip` voting.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SkipVote {
    /// Message is not `-skip` or was received on a non-server instance.
    Ignored,
    /// Vote was recorded, but not all connected players have voted or start conditions are unmet.
    Recorded,
    /// Every connected player has voted `-skip` in a non-campaign match during `WaitingForFunctions`.
    AllVoted,
}

impl GraphwarGameStateManager {
    pub fn game_state(&self) -> GraphwarGameState {
        self.state
    }

    /// Updates the game state, emits `GameStateInfo`, refreshes `pending_fire` on `WaitingForFunctions`
    /// and `SynchronizingResults`, and computes `winner` on `EndingGame`.
    pub fn set_state(&mut self, state: GraphwarGameState) {
        self.state = state;
        self.emit(GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent {
            game_state: state,
        }));
        match state {
            GameState::WaitingForFunctions | GameState::SynchronizingResults => {
                self.pending_fire = self
                    .get_module::<TurnManager>()
                    .borrow()
                    .get_current_turn_soldiers();
            }
            GameState::EndingGame => {
                let (a, b) = self.get_alive_teams();
                self.winner = Some(GraphwarGameResult::from_alive(
                    a,
                    b,
                    self.turn_limit.is_some(),
                ));
            }
            _ => {}
        }
    }

    /// Sets the disconnection reason without emitting an event.
    pub fn set_disconnect_reason(&mut self, reason: Option<String>) {
        self.set_disconnection_reason(reason);
    }

    /// Returns the recorded disconnection reason, if any.
    pub fn get_disconnect_reason(&self) -> Option<&str> {
        self.disconnection_reason()
    }

    /// Updates `turn_limit` and emits `TurnLimitInfo`.
    pub fn set_turn_limit(&mut self, limit: Option<u32>) {
        self.turn_limit = limit;
        self.emit(GraphwarEvent::TurnLimitInfo(ge::TurnLimitInfoEvent {
            turn_limit: limit,
        }));
    }

    pub fn turn_limit_opt(&self) -> Option<u32> {
        self.turn_limit
    }

    /// Updates `turn_count` and emits `TurnCountInfo`.
    pub fn set_turn_count(&mut self, count: u32) {
        self.turn_count = count;
        self.emit(GraphwarEvent::TurnCountInfo(ge::TurnCountInfoEvent {
            turn_count: count,
        }));
    }

    pub fn turn_count_u32(&self) -> u32 {
        self.turn_count
    }

    /// Updates the room lock flag and emits `LockInfo` unconditionally.
    pub fn set_lock(&mut self, lock: bool) {
        self.lock = lock;
        self.emit(GraphwarEvent::LockInfo(ge::LockInfoEvent { lock }));
    }

    /// Updates the room name and emits `GameNameInfo`.
    pub fn set_name(&mut self, name: String) {
        self.game_name = name;
        self.emit(GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent {
            game_name: self.game_name.clone(),
        }));
    }

    /// Assigns `EffectType::Ash` to all soldiers owned by `entity_id` when its skin has the bot prefix.
    pub fn handle_graphics_info(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
            entity_id,
            graphics_str,
        }) = event
        else {
            panic!()
        };
        if !graphics_str.starts_with(BOT_SKIN_PREFIX) {
            return;
        }
        let soldiers = self.get_module::<SoldierTable>();
        let effects = self.get_module::<GraphwarEntityEffectManager>();
        let soldiers = soldiers.borrow();
        for sid in soldiers.get_soldiers_from_owner(*entity_id) {
            effects.borrow_mut().set_entity_effect(sid, EffectType::Ash);
        }
    }

    /// Cleans up `removed_entities`, spawns `Death` effects for living soldiers owned by `entity_id`,
    /// removes `entity_id` from `pending_fire`, and triggers `fire_functions` if no pending shooters remain.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.removed_entities.retain(|&id| id != entity_id);
        let soldiers = self.get_module::<SoldierTable>();
        let life = self.get_module::<LifeState>();
        let effects = self.get_module::<GraphwarEffectManager>();
        let positions = self.get_module::<GraphwarPlanePosManager>();
        let clock = self.get_module::<GraphwarTickHandler>();
        {
            let soldiers = soldiers.borrow();
            for sid in soldiers.get_soldiers_from_owner(entity_id) {
                let life = life.borrow();
                if life.get_alive(sid) != Some(true) {
                    continue;
                }
                let positions = positions.borrow();
                if let Some(pos) = positions.get_position(sid) {
                    let tick = clock.borrow().current_tick;
                    let mut effects = effects.borrow_mut();
                    effects.add_new_effect((pos.pos_x, pos.pos_y), EffectType::Death, tick);
                }
            }
        }
        self.pending_fire.retain(|&id| id != entity_id);
        if self.pending_fire.is_empty()
            && self.is_server
            && self.state == GameState::WaitingForFunctions
        {
            self.fire_functions();
        }
    }

    /// Schedules the end-of-turn callback at `trigger_tick` to increment turn count, evaluate win/limit
    /// conditions, optionally revive surviving target sets, or advance to the next turn.
    pub fn queue_end_turn_trigger(&mut self, trigger_tick: u32) {
        self.pending_tick_triggers
            .entry(trigger_tick)
            .or_default()
            .push(Box::new(|gsm| {
                gsm.set_turn_count(gsm.turn_count.wrapping_add(1));
                let at_limit = gsm.turn_limit.is_some_and(|limit| gsm.turn_count >= limit);
                let (first, second) = gsm.get_alive_teams();
                if at_limit || !first || !second {
                    gsm.set_state(GameState::EndingGame);
                    gsm.return_to_setup_tick =
                        Some(gsm.current_tick().wrapping_add(ENDING_TO_SETUP_DELAY_TICKS));
                    return;
                }
                if gsm.reset_targets_on_partial_hit {
                    let targets = gsm.get_module::<GraphwarTargetManager>();
                    let life = gsm.get_module::<LifeState>();
                    let any_alive = targets
                        .borrow()
                        .get_all_targets()
                        .any(|&id| life.borrow().get_alive(id) == Some(true));
                    if any_alive {
                        for &id in targets.borrow().get_all_targets() {
                            life.borrow_mut().set_alive(id, true, None);
                        }
                    }
                }
                gsm.get_module::<TurnManager>().borrow().next_turn();
                gsm.set_state(GameState::WaitingForFunctions);
            }));
    }

    /// Admits a new connection during unlocked `Setup` if below `MAX_PLAYERS` (sending `GameStateInfo`
    /// and `GameNameInfo`), kicks it with `ConnectionRemoved` if locked or not in `Setup`, and silently
    /// ignores it when the room already has 10 players.
    pub fn handle_new_connection_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id }) = event else {
            panic!()
        };
        if self.state != GameState::Setup || self.lock {
            self.emit(GraphwarEvent::ConnectionRemoved(
                ge::ConnectionRemovedEvent {
                    connection_id,
                    reason: None,
                },
            ));
            return;
        }
        let players = self.get_module::<GraphwarPlayerManager>();
        if players.borrow().get_num_players() >= MAX_PLAYERS as u32 {
            return;
        }
        self.emit(GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent {
            game_state: self.state,
        }));
        self.emit(GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent {
            game_name: self.game_name.clone(),
        }));
        self.players.push(connection_id);
    }

    /// Removes all players owned by a disconnected connection, advances synchronization if no awaited
    /// connections remain, and emits `ClearBansRequest` if the departing connection was the room leader.
    pub fn handle_connection_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent { connection_id, .. }) =
            event
        else {
            panic!()
        };
        let players = self.get_module::<GraphwarPlayerManager>();
        let min_id = players.borrow().get_leader_connection_id();
        let owners = self.get_module::<GraphwarPlayerManager>();
        let ids = owners.borrow().get_players_from_connection(connection_id);
        for player_id in ids {
            self.removed_entities.push(player_id);
            self.emit(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
                entity_id: player_id,
            }));
        }
        self.players.retain(|&id| id != connection_id);
        if self.is_server && self.state == GameState::SynchronizingResults {
            self.sync_waiting.retain(|&id| id != connection_id);
            if self.sync_waiting.is_empty() {
                self.execute_results();
            }
        }
        if min_id == Some(connection_id) {
            self.emit(GraphwarEvent::ClearBansRequest(ge::ClearBansRequestEvent {}));
        }
    }

    /// Returns `true` if both teams have at least one soldier or target and `removed_entities` is empty.
    pub(crate) fn can_start(&self) -> bool {
        let teams = self.get_module::<TeamTable>();
        let soldiers = self.get_module::<SoldierTable>();
        let targets = self.get_module::<GraphwarTargetManager>();
        let mut present = [false; 2];
        let mut visit = |id| {
            if let Some(team) = teams.borrow().get_team(id) {
                present[team as usize] = true;
            }
        };
        for &id in soldiers.borrow().get_all_soldiers() {
            visit(id);
        }
        for &id in targets.borrow().get_all_targets() {
            visit(id);
        }
        drop((targets, soldiers, teams));
        present[0] && present[1] && self.removed_entities.is_empty()
    }

    /// Cycles the axis display mode during `Setup`.
    pub fn request_axis_mode_change(&mut self) {
        if self.state != GameState::Setup {
            return;
        }
        let modes = self.get_module::<GraphwarModeManager>();
        let next = AXIS_MODE_CHANGE[modes.borrow().get_axis_mode() as usize];
        modes.borrow_mut().set_axis_mode(next);
    }

    /// Cycles the turn timer mode during `Setup`.
    pub fn request_time_mode_change(&mut self) {
        if self.state != GameState::Setup {
            return;
        }
        let modes = self.get_module::<GraphwarModeManager>();
        let next = TIME_MODE_CHANGE[modes.borrow().get_time_mode() as usize];
        modes.borrow_mut().set_time_mode(next);
    }

    /// Toggles between sequential and simultaneous turns during `Setup`.
    pub fn request_turn_mode_change(&mut self) {
        if self.state != GameState::Setup {
            return;
        }
        let turns = self.get_module::<TurnManager>();
        let next = match turns.borrow().get_turn_mode() {
            TurnMode::SequentialTurns => TurnMode::SimultaneousTurns,
            TurnMode::SimultaneousTurns => TurnMode::SequentialTurns,
        };
        turns.borrow_mut().set_turn_mode(next);
    }

    /// Toggles between normal and differential-equation function modes during `Setup`.
    pub fn request_function_mode_change(&mut self) {
        if self.state != GameState::Setup {
            return;
        }
        let modes = self.get_module::<GraphwarModeManager>();
        let next = match modes.borrow().get_function_mode() {
            FunctionMode::NormalFunction => FunctionMode::DiffEqFunction,
            FunctionMode::DiffEqFunction => FunctionMode::NormalFunction,
        };
        modes.borrow_mut().set_function_mode(next);
    }

    /// Processes `-skip` chat votes on the server and regenerates/restarts the match once all players agree.
    pub fn handle_chat_message(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::ChatMessage(ge::ChatMessageEvent { entity_id, message }) = event else {
            panic!()
        };
        if self.register_skip_vote(*entity_id, message) == SkipVote::AllVoted {
            self.setup_and_start_game();
        }
    }

    pub(crate) fn register_skip_vote(&mut self, entity_id: u32, message: &str) -> SkipVote {
        if message != "-skip" || !self.is_server {
            return SkipVote::Ignored;
        }
        if !self.skip_votes.contains(&entity_id) {
            self.skip_votes.push(entity_id);
        }
        if self.players.iter().all(|p| self.skip_votes.contains(p))
            && self.state == GameState::WaitingForFunctions
            && !self.game_name.starts_with("Level")
        {
            SkipVote::AllVoted
        } else {
            SkipVote::Recorded
        }
    }
}

impl GraphwarGameStateManager {
    /// Queues `EntityRemoved` for every currently registered player entity.
    pub fn remove_all_players(&mut self, players: &GraphwarPlayerManager) -> Vec<Event> {
        let ids: Vec<u32> = players.get_all_players().copied().collect();
        let mut out = Vec::with_capacity(ids.len());
        for id in ids {
            self.removed_entities.push(id);
            self.emit(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
                entity_id: id,
            }));
            out.push(Event::EntityRemoved);
        }
        out
    }

    /// Removes one soldier from `player_id` when in `Setup`.
    pub fn request_remove_soldier(&mut self, player_id: u32) {
        if self.state == GameState::Setup {
            self.remove_soldier_from_player(player_id);
        }
    }

    /// Queues `EntityRemoved` for the last soldier collected for `player_id`, if any.
    pub fn remove_soldier_from_player(&mut self, player_id: u32) {
        let soldiers = self.get_module::<SoldierTable>();
        let owned = soldiers.borrow().get_soldiers_from_owner(player_id);
        if let Some(&last) = owned.last() {
            self.removed_entities.push(last);
            self.emit(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
                entity_id: last,
            }));
        }
    }

    /// Adjusts `player_id`'s soldier count to `want` during `Setup` by adding or removing soldiers.
    pub fn set_player_num_soldiers(&mut self, player_id: u32, want: u32) {
        if self.state != GameState::Setup {
            return;
        }
        let soldiers = self.get_module::<SoldierTable>();
        let have = soldiers.borrow().get_soldiers_from_owner(player_id).len();
        let want = want as usize;
        for _ in have..want {
            self.add_soldier_to_player(player_id);
        }
        for _ in want..have {
            self.remove_soldier_from_player(player_id);
        }
    }

    /// Removes `player_id` during `Setup`, emitting `BanConnectionRequest` if owned by a non-leader connection.
    pub fn request_remove_player(&mut self, player_id: u32) {
        if self.state != GameState::Setup {
            return;
        }
        let players = self.get_module::<GraphwarPlayerManager>();
        let owner = players.borrow().get_player_connection_id(player_id);
        let leader = players.borrow().get_leader_connection_id();
        if let (Some(conn), Some(min)) = (owner, leader) {
            if conn != min {
                self.emit(GraphwarEvent::BanConnectionRequest(
                    ge::BanConnectionRequestEvent {
                        player_connection_id: conn,
                        leader_connection_id: min,
                    },
                ));
            }
        }
        self.removed_entities.push(player_id);
        self.emit(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: player_id,
        }));
    }

    /// Marks all pending shooters owned by `player_id` as fired during `WaitingForFunctions`
    /// and triggers `fire_functions` on the server once `pending_fire` becomes empty.
    pub fn request_fire_function(&mut self, player_id: u32) -> bool {
        if self.state != GameState::WaitingForFunctions {
            return false;
        }
        let soldiers = self.get_module::<SoldierTable>();
        self.pending_fire.retain(|&soldier_id| {
            let soldiers = soldiers.borrow();
            if soldiers.get_soldier_owner(soldier_id) != Some(player_id) {
                return true;
            }
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::FunctionFire(ge::FunctionFireEvent {
                    soldier_id,
                }));
            false
        });

        if self.pending_fire.is_empty() && self.is_server {
            self.fire_functions();
            true
        } else {
            false
        }
    }

    /// Removes `owner_id` from `pending_fire` when `FunctionPoints` arrives during result calculation
    /// or synchronization, emitting `FunctionsCalculated` once all expected trajectories are received.
    pub fn handle_function_points(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent { owner_id, .. }) = event else {
            panic!()
        };
        if matches!(
            self.state,
            GameState::CalculatingResults | GameState::SynchronizingResults
        ) {
            self.pending_fire.retain(|&id| id != owner_id);
            if self.pending_fire.is_empty() {
                self.emit(GraphwarEvent::FunctionsCalculated(
                    ge::FunctionsCalculatedEvent {},
                ));
            }
        }
    }

    /// Removes `soldier_id` from `pending_fire` and unconditionally broadcasts `FunctionFire`.
    pub fn report_fired_function(&mut self, soldier_id: u32) -> Vec<Event> {
        self.pending_fire.retain(|&x| x != soldier_id);
        self.emit(GraphwarEvent::FunctionFire(ge::FunctionFireEvent {
            soldier_id,
        }));
        vec![Event::FunctionFire]
    }

    /// Switches `player_id` and all of their soldiers to the opposing team and assigns a new team color during `Setup`.
    pub fn request_change_team(&mut self, player_id: u32) {
        if self.state != GameState::Setup {
            return;
        }
        let teams = self.get_module::<TeamTable>();
        let Some(team) = teams.borrow_mut().get_team(player_id) else {
            return;
        };
        let to = team.other();
        teams.borrow_mut().add_to_team(player_id, to);
        let colors = self.get_module::<GraphwarColorManager>();
        colors.borrow_mut().add_team_color(player_id, to);
        let soldiers = self.get_module::<SoldierTable>();
        for id in soldiers.borrow().get_soldiers_from_owner(player_id) {
            teams.borrow_mut().add_to_team(id, to);
        }
    }

    /// Allocates a new player entity for `connection_id` during `Setup` if below `MAX_PLAYERS`,
    /// assigning them to the less-populated team and allocating a team color.
    pub fn request_new_player(&mut self, connection_id: u32) -> Option<u32> {
        if self.state != GameState::Setup {
            return None;
        }
        let players = self.get_module::<GraphwarPlayerManager>();
        if players.borrow().get_num_players() >= MAX_PLAYERS as u32 {
            return None;
        }
        let id = players.borrow_mut().add_new_player(connection_id);
        let teams = self.get_module::<TeamTable>();
        let team = teams.borrow().get_most_empty_team();
        teams.borrow_mut().add_to_team(id, team);
        let colors = self.get_module::<GraphwarColorManager>();
        colors.borrow_mut().add_team_color(id, team);
        Some(id)
    }

    /// Adds a soldier to `player_id` when in `Setup`.
    pub fn request_add_soldier(&mut self, player_id: u32) {
        if self.state == GameState::Setup {
            self.add_soldier_to_player(player_id);
        }
    }

    /// Spawns a soldier for `player_id` (up to `MAX_SOLDIERS_PER_PLAYER`), inheriting the owner's
    /// team, skin, face, hat, and corresponding death effect (`Ash` for bots, `Death` for humans).
    pub fn add_soldier_to_player(&mut self, player_id: u32) {
        let soldiers = self.get_module::<SoldierTable>();
        let teams = self.get_module::<TeamTable>();
        let graphics = self.get_module::<GraphwarGraphicsManager>();
        let effects = self.get_module::<GraphwarEntityEffectManager>();
        if soldiers.borrow().get_soldiers_from_owner(player_id).len() >= MAX_SOLDIERS_PER_PLAYER {
            return;
        }
        let id = soldiers.borrow_mut().add_new_soldier(player_id);
        let team = teams.borrow_mut().get_team(player_id);
        if let Some(team) = team {
            teams.borrow_mut().add_to_team(id, team);
        }
        let skin = graphics.borrow().get_skin_graphics(player_id).cloned();
        if let Some(value) = &skin {
            graphics
                .borrow_mut()
                .set_skin_graphics(id, value.clone());
        }
        let face = graphics.borrow().get_face_graphics(player_id).cloned();
        if let Some(value) = face {
            graphics.borrow_mut().set_face_graphics(id, value);
        }
        let hat = graphics.borrow().get_hat_graphics(player_id).cloned();
        if let Some(value) = hat {
            graphics.borrow_mut().set_hat_graphics(id, value);
        }
        let effect = if skin
            .as_deref()
            .is_some_and(|s| s.starts_with(BOT_SKIN_PREFIX))
        {
            EffectType::Ash
        } else {
            EffectType::Death
        };
        effects.borrow_mut().set_entity_effect(id, effect);
    }

    /// Updates the raw function expression for all active-turn soldiers owned by `player_id`.
    pub fn request_update_function(&mut self, player_id: u32, function: &str) {
        if self.state != GameState::WaitingForFunctions {
            return;
        }
        let turns = self.get_module::<TurnManager>();
        let soldiers = self.get_module::<SoldierTable>();
        let turns = turns.borrow();
        for sid in turns.get_current_turn_soldiers() {
            let soldiers = soldiers.borrow();
            if soldiers.get_soldier_owner(sid) == Some(player_id) {
                self.get_module::<GraphwarFunctionManager>()
                    .borrow_mut()
                    .set_function(sid, function, None);
            }
        }
    }

    /// Creates a target entity on `team` with the `"target"` skin and `Spark` hit effect.
    pub fn add_target(&mut self, team: GraphwarTeam) {
        let targets = self.get_module::<GraphwarTargetManager>();
        let graphics = self.get_module::<GraphwarGraphicsManager>();
        let effects = self.get_module::<GraphwarEntityEffectManager>();
        let id = targets.borrow_mut().add_new_target();
        let teams = self.get_module::<TeamTable>();
        teams.borrow_mut().add_to_team(id, team);
        graphics
            .borrow_mut()
            .set_skin_graphics(id, "target".to_owned());
        effects.borrow_mut().set_entity_effect(id, EffectType::Spark);
    }

    /// Marks all registered soldiers and targets alive with no pending death tick.
    pub fn set_all_alive(&mut self) {
        let life = self.get_module::<LifeState>();
        let soldiers = self.get_module::<SoldierTable>();
        for &id in soldiers.borrow().get_all_soldiers() {
            life.borrow_mut().set_alive(id, true, None);
        }
        let targets = self.get_module::<GraphwarTargetManager>();
        for &id in targets.borrow().get_all_targets() {
            life.borrow_mut().set_alive(id, true, None);
        }
    }

    /// Consumes buffered `shot_results`, schedules the end-of-turn trigger, queues trajectory
    /// activations, obstacle craters, entity deaths, and visual effects, and enters `ExecutingResults`.
    #[allow(clippy::too_many_arguments)]
    pub fn execute_results_on_container(
        &mut self,
        current_tick: u32,
        functions: &mut GraphwarFunctionManager,
        obstacles: &mut GraphwarObstacleManager,
        life: &mut LifeState,
        positions: &GraphwarPlanePosManager,
        entity_effects: &GraphwarEntityEffectManager,
        effects: &mut GraphwarEffectManager,
    ) -> ExecuteResultsPlan {
        self.pending_tick_triggers.clear();

        let mut end_turn_tick = current_tick.wrapping_add(1);
        for res in &self.shot_results {
            if let ShotResult::Path { points, .. } = res {
                let candidate = current_tick
                    .wrapping_add(EXECUTION_END_TURN_OFFSET_TICKS)
                    .wrapping_add((points.len() as u32) / EXECUTION_POINTS_PER_TICK);
                if candidate > end_turn_tick {
                    end_turn_tick = candidate;
                }
            }
        }
        self.queue_end_turn_trigger(end_turn_tick);

        let drained = std::mem::take(&mut self.shot_results);
        let mut active_functions = Vec::new();
        let mut emitted_effects = Vec::new();
        let mut destroyed_obstacles = Vec::new();
        let mut queued_deaths = Vec::new();
        let mut events = Vec::new();

        for item in drained {
            match item {
                ShotResult::Path {
                    owner: owner_id,
                    points,
                } => {
                    let active_tick = current_tick.wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    functions.set_function_active_tick(owner_id, Some(active_tick));
                    active_functions.push((owner_id, active_tick));
                    events.push(Event::FunctionActive);

                    if let Some(&(end_x, end_y)) = points.last() {
                        let explosion_tick = active_tick
                            .wrapping_add((points.len() as u32) / EXECUTION_POINTS_PER_TICK);
                        let effect_id = effects.add_new_effect(
                            (end_x, end_y),
                            EffectType::Explosion,
                            explosion_tick,
                        );
                        emitted_effects.push(EffectInfo {
                            pos_x: end_x,
                            pos_y: end_y,
                            effect_id,
                            start_tick: explosion_tick,
                            effect_type: EffectType::Explosion,
                        });
                        events.push(Event::EffectInfo);
                    }
                }
                ShotResult::Obstacle {
                    x: pos_x,
                    y: pos_y,
                    index: step_index,
                    ..
                } => {
                    let destroy_tick = current_tick
                        .wrapping_add(step_index / EXECUTION_POINTS_PER_TICK)
                        .wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    obstacles.queue_destroy_obstacle(
                        [pos_x, pos_y],
                        OBSTACLE_HOLE_RADIUS,
                        destroy_tick,
                    );
                    destroyed_obstacles.push(QueuedObstacleDestruction {
                        pos_x,
                        pos_y,
                        radius: OBSTACLE_HOLE_RADIUS,
                        tick: destroy_tick,
                    });
                    events.push(Event::QueueDestroyObstacle);
                }
                ShotResult::Miss { .. } | ShotResult::Count { .. } => {}
                ShotResult::Hit {
                    target: entity_id,
                    index: step_index,
                } => {
                    let death_tick = current_tick
                        .wrapping_add(step_index / EXECUTION_POINTS_PER_TICK)
                        .wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    life.set_queued_death(entity_id, death_tick);
                    queued_deaths.push(QueuedLifeDeath {
                        entity_id,
                        tick: death_tick,
                    });
                    events.push(Event::LifeQueuedDeath);

                    if let Some(pos) = positions.get_position(entity_id) {
                        if let Some(effect_type) = entity_effects.get_entity_effect(entity_id) {
                            let effect_id = effects.add_new_effect(
                                (pos.pos_x, pos.pos_y),
                                effect_type,
                                death_tick,
                            );
                            emitted_effects.push(EffectInfo {
                                pos_x: pos.pos_x,
                                pos_y: pos.pos_y,
                                effect_id,
                                start_tick: death_tick,
                                effect_type,
                            });
                            events.push(Event::EffectInfo);
                        }
                    }
                }
            }
        }

        self.set_state(GameState::ExecutingResults);
        events.push(Event::GameStateInfo);

        ExecuteResultsPlan {
            current_tick,
            end_turn_tick,
            active_functions,
            effects: emitted_effects,
            destroyed_obstacles,
            queued_deaths,
            events,
        }
    }

    /// Transitions to `CalculatingResults`, flushes remaining `pending_fire` soldiers, computes
    /// origin-corrected functions and shot trajectories on a cloned obstacle mask, and either executes
    /// immediately (when no trajectories were produced) or enters `SynchronizingResults`.
    #[allow(clippy::too_many_arguments)]
    pub fn fire_functions_on_container(
        &mut self,
        current_tick: u32,
        turns: &TurnManager,
        teams: &TeamTable,
        positions: &GraphwarPlanePosManager,
        obstacles: &mut GraphwarObstacleManager,
        life: &mut LifeState,
        functions: &mut GraphwarFunctionManager,
        modes: &GraphwarModeManager,
        entity_effects: &GraphwarEntityEffectManager,
        effects: &mut GraphwarEffectManager,
    ) -> FireFunctionsPlan {
        self.set_state(GameState::CalculatingResults);

        for &soldier_id in &self.pending_fire {
            self.emit(GraphwarEvent::FunctionFire(ge::FunctionFireEvent {
                soldier_id,
            }));
        }
        self.pending_fire.clear();

        let turn_soldiers: Vec<u32> = turns.get_current_turn_soldiers();

        for &sid in &turn_soldiers {
            let pos = positions.get_position(sid);
            let team = teams.get_team(sid);
            let raw_text = functions.get_function_text(sid).unwrap_or_default();
            match modes.function_mode {
                FunctionMode::DiffEqFunction => {
                    functions.set_function(sid, &raw_text, Some(&raw_text));
                }
                FunctionMode::NormalFunction => {
                    if let (Some(team), Some(pos)) = (team, pos) {
                        let corrected = GraphwarShotCalculator::calculate_corrected_function(
                            &raw_text,
                            &[pos.pos_x, pos.pos_y],
                            team == GraphwarTeam::Team2,
                        );
                        functions.set_function(sid, &raw_text, Some(&corrected));
                    }
                }
            }
        }

        // Carve obstacles only on a cloned mask during calculation; live obstacle destructions apply at execution ticks.
        let cfg = ShotConfig {
            step: SHOT_STEP,
            mask: Arc::new(Mutex::new(obstacles.data.lock().unwrap().cells.clone())),
            positions: Arc::clone(&positions.data),
            life: Arc::clone(&life.data),
            turn: Arc::clone(&turns.data),
            functions: Arc::clone(&functions.data),
            teams: Arc::clone(&teams.data),
            rasterize_obstacles: true,
            function_mode: modes.function_mode,
            enabled: true,
            count_obstacles: false,
        };
        self.shot_results = GraphwarShotCalculator::calculate_shot_results(&cfg);

        if self.shot_results.is_empty() {
            let exec = self.execute_results_on_container(
                current_tick,
                functions,
                obstacles,
                life,
                positions,
                entity_effects,
                effects,
            );
            return FireFunctionsPlan {
                shot_count: 0,
                sync_waiting: Vec::new(),
                next_state: GameState::ExecutingResults,
                executed_immediately: Some(exec),
            };
        }

        let mut shot_count = 0usize;
        for res in &self.shot_results {
            if let ShotResult::Path {
                owner: owner_id,
                points,
            } = res
            {
                shot_count += 1;
                functions.set_function_points(*owner_id, Some(points.clone()));
            }
        }

        self.sync_waiting = self.players.clone();
        let sync_waiting = self.sync_waiting.clone();
        self.set_state(GameState::SynchronizingResults);

        FireFunctionsPlan {
            shot_count,
            sync_waiting,
            next_state: GameState::SynchronizingResults,
            executed_immediately: None,
        }
    }
}

/// Obstacle destruction scheduled by `execute_results_on_container`.
#[derive(Debug, Clone, PartialEq)]
pub struct QueuedObstacleDestruction {
    pub pos_x: f64,
    pub pos_y: f64,
    pub radius: f64,
    pub tick: u32,
}

/// Entity death scheduled by `execute_results_on_container`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct QueuedLifeDeath {
    pub entity_id: u32,
    pub tick: u32,
}

/// Summary receipt returned by `GraphwarGameStateManager::execute_results_on_container`.
#[derive(Debug, Clone, PartialEq)]
pub struct ExecuteResultsPlan {
    pub current_tick: u32,
    pub end_turn_tick: u32,
    pub active_functions: Vec<(u32, u32)>,
    pub effects: Vec<EffectInfo>,
    pub destroyed_obstacles: Vec<QueuedObstacleDestruction>,
    pub queued_deaths: Vec<QueuedLifeDeath>,
    pub events: Vec<Event>,
}

/// Summary receipt returned by `GraphwarGameStateManager::fire_functions_on_container`.
#[derive(Debug, Clone, PartialEq)]
pub struct FireFunctionsPlan {
    pub shot_count: usize,
    pub sync_waiting: Vec<u32>,
    pub next_state: GameState,
    pub executed_immediately: Option<ExecuteResultsPlan>,
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_state_manager__inline_tests.rs"]
mod inline_tests;

/// Flight phase of a locally tracked trajectory.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ShotPhase {
    Idle,
    InFlight,
}

/// Victim category for a planned trajectory hit.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum KillKind {
    Soldier,
    Target,
}

/// Scheduled entity hit that lands once the trajectory reveals up to `point`.
#[derive(Debug, Clone, PartialEq)]
pub struct PlannedKill {
    /// Zero-based trajectory point index at which the hit occurs.
    pub point: usize,
    pub kind: KillKind,
    /// Soldier index when `kind == KillKind::Soldier`, or `-1` for targets.
    pub index: i64,
    /// Target entity ID when `kind == KillKind::Target`, or `-1` for soldiers.
    pub target_id: i64,
    /// Victim world position (used for spawning the hit effect).
    pub pos: (f64, f64),
}

impl PlannedKill {
    pub fn soldier(point: usize, index: i64, pos: (f64, f64)) -> Self {
        PlannedKill {
            point,
            kind: KillKind::Soldier,
            index,
            target_id: -1,
            pos,
        }
    }

    pub fn target(point: usize, target_id: i64, pos: (f64, f64)) -> Self {
        PlannedKill {
            point,
            kind: KillKind::Target,
            index: -1,
            target_id,
            pos,
        }
    }
}

/// Visual/state event emitted as a trajectory advances or finishes.
#[derive(Debug, Clone, PartialEq)]
pub enum ShotEvent {
    SoldierKilled {
        point: usize,
        index: i64,
        pos: (f64, f64),
    },
    TargetKilled {
        point: usize,
        target_id: i64,
        pos: (f64, f64),
    },
    Arrived {
        stop: (f64, f64),
    },
}

/// Result of calling `ShotLifecycle::settle`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SettleOutcome {
    /// `true` if this call settled a new turn, `false` if the shot had already settled.
    pub settled: bool,
    /// Cumulative number of settled turns.
    pub turns_used: i64,
}

/// Tracks progressive point reveal, deduplicated hit landing, and turn settlement for a fired shot.
#[derive(Debug, Clone)]
pub struct ShotLifecycle {
    phase: ShotPhase,
    total_points: usize,
    reveal: usize,
    pending: std::collections::VecDeque<PlannedKill>,
    stop: (f64, f64),
    settled: bool,
    turns_used: i64,
    hit_soldiers: Vec<i64>,
    hit_targets: Vec<i64>,
    kills_landed: i64,
    targets_landed: i64,
}

impl Default for ShotLifecycle {
    fn default() -> Self {
        ShotLifecycle::new()
    }
}

impl ShotLifecycle {
    pub fn new() -> Self {
        ShotLifecycle {
            phase: ShotPhase::Idle,
            total_points: 0,
            reveal: 0,
            pending: std::collections::VecDeque::new(),
            stop: (0.0, 0.0),
            settled: false,
            turns_used: 0,
            hit_soldiers: Vec::new(),
            hit_targets: Vec::new(),
            kills_landed: 0,
            targets_landed: 0,
        }
    }

    /// Resets flight state and cumulative turn count.
    pub fn reset(&mut self) {
        *self = ShotLifecycle::new();
    }

    /// Starts tracking a trajectory with `total_points`, sorting all planned hits by point index.
    pub fn begin(
        &mut self,
        total_points: usize,
        kills: Vec<PlannedKill>,
        target_kills: Vec<PlannedKill>,
        stop: (f64, f64),
        already_settled: bool,
    ) {
        self.phase = ShotPhase::InFlight;
        self.total_points = total_points;
        self.reveal = 0;
        self.stop = stop;
        self.settled = already_settled;
        self.hit_soldiers.clear();
        self.hit_targets.clear();
        self.kills_landed = 0;
        self.targets_landed = 0;
        self.pending = kills.into_iter().chain(target_kills).collect();
        self.pending
            .make_contiguous()
            .sort_by(|a, b| a.point.cmp(&b.point).then(a.kind_index().cmp(&b.kind_index())));
    }

    pub fn total_points(&self) -> usize {
        self.total_points
    }

    /// Returns `true` when fewer than 2 points exist or all points have been revealed.
    pub fn arrived(&self) -> bool {
        self.total_points < 2 || self.reveal >= self.total_points
    }

    /// Advances the revealed point count to `reveal` and returns any newly landed hits and arrival event.
    pub fn advance(&mut self, reveal: usize) -> Vec<ShotEvent> {
        let mut out = Vec::new();
        if self.phase != ShotPhase::InFlight {
            return out;
        }
        if reveal > self.reveal {
            self.reveal = reveal;
        }
        self.land_until(self.reveal, &mut out);
        if self.arrived() {
            self.reveal = self.reveal.max(self.total_points);
            self.land_until(usize::MAX, &mut out);
            self.phase = ShotPhase::Idle;
            out.push(ShotEvent::Arrived { stop: self.stop });
        }
        out
    }

    fn land_until(&mut self, upto: usize, out: &mut Vec<ShotEvent>) {
        while let Some(k) = self.pending.front() {
            if k.point > upto {
                break;
            }
            let k = self
                .pending
                .pop_front()
                .expect("front already checked non-empty");
            match k.kind {
                KillKind::Soldier => {
                    if self.hit_soldiers.contains(&k.index) {
                        continue;
                    }
                    self.hit_soldiers.push(k.index);
                    self.kills_landed += 1;
                    out.push(ShotEvent::SoldierKilled {
                        point: k.point,
                        index: k.index,
                        pos: k.pos,
                    });
                }
                KillKind::Target => {
                    if self.hit_targets.contains(&k.target_id) {
                        continue;
                    }
                    self.hit_targets.push(k.target_id);
                    self.targets_landed += 1;
                    out.push(ShotEvent::TargetKilled {
                        point: k.point,
                        target_id: k.target_id,
                        pos: k.pos,
                    });
                }
            }
        }
    }

    /// Immediately reveals all remaining points and completes flight.
    pub fn flush(&mut self) -> Vec<ShotEvent> {
        self.advance(usize::MAX)
    }

    /// Lands all remaining hits immediately without emitting `Arrived` or leaving `InFlight`.
    pub fn land_all(&mut self) -> Vec<ShotEvent> {
        let mut out = Vec::new();
        if self.phase != ShotPhase::InFlight {
            return out;
        }
        self.land_until(usize::MAX, &mut out);
        out
    }

    /// Marks the current shot as settled once and increments `turns_used`.
    pub fn settle(&mut self) -> SettleOutcome {
        if self.settled {
            return SettleOutcome {
                settled: false,
                turns_used: self.turns_used,
            };
        }
        self.settled = true;
        self.turns_used += 1;
        SettleOutcome {
            settled: true,
            turns_used: self.turns_used,
        }
    }

    /// Aborts an in-flight shot and clears unlanded hits.
    pub fn abort(&mut self) {
        self.phase = ShotPhase::Idle;
        self.pending.clear();
    }

    pub fn phase(&self) -> ShotPhase {
        self.phase
    }

    pub fn in_flight(&self) -> bool {
        self.phase == ShotPhase::InFlight
    }

    pub fn revealed(&self) -> usize {
        self.reveal
    }

    pub fn pending_count(&self) -> usize {
        self.pending.len()
    }

    pub fn pending_soldiers(&self) -> usize {
        self.pending
            .iter()
            .filter(|k| k.kind == KillKind::Soldier)
            .count()
    }

    pub fn pending_targets(&self) -> usize {
        self.pending
            .iter()
            .filter(|k| k.kind == KillKind::Target)
            .count()
    }

    pub fn kills_landed(&self) -> i64 {
        self.kills_landed
    }

    pub fn targets_landed(&self) -> i64 {
        self.targets_landed
    }

    pub fn settled(&self) -> bool {
        self.settled
    }

    pub fn turns_used(&self) -> i64 {
        self.turns_used
    }

    pub fn snapshot(&self) -> LifecycleSnapshot {
        LifecycleSnapshot {
            in_flight: self.in_flight(),
            revealed: self.reveal,
            total_points: self.total_points,
            pending: self.pending.len(),
            kills_landed: self.kills_landed,
            targets_landed: self.targets_landed,
            settled: self.settled,
            turns_used: self.turns_used,
        }
    }
}

impl PlannedKill {
    fn kind_index(&self) -> u8 {
        match self.kind {
            KillKind::Soldier => 0,
            KillKind::Target => 1,
        }
    }
}

/// Read-only state snapshot of a `ShotLifecycle`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LifecycleSnapshot {
    pub in_flight: bool,
    pub revealed: usize,
    pub total_points: usize,
    pub pending: usize,
    pub kills_landed: i64,
    pub targets_landed: i64,
    pub settled: bool,
    pub turns_used: i64,
}

/// Zero-based team index (`1` = `Team2`) to which campaign targets belong.
pub const TARGET_TEAM: i64 = 1;

/// Descriptive classification of a level's objective composition.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LevelKind {
    Versus,
    Targets,
    Both,
}

impl LevelKind {
    pub fn as_str(self) -> &'static str {
        match self {
            LevelKind::Versus => "versus",
            LevelKind::Targets => "targets",
            LevelKind::Both => "both",
        }
    }

    fn from_flags(has_targets: bool, has_opponent: bool) -> Self {
        match (has_targets, has_opponent) {
            (true, true) => LevelKind::Both,
            (true, false) => LevelKind::Targets,
            (false, _) => LevelKind::Versus,
        }
    }
}

/// Survival and turn-counter snapshot evaluated by `LevelRules`.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct MatchState {
    pub alive_team0: i64,
    pub alive_team1: i64,
    pub teams_present: Vec<i64>,
    pub targets_total: i64,
    pub targets_alive: i64,
    pub turns_used: i64,
}

impl MatchState {
    pub fn alive_of(&self, team: i64) -> i64 {
        match team {
            0 => self.alive_team0,
            1 => self.alive_team1,
            _ => 0,
        }
    }

    /// Total surviving entities for `team`, counting both soldiers and (for `TARGET_TEAM`) targets.
    pub fn survivors_of(&self, team: i64) -> i64 {
        let mut n = self.alive_of(team);
        if team == TARGET_TEAM && self.targets_total > 0 {
            n += self.targets_alive;
        }
        n
    }
}

/// Match outcome verdict computed by `LevelRules::evaluate`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Verdict {
    pub over: bool,
    pub human_won: bool,
    pub winner_team: i64,
    pub reason: &'static str,
}

/// Offline rule evaluator for campaign and versus match states.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LevelRules {
    pub kind: LevelKind,
    pub human_team: i64,
    /// Turn limit (`0` indicates no limit).
    pub turn_limit: i64,
    pub level_index: i64,
    pub targets_planned: i64,
}

impl LevelRules {
    pub fn for_campaign(
        targets_planned: i64,
        has_bot: bool,
        turn_limit: i64,
        level_index: i64,
        human_team: i64,
    ) -> Self {
        LevelRules {
            kind: LevelKind::from_flags(targets_planned > 0, has_bot),
            human_team,
            turn_limit: turn_limit.max(0),
            level_index,
            targets_planned,
        }
    }

    pub fn for_versus(human_team: i64) -> Self {
        LevelRules {
            kind: LevelKind::Versus,
            human_team,
            turn_limit: 0,
            level_index: -1,
            targets_planned: 0,
        }
    }

    pub fn for_match(
        has_targets: bool,
        has_opponent: bool,
        turn_limit: i64,
        human_team: i64,
    ) -> Self {
        LevelRules {
            kind: LevelKind::from_flags(has_targets, has_opponent),
            human_team,
            turn_limit: turn_limit.max(0),
            level_index: -1,
            targets_planned: 0,
        }
    }

    pub fn kind_name(&self) -> &'static str {
        self.kind.as_str()
    }

    pub fn has_targets(&self) -> bool {
        matches!(self.kind, LevelKind::Targets | LevelKind::Both)
    }

    pub fn has_opponent_rule(&self) -> bool {
        matches!(self.kind, LevelKind::Versus | LevelKind::Both)
    }

    /// Evaluates whether the match has ended due to team elimination or turn-limit exhaustion.
    pub fn evaluate(&self, st: &MatchState) -> Verdict {
        let mut judged: Vec<i64> = Vec::new();
        for t in &st.teams_present {
            if !judged.contains(t) {
                judged.push(*t);
            }
        }
        if st.targets_total > 0 && !judged.contains(&TARGET_TEAM) {
            judged.push(TARGET_TEAM);
        }
        if judged.is_empty() {
            return Verdict {
                over: false,
                human_won: false,
                winner_team: self.human_team,
                reason: "no_verdict",
            };
        }

        let team1_alive = st.survivors_of(0) > 0;
        let team2_alive = st.survivors_of(1) > 0;
        let wiped: Vec<i64> = judged
            .iter()
            .copied()
            .filter(|t| st.survivors_of(*t) == 0)
            .collect();
        let limit_hit = self.turn_limit > 0 && st.turns_used >= self.turn_limit;

        if wiped.is_empty() && !limit_hit {
            return Verdict {
                over: false,
                human_won: false,
                winner_team: self.human_team,
                reason: "playing",
            };
        }

        let byte =
            GraphwarGameResult::from_alive(team1_alive, team2_alive, self.turn_limit > 0) as u8;
        let winner_from_byte = match byte {
            0 => Some(0),
            1 => Some(1),
            _ => None,
        };
        let human_won =
            winner_from_byte == Some(self.human_team) && !wiped.contains(&self.human_team);
        let reason: &'static str = if wiped.contains(&0) && wiped.contains(&1) {
            "mutual_wipe"
        } else if wiped.contains(&self.human_team) {
            "own_wiped"
        } else if !wiped.is_empty() {
            let w = wiped
                .iter()
                .copied()
                .find(|t| *t != self.human_team)
                .unwrap_or(TARGET_TEAM);
            if w == TARGET_TEAM && st.alive_of(w) == 0 && st.targets_total > 0 {
                "targets_cleared"
            } else {
                "enemy_wiped"
            }
        } else {
            "turn_limit"
        };

        let winner_team = winner_from_byte.unwrap_or_else(|| {
            if self.human_team == 0 {
                1
            } else {
                0
            }
        });
        Verdict {
            over: true,
            human_won,
            winner_team,
            reason,
        }
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_state_manager__gap_f3_tests.rs"]
mod gap_f3_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_state_manager__f3_boundary_tests.rs"]
mod f3_boundary_tests;

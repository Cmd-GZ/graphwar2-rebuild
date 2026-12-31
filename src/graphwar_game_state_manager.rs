//! Match state machine, roster management, shot synchronization, and round settlement manager.
//! Coordinates lobby setup, turn deadlines, function calculation/synchronization, trajectory execution, and win/draw resolution.

use crate::graphwar_color_manager::GraphwarColorManager;
use crate::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
use crate::graphwar_entity_effect_manager::{GraphwarEntityEffectManager, BOT_SKIN_PREFIX};
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_function_manager::GraphwarFunctionManager;
use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
use crate::graphwar_life_manager::GraphwarLifeManager;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_shot_calculator::GraphwarShotCalculator;
use crate::graphwar_soldier_manager::GraphwarSoldierManager;
use crate::graphwar_target_manager::GraphwarTargetManager;
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::graphwar_turn_manager::GraphwarTurnManager;
use crate::weak_caller::WeakCaller;
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use self::GraphwarGameState as GameState;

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

    /// Returns the zero-based state index (`0..=7`).
    pub const fn index(self) -> u8 {
        self.as_u8()
    }

    /// Converts a raw discriminant byte into a `GraphwarGameState`.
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

    /// Parses a wire protocol state name into a `GraphwarGameState`.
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

/// Alias for [`crate::graphwar_shot_calculator::GraphwarShotResult`].
pub use crate::graphwar_shot_calculator::GraphwarShotResult as ShotResult;

/// Scheduled callback invoked on a target simulation tick.
pub type TickTrigger = Box<dyn FnMut(&mut GraphwarGameStateManager)>;


/// Authoritative or mirrored room and match state manager.
pub struct GraphwarGameStateManager {
    pub(crate) self_weak: Weak<RefCell<Self>>,
    /// Current room display name.
    pub game_name: String,
    pub(crate) event_queue: Rc<RefCell<GraphwarEventQueue>>,
    modules: Weak<RefCell<GraphwarModuleContainer>>,
    /// Admitted connection IDs tracked for synchronization and `-skip` voting.
    pub players: Vec<u32>,
    /// Calculated shot outcomes buffered between `fire_functions` and `execute_results`.
    pub shot_results: Vec<ShotResult>,
    pub pending_tick_triggers: HashMap<u32, Vec<TickTrigger>>,
    /// Active-turn soldier IDs that have not yet fired or finished point synchronization.
    pub pending_fire: Vec<u32>,
    /// Connection IDs still expected to confirm `FunctionsCalculated` during `SynchronizingResults`.
    pub sync_waiting: Vec<u32>,
    /// Optional reason string recorded when a connection is terminated.
    pub disconnection_reason: Option<String>,
    /// Entity IDs that have submitted `-skip` votes in the current match.
    pub skip_votes: Vec<u32>,
    /// Entity IDs queued for removal whose `EntityRemoved` event has not yet been processed.
    pub removed_entities: Vec<u32>,
    /// Target tick after which the server automatically transitions from `EndingGame` back to `Setup`.
    pub return_to_setup_tick: Option<u32>,
    /// Optional maximum turn limit for campaign or timed matches.
    pub turn_limit: Option<u32>,
    pub turn_count: u32,
    /// `true` on the authoritative server instance, `false` on client instances.
    pub is_server: bool,
    /// When `true`, revives all targets at end of turn if at least one target survived.
    pub reset_targets_on_partial_hit: bool,
    /// Whether the lobby is locked against new connections.
    pub lock: bool,
    /// Decided match result once `EndingGame` is entered.
    pub winner: Option<GraphwarGameResult>,
    /// Current room and match lifecycle phase.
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
    assert!(offset_of!(G, modules) == 224);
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
        modules: Weak<RefCell<GraphwarModuleContainer>>,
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
            modules,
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

    /// Broadcasts the initial state before registering the seven event subscriptions.
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        modules: Weak<RefCell<GraphwarModuleContainer>>,
        is_server: bool,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self::initial(
                event_queue,
                modules,
                weak.clone(),
                is_server,
            ))
        });
        {
            let mut state = manager.borrow_mut();
            let initial = state.state;
            state.set_state(initial);
        }
        manager
            .borrow_mut()
            .subscribe_to_events_event_handler(handler);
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

    /// Updates `turn_limit` and emits `TurnLimitInfo`.
    pub fn set_turn_limit(&mut self, limit: Option<u32>) {
        self.turn_limit = limit;
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::TurnLimitInfo(ge::TurnLimitInfoEvent {
                turn_limit: limit,
            }));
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
                    let clock = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(
                        &gsm.modules,
                    )
                    .unwrap();
                    let now = clock.borrow().current_tick;
                    gsm.return_to_setup_tick = Some(now.wrapping_add(ENDING_TO_SETUP_DELAY_TICKS));
                    return;
                }
                if gsm.reset_targets_on_partial_hit {
                    let targets = GraphwarModuleContainer::get_module_wk::<GraphwarTargetManager>(
                        &gsm.modules,
                    )
                    .unwrap();
                    let life = GraphwarModuleContainer::get_module_wk::<GraphwarLifeManager>(&gsm.modules)
                        .unwrap();
                    let mut any_alive = false;
                    for id in targets.borrow().get_all_targets() {
                        if life.borrow().get_alive(*id) == Some(true) {
                            any_alive = true;
                            break;
                        }
                    }
                    if any_alive {
                        for id in targets.borrow().get_all_targets() {
                            life.borrow_mut().set_alive(*id, true, None);
                        }
                    }
                }
                let turns =
                    GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(&gsm.modules).unwrap();
                turns.borrow_mut().next_turn();
                gsm.set_state(GameState::WaitingForFunctions);
            }));
    }

    /// Handles a lobby start request when currently in `Setup`.
    pub fn request_start_game(&mut self) {
        if self.state == GameState::Setup {
            self.setup_and_start_game();
        }
    }

    /// Resets entity life states, clears functions, initializes player and soldier turn queues, and enters `WaitingForFunctions`.
    pub fn start_game(&mut self) {
        let sync_connection_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent {
                connection_id: sync_connection_id,
            }));
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::ConnectionRemoved(
                ge::ConnectionRemovedEvent {
                    connection_id: sync_connection_id,
                    reason: None,
                },
            ));

        self.skip_votes.clear();
        self.winner = None;
        self.set_all_alive();
        self.clear_functions();
        self.set_turn_count(0);
        self.send_game_name_info();

        let turn_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(&self.modules).unwrap();
        turn_manager.borrow_mut().initialize_turns();
        self.set_state(GameState::WaitingForFunctions);
    }

    /// Updates the room name and emits `GameNameInfo`.
    pub fn set_name(&mut self, name: String) {
        self.game_name = name;
        self.send_game_name_info();
    }

    fn send_game_name_info(&self) {
        self.event_queue.borrow_mut().add_event(GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent {
            game_name: self.game_name.clone(),
        }));
    }

    /// Records `FunctionsCalculated` confirmation from `connection_id` during `SynchronizingResults`,
    /// advancing to `execute_results` once all awaited connections have confirmed.
    pub fn set_function_calculated(&mut self, connection_id: u32) {
        if self.state != GameState::SynchronizingResults {
            return;
        }
        self.sync_waiting.retain(|&id| id != connection_id);
        if self.sync_waiting.is_empty() {
            self.execute_results();
        }
    }

    /// Updates the game state, emits `GameStateInfo`, refreshes `pending_fire` on `WaitingForFunctions`
    /// and `SynchronizingResults`, and computes `winner` on `EndingGame`.
    pub fn set_state(&mut self, state: GraphwarGameState) {
        self.state = state;
        self.send_game_state_info();
        match state {
            GameState::WaitingForFunctions => {
                let turn_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(&self.modules).unwrap();
                self.pending_fire = turn_manager.borrow().get_current_turn_soldiers();
            }
            GameState::SynchronizingResults => {
                let turn_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(&self.modules).unwrap();
                self.pending_fire = turn_manager.borrow().get_current_turn_soldiers();
            }
            GameState::EndingGame => {
                self.winner = Some(match self.get_alive_teams() {
                    (true, false) => GraphwarGameResult::Team1,
                    (false, true) => GraphwarGameResult::Team2,
                    (true, true) if self.turn_limit.is_some() => GraphwarGameResult::Team2,
                    _ => GraphwarGameResult::Draw,
                });
            }
            _ => {}
        }
    }

    fn send_game_state_info(&self) {
        self.event_queue.borrow_mut().add_event(GraphwarEvent::GameStateInfo(
            ge::GameStateInfoEvent { game_state: self.state },
        ));
    }
}

pub const AXIS_MODE_CHANGE: [AxisMode; 4] = [
    GraphwarModeManager::get_next_axis_mode(AxisMode::NoAxis),
    GraphwarModeManager::get_next_axis_mode(AxisMode::OnlyMain),
    GraphwarModeManager::get_next_axis_mode(AxisMode::EveryFive),
    GraphwarModeManager::get_next_axis_mode(AxisMode::EveryUnit),
];

pub const TIME_MODE_CHANGE: [TimeMode; 6] = [
    GraphwarModeManager::get_next_time_mode(TimeMode::Timer30s),
    GraphwarModeManager::get_next_time_mode(TimeMode::Timer1m),
    GraphwarModeManager::get_next_time_mode(TimeMode::Timer2m),
    GraphwarModeManager::get_next_time_mode(TimeMode::Timer3m),
    GraphwarModeManager::get_next_time_mode(TimeMode::Timer5m),
    GraphwarModeManager::get_next_time_mode(TimeMode::TimerInf),
];

impl GraphwarGameStateManager {
    pub fn game_state(&self) -> GraphwarGameState {
        self.state
    }

    /// Flush pending submissions and solve all active shots on a copy of the field.
    pub fn fire_functions(&mut self) {
        self.set_state(GameState::CalculatingResults);
        for soldier_id in &self.pending_fire {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::FunctionFire(ge::FunctionFireEvent {
                    soldier_id: *soldier_id,
                }));
        }
        self.pending_fire.clear();

        {
            let turns =
                GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(&self.modules).unwrap();
            let modes =
                GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(&self.modules)
                    .unwrap();
            let turns = turns.borrow();
            for owner in turns.get_current_turn_soldiers() {
                let positions = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(
                    &self.modules,
                )
                .unwrap();
                let positions = positions.borrow();
                let position = positions.get_position(owner);
                let teams =
                    GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(&self.modules).unwrap();
                let team = teams.borrow().get_team(owner);
                let functions = GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(
                    &self.modules,
                )
                .unwrap();
                let text = functions
                    .borrow()
                    .get_function_text(owner)
                    .unwrap_or_default()
                    .clone();

                match modes.borrow().function_mode {
                    FunctionMode::DiffEqFunction => {
                        functions
                            .borrow_mut()
                            .set_function(owner, &text, Some(&text));
                    }
                    FunctionMode::NormalFunction => {
                        if let (Some(pos), Some(team)) = (position, team) {
                            let corrected = GraphwarShotCalculator::calculate_corrected_function(
                                &text,
                                &pos,
                                team == GraphwarTeam::Team2,
                            );
                            functions
                                .borrow_mut()
                                .set_function(owner, &text, Some(&corrected));
                        }
                    }
                }
            }
        }

        let obstacles =
            GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(&self.modules)
                .unwrap()
                .borrow()
                .get_data();
        let mask = obstacles.lock().unwrap().clone();
        let mask = Arc::new(Mutex::new(mask));
        let positions =
            GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(&self.modules)
                .unwrap()
                .borrow()
                .get_data();
        let life = GraphwarModuleContainer::get_module_wk::<GraphwarLifeManager>(&self.modules)
            .unwrap()
            .borrow()
            .get_data();
        let turn = GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(&self.modules)
            .unwrap()
            .borrow()
            .get_data();
        let functions =
            GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(&self.modules)
                .unwrap()
                .borrow()
                .get_data();
        let teams = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(&self.modules)
            .unwrap()
            .borrow()
            .get_data();
        let function_mode =
            GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(&self.modules)
                .unwrap()
                .borrow()
                .function_mode;
        let calculator = GraphwarShotCalculator {
            step: SHOT_STEP,
            mask,
            positions,
            life,
            turn,
            functions,
            teams,
            rasterize_obstacles: true,
            function_mode,
            enabled: true,
            count_obstacles: false,
        };
        self.shot_results = calculator.calculate_shot_results();
        if self.shot_results.is_empty() {
            self.execute_results();
            return;
        }

        for result in &self.shot_results {
            if let ShotResult::Path { owner, points, .. } = result {
                let points = points.clone();
                GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(&self.modules)
                    .unwrap()
                    .borrow_mut()
                    .set_function_points(*owner, Some(points));
            }
        }
        self.sync_waiting = self.players.clone();
        self.set_state(GameState::SynchronizingResults);
    }

    /// Sets the disconnection reason without emitting an event.
    pub fn set_disconnect_reason(&mut self, reason: Option<String>) {
        self.disconnection_reason = reason;
    }

    /// Returns the recorded disconnection reason, if any.
    pub fn get_disconnect_reason(&self) -> Option<&str> {
        self.disconnection_reason.as_deref()
    }

    /// Schedule the end of the turn, then publish each result in solver order.
    pub fn execute_results(&mut self) {
        self.pending_tick_triggers.clear();
        {
            let clock =
                GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.modules)
                    .unwrap();
            let now = clock.borrow().current_tick;
            let mut end = now.wrapping_add(1);
            for result in &self.shot_results {
                if let ShotResult::Path { points, .. } = result {
                    let trigger = now
                        .wrapping_add(EXECUTION_END_TURN_OFFSET_TICKS)
                        .wrapping_add(points.len() as u32 / EXECUTION_POINTS_PER_TICK);
                    end = end.max(trigger);
                }
            }
            self.queue_end_turn_trigger(end);
        }

        for result in std::mem::take(&mut self.shot_results) {
            match result {
                ShotResult::Path { owner, points, .. } => {
                    let clock = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(
                        &self.modules,
                    )
                    .unwrap();
                    let last = points.last().copied();
                    let active = clock.borrow().current_tick.wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    let functions =
                        GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(
                            &self.modules,
                        )
                        .unwrap();
                    functions.borrow_mut().set_function_active_tick(owner, Some(active));
                    if let Some(point) = last {
                        let tick =
                            active.wrapping_add(points.len() as u32 / EXECUTION_POINTS_PER_TICK);
                        GraphwarModuleContainer::get_module_wk::<GraphwarEffectManager>(
                            &self.modules,
                        )
                        .unwrap()
                        .borrow_mut()
                        .add_new_effect([point.x, point.y], EffectType::Explosion, tick);
                    }
                }
                ShotResult::Obstacle { x, y, index, .. } => {
                    let clock = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(
                        &self.modules,
                    )
                    .unwrap();
                    let tick = clock
                        .borrow()
                        .current_tick
                        .wrapping_add(index / EXECUTION_POINTS_PER_TICK)
                        .wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(
                        &self.modules,
                    )
                    .unwrap()
                    .borrow_mut()
                    .queue_destroy_obstacle([x, y], OBSTACLE_HOLE_RADIUS, tick);
                }
                ShotResult::Hit { target, index } => {
                    let clock = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(
                        &self.modules,
                    )
                    .unwrap();
                    let tick = clock
                        .borrow()
                        .current_tick
                        .wrapping_add(index / EXECUTION_POINTS_PER_TICK)
                        .wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    let life = GraphwarModuleContainer::get_module_wk::<GraphwarLifeManager>(&self.modules)
                        .unwrap();
                    life.borrow_mut().set_queued_death(target, tick);
                    let positions =
                        GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(
                            &self.modules,
                        )
                        .unwrap();
                    let positions = positions.borrow();
                    if let Some(pos) = positions.get_position(target) {
                        let registered = GraphwarModuleContainer::get_module_wk::<
                            GraphwarEntityEffectManager,
                        >(&self.modules)
                        .unwrap();
                        let effects =
                            GraphwarModuleContainer::get_module_wk::<GraphwarEffectManager>(
                                &self.modules,
                            )
                            .unwrap();
                        let effect = registered.borrow().get_entity_effect(target);
                        if let Some(kind) = effect {
                            effects
                                .borrow_mut()
                                .add_new_effect([pos.pos_x, pos.pos_y], kind, tick);
                        }
                    }
                }
                ShotResult::Miss { .. } | ShotResult::Count { .. } => {}
            }
        }
        self.set_state(GameState::ExecutingResults);
    }

    /// Updates `turn_count` and emits `TurnCountInfo`.
    pub fn set_turn_count(&mut self, count: u32) {
        self.turn_count = count;
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::TurnCountInfo(ge::TurnCountInfoEvent {
                turn_count: count,
            }));
    }

    pub fn turn_count_u32(&self) -> u32 {
        self.turn_count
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
            let turns =
                GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(&self.modules).unwrap();
            let end = turns.borrow().get_end_of_turn_tick();
            if end.is_some() && current_tick >= end.unwrap() && self.is_server {
                self.fire_functions();
            }
        }
        if self
            .return_to_setup_tick
            .is_some_and(|end| current_tick > end)
            && self.is_server
        {
            self.return_to_setup_tick = None;
            self.set_state(GameState::Setup);
        }
    }

    /// Register a player and assign the less populated team before picking a color.
    pub fn request_new_player(&mut self, connection_id: u32) -> Option<u32> {
        match self.state {
            GameState::Setup => {
                let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.modules).unwrap();

                if player_manager.borrow().get_num_players() < MAX_PLAYERS as u32 {
                    let new_player_id = player_manager.borrow_mut().add_new_player(connection_id);

                    let team_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(&self.modules).unwrap();
                    let most_empty_team = team_manager.borrow().get_most_empty_team();
                    team_manager.borrow_mut().add_to_team(new_player_id, most_empty_team);

                    let color_manager = GraphwarModuleContainer::get_module_wk::<GraphwarColorManager>(&self.modules).unwrap();
                    color_manager.borrow_mut().add_team_color(new_player_id, most_empty_team);
                    Some(new_player_id)
                } else {
                    None
                }
            }
            _ => None,
        }
    }

    /// Update the player and color before moving the player's soldiers.
    pub fn request_change_team(&mut self, player_id: u32) {
        match self.state {
            GameState::Setup => {
                let team_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(&self.modules).unwrap();

                let current_team = team_manager.borrow_mut().get_team(player_id);

                if let Some(current_team) = current_team {
                    let new_team = match current_team {
                        GraphwarTeam::Team1 => GraphwarTeam::Team2,
                        GraphwarTeam::Team2 => GraphwarTeam::Team1,
                    };

                    team_manager.borrow_mut().add_to_team(player_id, new_team);

                    let color_manager = GraphwarModuleContainer::get_module_wk::<GraphwarColorManager>(&self.modules).unwrap();
                    color_manager.borrow_mut().add_team_color(player_id, new_team);

                    let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(&self.modules).unwrap();
                    for soldier_id in soldier_manager.borrow().get_soldiers_from_owner(player_id) {
                        team_manager.borrow_mut().add_to_team(soldier_id, new_team);
                    }
                }
            }
            _ => {}
        }
    }

    pub fn request_remove_player(&mut self, player_id: u32) {
        match self.state {
            GameState::Setup => {
                let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.modules).unwrap();
                let player_connection_id = player_manager.borrow().get_player_connection_id(player_id);
                let leader_connection_id = player_manager.borrow().get_leader_connection_id();

                if let (Some(player_connection_id), Some(leader_connection_id)) = (player_connection_id, leader_connection_id) {
                    if player_connection_id != leader_connection_id {
                        self.event_queue.borrow_mut().add_event(GraphwarEvent::BanConnectionRequest(
                            ge::BanConnectionRequestEvent {
                                player_connection_id,
                                leader_connection_id,
                            },
                        ));
                    }
                }

                // Even an unknown player triggers removal.
                self.remove_player(player_id);
            }
            _ => {}
        }
    }

    /// Adds a soldier to `player_id` when in `Setup`.
    pub fn request_add_soldier(&mut self, player_id: u32) {
        if self.state == GameState::Setup {
            self.add_soldier_to_player(player_id);
        }
    }

    /// Removes one soldier from `player_id` when in `Setup`.
    pub fn request_remove_soldier(&mut self, player_id: u32) {
        if self.state == GameState::Setup {
            self.remove_soldier_from_player(player_id);
        }
    }

    /// Adjust the soldier count using the roster at entry.
    pub fn set_player_num_soldiers(&mut self, player_id: u32, num_soldiers: u32) {
        match self.state {
            GameState::Setup => {
                let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(&self.modules).unwrap();
                let current_num_soldiers = soldier_manager.borrow().get_soldiers_from_owner(player_id).len();
                let num_soldiers = num_soldiers as usize;

                if current_num_soldiers < num_soldiers {
                    for _ in 0..num_soldiers - current_num_soldiers {
                        self.add_soldier_to_player(player_id);
                    }
                }
                if current_num_soldiers > num_soldiers {
                    for _ in 0..current_num_soldiers - num_soldiers {
                        self.remove_soldier_from_player(player_id);
                    }
                }
            }
            _ => {}
        }
    }

    // Mode changes are available only during setup.
    pub fn request_axis_mode_change(&mut self) {
        match self.state {
            GameState::Setup => {
                let mode_manager = GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(&self.modules).unwrap();
                let next_axis_mode = GraphwarModeManager::get_next_axis_mode(mode_manager.borrow().get_axis_mode());
                mode_manager.borrow_mut().set_axis_mode(next_axis_mode);
            }
            _ => {}
        }
    }

    pub fn request_function_mode_change(&mut self) {
        match self.state {
            GameState::Setup => {
                let mode_manager = GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(&self.modules).unwrap();
                let next_function_mode = GraphwarModeManager::get_next_function_mode(mode_manager.borrow().get_function_mode());
                mode_manager.borrow_mut().set_function_mode(next_function_mode);
            }
            _ => {}
        }
    }

    pub fn request_turn_mode_change(&mut self) {
        match self.state {
            GameState::Setup => {
                let turn_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(&self.modules).unwrap();
                let next_turn_mode = GraphwarTurnManager::get_next_turn_mode(turn_manager.borrow().get_turn_mode());
                turn_manager.borrow_mut().set_turn_mode(next_turn_mode);
            }
            _ => {}
        }
    }

    pub fn request_time_mode_change(&mut self) {
        match self.state {
            GameState::Setup => {
                let mode_manager = GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(&self.modules).unwrap();
                let next_time_mode = GraphwarModeManager::get_next_time_mode(mode_manager.borrow().get_time_mode());
                mode_manager.borrow_mut().set_time_mode(next_time_mode);
            }
            _ => {}
        }
    }

    /// Generate the terrain only after both teams are ready and removals have been delivered.
    pub fn setup_and_start_game(&mut self) {
        if !self.can_start() {
            return;
        }
        let generator = crate::graphwar_level_generator::GraphwarLevelGenerator {
            modules: self.modules.clone(),
            event_queue: self.event_queue.clone(),
        };
        generator.generate_level();
        self.start_game();
    }

    pub(crate) fn can_start(&self) -> bool {
        self.both_teams_present() && self.removed_entities.is_empty()
    }

    /// Updates the room lock flag and emits `LockInfo` unconditionally.
    pub fn set_lock(&mut self, lock: bool) {
        self.lock = lock;
        self.event_queue.borrow_mut().add_event(GraphwarEvent::LockInfo(ge::LockInfoEvent { lock }));
    }

    fn both_teams_present(&self) -> bool {
        let team_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(&self.modules).unwrap();
        let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(&self.modules).unwrap();
        let target_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTargetManager>(&self.modules).unwrap();

        let mut team1_present = false;
        let mut team2_present = false;

        for soldier_id in soldier_manager.borrow().get_all_soldiers() {
            match team_manager.borrow().get_team(*soldier_id) {
                Some(GraphwarTeam::Team1) => team1_present = true,
                Some(GraphwarTeam::Team2) => team2_present = true,
                None => {}
            }
        }

        for target_id in target_manager.borrow().get_all_targets() {
            match team_manager.borrow().get_team(*target_id) {
                Some(GraphwarTeam::Team1) => team1_present = true,
                Some(GraphwarTeam::Team2) => team2_present = true,
                None => {}
            }
        }

        team1_present && team2_present
    }

    pub fn remove_all_players(&mut self) {
        let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.modules).unwrap();
        let removed_players: Vec<u32> = player_manager.borrow().get_all_players().map(|&id| id).collect();

        for player_id in removed_players {
            self.remove_player(player_id);
        }
    }

    fn remove_players_from_connection(&mut self, connection_id: u32) {
        let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.modules).unwrap();
        let removed_players: Vec<u32> = player_manager.borrow().get_players_from_connection(connection_id);

        for player_id in removed_players {
            self.remove_player(player_id);
        }
    }

    pub fn add_soldier_to_player(&mut self, player_id: u32) {
        let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(&self.modules).unwrap();
        let team_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(&self.modules).unwrap();
        let graphics_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGraphicsManager>(&self.modules).unwrap();
        let entity_effect_manager = GraphwarModuleContainer::get_module_wk::<GraphwarEntityEffectManager>(&self.modules).unwrap();

        if soldier_manager.borrow().get_soldiers_from_owner(player_id).len() < MAX_SOLDIERS_PER_PLAYER {
            let new_soldier_id = soldier_manager.borrow_mut().add_new_soldier(player_id);

            let player_team = team_manager.borrow_mut().get_team(player_id);
            if let Some(team) = player_team {
                team_manager.borrow_mut().add_to_team(new_soldier_id, team);
            }

            let skin_graphics_opt = graphics_manager.borrow().get_skin_graphics(player_id).cloned();
            if let Some(skin) = skin_graphics_opt.clone() {
                graphics_manager.borrow_mut().set_skin_graphics(new_soldier_id, skin);
            }

            let face_graphic = graphics_manager.borrow().get_face_graphics(player_id).cloned();
            if let Some(face) = face_graphic {
                graphics_manager.borrow_mut().set_face_graphics(new_soldier_id, face);
            }

            let head_graphic = graphics_manager.borrow().get_hat_graphics(player_id).cloned();
            if let Some(hat) = head_graphic {
                graphics_manager.borrow_mut().set_hat_graphics(new_soldier_id, hat);
            }

            if let Some(skin) = skin_graphics_opt {
                if skin.starts_with(BOT_SKIN_PREFIX) {
                    entity_effect_manager.borrow_mut().set_entity_effect(new_soldier_id, EffectType::Ash);
                } else {
                    entity_effect_manager.borrow_mut().set_entity_effect(new_soldier_id, EffectType::Death);
                }
            } else {
                entity_effect_manager.borrow_mut().set_entity_effect(new_soldier_id, EffectType::Death);
            }
        }
    }

    pub fn remove_soldier_from_player(&mut self, player_id: u32) {
        let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(&self.modules).unwrap();
        let soldiers = soldier_manager.borrow().get_soldiers_from_owner(player_id);

        if let Some(&soldier_id) = soldiers.last() {
            self.remove_soldier(soldier_id);
        }
    }

    fn remove_player(&mut self, player_id: u32) {
        self.removed_entities.push(player_id);
        self.event_queue.borrow_mut().add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: player_id }));
    }

    fn remove_soldier(&mut self, soldier_id: u32) {
        self.removed_entities.push(soldier_id);
        self.event_queue.borrow_mut().add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: soldier_id }));
    }

    /// Creates a target entity on `team` with the `"target"` skin and `Spark` hit effect.
    pub fn add_target(&mut self, team: GraphwarTeam) {
        let target_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTargetManager>(&self.modules).unwrap();
        let graphics_manager = GraphwarModuleContainer::get_module_wk::<GraphwarGraphicsManager>(&self.modules).unwrap();
        let entity_effect_manager = GraphwarModuleContainer::get_module_wk::<GraphwarEntityEffectManager>(&self.modules).unwrap();

        let new_target_id = target_manager.borrow_mut().add_new_target();

        let team_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(&self.modules).unwrap();
        team_manager.borrow_mut().add_to_team(new_target_id, team);

        graphics_manager.borrow_mut().set_skin_graphics(new_target_id, "target".to_owned());
        entity_effect_manager.borrow_mut().set_entity_effect(new_target_id, EffectType::Spark);
    }

    /// Restore soldiers and targets without cancelling queued deaths.
    pub fn set_all_alive(&mut self) {
        let life_manager = GraphwarModuleContainer::get_module_wk::<GraphwarLifeManager>(&self.modules).unwrap();

        let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(&self.modules).unwrap();
        for soldier_id in soldier_manager.borrow().get_all_soldiers() {
            life_manager.borrow_mut().set_alive(*soldier_id, true, None);
        }

        let target_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTargetManager>(&self.modules).unwrap();
        for target_id in target_manager.borrow().get_all_targets() {
            life_manager.borrow_mut().set_alive(*target_id, true, None);
        }
    }

    fn clear_functions(&self) {
        let function_manager = GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(&self.modules).unwrap();

        let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(&self.modules).unwrap();
        for soldier_id in soldier_manager.borrow().get_all_soldiers() {
            function_manager.borrow_mut().set_function(*soldier_id, "", None);
        }
    }

    /// Set the expression for every active soldier owned by this player.
    pub fn request_update_function(&mut self, player_id: u32, function: &str) {
        if self.state != GameState::WaitingForFunctions {
            return;
        }

        let turn_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTurnManager>(&self.modules).unwrap();
        let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(&self.modules).unwrap();

        for current_soldier_id in turn_manager.borrow().get_current_turn_soldiers() {
            if let Some(owner_player_id) = soldier_manager.borrow().get_soldier_owner(current_soldier_id) {
                if owner_player_id == player_id {
                    let function_manager = GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(&self.modules).unwrap();
                    function_manager.borrow_mut().set_function(current_soldier_id, function, None);
                }
            }
        }
    }

    /// Notify each pending soldier owned by this player. Only the server resolves the last shot.
    pub fn request_fire_function(&mut self, player_id: u32) {
        if self.state != GameState::WaitingForFunctions {
            return;
        }

        let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(&self.modules).unwrap();

        self.pending_fire.retain(|soldier_id| {
            if let Some(owner_player_id) = soldier_manager.borrow().get_soldier_owner(*soldier_id) {
                if owner_player_id == player_id {
                    self.event_queue.borrow_mut().add_event(GraphwarEvent::FunctionFire(
                        ge::FunctionFireEvent { soldier_id: *soldier_id },
                    ));
                    return false;
                }
            }
            true
        });

        if self.pending_fire.is_empty() && self.is_server {
            self.fire_functions();
        }
    }

    /// A report still emits a notification if the soldier was no longer pending.
    pub fn report_fired_function(&mut self, soldier_id: u32) {
        self.pending_fire.retain(|&id| id != soldier_id);
        self.event_queue.borrow_mut().add_event(GraphwarEvent::FunctionFire(
            ge::FunctionFireEvent { soldier_id },
        ));
    }

    /// Checks `GraphwarLifeManager` and `GraphwarTeamManager` to determine whether `(Team1, Team2)` each have at least one living entity.
    /// Both soldiers and targets are tracked in `GraphwarLifeManager` and keep their assigned team alive.
    pub fn get_alive_teams(&self) -> (bool, bool) {
        let team_manager = GraphwarModuleContainer::get_module_wk::<GraphwarTeamManager>(&self.modules).unwrap();
        let life_manager = GraphwarModuleContainer::get_module_wk::<GraphwarLifeManager>(&self.modules).unwrap();
        let entities = life_manager.borrow().get_all_entities();

        let mut team1_alive = false;
        let mut team2_alive = false;

        for entity_id in entities {
            if let Some(true) = life_manager.borrow().get_alive(entity_id) {
                if let Some(team) = team_manager.borrow().get_team(entity_id) {
                    match team {
                        GraphwarTeam::Team1 => team1_alive = true,
                        GraphwarTeam::Team2 => team2_alive = true,
                    }
                }
            }
        }
        (team1_alive, team2_alive)
    }

    /// Reject locked or active rooms. A full lobby silently ignores a new connection.
    pub fn handle_new_connection_event(&mut self, event: &GraphwarEvent) {
        match *event {
            GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id }) => {
                match self.state {
                    GameState::Setup => {
                        if !self.lock {
                            let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.modules).unwrap();

                            if player_manager.borrow().get_num_players() < MAX_PLAYERS as u32 {
                                self.send_game_state_info();
                                self.send_game_name_info();

                                self.players.push(connection_id);
                            }
                        } else {
                            self.event_queue.borrow_mut().add_event(GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent { connection_id, reason: None }));
                        }
                    }
                    _ => {
                        self.event_queue.borrow_mut().add_event(GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent { connection_id, reason: None }));
                    }
                }
            }
            _ => panic!(),
        }
    }

    /// Cleans up `removed_entities`, spawns `Death` effects for living soldiers owned by `entity_id`,
    /// removes `entity_id` from `pending_fire`, and triggers `fire_functions` if no pending shooters remain.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        match *event {
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) => {
                self.removed_entities.retain(|&id| id != entity_id);
                let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(&self.modules).unwrap();
                let life_manager = GraphwarModuleContainer::get_module_wk::<GraphwarLifeManager>(&self.modules).unwrap();
                let effect_manager = GraphwarModuleContainer::get_module_wk::<GraphwarEffectManager>(&self.modules).unwrap();
                let pos_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(&self.modules).unwrap();
                let tick_handler = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.modules).unwrap();
                for soldier_id in soldier_manager.borrow().get_soldiers_from_owner(entity_id) {
                    if let Some(true) = life_manager.borrow().get_alive(soldier_id) {
                        if let Some(soldier_pos) = pos_manager.borrow().get_position(soldier_id) {
                            let current_tick = tick_handler.borrow().current_tick;
                            effect_manager.borrow_mut().add_new_effect(
                                [soldier_pos.pos_x, soldier_pos.pos_y],
                                EffectType::Death,
                                current_tick,
                            );
                        }
                    }
                }
                self.pending_fire.retain(|&id| id != entity_id);
                if self.pending_fire.is_empty() && self.is_server && self.state == GameState::WaitingForFunctions {
                    self.fire_functions();
                }
            }
            _ => panic!(),
        }
    }

    /// Finish synchronization if the last awaited connection left, then clear bans if the leader left.
    pub fn handle_connection_removed_event(&mut self, event: &GraphwarEvent) {
        match *event {
            GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent { connection_id, .. }) => {
                let player_manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.modules).unwrap();
                let old_leader = player_manager.borrow().get_leader_connection_id();

                self.remove_players_from_connection(connection_id);
                self.players.retain(|&id| id != connection_id);

                if self.is_server && self.state == GameState::SynchronizingResults {
                    self.sync_waiting.retain(|&id| id != connection_id);

                    if self.sync_waiting.is_empty() {
                        self.execute_results();
                    }
                }

                if old_leader == Some(connection_id) {
                    self.event_queue.borrow_mut().add_event(GraphwarEvent::ClearBansRequest(ge::ClearBansRequestEvent {}));
                }
            }
            _ => panic!(),
        }
    }

    /// Removes `owner_id` from `pending_fire` when `FunctionPoints` arrives during result calculation
    /// or synchronization, emitting `FunctionsCalculated` once all expected trajectories are received.
    pub fn handle_function_points(&mut self, event: &GraphwarEvent) {
        match event {
            GraphwarEvent::FunctionPoints(event) => {
                match self.state {
                    GameState::CalculatingResults | GameState::SynchronizingResults => {
                        self.pending_fire.retain(|&id| id != event.owner_id);
                        if self.pending_fire.is_empty() {
                            self.event_queue.borrow_mut().add_event(GraphwarEvent::FunctionsCalculated(ge::FunctionsCalculatedEvent {}));
                        }
                    }
                    _ => {}
                }
            }
            _ => panic!(),
        }
    }

    /// Assigns `EffectType::Ash` to all soldiers owned by `entity_id` when its skin has the bot prefix.
    pub fn handle_graphics_info(&mut self, event: &GraphwarEvent) {
        match event {
            GraphwarEvent::SkinGraphicsInfo(event) => {
                if event.graphics_str.starts_with(BOT_SKIN_PREFIX) {
                    let soldier_manager = GraphwarModuleContainer::get_module_wk::<GraphwarSoldierManager>(&self.modules).unwrap();
                    let entity_effect_manager = GraphwarModuleContainer::get_module_wk::<GraphwarEntityEffectManager>(&self.modules).unwrap();
                    for soldier_id in soldier_manager.borrow().get_soldiers_from_owner(event.entity_id) {
                        entity_effect_manager.borrow_mut().set_entity_effect(soldier_id, EffectType::Ash);
                    }
                }
            }
            _ => panic!(),
        }
    }

    /// Register a vote and check whether everyone is ready to restart.
    pub(crate) fn vote_to_skip(&mut self, entity_id: u32) -> bool {
        if !self.skip_votes.iter().any(|&voter| voter == entity_id) {
            self.skip_votes.push(entity_id);
        }
        for &player in &self.players {
            if !self.skip_votes.iter().any(|&voter| voter == player) {
                return false;
            }
        }
        self.state == GameState::WaitingForFunctions
            && !self.game_name.starts_with("Level")
    }

    /// Processes `-skip` chat votes on the server and regenerates/restarts the match once all players agree.
    pub fn handle_chat_message(&mut self, event: &GraphwarEvent) {
        match event {
            GraphwarEvent::ChatMessage(event) => {
                if event.message == "-skip" && self.is_server && self.vote_to_skip(event.entity_id) {
                    self.setup_and_start_game();
                }
            }
            _ => panic!(),
        }
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_state_manager__inline_tests.rs"]
mod inline_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_state_manager__gap_f3_tests.rs"]
mod gap_f3_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_state_manager__f3_boundary_tests.rs"]
mod f3_boundary_tests;

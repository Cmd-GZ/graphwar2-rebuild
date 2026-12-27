//! Match state machine, roster management, shot synchronization, and round settlement manager.
//! Coordinates lobby setup, turn deadlines, function calculation/synchronization, trajectory execution, and win/draw resolution.

use crate::events::Event;
#[cfg(all(test, not(feature = "player-build")))]
use crate::game::Match;
use crate::graphwar_color_manager::GraphwarColorManager;
use crate::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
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
use crate::graphwar_shot_calculator::GraphwarShotCalculator;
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

/// Alias for [`crate::graphwar_shot_calculator::GraphwarShotResult`].
pub use crate::graphwar_shot_calculator::GraphwarShotResult as ShotResult;

/// Scheduled callback invoked on a target simulation tick.
pub type TickTrigger = Box<dyn FnMut(&mut GraphwarGameStateManager)>;

#[cfg(not(feature = "player-build"))] pub use crate::_scaffold::offline_events::GsmEvents;

/// Authoritative or mirrored room and match state manager.
#[repr(C)]
pub struct GraphwarGameStateManager {
    /// Current room display name.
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
    /// Optional maximum turn limit for campaign or timed matches.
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

    /// Broadcasts the initial state before registering the seven event subscriptions.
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
                        &gsm.container,
                    )
                    .unwrap();
                    let now = clock.borrow().current_tick;
                    gsm.return_to_setup_tick = Some(now.wrapping_add(ENDING_TO_SETUP_DELAY_TICKS));
                    return;
                }
                if gsm.reset_targets_on_partial_hit {
                    let targets = GraphwarModuleContainer::get_module_wk::<GraphwarTargetManager>(
                        &gsm.container,
                    )
                    .unwrap();
                    let life = GraphwarModuleContainer::get_module_wk::<LifeState>(&gsm.container)
                        .unwrap();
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
                let turns =
                    GraphwarModuleContainer::get_module_wk::<TurnManager>(&gsm.container).unwrap();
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

    /// Admits a new connection during unlocked `Setup` if below `MAX_PLAYERS` (sending `GameStateInfo`
    /// and `GameNameInfo`), kicks it with `ConnectionRemoved` if locked or not in `Setup`, and silently
    /// ignores it when the room already has 10 players.
    pub fn handle_new_connection_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id }) = event else {
            panic!()
        };
        if self.state != GameState::Setup {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::ConnectionRemoved(
                    ge::ConnectionRemovedEvent {
                        connection_id,
                        reason: None,
                    },
                ));
            return;
        }
        if self.lock {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::ConnectionRemoved(
                    ge::ConnectionRemovedEvent {
                        connection_id,
                        reason: None,
                    },
                ));
            return;
        }
        let players =
            GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.container)
                .unwrap();
        if players.borrow().get_num_players() >= MAX_PLAYERS as u32 {
            return;
        }
        self.send_game_state_info();
        self.send_game_name_info();
        self.players.push(connection_id);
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

        {
            let functions =
                GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(&self.container)
                    .unwrap();
            let soldiers =
                GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container).unwrap();
            for &id in soldiers.borrow().get_all_soldiers() {
                functions.borrow_mut().set_function(id, "", None);
            }
        }
        self.set_turn_count(0);
        self.send_game_name_info();

        let turns = GraphwarModuleContainer::get_module_wk::<TurnManager>(&self.container).unwrap();
        {
            let mut turns = turns.borrow_mut();
            turns.initialize_turns();
            turns.next_turn();
        }
        self.set_state(GameState::WaitingForFunctions);
    }

    /// Updates the room name and emits `GameNameInfo`.
    pub fn set_name(&mut self, name: String) {
        self.game_name = name;
        self.send_game_name_info();
    }

    fn send_game_name_info(&self) {
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent {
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
                let turns =
                    GraphwarModuleContainer::get_module_wk::<TurnManager>(&self.container).unwrap();
                self.pending_fire = turns.borrow().get_current_turn_soldiers();
            }
            GameState::SynchronizingResults => {
                let turns =
                    GraphwarModuleContainer::get_module_wk::<TurnManager>(&self.container).unwrap();
                self.pending_fire = turns.borrow().get_current_turn_soldiers();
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

    fn send_game_state_info(&self) {
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent {
                game_state: self.state,
            }));
    }

    pub fn take_outbox(&mut self) -> Vec<Event> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut().drain_tags()
    }
}

/// Cyclic transition table for `request_axis_mode_change` (`NoAxis -> EveryUnit -> EveryFive -> OnlyMain -> NoAxis`).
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
                GraphwarModuleContainer::get_module_wk::<TurnManager>(&self.container).unwrap();
            let modes =
                GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(&self.container)
                    .unwrap();
            let turns = turns.borrow();
            for owner in turns.get_current_turn_soldiers() {
                let positions = GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(
                    &self.container,
                )
                .unwrap();
                let positions = positions.borrow();
                let position = positions.get_position(owner);
                let teams =
                    GraphwarModuleContainer::get_module_wk::<TeamTable>(&self.container).unwrap();
                let team = teams.borrow().get_team(owner);
                let functions = GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(
                    &self.container,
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
            GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(&self.container)
                .unwrap()
                .borrow()
                .get_data();
        let mask = obstacles.lock().unwrap().clone();
        let mask = Arc::new(Mutex::new(mask));
        let positions =
            GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(&self.container)
                .unwrap()
                .borrow()
                .get_data();
        let life = GraphwarModuleContainer::get_module_wk::<LifeState>(&self.container)
            .unwrap()
            .borrow()
            .get_data();
        let turn = GraphwarModuleContainer::get_module_wk::<TurnManager>(&self.container)
            .unwrap()
            .borrow()
            .get_data();
        let functions =
            GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(&self.container)
                .unwrap()
                .borrow()
                .get_data();
        let teams = GraphwarModuleContainer::get_module_wk::<TeamTable>(&self.container)
            .unwrap()
            .borrow()
            .get_data();
        let function_mode =
            GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(&self.container)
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
                GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(&self.container)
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
                GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.container)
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
                        &self.container,
                    )
                    .unwrap();
                    let last = points.last().copied();
                    let active = clock.borrow().current_tick.wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    let functions =
                        GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(
                            &self.container,
                        )
                        .unwrap();
                    functions.borrow_mut().set_function_active_tick(owner, Some(active));
                    if let Some(point) = last {
                        let tick =
                            active.wrapping_add(points.len() as u32 / EXECUTION_POINTS_PER_TICK);
                        GraphwarModuleContainer::get_module_wk::<GraphwarEffectManager>(
                            &self.container,
                        )
                        .unwrap()
                        .borrow_mut()
                        .add_new_effect((point.x, point.y), EffectType::Explosion, tick);
                    }
                }
                ShotResult::Obstacle { x, y, index, .. } => {
                    let clock = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(
                        &self.container,
                    )
                    .unwrap();
                    let tick = clock
                        .borrow()
                        .current_tick
                        .wrapping_add(index / EXECUTION_POINTS_PER_TICK)
                        .wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    GraphwarModuleContainer::get_module_wk::<GraphwarObstacleManager>(
                        &self.container,
                    )
                    .unwrap()
                    .borrow_mut()
                    .queue_destroy_obstacle([x, y], OBSTACLE_HOLE_RADIUS, tick);
                }
                ShotResult::Hit { target, index } => {
                    let clock = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(
                        &self.container,
                    )
                    .unwrap();
                    let tick = clock
                        .borrow()
                        .current_tick
                        .wrapping_add(index / EXECUTION_POINTS_PER_TICK)
                        .wrapping_add(EXECUTION_LEAD_IN_TICKS);
                    let life = GraphwarModuleContainer::get_module_wk::<LifeState>(&self.container)
                        .unwrap();
                    life.borrow_mut().set_queued_death(target, tick);
                    let positions =
                        GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(
                            &self.container,
                        )
                        .unwrap();
                    let positions = positions.borrow();
                    if let Some(pos) = positions.get_position(target) {
                        let registered = GraphwarModuleContainer::get_module_wk::<
                            GraphwarEntityEffectManager,
                        >(&self.container)
                        .unwrap();
                        let effects =
                            GraphwarModuleContainer::get_module_wk::<GraphwarEffectManager>(
                                &self.container,
                            )
                            .unwrap();
                        let effect = registered.borrow().get_entity_effect(target);
                        if let Some(kind) = effect {
                            effects
                                .borrow_mut()
                                .add_new_effect((pos.pos_x, pos.pos_y), kind, tick);
                        }
                    }
                }
                ShotResult::Miss { .. } | ShotResult::Count { .. } => {}
            }
        }
        self.set_state(GameState::ExecutingResults);
    }

    pub fn turn_limit_opt(&self) -> Option<u32> {
        self.turn_limit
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
                GraphwarModuleContainer::get_module_wk::<TurnManager>(&self.container).unwrap();
            let end = turns.borrow().server_deadline();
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

    /// Allocates a new player entity for `connection_id` during `Setup` if below `MAX_PLAYERS`,
    /// assigning them to the less-populated team and allocating a team color.
    pub fn request_new_player(&mut self, connection_id: u32) -> Option<u32> {
        if self.state != GameState::Setup {
            return None;
        }
        let players =
            GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.container)
                .unwrap();
        if players.borrow().get_num_players() >= MAX_PLAYERS as u32 {
            return None;
        }
        let id = players.borrow_mut().add_new_player(connection_id);
        let teams = GraphwarModuleContainer::get_module_wk::<TeamTable>(&self.container).unwrap();
        let team = teams.borrow().get_most_empty_team();
        teams.borrow_mut().add_to_team(id, team);
        let colors =
            GraphwarModuleContainer::get_module_wk::<GraphwarColorManager>(&self.container)
                .unwrap();
        colors.borrow_mut().add_team_color(id, team);
        Some(id)
    }

    /// Switches `player_id` and all of their soldiers to the opposing team and assigns a new team color during `Setup`.
    pub fn request_change_team(&mut self, player_id: u32) {
        if self.state != GameState::Setup {
            return;
        }
        let teams = GraphwarModuleContainer::get_module_wk::<TeamTable>(&self.container).unwrap();
        let Some(team) = teams.borrow_mut().get_team(player_id) else {
            return;
        };
        let to = team.other();
        teams.borrow_mut().add_to_team(player_id, to);
        let colors =
            GraphwarModuleContainer::get_module_wk::<GraphwarColorManager>(&self.container)
                .unwrap();
        colors.borrow_mut().add_team_color(player_id, to);
        let soldiers =
            GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container).unwrap();
        for id in soldiers.borrow().get_soldiers_from_owner(player_id) {
            teams.borrow_mut().add_to_team(id, to);
        }
    }

    /// Removes `player_id` during `Setup`, emitting `BanConnectionRequest` if owned by a non-leader connection.
    pub fn request_remove_player(&mut self, player_id: u32) {
        if self.state != GameState::Setup {
            return;
        }
        let handle =
            GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.container)
                .unwrap();
        let players = handle.as_ref();
        let owner = players.borrow().get_player_connection_id(player_id);
        let leader = players.borrow().get_leader_connection_id();
        if let (Some(conn), Some(min)) = (owner, leader) {
            if conn != min {
                self.event_queue
                    .borrow_mut()
                    .add_event(GraphwarEvent::BanConnectionRequest(
                        ge::BanConnectionRequestEvent {
                            player_connection_id: conn,
                            leader_connection_id: min,
                        },
                    ));
            }
        }
        self.remove_player(player_id);
    }

    fn remove_player(&mut self, player_id: u32) {
        self.removed_entities.push(player_id);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
                entity_id: player_id,
            }));
    }

    /// Adjusts `player_id`'s soldier count to `want` during `Setup` by adding or removing soldiers.
    pub fn set_player_num_soldiers(&mut self, player_id: u32, want: u32) {
        if self.state != GameState::Setup {
            return;
        }
        let soldiers =
            GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container).unwrap();
        let have = soldiers.borrow().get_soldiers_from_owner(player_id).len();
        let want = want as usize;
        for _ in have..want {
            self.add_soldier_to_player(player_id);
        }
        for _ in want..have {
            self.remove_soldier_from_player(player_id);
        }
    }

    /// Cycles the axis display mode during `Setup`.
    pub fn request_axis_mode_change(&mut self) {
        if self.state != GameState::Setup {
            return;
        }
        let modes =
            GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(&self.container).unwrap();
        let next = AXIS_MODE_CHANGE[modes.borrow().get_axis_mode() as usize];
        modes.borrow_mut().set_axis_mode(next);
    }

    /// Toggles between normal and differential-equation function modes during `Setup`.
    pub fn request_function_mode_change(&mut self) {
        if self.state != GameState::Setup {
            return;
        }
        let modes =
            GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(&self.container).unwrap();
        let next = match modes.borrow().get_function_mode() {
            FunctionMode::NormalFunction => FunctionMode::DiffEqFunction,
            FunctionMode::DiffEqFunction => FunctionMode::NormalFunction,
        };
        modes.borrow_mut().set_function_mode(next);
    }

    /// Returns `true` if both teams have at least one soldier or target and `removed_entities` is empty.
    pub(crate) fn can_start(&self) -> bool {
        let teams = GraphwarModuleContainer::get_module_wk::<TeamTable>(&self.container).unwrap();
        let soldiers =
            GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container).unwrap();
        let targets =
            GraphwarModuleContainer::get_module_wk::<GraphwarTargetManager>(&self.container)
                .unwrap();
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

    /// Toggles between sequential and simultaneous turns during `Setup`.
    pub fn request_turn_mode_change(&mut self) {
        if self.state != GameState::Setup {
            return;
        }
        let turns = GraphwarModuleContainer::get_module_wk::<TurnManager>(&self.container).unwrap();
        let next = match turns.borrow().get_turn_mode() {
            TurnMode::SequentialTurns => TurnMode::SimultaneousTurns,
            TurnMode::SimultaneousTurns => TurnMode::SequentialTurns,
        };
        turns.borrow_mut().set_turn_mode(next);
    }

    /// Cycles the turn timer mode during `Setup`.
    pub fn request_time_mode_change(&mut self) {
        if self.state != GameState::Setup {
            return;
        }
        let modes =
            GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(&self.container).unwrap();
        let next = TIME_MODE_CHANGE[modes.borrow().get_time_mode() as usize];
        modes.borrow_mut().set_time_mode(next);
    }

    /// Updates the room lock flag and emits `LockInfo` unconditionally.
    pub fn set_lock(&mut self, lock: bool) {
        self.lock = lock;
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::LockInfo(ge::LockInfoEvent { lock }));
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

    /// Queues `EntityRemoved` for every currently registered player entity.
    pub fn remove_all_players(&mut self) {
        let players =
            GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.container)
                .unwrap();
        let ids: Vec<_> = players.borrow().get_all_players().map(|&id| id).collect();
        for id in ids {
            self.remove_player(id);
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

    /// Removes all players owned by a disconnected connection, advances synchronization if no awaited
    /// connections remain, and emits `ClearBansRequest` if the departing connection was the room leader.
    pub fn handle_connection_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent { connection_id, .. }) =
            event
        else {
            panic!()
        };
        let players =
            GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.container)
                .unwrap();
        let min_id = players.borrow().get_leader_connection_id();
        let owners =
            GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.container)
                .unwrap();
        let ids = owners.borrow().get_players_from_connection(connection_id);
        for player_id in ids {
            self.remove_player(player_id);
        }
        drop(owners);
        self.players.retain(|&id| id != connection_id);
        if self.is_server && self.state == GameState::SynchronizingResults {
            self.sync_waiting.retain(|&id| id != connection_id);
            if self.sync_waiting.is_empty() {
                self.execute_results();
            }
        }
        if min_id == Some(connection_id) {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::ClearBansRequest(
                    ge::ClearBansRequestEvent {},
                ));
        }
    }

    /// Removes one soldier from `player_id` when in `Setup`.
    pub fn request_remove_soldier(&mut self, player_id: u32) {
        if self.state == GameState::Setup {
            self.remove_soldier_from_player(player_id);
        }
    }

    /// Spawns a soldier for `player_id` (up to `MAX_SOLDIERS_PER_PLAYER`), inheriting the owner's
    /// team, skin, face, hat, and corresponding death effect (`Ash` for bots, `Death` for humans).
    pub fn add_soldier_to_player(&mut self, player_id: u32) {
        let soldiers =
            GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container).unwrap();
        let teams = GraphwarModuleContainer::get_module_wk::<TeamTable>(&self.container).unwrap();
        let graphics =
            GraphwarModuleContainer::get_module_wk::<GraphwarGraphicsManager>(&self.container)
                .unwrap();
        let effects =
            GraphwarModuleContainer::get_module_wk::<GraphwarEntityEffectManager>(&self.container)
                .unwrap();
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

    /// Queues `EntityRemoved` for the last soldier collected for `player_id`, if any.
    pub fn remove_soldier_from_player(&mut self, player_id: u32) {
        let soldiers =
            GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container).unwrap();
        let owned = soldiers.borrow().get_soldiers_from_owner(player_id);
        if let Some(&last) = owned.last() {
            self.removed_entities.push(last);
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
                    entity_id: last,
                }));
        }
    }

    /// Creates a target entity on `team` with the `"target"` skin and `Spark` hit effect.
    pub fn add_target(&mut self, team: GraphwarTeam) {
        let targets =
            GraphwarModuleContainer::get_module_wk::<GraphwarTargetManager>(&self.container)
                .unwrap();
        let graphics =
            GraphwarModuleContainer::get_module_wk::<GraphwarGraphicsManager>(&self.container)
                .unwrap();
        let effects =
            GraphwarModuleContainer::get_module_wk::<GraphwarEntityEffectManager>(&self.container)
                .unwrap();
        let id = targets.borrow_mut().add_new_target();
        let teams = GraphwarModuleContainer::get_module_wk::<TeamTable>(&self.container).unwrap();
        teams.borrow_mut().add_to_team(id, team);
        graphics
            .borrow_mut()
            .set_skin_graphics(id, "target".to_owned());
        effects.borrow_mut().set_entity_effect(id, EffectType::Spark);
    }

    /// Revives soldiers and targets and clears recorded death ticks. Queued deaths remain.
    pub fn set_all_alive(&mut self) {
        let life = GraphwarModuleContainer::get_module_wk::<LifeState>(&self.container).unwrap();
        let soldiers =
            GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container).unwrap();
        for &id in soldiers.borrow().get_all_soldiers() {
            life.borrow_mut().set_alive(id, true, None);
        }
        let targets =
            GraphwarModuleContainer::get_module_wk::<GraphwarTargetManager>(&self.container)
                .unwrap();
        for &id in targets.borrow().get_all_targets() {
            life.borrow_mut().set_alive(id, true, None);
        }
    }

    /// Updates the raw function expression for all active-turn soldiers owned by `player_id`.
    pub fn request_update_function(&mut self, player_id: u32, function: &str) {
        if self.state != GameState::WaitingForFunctions {
            return;
        }
        let turns = GraphwarModuleContainer::get_module_wk::<TurnManager>(&self.container).unwrap();
        let soldiers =
            GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container).unwrap();
        let turns = turns.borrow();
        for sid in turns.get_current_turn_soldiers() {
            let soldiers = soldiers.borrow();
            if soldiers.get_soldier_owner(sid) == Some(player_id) {
                GraphwarModuleContainer::get_module_wk::<GraphwarFunctionManager>(&self.container)
                    .unwrap()
                    .borrow_mut()
                    .set_function(sid, function, None);
            }
        }
    }

    /// Removes `soldier_id` from `pending_fire` and unconditionally broadcasts `FunctionFire`.
    pub fn report_fired_function(&mut self, soldier_id: u32) {
        self.pending_fire.retain(|&x| x != soldier_id);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::FunctionFire(ge::FunctionFireEvent {
                soldier_id,
            }));
    }

    /// Marks all pending shooters owned by `player_id` as fired during `WaitingForFunctions`
    /// and triggers `fire_functions` on the server once `pending_fire` becomes empty.
    pub fn request_fire_function(&mut self, player_id: u32) {
        if self.state != GameState::WaitingForFunctions {
            return;
        }
        let soldiers =
            GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container).unwrap();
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
        }
    }

    /// Checks `LifeState` and `TeamTable` to determine whether `(Team1, Team2)` each have at least one living entity.
    /// Both soldiers and targets are tracked in `LifeState` and keep their assigned team alive.
    pub fn get_alive_teams(&self) -> (bool, bool) {
        let teams = GraphwarModuleContainer::get_module_wk::<TeamTable>(&self.container).unwrap();
        let life = GraphwarModuleContainer::get_module_wk::<LifeState>(&self.container).unwrap();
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

    /// Adds a soldier to `player_id` when in `Setup`.
    pub fn request_add_soldier(&mut self, player_id: u32) {
        if self.state == GameState::Setup {
            self.add_soldier_to_player(player_id);
        }
    }

    /// Cleans up `removed_entities`, spawns `Death` effects for living soldiers owned by `entity_id`,
    /// removes `entity_id` from `pending_fire`, and triggers `fire_functions` if no pending shooters remain.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.removed_entities.retain(|&id| id != entity_id);
        let soldiers =
            GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container).unwrap();
        let life = GraphwarModuleContainer::get_module_wk::<LifeState>(&self.container).unwrap();
        let effects =
            GraphwarModuleContainer::get_module_wk::<GraphwarEffectManager>(&self.container)
                .unwrap();
        let positions =
            GraphwarModuleContainer::get_module_wk::<GraphwarPlanePosManager>(&self.container)
                .unwrap();
        let clock =
            GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.container).unwrap();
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
                self.event_queue
                    .borrow_mut()
                    .add_event(GraphwarEvent::FunctionsCalculated(
                        ge::FunctionsCalculatedEvent {},
                    ));
            }
        }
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
        let soldiers =
            GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container).unwrap();
        let effects =
            GraphwarModuleContainer::get_module_wk::<GraphwarEntityEffectManager>(&self.container)
                .unwrap();
        let soldiers = soldiers.borrow();
        for sid in soldiers.get_soldiers_from_owner(*entity_id) {
            effects.borrow_mut().set_entity_effect(sid, EffectType::Ash);
        }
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

//! Event subscription registry and queue dispatch pump mapping snake_case event names to discriminants.

use std::cell::RefCell;
use std::collections::HashMap;
use std::mem::{discriminant, Discriminant};
use std::rc::Rc;

use crate::graphwar_effect_manager::EffectType;
use crate::graphwar_event::{self as ge, Event, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_state_manager::GraphwarGameState as GameState;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_team_manager::GraphwarTeam;
use crate::graphwar_turn_manager::TurnMode;

// Prototype constructors resolve each subscription string to a `Discriminant<GraphwarEvent>`.
// Placeholder field values are used strictly for discriminant lookup and never enter the queue.
macro_rules! subscription_names {
    ($($name:literal => $tag:ident, $prototype:expr;)+) => {
        /// The 72 event names accepted by [`GraphwarEventHandler::subscribe_to_event`], ordered by discriminant.
        pub const DISPATCH_NAME_TAGS: &[(&str, Event)] = &[
            $(($name, Event::$tag),)+
        ];

        fn subscription_key(name: &str) -> Option<Discriminant<GraphwarEvent>> {
            let prototype = match name {
                $($name => $prototype,)+
                _ => return None,
            };
            Some(discriminant(&prototype))
        }
    };
}

subscription_names! {
    "tick_event" => TickEvent, GraphwarEvent::Tick(ge::TickEvent { current_tick: 0 });
    "tick_request_event" => TickRequest, GraphwarEvent::TickRequest(ge::TickRequestEvent {});
    "tick_reply_event" => TickReply,
        GraphwarEvent::TickReply(ge::TickReplyEvent { current_tick: 0 });
    "subscribe_event" => Subscribe,
        GraphwarEvent::Subscribe(ge::SubscribeEvent {
            subscriber_id: 0,
            subscribed_event_type: String::new(),
        });
    "new_connection_request_event" => NewConnectionRequest,
        GraphwarEvent::NewConnectionRequest(ge::NewConnectionRequestEvent {
            major_version: String::new(),
            minor_version: String::new(),
        });
    "new_connection_event" => NewConnection,
        GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 0 });
    "connection_removed_event" => ConnectionRemoved,
        GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id: 0,
            reason: None,
        });
    "connected_to_server_event" => ConnectedToServer,
        GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 0 });
    "new_player_request_event" => NewPlayerRequest,
        GraphwarEvent::NewPlayerRequest(ge::NewPlayerRequestEvent { connection_id: 0 });
    "new_bot_request_event" => NewBotRequest,
        GraphwarEvent::NewBotRequest(ge::NewBotRequestEvent { connection_id: 0, level: 0 });
    "bot_added_event" => BotAdded,
        GraphwarEvent::BotAdded(ge::BotAddedEvent { connection_id: 0, player_id: 0, level: 0 });
    "change_team_request_event" => ChangeTeamRequest,
        GraphwarEvent::ChangeTeamRequest(ge::ChangeTeamRequestEvent { player_id: 0 });
    "remove_player_request_event" => RemovePlayerRequest,
        GraphwarEvent::RemovePlayerRequest(ge::RemovePlayerRequestEvent { player_id: 0 });
    "player_info_event" => PlayerInfo,
        GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent { player_id: 0, connection_id: 0 });
    "entity_removed_event" => EntityRemoved,
        GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 0 });
    "soldier_info_event" => SoldierInfo,
        GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent { soldier_id: 0, player_id: 0 });
    "add_soldier_request_event" => AddSoldierRequest,
        GraphwarEvent::AddSoldierRequest(ge::AddSoldierRequestEvent { player_id: 0 });
    "remove_soldier_request_event" => RemoveSoldierRequest,
        GraphwarEvent::RemoveSoldierRequest(ge::RemoveSoldierRequestEvent { player_id: 0 });
    "axis_mode_change_request_event" => AxisModeChangeRequest,
        GraphwarEvent::AxisModeChangeRequest(ge::AxisModeChangeRequestEvent {});
    "function_mode_change_request_event" => FunctionModeChangeRequest,
        GraphwarEvent::FunctionModeChangeRequest(ge::FunctionModeChangeRequestEvent {});
    "turn_mode_change_request_event" => TurnModeChangeRequest,
        GraphwarEvent::TurnModeChangeRequest(ge::TurnModeChangeRequestEvent {});
    "time_mode_change_request_event" => TimeModeChangeRequest,
        GraphwarEvent::TimeModeChangeRequest(ge::TimeModeChangeRequestEvent {});
    "game_name_request_event" => GameNameRequest,
        GraphwarEvent::GameNameRequest(ge::GameNameRequestEvent { game_name: String::new() });
    "target_info_event" => TargetInfo,
        GraphwarEvent::TargetInfo(ge::TargetInfoEvent { target_id: 0 });
    "team_info_event" => TeamInfo,
        GraphwarEvent::TeamInfo(ge::TeamInfoEvent { entity_id: 0, team: GraphwarTeam::Team1 });
    "remove_team_event" => RemoveTeam,
        GraphwarEvent::RemoveTeam(ge::RemoveTeamEvent { entity_id: 0 });
    "pos_info_event" => PosInfo,
        GraphwarEvent::PosInfo(ge::PosInfoEvent { entity_id: 0, pos_x: 0.0, pos_y: 0.0, radius: 0.0 });
    "life_info_event" => LifeInfo,
        GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id: 0, alive: false });
    "life_queued_death_event" => LifeQueuedDeath,
        GraphwarEvent::LifeQueuedDeath(ge::LifeQueuedDeathEvent { entity_id: 0, tick: 0 });
    "game_name_info_event" => GameNameInfo,
        GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent { game_name: String::new() });
    "game_state_info_event" => GameStateInfo,
        GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GameState::Connecting });
    "game_start_request_event" => GameStartRequest,
        GraphwarEvent::GameStartRequest(ge::GameStartRequestEvent {});
    "function_fire_request_event" => FunctionFireRequest,
        GraphwarEvent::FunctionFireRequest(ge::FunctionFireRequestEvent { player_id: 0 });
    "function_fire_event" => FunctionFire,
        GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: 0 });
    "function_update_request_event" => FunctionUpdateRequest,
        GraphwarEvent::FunctionUpdateRequest(ge::FunctionUpdateRequestEvent {
            player_id: 0,
            function: String::new(),
        });
    "function_info_event" => FunctionInfo,
        GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 0,
            function: String::new(),
            corrected_function: None,
        });
    "function_active_event" => FunctionActive,
        GraphwarEvent::FunctionActive(ge::FunctionActiveEvent { owner_id: 0, active_tick: 0 });
    "function_points_event" => FunctionPoints,
        GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
            owner_id: 0,
            start_x: 0.0,
            start_y: 0.0,
            end_x: 0.0,
        });
    "functions_calculated_event" => FunctionsCalculated,
        GraphwarEvent::FunctionsCalculated(ge::FunctionsCalculatedEvent {});
    "clear_obstacles_event" => ClearObstacles,
        GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {});
    "add_obstacle_event" => AddObstacle,
        GraphwarEvent::AddObstacle(ge::AddObstacleEvent { pos_x: 0.0, pos_y: 0.0, radius: 0.0 });
    "destroy_obstacle_event" => DestroyObstacle,
        GraphwarEvent::DestroyObstacle(ge::DestroyObstacleEvent {
            pos_x: 0.0,
            pos_y: 0.0,
            radius: 0.0,
        });
    "queue_destroy_obstacle_event" => QueueDestroyObstacle,
        GraphwarEvent::QueueDestroyObstacle(ge::QueueDestroyObstacleEvent {
            pos_x: 0.0,
            pos_y: 0.0,
            radius: 0.0,
            tick: 0,
        });
    "turn_info_event" => TurnInfo,
        GraphwarEvent::TurnInfo(ge::TurnInfoEvent { player_id: 0, soldier_id: 0 });
    "effect_info_event" => EffectInfo,
        GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
            effect_id: 0,
            pos_x: 0.0,
            pos_y: 0.0,
            effect_type: EffectType::Explosion,
            start_tick: 0,
        });
    "axis_mode_info_event" => AxisModeInfo,
        GraphwarEvent::AxisModeInfo(ge::AxisModeInfoEvent { axis_mode: AxisMode::NoAxis });
    "function_mode_info_event" => FunctionModeInfo,
        GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent {
            function_mode: FunctionMode::NormalFunction,
        });
    "turn_mode_info_event" => TurnModeInfo,
        GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent { turn_mode: TurnMode::SequentialTurns });
    "time_mode_info_event" => TimeModeInfo,
        GraphwarEvent::TimeModeInfo(ge::TimeModeInfoEvent { time_mode: TimeMode::Timer30s });
    "end_of_turn_info_event" => EndOfTurnInfo,
        GraphwarEvent::EndOfTurnInfo(ge::EndOfTurnInfoEvent {
            end_of_turn_tick: 0,
            time_mode: TimeMode::Timer30s,
        });
    "skin_graphics_request_event" => SkinGraphicsRequest,
        GraphwarEvent::SkinGraphicsRequest(ge::SkinGraphicsRequestEvent {
            entity_id: 0,
            graphics_str: String::new(),
        });
    "skin_graphics_info_event" => SkinGraphicsInfo,
        GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
            entity_id: 0,
            graphics_str: String::new(),
        });
    "face_graphics_request_event" => FaceGraphicsRequest,
        GraphwarEvent::FaceGraphicsRequest(ge::FaceGraphicsRequestEvent {
            entity_id: 0,
            graphics_str: String::new(),
        });
    "face_graphics_info_event" => FaceGraphicsInfo,
        GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent {
            entity_id: 0,
            graphics_str: String::new(),
        });
    "hat_graphics_request_event" => HatGraphicsRequest,
        GraphwarEvent::HatGraphicsRequest(ge::HatGraphicsRequestEvent {
            entity_id: 0,
            graphics_str: String::new(),
        });
    "hat_graphics_info_event" => HatGraphicsInfo,
        GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent {
            entity_id: 0,
            graphics_str: String::new(),
        });
    "entity_effect_info_event" => EntityEffectInfo,
        GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent {
            entity_id: 0,
            effect_type: EffectType::Explosion,
        });
    "turn_limit_info_event" => TurnLimitInfo,
        GraphwarEvent::TurnLimitInfo(ge::TurnLimitInfoEvent { turn_limit: None });
    "turn_count_info_event" => TurnCountInfo,
        GraphwarEvent::TurnCountInfo(ge::TurnCountInfoEvent { turn_count: 0 });
    "name_request_event" => NameRequest,
        GraphwarEvent::NameRequest(ge::NameRequestEvent { entity_id: 0, name: String::new() });
    "name_info_event" => NameInfo,
        GraphwarEvent::NameInfo(ge::NameInfoEvent { entity_id: 0, name: String::new() });
    "color_info_event" => ColorInfo,
        GraphwarEvent::ColorInfo(ge::ColorInfoEvent {
            entity_id: 0,
            color: ge::GraphwarColor { r: 0, g: 0, b: 0 },
        });
    "game_info_event" => GameInfo,
        GraphwarEvent::GameInfo(ge::GameInfoEvent {
            game_info: ge::GameInfoPayload { address: "127.0.0.1:8080".parse().unwrap(), ..Default::default() },
        });
    "game_removed_event" => GameRemoved,
        GraphwarEvent::GameRemoved(ge::GameRemovedEvent {
            game_address: "127.0.0.1:8080".parse().unwrap(),
        });
    "rank_request_event" => RankRequest,
        GraphwarEvent::RankRequest(ge::RankRequestEvent { entity_id: 0, rank: None });
    "rank_info_event" => RankInfo,
        GraphwarEvent::RankInfo(ge::RankInfoEvent { entity_id: 0, rank: None });
    "lock_request_event" => LockRequest,
        GraphwarEvent::LockRequest(ge::LockRequestEvent { lock: false });
    "lock_info_event" => LockInfo, GraphwarEvent::LockInfo(ge::LockInfoEvent { lock: false });
    "chat_message_request_event" => ChatMessageRequest,
        GraphwarEvent::ChatMessageRequest(ge::ChatMessageRequestEvent {
            entity_id: 0,
            message: String::new(),
        });
    "chat_message_event" => ChatMessage,
        GraphwarEvent::ChatMessage(ge::ChatMessageEvent { entity_id: 0, message: String::new() });
    "ban_connection_request_event" => BanConnectionRequest,
        GraphwarEvent::BanConnectionRequest(ge::BanConnectionRequestEvent {
            player_connection_id: 0,
            leader_connection_id: 0,
        });
    "clear_bans_request_event" => ClearBansRequest,
        GraphwarEvent::ClearBansRequest(ge::ClearBansRequestEvent {});
}

#[cfg(not(feature = "player-build"))]
/// Number of event variants addressable by subscription name (`GameHeartbeat` and `VersionInfo` are unnamed).
pub const NAMED_VARIANT_COUNT: usize = 72;

impl Event {
    /// Looks up the logical [`Event`] tag for a snake_case subscription name.
    pub fn from_dispatch_name(name: &str) -> Option<Event> {
        DISPATCH_NAME_TAGS
            .iter()
            .find(|(n, _)| *n == name)
            .map(|(_, e)| *e)
    }
}

type Callback = Box<dyn FnMut(&GraphwarEvent)>;
type Subscribers = HashMap<u32, Callback>;

/// Dispatches queued [`GraphwarEvent`] entries to callbacks indexed by discriminant and subscription ID.
#[repr(C)]
#[derive(Default)]
pub struct GraphwarEventHandler {
    queue: Rc<RefCell<GraphwarEventQueue>>,
    subscribers: HashMap<Discriminant<GraphwarEvent>, Subscribers>,
}

impl std::fmt::Debug for GraphwarEventHandler {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("GraphwarEventHandler")
            .field("subscribers", &self.subscribers())
            .finish_non_exhaustive()
    }
}

impl GraphwarEventHandler {
    pub fn new(queue: Rc<RefCell<GraphwarEventQueue>>) -> Self {
        Self {
            queue,
            subscribers: HashMap::new(),
        }
    }

    pub fn get_event_discriminant(name: &str) -> Discriminant<GraphwarEvent> {
        let Some(key) = subscription_key(name) else {
            panic!();
        };
        key
    }

    pub fn subscribe_to_event(&mut self, name: &str, callback: Callback) {
        let key = Self::get_event_discriminant(name);
        // Construct even on a hit. Later maps on this thread depend on the sequence.
        let callbacks = self.subscribers.entry(key).or_insert(Subscribers::new());
        let id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        callbacks.insert(id, callback);
    }

    /// Run one event for a diagnostic caller.
    #[cfg(not(feature = "player-build"))]
    pub fn process_next_event(&mut self) -> Option<(GraphwarEvent, bool)> {
        self.process_next_event_if(|_| true)
    }

    /// Skip filtered events in the session harness.
    #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
    pub(crate) fn process_next_event_if(
        &mut self,
        accept: impl Fn(&GraphwarEvent) -> bool,
    ) -> Option<(GraphwarEvent, bool)> {
        loop {
            let entry = self.queue.borrow_mut().get_event()?;
            if accept(&entry) {
                let subscribed = self.dispatch(&entry);
                return Some((entry, subscribed));
            }
        }
    }

    /// Invokes all registered callbacks for an already-dequeued event.
    pub(crate) fn dispatch(&mut self, entry: &GraphwarEvent) -> bool {
        let Some(callbacks) = self.subscribers.get_mut(&discriminant(entry)) else {
            return false;
        };
        for callback in callbacks.values_mut() {
            callback(entry);
        }
        true
    }

    /// Drains and dispatches events until the primary queue is empty.
    pub fn process_events(&mut self) {
        self.process_events_with(|_, _| {});
    }

    pub(crate) fn process_events_with(&mut self, mut after: impl FnMut(&GraphwarEvent, bool)) {
        loop {
            let Some(event) = self.queue.borrow_mut().get_event() else {
                break;
            };
            let subscribed = self.dispatch(&event);
            after(&event, subscribed);
        }
    }

    /// Returns the number of registered callbacks for `name` (inspection helper).
    pub fn subscriber_count(&self, name: &str) -> usize {
        subscription_key(name)
            .and_then(|key| self.subscribers.get(&key))
            .map_or(0, Subscribers::len)
    }

    #[cfg(not(feature = "player-build"))]
    /// Returns sorted subscription IDs for `name`; runtime dispatch iterates in hash-table order.
    pub fn subscriber_ids(&self, name: &str) -> Vec<u32> {
        let mut ids = subscription_key(name)
            .and_then(|key| self.subscribers.get(&key))
            .map(|callbacks| callbacks.keys().copied().collect::<Vec<_>>())
            .unwrap_or_default();
        ids.sort_unstable();
        ids
    }

    pub fn subscribers(&self) -> Vec<(&'static str, usize)> {
        let mut out: Vec<_> = DISPATCH_NAME_TAGS
            .iter()
            .filter_map(|&(name, _)| {
                let callbacks = self.subscribers.get(&subscription_key(name)?)?;
                Some((name, callbacks.len()))
            })
            .collect();
        out.sort_unstable_by_key(|(name, _)| *name);
        out
    }
}

/// Returns the snake_case subscription name corresponding to `event`, if one exists.
pub fn dispatch_name(event: Event) -> Option<&'static str> {
    DISPATCH_NAME_TAGS
        .iter()
        .find(|(_, e)| *e == event)
        .map(|(name, _)| *name)
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_event_handler__tests.rs"]
mod tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_event_handler__recorded_removal_order.rs"]
mod recorded_removal_order;

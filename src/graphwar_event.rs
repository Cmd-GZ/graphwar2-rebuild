//! Network, simulation, and replay event payloads and the `GraphwarEvent` wire enum,
//! together with its JSON serialization, deserialization, and handshake constructors.

use std::net::SocketAddr;

use serde::{Deserialize, Serialize};

pub use crate::graphwar_color_manager::GraphwarColor;
use crate::graphwar_effect_manager::EffectType;
use crate::graphwar_game_info::GameInfo;
pub use crate::graphwar_game_info::{GameInfo as GameInfoPayload, GAME_INFO_FIELD_COUNT};
use crate::graphwar_game_state_manager::GraphwarGameState;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_team_manager::GraphwarTeam;
use crate::graphwar_turn_manager::TurnMode;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_event::*;

/// Advances the match simulation clock to `current_tick`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TickEvent {
    pub current_tick: u32,
}

/// Requests the server's current simulation tick.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TickRequestEvent {}

/// Replies to a tick request with the server's `current_tick`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TickReplyEvent {
    pub current_tick: u32,
}

/// Registers an internal event subscription for `subscriber_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SubscribeEvent {
    pub subscriber_id: u32,
    pub subscribed_event_type: String,
}

/// Requests a new client connection using the protocol major and minor version strings.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NewConnectionRequestEvent {
    pub major_version: String,
    pub minor_version: String,
}

/// Notifies modules that a new client connection `connection_id` was established.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NewConnectionEvent {
    pub connection_id: u32,
}

/// Notifies modules that `connection_id` disconnected or was rejected, with an optional reason.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ConnectionRemovedEvent {
    pub connection_id: u32,
    pub reason: Option<String>,
}

/// Confirms to a client that it connected to the server under `connection_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ConnectedToServerEvent {
    pub connection_id: u32,
}

/// Requests adding a new local player owned by `connection_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NewPlayerRequestEvent {
    pub connection_id: u32,
}

/// Requests adding a computer-controlled bot at difficulty `level`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NewBotRequestEvent {
    pub connection_id: u32,
    pub level: u32,
}

/// Announces a newly created computer-controlled bot player and its difficulty `level`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BotAddedEvent {
    pub connection_id: u32,
    pub player_id: u32,
    pub level: u32,
}

/// Requests toggling or changing the team assignment for `player_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ChangeTeamRequestEvent {
    pub player_id: u32,
}

/// Requests removing `player_id` from the room.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RemovePlayerRequestEvent {
    pub player_id: u32,
}

/// Associates `player_id` with its owning `connection_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PlayerInfoEvent {
    pub player_id: u32,
    pub connection_id: u32,
}

/// Announces that `entity_id` has been removed from the match or lobby.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EntityRemovedEvent {
    pub entity_id: u32,
}

/// Associates `soldier_id` with its owning `player_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SoldierInfoEvent {
    pub soldier_id: u32,
    pub player_id: u32,
}

/// Requests adding another soldier to `player_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AddSoldierRequestEvent {
    pub player_id: u32,
}

/// Requests removing a soldier from `player_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RemoveSoldierRequestEvent {
    pub player_id: u32,
}

/// Requests cycling the coordinate axis display mode.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AxisModeChangeRequestEvent {}

/// Requests cycling the function evaluation mode (normal vs. differential equation).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionModeChangeRequestEvent {}

/// Requests cycling the turn order mode.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnModeChangeRequestEvent {}

/// Requests cycling the per-turn timer mode.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TimeModeChangeRequestEvent {}

/// Requests changing the room display name to `game_name`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameNameRequestEvent {
    pub game_name: String,
}

/// Registers `target_id` as a hittable target entity on the board.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TargetInfoEvent {
    pub target_id: u32,
}

/// Assigns `entity_id` to `team`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TeamInfoEvent {
    pub entity_id: u32,
    pub team: GraphwarTeam,
}

/// Removes the team assignment for `entity_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RemoveTeamEvent {
    pub entity_id: u32,
}

/// Updates the board position and collision radius of `entity_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct PosInfoEvent {
    pub entity_id: u32,
    pub pos_x: f64,
    pub pos_y: f64,
    pub radius: f64,
}

/// Updates whether `entity_id` is currently alive.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LifeInfoEvent {
    pub entity_id: u32,
    pub alive: bool,
}

/// Schedules `entity_id` to die when simulation reaches `tick`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LifeQueuedDeathEvent {
    pub entity_id: u32,
    pub tick: u32,
}

/// Broadcasts the current room or match name.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameNameInfoEvent {
    pub game_name: String,
}

/// Broadcasts the current match state transition.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameStateInfoEvent {
    pub game_state: GraphwarGameState,
}

/// Requests starting the match from the setup lobby.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameStartRequestEvent {}

/// Requests firing the currently buffered function for `player_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionFireRequestEvent {
    pub player_id: u32,
}

/// Announces that `soldier_id` fired their function.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionFireEvent {
    pub soldier_id: u32,
}

/// Requests updating the draft function text for `player_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionUpdateRequestEvent {
    pub player_id: u32,
    pub function: String,
}

/// Broadcasts the raw and optionally offset-corrected function expression for `owner_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionInfoEvent {
    pub owner_id: u32,
    pub function: String,
    pub corrected_function: Option<String>,
}

/// Marks `owner_id`'s fired function trajectory as active starting at `active_tick`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionActiveEvent {
    pub owner_id: u32,
    pub active_tick: u32,
}

/// Describes the starting point and ending x-coordinate of `owner_id`'s sampled trajectory.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionPointsEvent {
    pub owner_id: u32,
    pub start_x: f64,
    pub start_y: f64,
    pub end_x: f64,
}

/// Signals that all active shot trajectories for the round have finished calculating.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionsCalculatedEvent {}

/// Clears all obstacles from the board mask.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ClearObstaclesEvent {}

/// Adds a circular obstacle at `(pos_x, pos_y)` with `radius`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AddObstacleEvent {
    pub pos_x: f64,
    pub pos_y: f64,
    pub radius: f64,
}

/// Immediately carves out a circular crater at `(pos_x, pos_y)` with `radius`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct DestroyObstacleEvent {
    pub pos_x: f64,
    pub pos_y: f64,
    pub radius: f64,
}

/// Schedules a circular crater carve-out at `(pos_x, pos_y)` with `radius` at `tick`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct QueueDestroyObstacleEvent {
    pub pos_x: f64,
    pub pos_y: f64,
    pub radius: f64,
    pub tick: u32,
}

/// Announces an active shooter pair `(player_id, soldier_id)` for the current turn.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnInfoEvent {
    pub player_id: u32,
    pub soldier_id: u32,
}

/// Spawns a visual effect of `effect_type` at `(pos_x, pos_y)` starting at `start_tick`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EffectInfoEvent {
    pub effect_id: u32,
    pub pos_x: f64,
    pub pos_y: f64,
    pub effect_type: EffectType,
    pub start_tick: u32,
}

/// Broadcasts the selected coordinate axis display mode.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AxisModeInfoEvent {
    pub axis_mode: AxisMode,
}

/// Broadcasts the selected function evaluation mode.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FunctionModeInfoEvent {
    pub function_mode: FunctionMode,
}

/// Broadcasts the selected turn order mode.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnModeInfoEvent {
    pub turn_mode: TurnMode,
}

/// Broadcasts the selected per-turn timer mode.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TimeModeInfoEvent {
    pub time_mode: TimeMode,
}

/// Broadcasts the deadline tick for the current turn under `time_mode`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EndOfTurnInfoEvent {
    pub end_of_turn_tick: u32,
    pub time_mode: TimeMode,
}

/// Requests setting `entity_id`'s skin identifier to `graphics_str`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SkinGraphicsRequestEvent {
    pub entity_id: u32,
    pub graphics_str: String,
}

/// Broadcasts `entity_id`'s skin identifier `graphics_str`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SkinGraphicsInfoEvent {
    pub entity_id: u32,
    pub graphics_str: String,
}

/// Requests setting `entity_id`'s face identifier to `graphics_str`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FaceGraphicsRequestEvent {
    pub entity_id: u32,
    pub graphics_str: String,
}

/// Broadcasts `entity_id`'s face identifier `graphics_str`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct FaceGraphicsInfoEvent {
    pub entity_id: u32,
    pub graphics_str: String,
}

/// Requests setting `entity_id`'s hat identifier to `graphics_str`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HatGraphicsRequestEvent {
    pub entity_id: u32,
    pub graphics_str: String,
}

/// Broadcasts `entity_id`'s hat identifier `graphics_str`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct HatGraphicsInfoEvent {
    pub entity_id: u32,
    pub graphics_str: String,
}

/// Attaches a status/entity visual effect to `entity_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct EntityEffectInfoEvent {
    pub entity_id: u32,
    pub effect_type: EffectType,
}

/// Broadcasts the optional maximum turn limit for the match.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnLimitInfoEvent {
    pub turn_limit: Option<u32>,
}

/// Broadcasts the completed turn count.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnCountInfoEvent {
    pub turn_count: u32,
}

/// Requests updating `entity_id`'s display name.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NameRequestEvent {
    pub entity_id: u32,
    pub name: String,
}

/// Broadcasts `entity_id`'s display name.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct NameInfoEvent {
    pub entity_id: u32,
    pub name: String,
}

/// Broadcasts `entity_id`'s RGB color.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ColorInfoEvent {
    pub entity_id: u32,
    pub color: GraphwarColor,
}

/// Advertises room metadata to the server broker or LAN discovery listeners.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameInfoEvent {
    pub game_info: GameInfo,
}

/// Keeps an advertised room listing alive on the server broker.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameHeartbeatEvent {}

/// Notifies lobby clients that the room hosted at `game_address` is no longer listed.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct GameRemovedEvent {
    pub game_address: SocketAddr,
}

/// Reports client version and platform information to the server broker.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct VersionInfoEvent {
    pub version: String,
    pub system: String,
}

/// Requests setting `entity_id`'s campaign completion rank.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RankRequestEvent {
    pub entity_id: u32,
    pub rank: Option<u32>,
}

/// Broadcasts `entity_id`'s campaign completion rank.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RankInfoEvent {
    pub entity_id: u32,
    pub rank: Option<u32>,
}

/// Requests locking or unlocking the room setup settings.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LockRequestEvent {
    pub lock: bool,
}

/// Broadcasts whether the room setup settings are locked.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LockInfoEvent {
    pub lock: bool,
}

/// Requests sending a chat `message` from `entity_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ChatMessageRequestEvent {
    pub entity_id: u32,
    pub message: String,
}

/// Broadcasts a chat `message` authored by `entity_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ChatMessageEvent {
    pub entity_id: u32,
    pub message: String,
}

/// Requests banning `player_connection_id` on behalf of room leader `leader_connection_id`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct BanConnectionRequestEvent {
    pub player_connection_id: u32,
    pub leader_connection_id: u32,
}

/// Requests clearing all banned addresses for the current room.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ClearBansRequestEvent {}

/// Logical discriminant of a [`GraphwarEvent`] without its payload.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u16)]
pub enum Event {
    TickEvent = 0,
    TickRequest = 1,
    TickReply = 2,
    Subscribe = 3,
    NewConnectionRequest = 4,
    NewConnection = 5,
    ConnectionRemoved = 6,
    ConnectedToServer = 7,
    NewPlayerRequest = 8,
    NewBotRequest = 9,
    BotAdded = 10,
    ChangeTeamRequest = 11,
    RemovePlayerRequest = 12,
    PlayerInfo = 13,
    EntityRemoved = 14,
    SoldierInfo = 15,
    AddSoldierRequest = 16,
    RemoveSoldierRequest = 17,
    AxisModeChangeRequest = 18,
    FunctionModeChangeRequest = 19,
    TurnModeChangeRequest = 20,
    TimeModeChangeRequest = 21,
    GameNameRequest = 22,
    TargetInfo = 23,
    TeamInfo = 24,
    RemoveTeam = 25,
    PosInfo = 26,
    LifeInfo = 27,
    LifeQueuedDeath = 28,
    GameNameInfo = 29,
    GameStateInfo = 30,
    GameStartRequest = 31,
    FunctionFireRequest = 32,
    FunctionFire = 33,
    FunctionUpdateRequest = 34,
    FunctionInfo = 35,
    FunctionActive = 36,
    FunctionPoints = 37,
    FunctionsCalculated = 38,
    ClearObstacles = 39,
    AddObstacle = 40,
    DestroyObstacle = 41,
    QueueDestroyObstacle = 42,
    TurnInfo = 43,
    EffectInfo = 44,
    AxisModeInfo = 45,
    FunctionModeInfo = 46,
    TurnModeInfo = 47,
    TimeModeInfo = 48,
    EndOfTurnInfo = 49,
    SkinGraphicsRequest = 50,
    SkinGraphicsInfo = 51,
    FaceGraphicsRequest = 52,
    FaceGraphicsInfo = 53,
    HatGraphicsRequest = 54,
    HatGraphicsInfo = 55,
    EntityEffectInfo = 56,
    TurnLimitInfo = 57,
    TurnCountInfo = 58,
    NameRequest = 59,
    NameInfo = 60,
    ColorInfo = 61,
    GameInfo = 62,
    GameHeartbeat = 63,
    GameRemoved = 64,
    VersionInfo = 65,
    RankRequest = 66,
    RankInfo = 67,
    LockRequest = 68,
    LockInfo = 69,
    ChatMessageRequest = 70,
    ChatMessage = 71,
    BanConnectionRequest = 72,
    ClearBansRequest = 73,
}

impl Event {
    /// Internal index. JSON frames carry the variant name.
    pub const fn wire_tag(self) -> u16 {
        self as u16
    }
}

/// Externally tagged union of all 74 Graphwar II simulation, UI, and networking events.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub enum GraphwarEvent {
    Tick(TickEvent),
    TickRequest(TickRequestEvent),
    TickReply(TickReplyEvent),
    Subscribe(SubscribeEvent),
    NewConnectionRequest(NewConnectionRequestEvent),
    NewConnection(NewConnectionEvent),
    ConnectionRemoved(ConnectionRemovedEvent),
    ConnectedToServer(ConnectedToServerEvent),
    NewPlayerRequest(NewPlayerRequestEvent),
    NewBotRequest(NewBotRequestEvent),
    BotAdded(BotAddedEvent),
    ChangeTeamRequest(ChangeTeamRequestEvent),
    RemovePlayerRequest(RemovePlayerRequestEvent),
    PlayerInfo(PlayerInfoEvent),
    EntityRemoved(EntityRemovedEvent),
    SoldierInfo(SoldierInfoEvent),
    AddSoldierRequest(AddSoldierRequestEvent),
    RemoveSoldierRequest(RemoveSoldierRequestEvent),
    AxisModeChangeRequest(AxisModeChangeRequestEvent),
    FunctionModeChangeRequest(FunctionModeChangeRequestEvent),
    TurnModeChangeRequest(TurnModeChangeRequestEvent),
    TimeModeChangeRequest(TimeModeChangeRequestEvent),
    GameNameRequest(GameNameRequestEvent),
    TargetInfo(TargetInfoEvent),
    TeamInfo(TeamInfoEvent),
    RemoveTeam(RemoveTeamEvent),
    PosInfo(PosInfoEvent),
    LifeInfo(LifeInfoEvent),
    LifeQueuedDeath(LifeQueuedDeathEvent),
    GameNameInfo(GameNameInfoEvent),
    GameStateInfo(GameStateInfoEvent),
    GameStartRequest(GameStartRequestEvent),
    FunctionFireRequest(FunctionFireRequestEvent),
    FunctionFire(FunctionFireEvent),
    FunctionUpdateRequest(FunctionUpdateRequestEvent),
    FunctionInfo(FunctionInfoEvent),
    FunctionActive(FunctionActiveEvent),
    FunctionPoints(FunctionPointsEvent),
    FunctionsCalculated(FunctionsCalculatedEvent),
    ClearObstacles(ClearObstaclesEvent),
    AddObstacle(AddObstacleEvent),
    DestroyObstacle(DestroyObstacleEvent),
    QueueDestroyObstacle(QueueDestroyObstacleEvent),
    TurnInfo(TurnInfoEvent),
    EffectInfo(EffectInfoEvent),
    AxisModeInfo(AxisModeInfoEvent),
    FunctionModeInfo(FunctionModeInfoEvent),
    TurnModeInfo(TurnModeInfoEvent),
    TimeModeInfo(TimeModeInfoEvent),
    EndOfTurnInfo(EndOfTurnInfoEvent),
    SkinGraphicsRequest(SkinGraphicsRequestEvent),
    SkinGraphicsInfo(SkinGraphicsInfoEvent),
    FaceGraphicsRequest(FaceGraphicsRequestEvent),
    FaceGraphicsInfo(FaceGraphicsInfoEvent),
    HatGraphicsRequest(HatGraphicsRequestEvent),
    HatGraphicsInfo(HatGraphicsInfoEvent),
    EntityEffectInfo(EntityEffectInfoEvent),
    TurnLimitInfo(TurnLimitInfoEvent),
    TurnCountInfo(TurnCountInfoEvent),
    NameRequest(NameRequestEvent),
    NameInfo(NameInfoEvent),
    ColorInfo(ColorInfoEvent),
    GameInfo(GameInfoEvent),
    GameHeartbeat(GameHeartbeatEvent),
    GameRemoved(GameRemovedEvent),
    VersionInfo(VersionInfoEvent),
    RankRequest(RankRequestEvent),
    RankInfo(RankInfoEvent),
    LockRequest(LockRequestEvent),
    LockInfo(LockInfoEvent),
    ChatMessageRequest(ChatMessageRequestEvent),
    ChatMessage(ChatMessageEvent),
    BanConnectionRequest(BanConnectionRequestEvent),
    ClearBansRequest(ClearBansRequestEvent),
}

impl GraphwarEvent {
    /// Returns the logical discriminant used by event queues and logs.
    pub const fn event(&self) -> Event {
        match self {
            Self::Tick(_) => Event::TickEvent,
            Self::TickRequest(_) => Event::TickRequest,
            Self::TickReply(_) => Event::TickReply,
            Self::Subscribe(_) => Event::Subscribe,
            Self::NewConnectionRequest(_) => Event::NewConnectionRequest,
            Self::NewConnection(_) => Event::NewConnection,
            Self::ConnectionRemoved(_) => Event::ConnectionRemoved,
            Self::ConnectedToServer(_) => Event::ConnectedToServer,
            Self::NewPlayerRequest(_) => Event::NewPlayerRequest,
            Self::NewBotRequest(_) => Event::NewBotRequest,
            Self::BotAdded(_) => Event::BotAdded,
            Self::ChangeTeamRequest(_) => Event::ChangeTeamRequest,
            Self::RemovePlayerRequest(_) => Event::RemovePlayerRequest,
            Self::PlayerInfo(_) => Event::PlayerInfo,
            Self::EntityRemoved(_) => Event::EntityRemoved,
            Self::SoldierInfo(_) => Event::SoldierInfo,
            Self::AddSoldierRequest(_) => Event::AddSoldierRequest,
            Self::RemoveSoldierRequest(_) => Event::RemoveSoldierRequest,
            Self::AxisModeChangeRequest(_) => Event::AxisModeChangeRequest,
            Self::FunctionModeChangeRequest(_) => Event::FunctionModeChangeRequest,
            Self::TurnModeChangeRequest(_) => Event::TurnModeChangeRequest,
            Self::TimeModeChangeRequest(_) => Event::TimeModeChangeRequest,
            Self::GameNameRequest(_) => Event::GameNameRequest,
            Self::TargetInfo(_) => Event::TargetInfo,
            Self::TeamInfo(_) => Event::TeamInfo,
            Self::RemoveTeam(_) => Event::RemoveTeam,
            Self::PosInfo(_) => Event::PosInfo,
            Self::LifeInfo(_) => Event::LifeInfo,
            Self::LifeQueuedDeath(_) => Event::LifeQueuedDeath,
            Self::GameNameInfo(_) => Event::GameNameInfo,
            Self::GameStateInfo(_) => Event::GameStateInfo,
            Self::GameStartRequest(_) => Event::GameStartRequest,
            Self::FunctionFireRequest(_) => Event::FunctionFireRequest,
            Self::FunctionFire(_) => Event::FunctionFire,
            Self::FunctionUpdateRequest(_) => Event::FunctionUpdateRequest,
            Self::FunctionInfo(_) => Event::FunctionInfo,
            Self::FunctionActive(_) => Event::FunctionActive,
            Self::FunctionPoints(_) => Event::FunctionPoints,
            Self::FunctionsCalculated(_) => Event::FunctionsCalculated,
            Self::ClearObstacles(_) => Event::ClearObstacles,
            Self::AddObstacle(_) => Event::AddObstacle,
            Self::DestroyObstacle(_) => Event::DestroyObstacle,
            Self::QueueDestroyObstacle(_) => Event::QueueDestroyObstacle,
            Self::TurnInfo(_) => Event::TurnInfo,
            Self::EffectInfo(_) => Event::EffectInfo,
            Self::AxisModeInfo(_) => Event::AxisModeInfo,
            Self::FunctionModeInfo(_) => Event::FunctionModeInfo,
            Self::TurnModeInfo(_) => Event::TurnModeInfo,
            Self::TimeModeInfo(_) => Event::TimeModeInfo,
            Self::EndOfTurnInfo(_) => Event::EndOfTurnInfo,
            Self::SkinGraphicsRequest(_) => Event::SkinGraphicsRequest,
            Self::SkinGraphicsInfo(_) => Event::SkinGraphicsInfo,
            Self::FaceGraphicsRequest(_) => Event::FaceGraphicsRequest,
            Self::FaceGraphicsInfo(_) => Event::FaceGraphicsInfo,
            Self::HatGraphicsRequest(_) => Event::HatGraphicsRequest,
            Self::HatGraphicsInfo(_) => Event::HatGraphicsInfo,
            Self::EntityEffectInfo(_) => Event::EntityEffectInfo,
            Self::TurnLimitInfo(_) => Event::TurnLimitInfo,
            Self::TurnCountInfo(_) => Event::TurnCountInfo,
            Self::NameRequest(_) => Event::NameRequest,
            Self::NameInfo(_) => Event::NameInfo,
            Self::ColorInfo(_) => Event::ColorInfo,
            Self::GameInfo(_) => Event::GameInfo,
            Self::GameHeartbeat(_) => Event::GameHeartbeat,
            Self::GameRemoved(_) => Event::GameRemoved,
            Self::VersionInfo(_) => Event::VersionInfo,
            Self::RankRequest(_) => Event::RankRequest,
            Self::RankInfo(_) => Event::RankInfo,
            Self::LockRequest(_) => Event::LockRequest,
            Self::LockInfo(_) => Event::LockInfo,
            Self::ChatMessageRequest(_) => Event::ChatMessageRequest,
            Self::ChatMessage(_) => Event::ChatMessage,
            Self::BanConnectionRequest(_) => Event::BanConnectionRequest,
            Self::ClearBansRequest(_) => Event::ClearBansRequest,
        }
    }

    /// Encodes the event as compact UTF-8 JSON bytes, discarding any serialization error.
    pub fn serialize(&self) -> Option<Vec<u8>> {
        serde_json::to_vec(self).ok()
    }

    /// Decodes a UTF-8 JSON frame into a [`GraphwarEvent`], logging malformed UTF-8 or JSON
    /// inputs to standard output with a UTC timestamp.
    pub fn deserialize(bytes: &[u8]) -> Option<GraphwarEvent> {
        match std::str::from_utf8(bytes) {
            Err(_) => {
                println!(
                    "[{}] src/graphwar_event.rs:1154 - {}",
                    chrono::Utc::now(),
                    format!("Failed to deserialize {:?}.", bytes)
                );
                None
            }
            Ok(s) => match serde_json::from_str::<GraphwarEvent>(s) {
                Err(_) => {
                    println!(
                        "[{}] src/graphwar_event.rs:1149 - {}",
                        chrono::Utc::now(),
                        format!("Failed to deserialize {}.", s)
                    );
                    None
                }
                Ok(event) => Some(event),
            },
        }
    }

    /// Constructs the client handshake [`GraphwarEvent::NewConnectionRequest`] for version 2.0.60.
    pub fn make_new_connection_request_event() -> GraphwarEvent {
        GraphwarEvent::NewConnectionRequest(NewConnectionRequestEvent {
            major_version: NEW_CONNECTION_REQUEST_MAJOR.to_string(),
            minor_version: NEW_CONNECTION_REQUEST_MINOR.to_string(),
        })
    }
}

/// Protocol major version sent in [`GraphwarEvent::make_new_connection_request_event`].
pub const NEW_CONNECTION_REQUEST_MAJOR: &str = "2.0";

/// Protocol minor version sent in [`GraphwarEvent::make_new_connection_request_event`].
pub const NEW_CONNECTION_REQUEST_MINOR: &str = "60";

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_event.rs"]
mod tests;

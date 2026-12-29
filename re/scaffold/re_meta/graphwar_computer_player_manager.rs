//! Reverse-engineering audit metadata for `graphwar_computer_player_manager`.

use crate::graphwar_computer_player_manager::{bot_name, skin_for_level, BOT_FACE, BOT_HAT};
use crate::graphwar_event::{self as ge, GraphwarEvent};

/// Low-byte discriminant for `turn_info_event`.
pub const EVENT_TURN_INFO: u8 = 43;
/// Low-byte discriminant for `entity_removed_event`.
pub const EVENT_ENTITY_REMOVED: u8 = 14;
/// Low-byte discriminant for `bot_added_event`.
pub const EVENT_BOT_ADDED: u8 = 10;

/// In-memory `GraphwarEvent` tag word for `TurnInfo`.
pub const TAG_TURN_INFO: u64 = 0x8000_0000_0000_002b;
/// In-memory `GraphwarEvent` tag word for `EntityRemoved`.
pub const TAG_ENTITY_REMOVED: u64 = 0x8000_0000_0000_000e;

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
            name: bot_name(name_index as usize),
            skin: skin_for_level(level),
            face: BOT_FACE,
            hat: BOT_HAT,
        }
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

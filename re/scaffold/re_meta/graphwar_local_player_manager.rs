//! Reverse-engineering audit metadata for `graphwar_local_player_manager`.

pub const EVENT_CONNECTED_TO_SERVER: u16 = 7;
pub const EVENT_NEW_PLAYER_REQUEST: u16 = 8;
pub const EVENT_PLAYER_INFO: u16 = 13;
pub const EVENT_ENTITY_REMOVED: u16 = 14;
pub const EVENT_NAME_REQUEST: u16 = 59;
pub const EVENT_SKIN_GRAPHICS_REQUEST: u16 = 50;
pub const EVENT_FACE_GRAPHICS_REQUEST: u16 = 52;
pub const EVENT_HAT_GRAPHICS_REQUEST: u16 = 54;
pub const EVENT_RANK_REQUEST: u16 = 66;

pub const PLAYER_IDS_OFFSET: usize = 0x00;
pub const CONNECTED_OFFSET: usize = 0x18;
pub const CONNECTION_ID_OFFSET: usize = 0x1c;
pub const EVENT_CHANNEL_OFFSET: usize = 0x28;
pub const MODULE_CONTAINER_OFFSET: usize = 0x30;
pub const PLAYER_CONFIG_OFFSET: usize = 0x38;
pub const CONFIG_NAME_OFFSET: usize = 0x18;
pub const CONFIG_SKIN_OFFSET: usize = 0x30;
pub const CONFIG_FACE_OFFSET: usize = 0x48;
pub const CONFIG_HAT_OFFSET: usize = 0x60;

pub const PLAYER_INFO_PLAYER_OFFSET: usize = 0x08;
pub const PLAYER_INFO_CONNECTION_OFFSET: usize = 0x0c;

pub const STRING_REQUEST_STRING_OFFSET: usize = 0x00;
pub const STRING_REQUEST_PLAYER_OFFSET: usize = 0x18;
pub const STRING_REQUEST_PAYLOAD_SIZE: usize = 0x20;

pub const RANK_REQUEST_FLAG_OFFSET: usize = 0x08;
pub const RANK_REQUEST_LEVEL_OFFSET: usize = 0x0c;
pub const RANK_REQUEST_PLAYER_OFFSET: usize = 0x10;
pub const RANK_REQUEST_FLAG: u32 = 1;

/// Event subscription descriptor for `GraphwarLocalPlayerManager`.
#[derive(Debug, Clone, Copy)]
pub struct Subscription {
    pub name: &'static str,
    pub tag: u16,
    pub handler: &'static str,
}

/// Subscriptions registered by `GraphwarLocalPlayerManager::new`.
pub const SUBSCRIPTIONS: [Subscription; 3] = [
    Subscription {
        name: "connected_to_server_event",
        tag: 7,
        handler: "handle_connected_to_server",
    },
    Subscription {
        name: "player_info_event",
        tag: 13,
        handler: "handle_player_info",
    },
    Subscription {
        name: "entity_removed_event",
        tag: 14,
        handler: "handle_entity_removed_event",
    },
];

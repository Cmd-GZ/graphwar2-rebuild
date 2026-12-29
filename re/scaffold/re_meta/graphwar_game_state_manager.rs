//! Reverse-engineering audit metadata for `graphwar_game_state_manager`.

use crate::graphwar_event::Event;
use crate::graphwar_game_state_manager::GraphwarGameStateManager;

pub const EVENT_TICK: u16 = 0;
pub const EVENT_NEW_CONNECTION: u16 = 5;
pub const EVENT_CONNECTION_REMOVED: u16 = 6;
pub const EVENT_ENTITY_REMOVED: u16 = 14;
pub const EVENT_FUNCTION_POINTS: u16 = 37;
pub const EVENT_SKIN_GRAPHICS_INFO: u16 = 51;
pub const EVENT_CHAT_MESSAGE: u16 = 71;

/// Audit record for an event subscription registered by `GraphwarGameStateManager::new`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Subscription {
    pub name: &'static str,
    pub tag: u16,
    pub handler: &'static str,
    pub site: u64,
    pub entry: u64,
    pub add_event: usize,
    pub landed: bool,
}

pub const SUBSCRIBED_EVENTS: [Subscription; 7] = [
    Subscription {
        name: "tick_event",
        tag: EVENT_TICK,
        handler: "GraphwarGameStateManager::handle_tick",
        site: 0x477c92,
        entry: 0x470840,
        add_event: 1,
        landed: true,
    },
    Subscription {
        name: "new_connection_event",
        tag: EVENT_NEW_CONNECTION,
        handler: "GraphwarGameStateManager::handle_new_connection_event",
        site: 0x477ce8,
        entry: 0x477140,
        add_event: 4,
        landed: true,
    },
    Subscription {
        name: "entity_removed_event",
        tag: EVENT_ENTITY_REMOVED,
        handler: "GraphwarGameStateManager::handle_entity_removed_event",
        site: 0x477d3e,
        entry: 0x476a20,
        add_event: 1,
        landed: true,
    },
    Subscription {
        name: "connection_removed_event",
        tag: EVENT_CONNECTION_REMOVED,
        handler: "GraphwarGameStateManager::handle_connection_removed_event",
        site: 0x477d94,
        entry: 0x477540,
        add_event: 2,
        landed: true,
    },
    Subscription {
        name: "function_points_event",
        tag: EVENT_FUNCTION_POINTS,
        handler: "GraphwarGameStateManager::handle_function_points",
        site: 0x477dea,
        entry: 0x4758b0,
        add_event: 1,
        landed: true,
    },
    Subscription {
        name: "skin_graphics_info_event",
        tag: EVENT_SKIN_GRAPHICS_INFO,
        handler: "GraphwarGameStateManager::handle_graphics_info",
        site: 0x477e40,
        entry: 0x4741a0,
        add_event: 1,
        landed: true,
    },
    Subscription {
        name: "chat_message_event",
        tag: EVENT_CHAT_MESSAGE,
        handler: "GraphwarGameStateManager::handle_chat_message",
        site: 0x477e96,
        entry: 0x473d00,
        add_event: 0,
        landed: true,
    },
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
    pub fn take_outbox(&mut self) -> Vec<Event> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut().drain_tags()
    }
}

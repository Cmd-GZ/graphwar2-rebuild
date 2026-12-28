//! Reverse-engineering audit metadata for `graphwar_game_recorder`.

use crate::graphwar_game_state_manager::GraphwarGameState;

/// In-memory stride of `EventInfo` in bytes.
pub const EVENT_INFO_STRIDE: usize = 0x50;

/// Size of `GraphwarEvent` in bytes within `EventInfo`.
pub const GRAPHWAR_EVENT_SIZE: usize = 0x48;

/// Size of `GraphwarGameRecorder` in bytes.
pub const RECORDER_SIZE: usize = 0x38;

/// Size of `RefCell<GraphwarGameRecorder>` in bytes.
pub const REFCELL_RECORDER_SIZE: usize = 0x40;

/// Allocation size of `RcInner<RefCell<GraphwarGameRecorder>>` in bytes.
pub const RC_INNER_SIZE: usize = 0x50;

/// Field offset of `last_state` within `GraphwarGameRecorder`.
pub const OFFSET_LAST_STATE: usize = 0x30;

/// Game state discriminants that trigger saving or buffer clearing.
pub const STATE_ENDING_GAME: u8 = GraphwarGameState::EndingGame as u8;
pub const STATE_SETUP: u8 = GraphwarGameState::Setup as u8;

/// Replay state reported before the first state event.
pub const INITIAL_LAST_STATE: u8 = 8;

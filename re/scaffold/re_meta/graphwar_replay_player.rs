//! Reverse-engineering audit metadata for `graphwar_replay_player`.

/// Byte stride of each `EventInfo` element in `GraphwarReplayPlayer::events`.
pub const REPLAY_EVENT_STRIDE: usize = 0x50;
/// Offset of the `tick` field inside `EventInfo`.
pub const REPLAY_EVENT_TICK_OFFSET: usize = 0x48;
/// Offset of the `state` byte in `RcInner<RefCell<GraphwarGameStateManager>>`.
pub const GAME_STATE_GATE_OFFSET: usize = 0x138;
/// Offset of `current_tick` in `RcInner<RefCell<GraphwarTickHandler>>`.
pub const TICK_HANDLER_TICK_OFFSET: usize = 0x58;

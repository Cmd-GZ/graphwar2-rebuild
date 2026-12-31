//! Reverse-engineering audit metadata for `graphwar_game_server`.

use crate::graphwar_game_server::GameServerData;

pub const SERVER_BIND_FAILED_PREFIX: &str = "Server failed to bind: ";
pub const THREAD_NAME_PREFIX: &str = "room-";
pub const ROOM_INFO_LOCAL_ADDR: &str = "::1";

/// Bind failure site embedded in the original log template.
pub const LOG_FMT_FILE_LINE: &str = "src/graphwar_game_server.rs:175";

/// Byte offset of the cached port discriminant in the ARM64 `GraphwarGameServer` layout.
pub const PORT_FLAG_OFFSET: usize = 0x74;
/// Byte offset of the cached `u16` port value in the ARM64 `GraphwarGameServer` layout.
pub const PORT_VALUE_OFFSET: usize = 0x76;
/// Byte offset of the port receiver channel in the ARM64 `GraphwarGameServer` layout.
pub const PORT_CHANNEL_OFFSET: usize = 0x20;
/// `None` niche sentinel written to the port receiver channel word after taking it.
pub const PORT_CHANNEL_SENTINEL: usize = 3;

/// Linux x86-64 ELF vaddr of `GameServerData::subscribe_to_room_info_updates::{{closure}}`.
pub const ROOM_INFO_UPDATE_CLOSURE_X86: u64 = 0x44e8f0;
/// Android ARM64 ELF vaddr of `GameServerData::subscribe_to_room_info_updates::{{closure}}`.
pub const ROOM_INFO_UPDATE_CLOSURE_ARM64: u64 = 0x4820a8;
/// Linux x86-64 FDE size in bytes of the room info update closure.
pub const ROOM_INFO_UPDATE_CLOSURE_X86_SIZE: usize = 0x8f9;
/// Android ARM64 symbol size in bytes of the room info update closure.
pub const ROOM_INFO_UPDATE_CLOSURE_ARM64_SIZE: usize = 0x8d4;

impl GameServerData {
    /// Count subscribers registered under `name` on this server's event handler.
    pub fn room_info_subscriber_count(&self, name: &str) -> usize {
        self.event_handler.subscriber_count(name)
    }
}

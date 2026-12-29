//! Layout anchors for the LAN broadcaster.

/// Byte offset of the discovered-rooms map inside `GraphwarLanBroadcasterV6`.
pub const OFF_ROOMS: usize = 0x78;
/// Byte offset of the discovered-rooms entry count inside `GraphwarLanBroadcasterV6`.
pub const OFF_ROOMS_LEN: usize = 0x90;
/// Byte offset of the discovered-rooms `RandomState` hasher inside `GraphwarLanBroadcasterV6`.
pub const OFF_ROOMS_HASHER: usize = 0x98;

/// Sentinel file descriptor value indicating an unbound UDP socket on Unix builds.
pub const FD_NONE: i32 = -1;

/// Total size in bytes of `GraphwarLanBroadcasterV6` on 64-bit Unix targets.
pub const STRUCT_SIZE: usize = 0xc0;

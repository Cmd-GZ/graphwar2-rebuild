//! Reverse-engineering audit metadata for `graphwar_graphics_manager`.

pub const SELF_WEAK_OFFSET: usize = 0x00;
pub const EVENT_QUEUE_OFFSET: usize = 0x08;
pub const CONTAINER_WEAK_OFFSET: usize = 0x10;
pub const HEADER_SIZE: usize = 0x18;
pub const MAP_STRIDE: usize = 0x30;
pub const MAP_ITEMS_OFFSET: usize = 0x18;
pub const MAP_HASHER_OFFSET: usize = 0x20;
pub const NAME_OFFSET: usize = 0x08;

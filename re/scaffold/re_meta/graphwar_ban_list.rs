//! Reverse-engineering audit metadata for `graphwar_ban_list`.

/// Expected `size_of::<GraphwarBanList>()` on 64-bit targets.
pub const SIZE: usize = 96;

/// Expected allocation size of `RcInner<RefCell<GraphwarBanList>>` on 64-bit targets.
pub const RC_INNER_SIZE: usize = 0x78;

//! Reverse-engineering audit metadata for `graphwar_stream_buffer`.

/// Niche discriminant for `Ok(None)` in `io::Result<Option<GraphwarEvent>>`.
pub const TAG_OK_NONE: u64 = 0x8000_0000_0000_004a;

/// Niche discriminant for `Err(io::Error)` in `io::Result<Option<GraphwarEvent>>`.
pub const TAG_ERR: u64 = 0x8000_0000_0000_004b;

/// Android `std::io::ErrorKind::Other` numeric discriminant for custom framing errors.
pub const CUSTOM_ERROR_KIND: u8 = 0x28;

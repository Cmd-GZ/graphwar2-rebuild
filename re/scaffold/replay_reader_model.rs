// Filesystem overrides and in-memory decoding for research builds.
use crate::_scaffold::replay_inflate::{is_gzip, InflateError};

/// Byte length of [`REPLAY_DIR`].
pub const REPLAY_DIR_LEN: usize = 15;

/// Godot `FileAccess::ModeFlags::READ` constant.
pub const FILE_MODE_READ: i32 = 1;

/// Failure reason when decoding a replay payload.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReplayReadError {
    /// File is missing or unreadable.
    Io,
    /// Gzip decompression failed.
    Inflate(InflateError),
    /// Decompressed payload is not valid UTF-8.
    NotUtf8,
    /// No valid event lines were decoded.
    Empty,
}

impl ReplayReadError {
    /// Short identifier for logging and diagnostics.
    pub fn as_str(self) -> &'static str {
        match self {
            ReplayReadError::Io => "io",
            ReplayReadError::Inflate(_) => "inflate",
            ReplayReadError::NotUtf8 => "not-utf8",
            ReplayReadError::Empty => "empty",
        }
    }
}

#[cfg(feature = "gdext-bindings")]
impl GraphwarReplayReader {
    pub(crate) fn read_path(path: String) -> Vec<EventInfo> {
        let mut events = Vec::new();
        Self::read_into(&path, &mut events);
        events
    }
}

/// Model a directory listing without a Godot filesystem.
pub fn load_games<I, S>(files: I) -> Vec<String>
where
    I: IntoIterator<Item = S>,
    S: Into<String>,
{
    files.into_iter().map(Into::into).collect()
}

pub const FILE_ACCESS_CLASS: &str = "FileAccess";
pub const GZ_READ_BUFFER: usize = 0x8000;
pub const EVENT_INFO_SIZE: usize = 0x50;

/// Decode a captured gzipped replay buffer in memory.
pub fn load_game(_name: &str, bytes: &[u8]) -> Vec<EventInfo> {
    decode_gzip(bytes).unwrap_or_default()
}

fn decode_gzip(bytes: &[u8]) -> Result<Vec<EventInfo>, std::io::ErrorKind> {
    let input = &bytes[..bytes.len().min(FILE_READ_CAP as usize)];
    let mut reader = GzDecoder::new(input);
    let mut text = String::new();
    reader.read_to_string(&mut text).map_err(|e| e.kind())?;
    Ok(parse_event_lines(&text))
}

/// Decode either gzipped or plain JSONL replay bytes, returning an error if empty.
pub fn load_game_bytes(name: &str, bytes: &[u8]) -> Result<Vec<EventInfo>, ReplayReadError> {
    load_game_at(&replay_file(name), bytes)
}

pub fn load_game_at(_path: &str, bytes: &[u8]) -> Result<Vec<EventInfo>, ReplayReadError> {
    let events = if is_gzip(bytes) {
        decode_gzip(bytes).map_err(|kind| match kind {
            std::io::ErrorKind::UnexpectedEof => ReplayReadError::Inflate(InflateError::Truncated),
            std::io::ErrorKind::InvalidData => ReplayReadError::NotUtf8,
            _ => ReplayReadError::Inflate(InflateError::BadFormat),
        })?
    } else {
        parse_event_lines(std::str::from_utf8(bytes).map_err(|_| ReplayReadError::NotUtf8)?)
    };
    if events.is_empty() {
        return Err(ReplayReadError::Empty);
    }
    Ok(events)
}

pub fn parse_event_lines(text: &str) -> Vec<EventInfo> {
    let mut out = Vec::new();
    append_event_lines(text, &mut out);
    out
}

/// Highest tick recorded across `events` (independent of file line order).
pub fn last_tick(events: &[EventInfo]) -> Option<u32> {
    events.iter().map(|e| e.tick).max()
}

pub fn event_names(events: &[EventInfo]) -> Vec<&'static str> {
    use crate::_scaffold::protocol::WIRE_SPEC;
    events
        .iter()
        .map(|e| {
            let tag = e.event.wire_tag();
            WIRE_SPEC
                .iter()
                .find(|w| w.tag == Some(tag))
                .expect("wire name")
                .name
        })
        .collect()
}

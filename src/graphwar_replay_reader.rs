//! Replay file discovery and gzipped JSONL event decoding from `user://replays/`.

use std::io::Read;

use flate2::read::GzDecoder;
use crate::_scaffold::replay_inflate::{is_gzip, InflateError};
use crate::graphwar_game_recorder::EventInfo;

/// Godot user directory prefix for saved replay files (includes trailing slash).
pub const REPLAY_DIR: &str = "user://replays/";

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

/// Build the full Godot replay path for `name` under [`REPLAY_DIR`].
pub fn replay_file(name: &str) -> String {
    let mut s = String::with_capacity(REPLAY_DIR_LEN + name.len());
    s.push_str(REPLAY_DIR);
    s.push_str(name);
    s
}

/// Holds the list of discovered replay file names and decodes individual replays.
#[derive(Default, Debug)]
pub struct GraphwarReplayReader {
    pub games: Vec<String>,
}

impl GraphwarReplayReader {
    #[cfg(feature = "gdext-bindings")]
    pub fn load_games(&mut self, root: &str) {
        let files = godot::classes::DirAccess::get_files_at(root);
        self.games = files.to_vec().into_iter().map(|name| name.to_string()).collect();
    }

    /// Read and decompress a replay file via the host reader callback.
    /// Returns an empty vector if opening, decompression, or UTF-8 validation fails.
    pub fn load_game<B: AsRef<[u8]>>(
        &self,
        name: String,
        read: impl FnOnce(&str, u32) -> Option<B>,
    ) -> Vec<EventInfo> {
        let Some(data) = read(&replay_file(&name), FILE_READ_CAP) else {
            return Vec::new();
        };
        decode_gzip(data.as_ref()).unwrap_or_default()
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
pub const FILE_READ_CAP: u32 = 10_000_000;
pub const GZ_READ_BUFFER: usize = 0x8000;
pub const LINE_SEP: &str = "\n";
pub const EVENT_INFO_SIZE: usize = 0x50;

/// Decode a captured gzipped replay buffer in memory.
pub fn load_game(name: &str, bytes: &[u8]) -> Vec<EventInfo> {
    GraphwarReplayReader::default().load_game(name.to_owned(), |_, _| Some(bytes))
}

fn decode_gzip(bytes: &[u8]) -> Result<Vec<EventInfo>, ReplayReadError> {
    let input = &bytes[..bytes.len().min(FILE_READ_CAP as usize)];
    let mut text = String::new();
    GzDecoder::new(input)
        .read_to_string(&mut text)
        .map_err(|e| match e.kind() {
            std::io::ErrorKind::UnexpectedEof => ReplayReadError::Inflate(InflateError::Truncated),
            std::io::ErrorKind::InvalidData => ReplayReadError::NotUtf8,
            _ => ReplayReadError::Inflate(InflateError::BadFormat),
        })?;
    Ok(parse_event_lines(&text))
}

/// Decode either gzipped or plain JSONL replay bytes, returning an error if empty.
pub fn load_game_bytes(name: &str, bytes: &[u8]) -> Result<Vec<EventInfo>, ReplayReadError> {
    load_game_at(&replay_file(name), bytes)
}

pub fn load_game_at(_path: &str, bytes: &[u8]) -> Result<Vec<EventInfo>, ReplayReadError> {
    let events = if is_gzip(bytes) {
        decode_gzip(bytes)?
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
    for line in text.split(LINE_SEP) {
        if let Some(info) = parse_event_line(line) {
            out.push(info);
        }
    }
    out
}

pub fn parse_event_line(line: &str) -> Option<EventInfo> {
    serde_json::from_str(line).ok()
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

//! Replay file discovery and gzipped JSONL event decoding from `user://replays/`.

#[cfg(feature = "gdext-bindings")]
use std::io::Read;

#[cfg(feature = "gdext-bindings")]
use flate2::read::GzDecoder;
#[cfg(feature = "gdext-bindings")]
use godot::classes::{file_access::ModeFlags, DirAccess, FileAccess};

use crate::graphwar_game_recorder::EventInfo;

/// Godot user directory prefix for saved replay files (includes trailing slash).
pub const REPLAY_DIR: &str = "user://replays/";

/// Build the full Godot replay path for `name` under [`REPLAY_DIR`].
pub fn replay_file(name: &str) -> String {
    let mut s = String::from(REPLAY_DIR);
    s.push_str(name);
    s
}

/// Holds the list of discovered replay file names and decodes individual replays.
#[derive(Default, Debug)]
pub struct GraphwarReplayReader {
    pub games: Vec<String>,
}

#[cfg(feature = "gdext-bindings")]
impl GraphwarReplayReader {
    pub fn load_games(&mut self) {
        let files = DirAccess::get_files_at(REPLAY_DIR);
        self.games = files
            .to_vec()
            .into_iter()
            .map(|name| name.to_string())
            .collect();
    }

    pub fn load_game(&self, name: String) -> Vec<EventInfo> {
        let mut events = Vec::new();
        let path = replay_file(&name);
        Self::read_into(&path, &mut events);
        events
    }

    pub(crate) fn read_into(path: &String, events: &mut Vec<EventInfo>) {
        if let Some(mut file) = FileAccess::open(path, ModeFlags::READ) {
            let data = file.get_buffer(i64::from(FILE_READ_CAP)).to_vec();
            let mut reader = GzDecoder::new(data.as_slice());
            let mut text = String::new();
            if reader.read_to_string(&mut text).is_ok() {
                append_event_lines(&text, events);
            }
        }
    }
}

pub const FILE_READ_CAP: u32 = 10_000_000;
pub const LINE_SEP: &str = "\n";

pub(crate) fn append_event_lines(text: &str, events: &mut Vec<EventInfo>) {
    for line in text.split(LINE_SEP) {
        if let Some(info) = parse_event_line(line) {
            events.push(info);
        }
    }
}

pub fn parse_event_line(line: &str) -> Option<EventInfo> {
    serde_json::from_str(line).ok()
}

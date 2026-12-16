//! Replay browser screen controller (`GraphwarReplayScreenControl`), incrementally
//! loading saved replay metadata one entry per frame on the main thread and forwarding
//! selected replay event streams to `GraphwarRootNode`.

use std::cell::RefCell;
use std::collections::{HashMap, VecDeque};
use std::rc::{Rc, Weak};
use std::sync::mpsc::{self, Receiver, Sender};

pub use crate::_scaffold::replay_screen::{
    ReplayFiles, ReplayProcessStep, ReplayRowId, ReplayScreenHost,
};
use crate::graphwar_game_recorder::EventInfo;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_replay_reader::GraphwarReplayReader;
use crate::graphwar_turn_manager::TurnMode;

/// Mode icon button node names inside each instantiated replay list row.
pub const MODE_BUTTONS: [&str; 4] = [
    "AxisModeButton",
    "FunctionModeButton",
    "TurnModeButton",
    "TimeModeButton",
];

/// PackedScene path instantiated for each replay row in the browser list.
pub const ENTRY_SCENE: &str = "res://replay_entry.tscn";

/// Label node name displaying the formatted UTC replay timestamp.
pub const ENTRY_NAME_LABEL: &str = "ReplayName";

/// Label node name displaying the match room name.
pub const ENTRY_GAME_NAME_LABEL: &str = "GameName";

/// Button node name triggering replay playback when pressed.
pub const PLAY_REPLAY_BUTTON: &str = "PlayReplayButton";

/// Container node holding instantiated replay entry rows.
pub const REPLAYS_CONTAINER: &str = "ReplaysContainer";

/// Method name invoked on `TimeModeButton` to clear or assign its button icon.
pub const SET_BUTTON_ICON: &str = "set_button_icon";

/// UTC timestamp format string used to format Unix-second replay filenames.
pub const TIMESTAMP_FORMAT: &str = "%Y-%m-%d %H:%M:%S";

/// Expected byte size of `GraphwarReplayScreenControl` on 64-bit targets.
pub const STRUCT_SIZE: usize = 0xa0;

/// Expected byte size of `RcInner<RefCell<GraphwarReplayScreenControl>>` on 64-bit targets.
pub const RC_INNER_SIZE: usize = 0xb8;

/// Expected byte size of `ReplayEntryInfo` on 64-bit targets.
pub const ENTRY_INFO_SIZE: usize = 0x58;

/// Default [`AxisMode`] before scanning replay events.
pub const DEFAULT_AXIS_MODE: AxisMode = AxisMode::EveryUnit;

/// Default [`FunctionMode`] before scanning replay events.
pub const DEFAULT_FUNCTION_MODE: FunctionMode = FunctionMode::NormalFunction;

/// Default [`TurnMode`] before scanning replay events.
pub const DEFAULT_TURN_MODE: TurnMode = TurnMode::SequentialTurns;

/// Default [`TimeMode`] before scanning replay events.
pub const DEFAULT_TIME_MODE: TimeMode = TimeMode::Timer1m;

/// Decoded event sequence of a single saved replay file.
pub type LoadedGame = Vec<EventInfo>;

/// Metadata extracted from a saved replay file to populate a row in `ReplaysContainer`.
#[derive(Debug, Clone, PartialEq, Eq)]
#[repr(C)]
pub struct ReplayEntryInfo {
    /// Filename on disk (typically a decimal Unix timestamp in seconds).
    pub file_name: String,
    /// UTC timestamp formatted with [`TIMESTAMP_FORMAT`], or empty if parsing fails.
    pub replay_name: String,
    /// Match name from the last `GameNameInfo` event; empty names cause the row to be skipped.
    pub game_name: String,
    /// Optional turn limit from the last `TurnLimitInfo` event.
    pub turn_limit: Option<u32>,
    /// Function evaluation mode from the last `FunctionModeInfo` event.
    pub function_mode: FunctionMode,
    /// Turn order mode from the last `TurnModeInfo` event.
    pub turn_mode: TurnMode,
    /// Coordinate axis display mode from the last `AxisModeInfo` event.
    pub axis_mode: AxisMode,
    /// Per-turn timer mode from the last `TimeModeInfo` event.
    pub time_mode: TimeMode,
}

impl ReplayEntryInfo {
    /// Initializes a [`ReplayEntryInfo`] for `file_name` with default mode settings.
    pub fn with_defaults(file_name: String) -> Self {
        Self {
            file_name,
            replay_name: String::new(),
            game_name: String::new(),
            axis_mode: DEFAULT_AXIS_MODE,
            function_mode: DEFAULT_FUNCTION_MODE,
            turn_mode: DEFAULT_TURN_MODE,
            time_mode: DEFAULT_TIME_MODE,
            turn_limit: None,
        }
    }
}

/// Parses `file_name` as a signed 64-bit Unix timestamp in seconds and formats it in UTC
/// using [`TIMESTAMP_FORMAT`], returning an empty string if parsing fails or overflows.
pub fn format_replay_timestamp(file_name: &str) -> String {
    let Ok(secs) = file_name.parse::<i64>() else {
        return String::new();
    };
    let Some(dt) = chrono::DateTime::from_timestamp(secs, 0) else {
        return String::new();
    };
    dt.format(TIMESTAMP_FORMAT).to_string()
}

/// Scans `events` in order and extracts the [`ReplayEntryInfo`] metadata for `file_name`.
pub fn extract_replay_entry_info(file_name: &str, events: &[EventInfo]) -> ReplayEntryInfo {
    replay_entry(file_name.to_owned(), events.iter().cloned())
}

fn replay_entry(
    file_name: String,
    events: impl IntoIterator<Item = EventInfo>,
) -> ReplayEntryInfo {
    let mut info = ReplayEntryInfo::with_defaults(file_name);
    info.replay_name = format_replay_timestamp(&info.file_name);

    use crate::graphwar_event::GraphwarEvent;
    for ev in events {
        match ev.event {
            GraphwarEvent::GameNameInfo(e) => info.game_name = e.game_name,
            GraphwarEvent::AxisModeInfo(e) => info.axis_mode = e.axis_mode,
            GraphwarEvent::FunctionModeInfo(e) => info.function_mode = e.function_mode,
            GraphwarEvent::TurnModeInfo(e) => info.turn_mode = e.turn_mode,
            GraphwarEvent::TimeModeInfo(e) => info.time_mode = e.time_mode,
            GraphwarEvent::TurnLimitInfo(e) => info.turn_limit = e.turn_limit,
            _ => {}
        }
    }
    info
}

/// Callback invoked when `PlayReplayButton` is pressed on a replay row: reloads the
/// replay file from disk and sends its event list over the replay channel.
pub type ReplaySelection = Box<dyn FnMut(&mut dyn ReplayFiles) -> bool>;

#[repr(C)]
struct ReplayCapture {
    replay_tx: Sender<LoadedGame>,
    file_name: String,
}

/// Controller driving the replay browser screen (`ReplaysContainer`).
#[repr(C)]
#[derive(Debug)]
pub struct GraphwarReplayScreenControl<N = ReplayRowId, C = ReplayRowId> {
    replay_tx: Sender<LoadedGame>,
    replay_reader: GraphwarReplayReader,
    pending_replays: VecDeque<String>,
    self_weak: Weak<RefCell<Self>>,
    entries: HashMap<String, N>,
    root_node: N,
    replays_container: C,
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    use core::mem::{offset_of, size_of};
    type Controller = GraphwarReplayScreenControl;
    assert!(size_of::<Controller>() == STRUCT_SIZE);
    assert!(size_of::<RefCell<Controller>>() + 16 == RC_INNER_SIZE);
    assert!(offset_of!(Controller, replay_tx) == 0);
    assert!(offset_of!(Controller, replay_reader) == 16);
    assert!(offset_of!(Controller, pending_replays) == 40);
    assert!(offset_of!(Controller, self_weak) == 72);
    assert!(offset_of!(Controller, entries) == 80);
    assert!(offset_of!(Controller, root_node) == 128);
    assert!(offset_of!(Controller, replays_container) == 144);
    assert!(size_of::<(String, ReplayRowId)>() == 40);
    assert!(size_of::<ReplayCapture>() == 40);
    assert!(offset_of!(ReplayCapture, file_name) == 16);
    assert!(size_of::<ReplayEntryInfo>() == ENTRY_INFO_SIZE);
    assert!(offset_of!(ReplayEntryInfo, file_name) == 0);
    assert!(offset_of!(ReplayEntryInfo, replay_name) == 24);
    assert!(offset_of!(ReplayEntryInfo, game_name) == 48);
    assert!(offset_of!(ReplayEntryInfo, turn_limit) == 72);
    assert!(offset_of!(ReplayEntryInfo, function_mode) == 80);
    assert!(offset_of!(ReplayEntryInfo, turn_mode) == 81);
    assert!(offset_of!(ReplayEntryInfo, axis_mode) == 82);
    assert!(offset_of!(ReplayEntryInfo, time_mode) == 83);
};

impl<N: Clone, C> GraphwarReplayScreenControl<N, C> {
    /// Creates the replay screen controller and channel pair when `ReplaysContainer` is present.
    pub fn new(
        root_node: N,
        host: &mut impl ReplayScreenHost<Node = N, Container = C>,
    ) -> Option<(Rc<RefCell<Self>>, Receiver<LoadedGame>)> {
        let (replay_tx, rx) = mpsc::channel();
        let replays_container = host.find_replays_container(&root_node)?;
        let control = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                replay_tx,
                replay_reader: GraphwarReplayReader::default(),
                pending_replays: VecDeque::new(),
                self_weak: weak.clone(),
                entries: HashMap::new(),
                root_node,
                replays_container,
            })
        });
        Some((control, rx))
    }

    pub fn reader(&self) -> &GraphwarReplayReader {
        &self.replay_reader
    }

    pub fn pending_replays(&self) -> &VecDeque<String> {
        &self.pending_replays
    }

    pub fn entry_count(&self) -> usize {
        self.entries.len()
    }

    pub fn row_id_of(&self, file_name: &str) -> Option<&N> {
        self.entries.get(file_name)
    }

    /// Frees existing replay rows, reloads the replay directory listing, and queues filenames
    /// in reverse order so the newest replays load first.
    pub fn update(&mut self, host: &mut impl ReplayScreenHost<Node = N, Container = C>) -> usize {
        let freed = self.entries.len();
        for row in self.entries.values_mut() {
            host.queue_free_row(row);
        }
        self.entries.clear();
        self.replay_reader.load_games(host.load_games());
        self.pending_replays.clear();
        for name in self.replay_reader.games.iter().rev() {
            self.pending_replays.push_back(name.clone());
        }
        freed
    }

    /// Pops at most one pending replay filename per frame and populates its UI row.
    pub fn process(
        &mut self,
        host: &mut impl ReplayScreenHost<Node = N, Container = C>,
    ) -> ReplayProcessStep<N> {
        let Some(file_name) = self.pending_replays.pop_front() else {
            return ReplayProcessStep::Idle;
        };
        self.update_replay_list(host, file_name)
    }

    /// Loads `file_name`, extracts its metadata, skips empty-named or duplicate entries, and
    /// instantiates and populates a `replay_entry.tscn` row with a `PlayReplayButton` callback.
    fn update_replay_list(
        &mut self,
        host: &mut impl ReplayScreenHost<Node = N, Container = C>,
        file_name: String,
    ) -> ReplayProcessStep<N> {
        let events = host.load_game(&self.replay_reader, &file_name);
        let info = replay_entry(file_name.clone(), events);
        if info.game_name.is_empty() {
            return ReplayProcessStep::SkippedEmptyGameName { file_name };
        }
        if self.entries.contains_key(&file_name) {
            return ReplayProcessStep::SkippedDuplicate { file_name };
        }

        let capture = ReplayCapture {
            replay_tx: self.replay_tx.clone(),
            file_name: file_name.clone(),
        };
        let selection: ReplaySelection = Box::new(move |files| {
            let ReplayCapture {
                replay_tx,
                file_name,
            } = &capture;
            let mut reader = GraphwarReplayReader::default();
            reader.load_games(files.load_games());
            let events = files.load_game(&reader, file_name);
            replay_tx.send(events).is_ok()
        });
        let row =
            host.instantiate_replay_row(&mut self.replays_container, &file_name, selection);
        self.entries.insert(file_name, row.clone());
        host.set_replay_name(&row, &info.replay_name);
        host.set_game_name(&row, &info.game_name);
        host.set_axis_mode_icon(&row, info.axis_mode);
        host.set_function_mode_icon(&row, info.function_mode);
        host.set_turn_mode_icon(&row, info.turn_mode);
        let mut button = host.time_mode_button(&row);
        if host.time_mode_button_text(&button).is_empty() {
            host.set_time_mode_icon(&mut button, info.time_mode);
        }
        let mut button = host.time_mode_button(&row);
        if let Some(limit) = info.turn_limit {
            host.clear_time_mode_icon_and_set_text(&mut button, &limit.to_string());
        }
        ReplayProcessStep::Added { row_id: row, info }
    }
}

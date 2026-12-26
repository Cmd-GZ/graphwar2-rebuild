//! Replay browser screen controller (`GraphwarReplayScreenControl`), incrementally
//! loading saved replay metadata one entry per frame on the main thread and forwarding
//! selected replay event streams to `GraphwarRootNode`.

use std::sync::mpsc::Sender;

#[cfg(feature = "gdext-bindings")]
use std::{
    cell::RefCell,
    collections::{HashMap, VecDeque},
    rc::{Rc, Weak},
    sync::mpsc::{self, Receiver},
};

#[cfg(feature = "gdext-bindings")]
use godot::{
    classes::{
        file_access::ModeFlags, Button, Control, FileAccess, Label, Node, PackedScene, Texture2D,
        VBoxContainer,
    },
    prelude::*,
};

#[cfg(feature = "gdext-bindings")]
use crate::{
    graphwar_button::GraphwarButton, graphwar_nodes::GraphwarNodes,
    graphwar_replay_reader::REPLAY_DIR, graphwar_texture_loader::GodotTextureLoader,
};

use crate::graphwar_game_recorder::EventInfo;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
#[cfg(feature = "gdext-bindings")]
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

fn replay_entry(file_name: String, events: impl IntoIterator<Item = EventInfo>) -> ReplayEntryInfo {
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

#[repr(C)]
struct ReplayCapture {
    replay_tx: Sender<LoadedGame>,
    file_name: String,
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    use core::mem::{offset_of, size_of};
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

#[cfg(not(feature = "player-build"))]
#[path = "../re/scaffold/replay_control_harness.rs"]
mod harness;
#[cfg(not(feature = "player-build"))]
pub use harness::{
    ReplayFiles, ReplayProcessStep, ReplayRowId, ReplayScreenHarness, ReplayScreenHost,
    ReplaySelection,
};

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
#[path = "../re/scaffold/replay_control_diagnostics.rs"]
mod diagnostics;

#[cfg(feature = "gdext-bindings")]
/// Controller driving the replay browser screen (`ReplaysContainer`).
#[repr(C)]
#[derive(Debug)]
pub struct GraphwarReplayScreenControl {
    replay_tx: Sender<LoadedGame>,
    replay_reader: GraphwarReplayReader,
    pending_replays: VecDeque<String>,
    self_weak: Weak<RefCell<Self>>,
    entries: HashMap<String, Gd<Control>>,
    root_node: Gd<Node>,
    replays_container: Gd<VBoxContainer>,
}

#[cfg(all(
    feature = "gdext-bindings",
    target_pointer_width = "64",
    not(debug_assertions)
))]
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
    assert!(size_of::<(String, Gd<Control>)>() == 40);
};

#[cfg(feature = "gdext-bindings")]
#[derive(Default)]
struct Directory {
    #[cfg(not(feature = "player-build"))]
    scan_dir: Option<String>,
}

#[cfg(feature = "gdext-bindings")]
impl Directory {
    fn root(&self) -> &str {
        #[cfg(not(feature = "player-build"))]
        if let Some(dir) = &self.scan_dir {
            return dir;
        }
        REPLAY_DIR
    }

    #[cfg(not(feature = "player-build"))]
    fn path(&self, file_name: &str) -> String {
        let dir = self.root();
        let separator = if dir.ends_with('/') { "" } else { "/" };
        format!("{dir}{separator}{file_name}")
    }

    fn load_game(&self, reader: &GraphwarReplayReader, file_name: &str) -> LoadedGame {
        reader.load_game(file_name.to_owned(), |path, cap| {
            #[cfg(not(feature = "player-build"))]
            let custom = (self.root() != REPLAY_DIR).then(|| self.path(file_name));
            #[cfg(not(feature = "player-build"))]
            let path = custom.as_deref().unwrap_or(path);
            let mut file = FileAccess::open(&GString::from(path), ModeFlags::READ)?;
            Some(file.get_buffer(i64::from(cap)).to_vec())
        })
    }
}

#[cfg(feature = "gdext-bindings")]
impl GraphwarReplayScreenControl {
    pub fn new(root_node: Gd<Node>) -> (Rc<RefCell<Self>>, Receiver<LoadedGame>) {
        let (replay_tx, rx) = mpsc::channel();
        let control = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                replay_tx,
                replay_reader: GraphwarReplayReader::default(),
                pending_replays: VecDeque::new(),
                self_weak: weak.clone(),
                entries: HashMap::new(),
                root_node: root_node.clone(),
                replays_container: GraphwarNodes::get_node_by_name_rec::<VBoxContainer>(
                    root_node.clone(),
                    REPLAYS_CONTAINER,
                )
                .unwrap(),
            })
        });
        (control, rx)
    }

    /// Returns `(field_name, byte_offset, byte_size)` for all 7 fields of this controller.
    pub const fn field_layout() -> [(&'static str, usize, usize); 7] {
        use core::mem::{offset_of, size_of};
        [
            (
                "replay_tx",
                offset_of!(Self, replay_tx),
                size_of::<Sender<LoadedGame>>(),
            ),
            (
                "replay_reader",
                offset_of!(Self, replay_reader),
                size_of::<GraphwarReplayReader>(),
            ),
            (
                "pending_replays",
                offset_of!(Self, pending_replays),
                size_of::<VecDeque<String>>(),
            ),
            (
                "self_weak",
                offset_of!(Self, self_weak),
                size_of::<Weak<RefCell<Self>>>(),
            ),
            (
                "entries",
                offset_of!(Self, entries),
                size_of::<HashMap<String, Gd<Control>>>(),
            ),
            (
                "root_node",
                offset_of!(Self, root_node),
                size_of::<Gd<Node>>(),
            ),
            (
                "replays_container",
                offset_of!(Self, replays_container),
                size_of::<Gd<VBoxContainer>>(),
            ),
        ]
    }

    pub fn update(&mut self) {
        for row in self.entries.values_mut() {
            row.queue_free();
        }
        self.entries.clear();
        #[cfg(not(feature = "player-build"))]
        let directory = self.diag_paths().0;
        #[cfg(feature = "player-build")]
        let directory = Directory::default();
        self.replay_reader.load_games(directory.root());
        self.pending_replays.clear();
        for name in self.replay_reader.games.iter().rev() {
            self.pending_replays.push_back(name.clone());
        }
    }

    /// Populate one row per frame.
    pub fn process(&mut self, texture_loader: &GodotTextureLoader) {
        if let Some(file_name) = self.pending_replays.pop_front() {
            self.update_replay_list(texture_loader, file_name);
        }
    }

    fn update_replay_list(&mut self, textures: &GodotTextureLoader, file_name: String) {
        #[cfg(not(feature = "player-build"))]
        let (directory, path_tx) = self.diag_paths();
        #[cfg(feature = "player-build")]
        let directory = Directory::default();
        let events = directory.load_game(&self.replay_reader, &file_name);
        let info = replay_entry(file_name, events);
        if info.game_name.is_empty() || self.entries.contains_key(&info.file_name) {
            return;
        }
        let scene = load::<PackedScene>(ENTRY_SCENE);
        let row = scene.instantiate_as::<Control>();
        #[cfg(not(feature = "player-build"))]
        let (row, full_path) = {
            let mut row = row;
            let path = directory.path(&info.file_name);
            row.set_meta("replay_path", &GString::from(path.as_str()).to_variant());
            row.set_meta("replay_file", &GString::from(&info.file_name).to_variant());
            (row, path)
        };
        self.replays_container.add_child(&row);
        let mut play = GraphwarNodes::get_node_by_name_rec::<GraphwarButton>(
            row.clone().upcast::<Node>(),
            PLAY_REPLAY_BUTTON,
        )
        .unwrap();
        let capture = ReplayCapture {
            file_name: info.file_name.clone(),
            replay_tx: self.replay_tx.clone(),
        };
        play.bind_mut().add_pressed_callback(Box::new(move |_| {
            let ReplayCapture {
                replay_tx,
                file_name,
            } = &capture;
            let mut reader = GraphwarReplayReader::default();
            reader.load_games(directory.root());
            let events = directory.load_game(&reader, file_name);
            let _sent = replay_tx.send(events).is_ok();
            #[cfg(not(feature = "player-build"))]
            if _sent {
                if let Some(tx) = &path_tx {
                    let _ = tx.send(full_path.clone());
                }
            }
        }));
        self.entries.insert(info.file_name.clone(), row.clone());
        GraphwarNodes::get_node_by_name_rec::<Label>(
            row.clone().upcast::<Node>(),
            ENTRY_NAME_LABEL,
        )
        .unwrap()
        .set_text(&GString::from(&info.replay_name));
        GraphwarNodes::get_node_by_name_rec::<Label>(
            row.clone().upcast::<Node>(),
            ENTRY_GAME_NAME_LABEL,
        )
        .unwrap()
        .set_text(&GString::from(&info.game_name));

        let button = |name: &str| {
            GraphwarNodes::get_node_by_name_rec::<Button>(row.clone().upcast::<Node>(), name)
                .unwrap()
        };
        let set_icon = |mut button: Gd<Button>, texture: Option<Gd<Texture2D>>| {
            if let Some(texture) = texture {
                button.set_button_icon(&texture);
            }
        };
        set_icon(
            button(MODE_BUTTONS[0]),
            textures.get_axis_mode_texture(&info.axis_mode),
        );
        set_icon(
            button(MODE_BUTTONS[1]),
            textures.get_function_mode_texture(&info.function_mode),
        );
        set_icon(
            button(MODE_BUTTONS[2]),
            textures.get_turn_mode_texture(&info.turn_mode),
        );
        let timer = button(MODE_BUTTONS[3]);
        if timer.get_text().is_empty() {
            set_icon(timer, textures.get_time_mode_texture(&info.time_mode));
        }
        let mut timer = button(MODE_BUTTONS[3]);
        if let Some(limit) = info.turn_limit {
            timer.call(SET_BUTTON_ICON, &[Variant::nil()]);
            timer.set_text(&GString::from(&limit.to_string()));
        }
    }
}

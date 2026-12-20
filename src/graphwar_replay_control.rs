//! Replay browser screen controller (`GraphwarReplayScreenControl`), incrementally
//! loading saved replay metadata one entry per frame on the main thread and forwarding
//! selected replay event streams to `GraphwarRootNode`.

use std::cell::RefCell;
use std::collections::{HashMap, VecDeque};
use std::rc::{Rc, Weak};
use std::sync::mpsc::{self, Receiver, Sender};

use crate::graphwar_game_recorder::EventInfo;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_replay_reader::GraphwarReplayReader;
use crate::graphwar_turn_manager::TurnMode;

/// Two-word opaque node identifier used by headless replay hosts (matching release `Gd<Node>` size).
pub type ReplayRowId = [u64; 2];

/// Per-frame replay browser step outcome returned to callers and offline tests.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ReplayProcessStep<N = ReplayRowId> {
    Idle,
    SkippedEmptyGameName { file_name: String },
    SkippedDuplicate { file_name: String },
    Added { row_id: N, info: ReplayEntryInfo },
}

/// Filesystem seam for enumerating and loading saved replay files.
pub trait ReplayFiles {
    fn load_games(&mut self) -> Vec<String>;
    fn load_game(&mut self, reader: &GraphwarReplayReader, file_name: &str) -> LoadedGame;
}

/// Scene-tree UI seam implemented by headless test hosts and the live Godot replay host.
pub trait ReplayScreenHost: ReplayFiles {
    type Node: Clone;
    type Container;
    type Button;

    fn find_replays_container(&mut self, root: &Self::Node) -> Option<Self::Container>;
    fn queue_free_row(&mut self, row: &mut Self::Node);
    fn instantiate_replay_row(
        &mut self,
        container: &mut Self::Container,
        file_name: &str,
        selection: impl FnMut(&mut dyn ReplayFiles) -> bool + 'static,
    ) -> Self::Node;
    fn set_replay_name(&mut self, row: &Self::Node, text: &str);
    fn set_game_name(&mut self, row: &Self::Node, text: &str);
    fn set_axis_mode_icon(&mut self, row: &Self::Node, mode: AxisMode);
    fn set_function_mode_icon(&mut self, row: &Self::Node, mode: FunctionMode);
    fn set_turn_mode_icon(&mut self, row: &Self::Node, mode: TurnMode);
    fn time_mode_button(&mut self, row: &Self::Node) -> Self::Button;
    fn time_mode_button_text(&self, button: &Self::Button) -> String;
    fn set_time_mode_icon(&mut self, button: &mut Self::Button, mode: TimeMode);
    fn clear_time_mode_icon_and_set_text(&mut self, button: &mut Self::Button, text: &str);
}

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

/// Offline hosts can retain selections without owning a Godot button.
#[cfg(not(feature = "player-build"))]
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

    pub fn pending_count(&self) -> usize {
        self.pending_replays.len()
    }

    pub fn entry_count(&self) -> usize {
        self.entries.len()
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
                size_of::<HashMap<String, N>>(),
            ),
            ("root_node", offset_of!(Self, root_node), size_of::<N>()),
            (
                "replays_container",
                offset_of!(Self, replays_container),
                size_of::<C>(),
            ),
        ]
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
        let selection = move |files: &mut dyn ReplayFiles| {
            let ReplayCapture {
                replay_tx,
                file_name,
            } = &capture;
            let mut reader = GraphwarReplayReader::default();
            reader.load_games(files.load_games());
            let events = files.load_game(&reader, file_name);
            replay_tx.send(events).is_ok()
        };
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

#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]
impl<N, C> Drop for GraphwarReplayScreenControl<N, C> {
    fn drop(&mut self) {
        godot_host::remove_diag(self.self_weak.as_ptr() as usize);
    }
}

#[cfg(feature = "gdext-bindings")]
pub mod godot_host {
    use std::cell::RefCell;
    use std::rc::Rc;
    use std::sync::mpsc::Receiver;
    #[cfg(not(feature = "player-build"))]
    use std::collections::HashMap;
    #[cfg(not(feature = "player-build"))]
    use std::rc::Weak;
    #[cfg(not(feature = "player-build"))]
    use std::sync::mpsc::{self, Sender};

    use godot::classes::file_access::ModeFlags;
    use godot::classes::{
        Button, FileAccess, Label, Node, PackedScene, ResourceLoader, Texture2D, VBoxContainer,
    };
    use godot::prelude::*;

    use super::{
        GraphwarReplayScreenControl, LoadedGame, ReplayFiles, ReplayScreenHost,
        ENTRY_GAME_NAME_LABEL, ENTRY_NAME_LABEL, ENTRY_SCENE, MODE_BUTTONS, PLAY_REPLAY_BUTTON,
        REPLAYS_CONTAINER, SET_BUTTON_ICON,
    };
    use crate::graphwar_button::GraphwarButton;
    use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use crate::graphwar_replay_reader::{GraphwarReplayReader, REPLAY_DIR};
    use crate::graphwar_texture_loader::GodotTextureLoader;
    use crate::graphwar_turn_manager::TurnMode;

    /// Live Godot replay browser controller directly instantiating [`GraphwarReplayScreenControl`].
    pub type LiveReplayScreenControl = GraphwarReplayScreenControl<Gd<Node>, Gd<VBoxContainer>>;

    #[cfg(all(target_pointer_width = "64", not(debug_assertions)))]
    const _: () = {
        assert!(size_of::<Gd<Node>>() == 16);
        assert!(size_of::<(String, Gd<Node>)>() == 40);
        assert!(size_of::<LiveReplayScreenControl>() == 160);
        assert!(size_of::<RefCell<LiveReplayScreenControl>>() + 16 == 184);
    };

    #[cfg(not(feature = "player-build"))]
    struct ReplayDiagEntry {
        owner: Weak<RefCell<LiveReplayScreenControl>>,
        scan_dir: String,
        selected_path_tx: Option<Sender<String>>,
    }

    #[cfg(not(feature = "player-build"))]
    thread_local! {
        static REPLAY_DIAG: RefCell<HashMap<usize, ReplayDiagEntry>> = RefCell::new(HashMap::new());
    }

    #[cfg(not(feature = "player-build"))]
    fn prune_dead_diag(map: &mut HashMap<usize, ReplayDiagEntry>) {
        map.retain(|_, entry| entry.owner.strong_count() > 0);
    }

    #[cfg(not(feature = "player-build"))]
    pub(super) fn remove_diag(key: usize) {
        let _ = REPLAY_DIAG.try_with(|map| {
            if let Ok(mut map) = map.try_borrow_mut() {
                map.remove(&key);
            }
        });
    }

    #[derive(Clone, Default)]
    struct Directory {
        #[cfg(not(feature = "player-build"))]
        scan_dir: Option<String>,
    }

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
    }

    impl ReplayFiles for Directory {
        fn load_games(&mut self) -> Vec<String> {
            let packed = crate::_scaffold::replay_store::replay_file_names(self.root());
            packed.as_slice().iter().map(ToString::to_string).collect()
        }

        fn load_game(&mut self, reader: &GraphwarReplayReader, file_name: &str) -> LoadedGame {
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

    fn child<T>(row: &Gd<Node>, name: &str) -> Gd<T>
    where
        T: Inherits<Node>,
    {
        row.find_child_ex(name)
            .recursive(true)
            .owned(false)
            .done()
            .unwrap_or_else(|| panic!("missing {name} in {ENTRY_SCENE}"))
            .cast::<T>()
    }

    fn mode_icon(button: &mut Gd<Button>, texture: Option<Gd<Texture2D>>) {
        if let Some(texture) = texture {
            button.set_button_icon(&texture);
        }
    }

    struct GodotReplayHost<'a> {
        directory: Directory,
        texture_loader: Option<&'a Rc<RefCell<GodotTextureLoader>>>,
        #[cfg(not(feature = "player-build"))]
        selected_path_tx: Option<Sender<String>>,
    }

    impl ReplayFiles for GodotReplayHost<'_> {
        fn load_games(&mut self) -> Vec<String> {
            self.directory.load_games()
        }

        fn load_game(&mut self, reader: &GraphwarReplayReader, file_name: &str) -> LoadedGame {
            self.directory.load_game(reader, file_name)
        }
    }

    impl ReplayScreenHost for GodotReplayHost<'_> {
        type Node = Gd<Node>;
        type Container = Gd<VBoxContainer>;
        type Button = Gd<Button>;

        fn find_replays_container(&mut self, root: &Self::Node) -> Option<Self::Container> {
            root.find_child_ex(REPLAYS_CONTAINER)
                .recursive(true)
                .owned(false)
                .done()?
                .try_cast::<VBoxContainer>()
                .ok()
        }

        fn queue_free_row(&mut self, row: &mut Self::Node) {
            row.queue_free();
        }

        fn instantiate_replay_row(
            &mut self,
            container: &mut Self::Container,
            _file_name: &str,
            mut selection: impl FnMut(&mut dyn ReplayFiles) -> bool + 'static,
        ) -> Self::Node {
            let row = ResourceLoader::singleton()
                .load(ENTRY_SCENE)
                .expect("replay_entry.tscn")
                .cast::<PackedScene>()
                .instantiate()
                .expect("instantiate replay_entry");
            let mut directory = self.directory.clone();
            #[cfg(not(feature = "player-build"))]
            let (row, full_path, path_tx) = {
                let mut row = row;
                let path = directory.path(_file_name);
                row.set_meta("replay_path", &GString::from(path.as_str()).to_variant());
                row.set_meta("replay_file", &GString::from(_file_name).to_variant());
                (row, path, self.selected_path_tx.clone())
            };
            container.add_child(&row);
            let on_pressed = move |_text: &str| {
                let _sent = selection(&mut directory);
                #[cfg(not(feature = "player-build"))]
                if _sent {
                    if let Some(tx) = &path_tx {
                        let _ = tx.send(full_path.clone());
                    }
                }
            };
            child::<GraphwarButton>(&row, PLAY_REPLAY_BUTTON)
                .bind_mut()
                .add_pressed_callback(Box::new(on_pressed));
            row
        }

        fn set_replay_name(&mut self, row: &Self::Node, text: &str) {
            child::<Label>(row, ENTRY_NAME_LABEL).set_text(&GString::from(text));
        }

        fn set_game_name(&mut self, row: &Self::Node, text: &str) {
            child::<Label>(row, ENTRY_GAME_NAME_LABEL).set_text(&GString::from(text));
        }

        fn set_axis_mode_icon(&mut self, row: &Self::Node, mode: AxisMode) {
            let tex = self
                .texture_loader
                .and_then(|l| l.borrow().get_axis_mode_texture(&mode));
            mode_icon(&mut child(row, MODE_BUTTONS[0]), tex);
        }

        fn set_function_mode_icon(&mut self, row: &Self::Node, mode: FunctionMode) {
            let tex = self
                .texture_loader
                .and_then(|l| l.borrow().get_function_mode_texture(&mode));
            mode_icon(&mut child(row, MODE_BUTTONS[1]), tex);
        }

        fn set_turn_mode_icon(&mut self, row: &Self::Node, mode: TurnMode) {
            let tex = self
                .texture_loader
                .and_then(|l| l.borrow().get_turn_mode_texture(&mode));
            mode_icon(&mut child(row, MODE_BUTTONS[2]), tex);
        }

        fn time_mode_button(&mut self, row: &Self::Node) -> Self::Button {
            child(row, MODE_BUTTONS[3])
        }

        fn time_mode_button_text(&self, button: &Self::Button) -> String {
            button.get_text().to_string()
        }

        fn set_time_mode_icon(&mut self, button: &mut Self::Button, mode: TimeMode) {
            let tex = self
                .texture_loader
                .and_then(|l| l.borrow().get_time_mode_texture(&mode));
            mode_icon(button, tex);
        }

        fn clear_time_mode_icon_and_set_text(&mut self, button: &mut Self::Button, text: &str) {
            button.call(SET_BUTTON_ICON, &[Variant::nil()]);
            button.set_text(&GString::from(text));
        }
    }

    impl LiveReplayScreenControl {
        #[cfg(not(feature = "player-build"))]
        fn diag_key(&self) -> usize {
            self.self_weak.as_ptr() as usize
        }

        fn host<'a>(
            &self,
            texture_loader: Option<&'a Rc<RefCell<GodotTextureLoader>>>,
        ) -> GodotReplayHost<'a> {
            #[cfg(not(feature = "player-build"))]
            {
                let key = self.diag_key();
                let (scan_dir, selected_path_tx) = REPLAY_DIAG.with(|map| {
                    let map = map.borrow();
                    map.get(&key)
                        .map(|entry| (Some(entry.scan_dir.clone()), entry.selected_path_tx.clone()))
                        .unwrap_or_default()
                });
                GodotReplayHost {
                    directory: Directory { scan_dir },
                    texture_loader,
                    selected_path_tx,
                }
            }
            #[cfg(feature = "player-build")]
            {
                GodotReplayHost {
                    directory: Directory::default(),
                    texture_loader,
                }
            }
        }

        /// Mounts `LiveReplayScreenControl` when `ReplaysContainer` is present under `root`.
        pub fn mount(root: &Gd<Node>) -> Option<(Rc<RefCell<Self>>, Receiver<LoadedGame>)> {
            let mut host = GodotReplayHost {
                directory: Directory::default(),
                texture_loader: None,
                #[cfg(not(feature = "player-build"))]
                selected_path_tx: None,
            };
            Self::new(root.clone(), &mut host)
        }

        /// Installs a dev-only channel reporting selected replay file paths into the sidecar table.
        #[cfg(not(feature = "player-build"))]
        pub fn install_path_channel(&self) -> Receiver<String> {
            let (tx, rx) = mpsc::channel();
            let key = self.diag_key();
            let owner = self.self_weak.clone();
            REPLAY_DIAG.with(|map| {
                let mut map = map.borrow_mut();
                prune_dead_diag(&mut map);
                let entry = map.entry(key).or_insert_with(|| ReplayDiagEntry {
                    owner,
                    scan_dir: REPLAY_DIR.to_owned(),
                    selected_path_tx: None,
                });
                entry.selected_path_tx = Some(tx);
            });
            rx
        }

        /// Overrides the replay scan directory for dev diagnostics and refreshes the list.
        #[cfg(not(feature = "player-build"))]
        pub fn set_scan_dir(&mut self, dir: &str) {
            let dir = dir.trim();
            let target = if dir.is_empty() { REPLAY_DIR } else { dir }.to_owned();
            let key = self.diag_key();
            let owner = self.self_weak.clone();
            REPLAY_DIAG.with(|map| {
                let mut map = map.borrow_mut();
                prune_dead_diag(&mut map);
                let entry = map.entry(key).or_insert_with(|| ReplayDiagEntry {
                    owner,
                    scan_dir: REPLAY_DIR.to_owned(),
                    selected_path_tx: None,
                });
                entry.scan_dir = target;
            });
            self.update_live();
        }

        /// Reloads the replay directory listing and clears existing UI rows.
        pub fn update_live(&mut self) {
            let mut host = self.host(None);
            self.update(&mut host);
        }

        /// Loads at most one pending replay row using `texture_loader` for mode icons.
        pub fn process_live(&mut self, texture_loader: &Rc<RefCell<GodotTextureLoader>>) {
            let mut host = self.host(Some(texture_loader));
            self.process(&mut host);
        }
    }
}

#[cfg(feature = "gdext-bindings")]
pub use godot_host::LiveReplayScreenControl;

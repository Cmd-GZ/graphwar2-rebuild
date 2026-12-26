//! Simulate the replay list with scripted callbacks, without constructing engine nodes.

use std::cell::RefCell;
use std::collections::{HashMap, VecDeque};
use std::rc::Rc;
use std::sync::mpsc::{self, Receiver, Sender};

use super::{
    replay_entry, AxisMode, FunctionMode, LoadedGame, ReplayCapture, ReplayEntryInfo, TimeMode,
    TurnMode,
};
use crate::graphwar_replay_reader::GraphwarReplayReader;

/// Two-word opaque node identifier used by headless replay hosts.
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
    fn load_games(&mut self, reader: &mut GraphwarReplayReader);
    fn load_game(&mut self, reader: &GraphwarReplayReader, file_name: &str) -> LoadedGame;
}

/// Scene-tree UI seam for offline control tests.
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

/// Offline hosts can retain selections without owning a Godot button.
pub type ReplaySelection = Box<dyn FnMut(&mut dyn ReplayFiles) -> bool>;

/// Test driver for replay files and mock UI callbacks.
pub struct ReplayScreenHarness<N = ReplayRowId, C = ReplayRowId> {
    replay_tx: Sender<LoadedGame>,
    replay_reader: GraphwarReplayReader,
    pending_replays: VecDeque<String>,
    entries: HashMap<String, N>,
    _owner: std::rc::Weak<RefCell<Self>>,
    replays_container: C,
}

impl<N: Clone, C> ReplayScreenHarness<N, C> {
    /// Creates the replay screen controller and channel pair when `ReplaysContainer` is present.
    pub fn new(
        root_node: N,
        host: &mut impl ReplayScreenHost<Node = N, Container = C>,
    ) -> (Rc<RefCell<Self>>, Receiver<LoadedGame>) {
        let (replay_tx, rx) = mpsc::channel();
        let control = Rc::new_cyclic(|owner| {
            RefCell::new(Self {
                replay_tx,
                replay_reader: GraphwarReplayReader::default(),
                pending_replays: VecDeque::new(),
                entries: HashMap::new(),
                _owner: owner.clone(),
                replays_container: host.find_replays_container(&root_node).unwrap(),
            })
        });
        (control, rx)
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
        host.load_games(&mut self.replay_reader);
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
        let info = ReplayEntryInfo::with_defaults(file_name.clone());
        let events = host.load_game(&self.replay_reader, &file_name);
        let info = replay_entry(info, &file_name, events);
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
            files.load_games(&mut reader);
            let events = files.load_game(&reader, file_name);
            replay_tx.send(events).is_ok()
        };
        let row = host.instantiate_replay_row(&mut self.replays_container, &file_name, selection);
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

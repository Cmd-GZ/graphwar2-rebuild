//! Keep replay path overrides out of player builds.

use super::*;
use crate::graphwar_replay_reader::REPLAY_DIR;
use godot::classes::DirAccess;

#[derive(Default)]
pub(super) struct Directory {
    scan_dir: Option<String>,
}

impl Directory {
    fn root(&self) -> &str {
        self.scan_dir.as_deref().unwrap_or(REPLAY_DIR)
    }

    pub(super) fn path(&self, file_name: &str) -> String {
        let dir = self.root();
        let separator = if dir.ends_with('/') { "" } else { "/" };
        format!("{dir}{separator}{file_name}")
    }

    pub(super) fn load_games(&self, reader: &mut GraphwarReplayReader) {
        if self.root() == REPLAY_DIR {
            reader.load_games();
        } else {
            let files = DirAccess::get_files_at(self.root());
            reader.games = files
                .to_vec()
                .into_iter()
                .map(|name| name.to_string())
                .collect();
        }
    }

    pub(super) fn load_game(&self, reader: &GraphwarReplayReader, name: &str) -> LoadedGame {
        if self.root() == REPLAY_DIR {
            reader.load_game(name.to_owned())
        } else {
            let mut events = Vec::new();
            GraphwarReplayReader::read_into(&self.path(name), &mut events);
            events
        }
    }
}

struct ReplayDiagEntry {
    owner: Weak<RefCell<GraphwarReplayScreenControl>>,
    scan_dir: String,
    selected_path_tx: Option<Sender<String>>,
}

thread_local! {
    static REPLAY_DIAG: RefCell<HashMap<usize, ReplayDiagEntry>> = RefCell::new(HashMap::new());
}

fn prune_dead_diag(map: &mut HashMap<usize, ReplayDiagEntry>) {
    map.retain(|_, entry| entry.owner.strong_count() > 0);
}

pub(super) fn remove_diag(key: usize) {
    let _ = REPLAY_DIAG.try_with(|map| {
        if let Ok(mut map) = map.try_borrow_mut() {
            map.remove(&key);
        }
    });
}

impl Drop for GraphwarReplayScreenControl {
    fn drop(&mut self) {
        remove_diag(self.diag_key());
    }
}

impl GraphwarReplayScreenControl {
    fn diag_key(&self) -> usize {
        self.self_weak.as_ptr() as usize
    }

    pub(super) fn diag_paths(&self) -> (Directory, Option<Sender<String>>) {
        REPLAY_DIAG.with(|map| {
            map.borrow()
                .get(&self.diag_key())
                .map(|entry| {
                    (
                        Directory {
                            scan_dir: Some(entry.scan_dir.clone()),
                        },
                        entry.selected_path_tx.clone(),
                    )
                })
                .unwrap_or_default()
        })
    }

    pub fn pending_count(&self) -> usize {
        self.pending_replays.len()
    }

    pub fn entry_count(&self) -> usize {
        self.entries.len()
    }

    /// Installs a dev-only channel reporting selected replay file paths into the sidecar table.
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
        self.update();
    }
}

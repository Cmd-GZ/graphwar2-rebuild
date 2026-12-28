//! Reverse-engineering test and CLI workspace crate (`gw2-re`).

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

pub use gw2_rebuild;

/// Returns the repository root directory (`..` from `re/`).
pub fn repo_root() -> &'static Path {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("re/ crate must reside under repository root")
}

/// Use reproducible data for corpus tests. CLI defaults still follow the game.
pub fn replay_corpus() -> PathBuf {
    let dir = std::env::var_os("GW2_REPLAY_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(snapshot_dir);
    assert!(dir.is_dir(), "missing replay corpus: {}", dir.display());
    dir
}

fn snapshot_dir() -> PathBuf {
    repo_root().join(".reference/replays/gw2-replays-snapshot/replays")
}

/// Use the original event counts when the selected directory is the frozen
/// snapshot, including paths supplied through a symlink or GW2_REPLAY_DIR.
pub fn frozen_replay_counts(dir: &Path) -> Option<BTreeMap<PathBuf, usize>> {
    let frozen = snapshot_dir();
    if !frozen.try_exists().unwrap()
        || dir.canonicalize().unwrap() != frozen.canonicalize().unwrap()
    {
        return None;
    }
    for manifest in ["MANIFEST.tsv", "SHA256SUMS"] {
        assert!(
            dir.join(manifest).is_file(),
            "missing replay manifest {manifest}"
        );
    }
    #[derive(serde::Deserialize)]
    #[serde(untagged)]
    enum Row {
        Replay { replay: String, count: usize },
        Scenario { case: String },
    }
    let mut counts = BTreeMap::new();
    for line in include_str!("../fixtures/replay_player_truth.jsonl").lines() {
        match serde_json::from_str::<Row>(line).expect("invalid replay fixture") {
            Row::Replay { replay, count } => {
                assert!(counts.insert(dir.join(replay), count).is_none());
            }
            Row::Scenario { case } => assert!(!case.is_empty()),
        }
    }
    assert_eq!(counts.len(), 401);
    assert_eq!(counts.values().sum::<usize>(), 103_183);
    Some(counts)
}

/// Enumerate every replay, failing on unreadable entries or an incomplete snapshot.
pub fn checked_replay_files(dir: &Path, frozen: Option<&BTreeMap<PathBuf, usize>>) -> Vec<PathBuf> {
    let mut paths = Vec::new();
    for entry in dir.read_dir().expect("cannot enumerate replay corpus") {
        let entry = entry.expect("unreadable replay directory entry");
        let name = entry.file_name();
        if name == "SHA256SUMS" || name == "MANIFEST.tsv" {
            continue;
        }
        let path = entry.path();
        let meta = path
            .metadata()
            .unwrap_or_else(|e| panic!("cannot stat {}: {e}", path.display()));
        assert!(meta.is_file(), "expected replay file at {}", path.display());
        paths.push(path);
    }
    assert!(!paths.is_empty(), "empty replay corpus");
    paths.sort();
    if let Some(counts) = frozen {
        assert!(
            paths.iter().eq(counts.keys()),
            "unexpected frozen replay set"
        );
    }
    paths
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../tests/support/replay_meta.rs"]
mod replay_meta;

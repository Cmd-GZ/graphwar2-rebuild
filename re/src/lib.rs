//! Reverse-engineering test and CLI workspace crate (`gw2-re`).

use std::path::Path;

pub use gw2_rebuild;

/// Returns the repository root directory (`..` from `re/`).
pub fn repo_root() -> &'static Path {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("re/ crate must reside under repository root")
}

/// Use reproducible data for corpus tests. CLI defaults still follow the game.
pub fn replay_corpus() -> std::path::PathBuf {
    let dir = std::env::var_os("GW2_REPLAY_DIR")
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| repo_root().join(".reference/replays/gw2-replays-snapshot/replays"));
    assert!(dir.is_dir(), "missing replay corpus: {}", dir.display());
    dir
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../tests/support/replay_meta.rs"]
mod replay_meta;

//! Reverse-engineering test and CLI workspace crate (`gw2-re`).

use std::path::Path;

pub use gw2_rebuild;

/// Returns the repository root directory (`..` from `re/`).
pub fn repo_root() -> &'static Path {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .expect("re/ crate must reside under repository root")
}

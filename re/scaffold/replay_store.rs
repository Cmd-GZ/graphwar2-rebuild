//! Replay storage exports and helpers for offline tests.

pub use crate::graphwar_game_recorder::{GameFiles, ReplayStorage};

// The offline core has no Godot filesystem. A caller can supply a storage
// implementation through new_with_storage (e.g. a capture for comparison).
#[cfg(not(feature = "gdext-bindings"))]
impl ReplayStorage for GameFiles {
    type File = std::convert::Infallible;
    fn make_directory(&self, _: &str) {}
    fn open_write(&self, _: &str) -> Option<Self::File> {
        None
    }
    fn store(&self, file: &mut Self::File, _: Vec<u8>) {
        match *file {}
    }
    fn close(&self, file: &mut Self::File) {
        match *file {}
    }
}

#[cfg(not(feature = "player-build"))]
/// Compresses the complete UTF-8 JSONL buffer into a single default-level gzip stream.
pub fn compress_replay(text: &[u8]) -> Vec<u8> {
    use std::io::Write;
    let mut gzip = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::default());
    gzip.write_all(text).expect("write gzip into Vec");
    gzip.finish().expect("finish gzip into Vec")
}

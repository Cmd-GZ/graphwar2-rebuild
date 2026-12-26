//! Godot directory, clock and FileAccess at the boundary of save_game.
//! Tests inject the same operations without writing to user://.
use std::time::{SystemTime, UNIX_EPOCH};

pub trait ReplayStorage {
    type File;
    fn make_directory(&self, path: &str);
    fn unix_seconds(&self) -> u64 {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs()
    }
    fn open_write(&self, path: &str) -> Option<Self::File>;
    fn store(&self, file: &mut Self::File, bytes: Vec<u8>);
    fn close(&self, file: &mut Self::File);
}

#[derive(Clone, Copy)]
pub struct GameFiles;

#[cfg(feature = "gdext-bindings")]
impl ReplayStorage for GameFiles {
    type File = godot::obj::Gd<godot::classes::FileAccess>;

    fn make_directory(&self, path: &str) {
        if godot::sys::is_godot_initialized() {
            godot::classes::DirAccess::make_dir_recursive_absolute(path);
        }
    }

    fn open_write(&self, path: &str) -> Option<Self::File> {
        use godot::classes::{file_access::ModeFlags, FileAccess};
        if !godot::sys::is_godot_initialized() {
            return None;
        }
        FileAccess::open(path, ModeFlags::WRITE)
    }

    fn store(&self, file: &mut Self::File, bytes: Vec<u8>) {
        let packed: godot::builtin::PackedByteArray = bytes.into_iter().collect();
        let _ = file.store_buffer(&packed);
    }

    fn close(&self, file: &mut Self::File) {
        file.close();
    }
}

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

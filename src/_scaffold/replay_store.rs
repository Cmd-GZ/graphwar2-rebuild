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
    fn store_and_close(&self, file: Self::File, bytes: &[u8]);
}

#[derive(Clone, Copy)]
pub struct GameFiles;

/// Godot reports a missing directory as an error even though the result
/// is empty. A fresh installation has no replays/ until its first save.
#[cfg(feature = "gdext-bindings")]
pub fn replay_file_names(path: &str) -> godot::builtin::PackedStringArray {
    use godot::classes::DirAccess;
    if DirAccess::dir_exists_absolute(path) {
        DirAccess::get_files_at(path)
    } else {
        godot::builtin::PackedStringArray::new()
    }
}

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

    fn store_and_close(&self, mut file: Self::File, bytes: &[u8]) {
        let _ = file.store_buffer(&godot::builtin::PackedByteArray::from(bytes));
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
    fn store_and_close(&self, file: Self::File, _: &[u8]) {
        match file {}
    }
}

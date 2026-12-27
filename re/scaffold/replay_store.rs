//! Replay storage for offline tests.

use core::cell::RefCell;
use std::rc::{Rc, Weak};
use std::time::{SystemTime, UNIX_EPOCH};

use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_recorder::{replay_path, GraphwarGameRecorder, REPLAY_DIR};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::weak_caller::WeakCaller;

pub(crate) fn engine_ready() -> bool {
    #[cfg(feature = "gdext-bindings")]
    {
        godot::sys::is_initialized()
    }
    #[cfg(not(feature = "gdext-bindings"))]
    {
        false
    }
}

/// Directory, clock and file operations used when saving a replay.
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

impl GraphwarGameRecorder {
    /// Variant constructor using an injected [`ReplayStorage`] backend for in-memory testing.
    pub fn new_with_storage<S: ReplayStorage + Clone + 'static>(
        event_handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        module_container: Weak<RefCell<GraphwarModuleContainer>>,
        storage: S,
    ) -> Rc<RefCell<Self>> {
        Self::register(
            event_handler,
            event_queue,
            module_container,
            move |weak, event| {
                WeakCaller::call(
                    weak,
                    |me, (event, storage)| me.save_event_with_storage(event, storage),
                    (event, &storage),
                );
            },
        )
    }

    fn save_event_with_storage(&mut self, event: &GraphwarEvent, storage: &impl ReplayStorage) {
        let clock =
            GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(self.module_container())
                .unwrap();
        let tick = clock.borrow().current_tick;
        if self.append(tick, event) {
            self.save_game_with_storage(storage);
        }
    }

    pub fn save_game_with_storage(&mut self, storage: &impl ReplayStorage) {
        storage.make_directory(REPLAY_DIR);
        let path = replay_path(storage.unix_seconds());
        if let Some(mut file) = storage.open_write(&path) {
            self.write_game(|bytes| {
                if let Some(bytes) = bytes {
                    storage.store(&mut file, bytes);
                }
                storage.close(&mut file);
            });
        }
        self.clear_recording();
    }
}

/// Compresses the complete UTF-8 JSONL buffer into a single default-level gzip stream.
pub fn compress_replay(text: &[u8]) -> Vec<u8> {
    use std::io::Write;
    let mut gzip = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::default());
    gzip.write_all(text).expect("write gzip into Vec");
    gzip.finish().expect("finish gzip into Vec")
}

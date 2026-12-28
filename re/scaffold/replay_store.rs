//! Replay storage for offline tests.

use core::cell::RefCell;
use std::rc::Rc;
use std::time::{SystemTime, UNIX_EPOCH};

use crate::graphwar_game_recorder::{GraphwarGameRecorder, REPLAY_DIR};

pub fn replay_path(unix_secs: u64) -> String {
    format!("{REPLAY_DIR}{unix_secs}")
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

type Sink = Box<dyn Fn(&GraphwarGameRecorder)>;

thread_local! {
    static SINK: RefCell<Option<Sink>> = const { RefCell::new(None) };
}

/// Redirect only the named recorder on this thread, keeping its original subscriptions.
/// Borrowing the owner for the entire call keeps its identity stable without a new weak handle.
pub fn with_storage<T>(
    owner: &Rc<RefCell<GraphwarGameRecorder>>,
    storage: impl ReplayStorage + 'static,
    run: impl FnOnce() -> T,
) -> T {
    struct Reset;

    impl Drop for Reset {
        fn drop(&mut self) {
            SINK.take();
        }
    }

    let id = Rc::as_ptr(owner);
    SINK.with_borrow_mut(|slot| {
        assert!(slot.is_none(), "nested replay storage");
        *slot = Some(Box::new(move |recorder| {
            if recorder.self_weak().as_ptr() == id {
                store(recorder, &storage);
            }
        }));
    });
    let _guard = Reset;
    run()
}

pub(crate) fn capture(recorder: &GraphwarGameRecorder) {
    SINK.with_borrow(|slot| {
        if let Some(save) = slot {
            save(recorder);
        }
    });
}

fn store(recorder: &GraphwarGameRecorder, storage: &impl ReplayStorage) {
    storage.make_directory(REPLAY_DIR);
    let path = replay_path(storage.unix_seconds());
    if let Some(mut file) = storage.open_write(&path) {
        recorder.write_game(|bytes| {
            if let Some(bytes) = bytes {
                storage.store(&mut file, bytes);
            }
            storage.close(&mut file);
        });
    }
}

/// Compresses the complete UTF-8 JSONL buffer into a single default-level gzip stream.
pub fn compress_replay(text: &[u8]) -> Vec<u8> {
    use std::io::Write;
    let mut gzip = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::default());
    gzip.write_all(text).expect("write gzip into Vec");
    gzip.finish().expect("finish gzip into Vec")
}

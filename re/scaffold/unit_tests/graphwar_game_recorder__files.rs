//! Capture the real encoded replay in lifecycle tests that run without Godot.

use std::cell::RefCell;
use std::io::Read;

use super::{EventInfo, GameState, GraphwarEvent, GraphwarGameRecorder};

thread_local! {
    static FILES: RefCell<Option<Vec<Vec<u8>>>> = const { RefCell::new(None) };
}

/// Only the thread running a campaign test redirects saves.
pub(crate) struct Capture;

impl Capture {
    pub(crate) fn start() -> Self {
        FILES.with(|slot| assert!(slot.replace(Some(Vec::new())).is_none()));
        Self
    }

    pub(crate) fn check_ending(self) {
        FILES.with(|slot| {
            let files = slot.borrow();
            let files = files.as_ref().unwrap();
            assert_eq!(files.len(), 1, "expected one automatic replay");
            let mut text = String::new();
            flate2::read::GzDecoder::new(&files[0][..])
                .read_to_string(&mut text)
                .unwrap();
            assert!(text.ends_with('\n'));
            let events: Vec<EventInfo> = text
                .lines()
                .map(|line| serde_json::from_str(line).expect("valid event"))
                .collect();
            assert!(matches!(
                events.last(),
                Some(EventInfo { event: GraphwarEvent::GameStateInfo(state), .. })
                    if state.game_state == GameState::EndingGame
            ));
        });
    }
}

impl Drop for Capture {
    fn drop(&mut self) {
        let _ = FILES.with(|slot| slot.replace(None));
    }
}

pub(super) fn save(recorder: &mut GraphwarGameRecorder) -> bool {
    FILES.with(|slot| {
        let mut files = slot.borrow_mut();
        let Some(files) = files.as_mut() else {
            return false;
        };
        recorder.write_game(|bytes| files.push(bytes.expect("encode campaign replay")));
        recorder.events.clear();
        true
    })
}

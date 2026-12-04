use std::cell::RefCell;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::rc::Rc;

use gw2_rebuild::graphwar_game_client::{EventPayload, EventQueue, QueuedEvent};
use gw2_rebuild::graphwar_setup_control::change_team_request_event_a;

#[derive(Default)]
struct Queue(Vec<QueuedEvent>);
impl EventQueue for Queue {
    fn push(&mut self, ev: QueuedEvent) {
        self.0.push(ev);
    }
}

// Truth comes from the original machine code, including both RefCell panic gates.
#[test]
fn original_change_team_callback_truth() {
    for line in include_str!("../fixtures/entry_change_team_truth.tsv").lines() {
        if line.starts_with('#') || line.starts_with("present") {
            continue;
        }
        let c: Vec<_> = line.split('\t').collect();
        let present = c[0] == "1";
        let outer: i32 = c[1].parse().unwrap();
        let inner: i32 = c[2].parse().unwrap();
        let arg: i32 = c[3].parse().unwrap();
        let queue = Rc::new(RefCell::new(Queue::default()));
        let state = RefCell::new(present.then(|| queue.clone()));
        let outer_read = (outer > 0).then(|| state.borrow());
        let outer_write = (outer < 0).then(|| state.borrow_mut());
        let inner_read = (inner > 0).then(|| queue.borrow());
        let inner_write = (inner < 0).then(|| queue.borrow_mut());
        let result = catch_unwind(AssertUnwindSafe(|| change_team_request_event_a(&state, arg)));
        assert_eq!(result.is_err(), c[4] == "panic", "{line}");
        drop((outer_read, outer_write, inner_read, inner_write));
        // After releasing test-owned guards, successful callbacks and Rust unwinding
        // must leave both levels borrowable; oracle post-panic words are unspecified.
        let _state = state.borrow_mut();
        let queue = queue.borrow_mut();
        assert_eq!(queue.0.len(), usize::from(c[5] != "-"), "{line}");
        if let Some(ev) = queue.0.first() {
            assert_eq!(format!("{:016x}", ev.tag_word()), c[5], "{line}");
            let EventPayload::Id(payload) = ev.payload else { panic!("wrong payload") };
            assert_eq!(payload.to_string(), c[6], "{line}");
        }
        if c[4] == "ok" {
            assert_eq!(c[7], "0", "{line}");
            assert_eq!(c[8], c[2], "{line}");
        }
    }
}

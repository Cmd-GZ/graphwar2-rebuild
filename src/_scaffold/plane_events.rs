//! Hand the original event payloads to the Godot node after the client borrow
//! ends. A replay rewind replaces both the event handler and this inbox.

use std::cell::RefCell;
use std::rc::Rc;

use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::QueuedEvent;
use crate::graphwar_plane::PLANE_READY_EVENTS;

pub(crate) struct PlaneEvents(Rc<RefCell<Vec<QueuedEvent>>>);

impl PlaneEvents {
    pub(crate) fn subscribe(handler: &mut GraphwarEventHandler) -> Self {
        let pending = Rc::new(RefCell::new(vec![QueuedEvent::ClearObstacles]));
        for name in PLANE_READY_EVENTS {
            let weak = Rc::downgrade(&pending);
            assert!(handler.subscribe_to_payload(name, move |event| {
                if let Some(queue) = weak.upgrade() {
                    queue.borrow_mut().push(event.clone());
                }
            }));
        }
        Self(pending)
    }

    pub(crate) fn take(&self) -> Vec<QueuedEvent> {
        self.0.take()
    }
}

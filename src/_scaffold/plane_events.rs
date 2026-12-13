//! Defer the Godot borrow until event dispatch is finished. The plane keeps
//! its subscriptions when the backend replaces the underlying game client.

use std::cell::RefCell;
use std::rc::Rc;

use crate::graphwar_backend::GraphwarBackend;
use crate::graphwar_event_queue::QueuedEvent;
use crate::graphwar_plane::PLANE_READY_EVENTS;

#[derive(Clone, Default)]
pub(crate) struct PlaneEvents(Rc<RefCell<Vec<QueuedEvent>>>);

impl PlaneEvents {
    pub(crate) fn subscribe(backend: &mut GraphwarBackend) -> Self {
        let events = Self::default();
        for name in PLANE_READY_EVENTS {
            let pending = events.0.clone();
            backend.subscribe_to_event(name, move |event| {
                pending.borrow_mut().push(event.clone());
            });
        }
        events
    }

    pub(crate) fn reset(&self) {
        let mut pending = self.0.borrow_mut();
        pending.clear();
        pending.push(QueuedEvent::ClearObstacles);
    }

    pub(crate) fn take(&self) -> Vec<QueuedEvent> {
        self.0.take()
    }
}

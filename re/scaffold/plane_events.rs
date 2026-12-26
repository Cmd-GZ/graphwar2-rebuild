//! Standalone replay and network probes record obstacle events without a scene.
//! Godot installs its own callbacks in GraphwarPlane::ready.

use std::cell::RefCell;
use std::rc::Rc;

use crate::graphwar_backend::GraphwarBackend;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_plane::PLANE_READY_EVENTS;

#[derive(Clone, Default)]
pub(crate) struct PlaneEvents(Rc<RefCell<Vec<GraphwarEvent>>>);

impl PlaneEvents {
    pub(crate) fn subscribe(backend: &mut GraphwarBackend) -> Self {
        let events = Self::default();
        for name in PLANE_READY_EVENTS {
            let pending = events.0.clone();
            backend.subscribe_to_event(name, Box::new(move |event| {
                pending.borrow_mut().push(event.clone());
            }));
        }
        events
    }

    pub(crate) fn reset(&self) {
        let mut pending = self.0.borrow_mut();
        pending.clear();
        pending.push(GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}));
    }

    pub(crate) fn take(&self) -> Vec<GraphwarEvent> {
        self.0.take()
    }
}

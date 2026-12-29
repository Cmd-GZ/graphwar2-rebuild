//! Reverse-engineering audit metadata for `graphwar_plane_pos_manager`.

use std::sync::{Arc, Mutex};

use crate::_scaffold::events::Event;
use crate::graphwar_plane_pos_manager::{GraphwarPlanePosData, GraphwarPlanePosManager};

/// Expected byte size of [`GraphwarPlanePosManager`].
pub const MANAGER_SIZE: usize = 24;

/// Expected byte size of [`GraphwarPlanePosData`].
pub const DATA_SIZE: usize = 48;

/// Wire tag expected by `handle_entity_removed_event` (`entity_removed_event`).
pub const ENTITY_REMOVED_EVENT_TAG: u16 = Event::EntityRemoved.wire_tag();

impl GraphwarPlanePosManager {
    /// Expected byte size of [`GraphwarPlanePosManager`].
    pub const SIZE: usize = MANAGER_SIZE;

    /// Returns the raw inner pointer of the shared `Arc<Mutex<GraphwarPlanePosData>>` allocation.
    pub fn data_arc_ptr(&self) -> *const Mutex<GraphwarPlanePosData> {
        Arc::as_ptr(&self.data)
    }
}

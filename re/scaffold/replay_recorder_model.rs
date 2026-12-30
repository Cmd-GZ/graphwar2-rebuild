//! Recorder storage and inspection without the engine.
use super::*;
use crate::_scaffold::re_meta::graphwar_game_recorder::INITIAL_LAST_STATE;

pub(super) fn save_without_engine(recorder: &GraphwarGameRecorder) -> bool {
    #[cfg(feature = "gdext-bindings")]
    if godot::sys::is_initialized() {
        return false;
    }
    crate::_scaffold::replay_store::capture(recorder);
    true
}

impl GraphwarGameRecorder {
    pub fn events(&self) -> &[EventInfo] {
        &self.events
    }
    pub fn len(&self) -> usize {
        self.events.len()
    }
    pub fn is_empty(&self) -> bool {
        self.events.is_empty()
    }
    pub fn last_state(&self) -> u8 {
        self.last_state
            .map(GameState::index)
            .unwrap_or(INITIAL_LAST_STATE)
    }
    pub fn self_weak(&self) -> &Weak<RefCell<GraphwarGameRecorder>> {
        &self.self_weak
    }
    pub fn event_queue(&self) -> &Rc<RefCell<GraphwarEventQueue>> {
        &self.event_queue
    }
    pub fn module_container(&self) -> &Weak<RefCell<GraphwarModuleContainer>> {
        &self.module_container
    }
}

// Offline recorder construction and inspection.

/// Game state discriminants that trigger saving or buffer clearing.
pub const STATE_ENDING_GAME: u8 = GameState::EndingGame as u8;
pub const STATE_SETUP: u8 = GameState::Setup as u8;

/// Replay state reported before the first state event.
pub const INITIAL_LAST_STATE: u8 = 8;

pub fn replay_path(unix_secs: u64) -> String {
    format!("{REPLAY_DIR}{unix_secs}")
}

impl Default for GraphwarGameRecorder {
    fn default() -> Self {
        Self::detached()
    }
}

impl GraphwarGameRecorder {
    /// Standalone buffer without a live module container for offline event inspection.
    pub fn detached() -> Self {
        Self {
            events: Vec::new(),
            self_weak: Weak::new(),
            event_queue: Rc::new(RefCell::new(GraphwarEventQueue::new())),
            module_container: Weak::new(),
            last_state: None,
        }
    }

    pub fn record(&mut self, tick: u32, event: GraphwarEvent) {
        if self.append(tick, &event) {
            self.save_game();
        }
    }

    pub(crate) fn clear_recording(&mut self) {
        self.events.clear();
    }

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

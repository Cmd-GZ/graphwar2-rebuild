//! Match replay recorder that timestamps subscribed events and writes gzipped JSONL files.

use core::cell::RefCell;
use std::io::Write;
use std::rc::{Rc, Weak};

use crate::_scaffold::replay_store::{GameFiles, ReplayStorage};
pub use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_state_manager::GraphwarGameState as GameState;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::weak_caller::WeakCaller;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_game_recorder::*;

/// Replay output directory (with trailing slash).
pub const REPLAY_DIR: &str = "user://replays/";

/// Broadcast event names subscribed to by [`GraphwarGameRecorder::new`] in registration order.
pub const SUBSCRIPTIONS: [&str; 32] = [
    "player_info_event",
    "entity_removed_event",
    "soldier_info_event",
    "target_info_event",
    "team_info_event",
    "remove_team_event",
    "pos_info_event",
    "life_info_event",
    "game_state_info_event",
    "function_fire_event",
    "function_info_event",
    "function_active_event",
    "function_points_event",
    "clear_obstacles_event",
    "add_obstacle_event",
    "destroy_obstacle_event",
    "turn_info_event",
    "effect_info_event",
    "axis_mode_info_event",
    "function_mode_info_event",
    "turn_mode_info_event",
    "time_mode_info_event",
    "end_of_turn_info_event",
    "game_name_info_event",
    "skin_graphics_info_event",
    "face_graphics_info_event",
    "hat_graphics_info_event",
    "entity_effect_info_event",
    "turn_limit_info_event",
    "turn_count_info_event",
    "name_info_event",
    "color_info_event",
];

/// Game state discriminants that trigger saving or buffer clearing.
pub const STATE_ENDING_GAME: u8 = GameState::EndingGame as u8;
pub const STATE_SETUP: u8 = GameState::Setup as u8;

/// Sentinel discriminant representing `Option<GameState>::None` before any state event arrives.
pub const INITIAL_LAST_STATE: u8 = 8;

/// Single recorded replay entry pairing a cloned [`GraphwarEvent`] with the local integer tick.
#[derive(Debug, Clone, PartialEq, serde::Serialize, serde::Deserialize)]
#[repr(C)]
pub struct EventInfo {
    pub event: GraphwarEvent,
    pub tick: u32,
}

impl EventInfo {
    pub fn to_json_line(&self) -> String {
        serde_json::to_string(self).expect("serialize EventInfo")
    }
}

pub fn replay_path(unix_secs: u64) -> String {
    format!("{REPLAY_DIR}{unix_secs}")
}

/// Compresses the complete UTF-8 JSONL buffer into a single default-level gzip stream.
pub fn compress_replay(text: &[u8]) -> Vec<u8> {
    let mut gzip = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::default());
    gzip.write_all(text).expect("write gzip into Vec");
    gzip.finish().expect("finish gzip into Vec")
}

/// Buffers subscribed match events and flushes them to disk on game completion or manual save.
#[derive(Debug)]
#[repr(C)]
pub struct GraphwarGameRecorder {
    events: Vec<EventInfo>,
    self_weak: Weak<RefCell<GraphwarGameRecorder>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    module_container: Weak<RefCell<GraphwarModuleContainer>>,
    last_state: Option<GameState>,
}

impl Default for GraphwarGameRecorder {
    fn default() -> Self {
        Self::detached()
    }
}

impl GraphwarGameRecorder {
    pub fn new(
        event_handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        module_container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        Self::register(event_handler, event_queue, module_container, |weak, event| {
            WeakCaller::call(weak, Self::save_event, event);
        })
    }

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

    fn register(
        event_handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        module_container: Weak<RefCell<GraphwarModuleContainer>>,
        record: impl Fn(Weak<RefCell<Self>>, &GraphwarEvent) + Clone + 'static,
    ) -> Rc<RefCell<Self>> {
        let this = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                events: Vec::new(),
                self_weak: weak.clone(),
                event_queue,
                module_container,
                last_state: None,
            })
        });
        this.borrow_mut().subscribe_to_events(event_handler, record);
        this
    }

    fn subscribe_to_events(
        &mut self,
        handler: &mut GraphwarEventHandler,
        record: impl Fn(Weak<RefCell<Self>>, &GraphwarEvent) + Clone + 'static,
    ) {
        for name in SUBSCRIPTIONS {
            let weak = self.self_weak.clone();
            let record = record.clone();
            handler.subscribe_to_event(name, Box::new(move |event| record(weak.clone(), event)));
        }
    }

    fn save_event(&mut self, event: &GraphwarEvent) {
        self.save_event_with_storage(event, &GameFiles);
    }

    fn save_event_with_storage(&mut self, event: &GraphwarEvent, storage: &impl ReplayStorage) {
        let clock =
            GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.module_container)
                .expect("recorder requires GraphwarTickHandler");
        let tick = clock.borrow().current_tick;
        self.record_with_storage(tick, event.clone(), storage);
    }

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

    pub fn record(&mut self, tick: u32, event: GraphwarEvent) {
        self.record_with_storage(tick, event, &GameFiles);
    }

    fn record_with_storage(
        &mut self,
        tick: u32,
        event: GraphwarEvent,
        storage: &impl ReplayStorage,
    ) {
        let next = match &event {
            GraphwarEvent::GameStateInfo(info) => Some(info.game_state),
            _ => None,
        };
        self.events.push(EventInfo { event, tick });
        if let Some(state) = next {
            let previous = self.last_state.replace(state);
            // Update `last_state` before `save_game`; transitioning from `EndingGame` directly
            // to `Setup` discards the post-match buffer, including the `Setup` event itself.
            match (previous, state) {
                (Some(GameState::EndingGame), GameState::Setup) => self.events.clear(),
                (Some(GameState::EndingGame), GameState::EndingGame) => {}
                (_, GameState::EndingGame) => self.save_game(storage),
                _ => {}
            }
        }
    }

    pub fn save_game_text(&self) -> String {
        let mut out = String::new();
        for e in &self.events {
            out.push_str(&e.to_json_line());
            out.push('\n');
        }
        out
    }

    /// Writes the buffered events as a gzipped JSONL replay file and clears the buffer.
    pub fn save_game(&mut self, storage: &impl ReplayStorage) {
        storage.make_directory(REPLAY_DIR);
        let path = replay_path(storage.unix_seconds());
        if let Some(file) = storage.open_write(&path) {
            let data = compress_replay(self.save_game_text().as_bytes());
            storage.store_and_close(file, &data);
        }
        // Clear buffered events even if opening the output file fails.
        self.events.clear();
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_recorder__layout_pins.rs"]
mod layout_pins;

//! Match replay recorder that timestamps subscribed events and writes gzipped JSONL files.

use core::cell::RefCell;
use std::io::Write;
use std::rc::{Rc, Weak};

pub use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_game_state_manager::GraphwarGameState as GameState;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::weak_caller::WeakCaller;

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

/// Single recorded replay entry pairing a cloned [`GraphwarEvent`] with the local integer tick.
#[derive(Debug, Clone, PartialEq, serde::Serialize, serde::Deserialize)]
#[repr(C)]
pub struct EventInfo {
    pub event: GraphwarEvent,
    pub tick: u32,
}

/// Buffers subscribed match events and flushes them to disk on game completion or manual save.
#[derive(Debug)]
pub struct GraphwarGameRecorder {
    self_weak: Weak<RefCell<GraphwarGameRecorder>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    modules: Weak<RefCell<GraphwarModuleContainer>>,
    events: Vec<EventInfo>,
    last_state: Option<GameState>,
}

#[cfg(not(feature = "player-build"))]
#[path = "../re/scaffold/replay_recorder_model.rs"]
mod offline;

impl GraphwarGameRecorder {
    pub fn new(
        event_handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        module_container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        let this = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                modules: module_container,
                events: Vec::new(),
                last_state: None,
            })
        });
        this.borrow_mut().subscribe_to_events(event_handler);
        this
    }

    fn subscribe_to_events(&mut self, handler: &mut GraphwarEventHandler) {
        for name in SUBSCRIPTIONS {
            let weak = self.self_weak.clone();
            handler.subscribe_to_event(
                name,
                Box::new(move |event| WeakCaller::call(weak.clone(), Self::save_event, event)),
            );
        }
    }

    /// Append the event before a state change can trigger a save.
    fn save_event(&mut self, event: &GraphwarEvent) {
        let tick_handler = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.modules).unwrap();
        let current_tick = tick_handler.borrow().current_tick;
        self.events.push(EventInfo {
            event: event.clone(),
            tick: current_tick,
        });

        if let GraphwarEvent::GameStateInfo(info) = event {
            let state = info.game_state;
            let save = match state {
                GameState::EndingGame => self.last_state != Some(GameState::EndingGame),
                GameState::Setup if self.last_state == Some(GameState::EndingGame) => {
                    self.events.clear();
                    false
                }
                _ => false,
            };
            self.last_state = Some(state);
            if save {
                self.save_game();
            }
        }
    }

    /// Save the current buffer, then clear it even if the file could not be opened.
    pub fn save_game(&mut self) {
        #[cfg(all(test, not(feature = "standalone")))]
        if test_files::save(self) {
            return;
        }
        #[cfg(not(feature = "player-build"))]
        if offline::save_without_engine(self) {
            self.events.clear();
            return;
        }

        #[cfg(feature = "gdext-bindings")]
        {
            use godot::classes::{file_access::ModeFlags, DirAccess, FileAccess};
            use std::time::{SystemTime, UNIX_EPOCH};

            DirAccess::make_dir_recursive_absolute(REPLAY_DIR);

            let time_since_epoch = SystemTime::now().duration_since(UNIX_EPOCH).unwrap();
            let name = time_since_epoch.as_secs().to_string();
            let path = String::from(REPLAY_DIR) + &name;
            if let Some(mut file) = FileAccess::open(&path, ModeFlags::WRITE) {
                let mut text = String::new();
                for event_info in &self.events {
                    let event_string = serde_json::to_string(event_info).unwrap();
                    text.push_str(&event_string);
                    text.push('\n');
                }
                Self::write_text(text, |bytes| {
                    if let Some(bytes) = bytes {
                        let packed: godot::builtin::PackedByteArray = bytes.into_iter().collect();
                        let _ = file.store_buffer(&packed);
                    }
                    file.close();
                });
            }
            self.events.clear();
        }
    }

    pub fn save_game_text(&self) -> String {
        let mut out = String::new();
        for e in &self.events {
            let line = e.to_json_line();
            out.push_str(&line);
            out.push('\n');
        }
        out
    }

    #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
    pub(crate) fn write_game(&self, store_and_close: impl FnOnce(Option<Vec<u8>>)) {
        Self::write_text(self.save_game_text(), store_and_close);
    }

    fn write_text(text: String, store_and_close: impl FnOnce(Option<Vec<u8>>)) {
        let mut gzip = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::default());
        let bytes = if gzip.write_all(text.as_bytes()).is_ok() {
            gzip.finish().ok()
        } else {
            None
        };
        store_and_close(bytes);
    }
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    use core::mem::{offset_of, size_of};
    type M = GraphwarGameRecorder;
    assert!(size_of::<M>() == 56);
    assert!(offset_of!(M, events) == 0);
    assert!(offset_of!(M, self_weak) == 24);
    assert!(offset_of!(M, event_queue) == 32);
    assert!(offset_of!(M, modules) == 40);
    assert!(offset_of!(M, last_state) == 48);
};

impl EventInfo {
    pub fn to_json_line(&self) -> String {
        serde_json::to_string(self).unwrap()
    }
}

#[cfg(all(test, not(feature = "standalone")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_recorder__files.rs"]
pub(crate) mod test_files;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_game_recorder__layout_pins.rs"]
mod layout_pins;

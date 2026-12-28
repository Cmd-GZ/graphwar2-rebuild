//! Offline trajectory inspection and client request tracing.
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use crate::graphwar_backend::GraphwarBackend;
use crate::graphwar_event::Event;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_function_manager::{
    function_fade_on_tick, is_active_on_tick, is_active_on_tick_no_fade, FunctionState,
    GraphwarFunctionData, GraphwarFunctionManager, ACTIVE_TAIL_POINTS, REVEAL_POINTS_PER_TICK,
};
use crate::graphwar_game_client::{CMD_FIRE, CMD_START_GAME};
use crate::{math_function, Token};

/// Returns the maximum non-wrapping elapsed tick offset `d = tick - active_tick` for which a curve of `points_len` points remains active.
pub fn active_window_ticks(points_len: usize) -> u64 {
    let n = (points_len as u64).saturating_add(ACTIVE_TAIL_POINTS - 1);
    n / REVEAL_POINTS_PER_TICK as u64
}

impl FunctionState {
    /// Size of [`FunctionState`] in bytes (`112`).
    pub const SIZE: usize = std::mem::size_of::<FunctionState>();
}

impl GraphwarFunctionData {
    /// Returns a clone of the corrected function text for `owner_id`.
    pub fn get_corrected_function_text(&self, owner_id: u32) -> Option<String> {
        self.functions
            .get(&owner_id)
            .and_then(|st| st.corrected_function_text.clone())
    }

    /// Returns the tick at which `owner_id`'s function was last updated.
    pub fn get_function_update_tick(&self, owner_id: u32) -> Option<u32> {
        self.functions.get(&owner_id).and_then(|st| st.update_tick)
    }
}

impl GraphwarFunctionManager {
    /// Size of [`GraphwarFunctionManager`] in bytes (`32`).
    pub const SIZE: usize = std::mem::size_of::<GraphwarFunctionManager>();

    /// Returns a clone of the corrected function text for `owner_id`.
    pub fn get_corrected_function_text(&self, owner_id: u32) -> Option<String> {
        self.data
            .lock()
            .expect("function data mutex poisoned")
            .get_corrected_function_text(owner_id)
    }

    /// Returns the tick at which `owner_id`'s function was last updated.
    pub fn get_function_update_tick(&self, owner_id: u32) -> Option<u32> {
        self.data
            .lock()
            .expect("function data mutex poisoned")
            .get_function_update_tick(owner_id)
    }

    /// Returns the curve opacity (`0.0..=1.0`) for `owner_id` at `tick`.
    pub fn get_function_fade_on_tick(&self, owner_id: u32, tick: u32) -> f64 {
        self.data
            .lock()
            .expect("function data mutex poisoned")
            .get_function_fade_on_tick(owner_id, tick)
    }

    /// Clears all stored function records.
    pub fn clear_functions(&mut self) {
        self.data
            .lock()
            .expect("function data mutex poisoned")
            .clear_functions();
    }

    /// Constructs a detached instance with an isolated event queue and empty container handle for wiring probes.
    pub fn skeleton() -> Self {
        Self {
            self_weak: Weak::new(),
            event_queue: Rc::new(RefCell::new(GraphwarEventQueue::new())),
            container: Weak::new(),
            data: Arc::new(Mutex::new(GraphwarFunctionData::default())),
        }
    }

    /// Returns the raw pointer to the inner `Mutex<GraphwarFunctionData>`.
    pub fn data_mutex_ptr(&self) -> *const Mutex<GraphwarFunctionData> {
        Arc::as_ptr(&self.data)
    }

    /// Clears the trajectory points for `owner_id` without emitting an event.
    pub fn clear_function_points(&mut self, owner_id: u32) {
        self.set_function_points(owner_id, None);
    }
}

/// Standalone table projection used by offline wiring and inspection harnesses.
#[derive(Debug)]
pub struct FunctionTable {
    slots: HashMap<u32, Vec<Token>>,
    function_text: HashMap<u32, String>,
    corrected_text: HashMap<u32, String>,
    active_tick: HashMap<u32, u32>,
    points: HashMap<u32, (f64, f64)>,
    full_points: HashMap<u32, Vec<(f64, f64)>>,
    points_len: HashMap<u32, usize>,
    pub subscribed: Vec<&'static str>,
    pub outbox: Vec<Event>,
}

impl Default for FunctionTable {
    fn default() -> Self {
        Self {
            slots: HashMap::new(),
            function_text: HashMap::new(),
            corrected_text: HashMap::new(),
            active_tick: HashMap::new(),
            points: HashMap::new(),
            full_points: HashMap::new(),
            points_len: HashMap::new(),
            subscribed: Vec::new(),
            outbox: Vec::new(),
        }
    }
}

impl FunctionTable {
    /// Creates an empty [`FunctionTable`].
    pub fn new() -> Self {
        Self::default()
    }

    /// Stores parsed `tokens` for `soldier_id` and records a `FunctionInfo` event in `outbox`.
    pub fn set_function(&mut self, soldier_id: u32, tokens: Vec<Token>) {
        self.slots.insert(soldier_id, tokens);
        self.function_text.remove(&soldier_id);
        self.corrected_text.remove(&soldier_id);
        self.outbox.push(Event::FunctionInfo);
    }

    /// Parses `corrected_function` (or `""`), resets trajectory state for `owner_id`, and records `FunctionInfo`.
    pub fn set_function_with_corrected(
        &mut self,
        owner_id: u32,
        function: &str,
        corrected_function: Option<&str>,
    ) {
        let tokens = math_function::parse(corrected_function.unwrap_or(""));
        self.slots.insert(owner_id, tokens);
        self.function_text.insert(owner_id, function.to_string());
        if let Some(corrected) = corrected_function {
            self.corrected_text.insert(owner_id, corrected.to_string());
        } else {
            self.corrected_text.remove(&owner_id);
        }
        self.active_tick.remove(&owner_id);
        self.points.remove(&owner_id);
        self.full_points.remove(&owner_id);
        self.points_len.remove(&owner_id);
        self.outbox.push(Event::FunctionInfo);
    }

    /// Returns the stored token slice for `soldier_id`.
    pub fn get_function(&self, soldier_id: u32) -> Option<&[Token]> {
        self.slots.get(&soldier_id).map(|v| v.as_slice())
    }

    /// Returns the raw function string for `soldier_id`, formatting the stored tokens if raw text is absent.
    pub fn get_function_text(&self, soldier_id: u32) -> Option<String> {
        if let Some(text) = self.function_text.get(&soldier_id) {
            return Some(text.clone());
        }
        self.get_function(soldier_id).map(math_function::to_text)
    }

    /// Returns the corrected function text stored by [`Self::set_function_with_corrected`].
    pub fn get_corrected_function_text(&self, soldier_id: u32) -> Option<&str> {
        self.corrected_text.get(&soldier_id).map(String::as_str)
    }

    /// Records the launch activation `tick` for `soldier_id` and pushes `FunctionActive`.
    pub fn set_function_active_tick(&mut self, soldier_id: u32, tick: u32) {
        self.active_tick.insert(soldier_id, tick);
        self.outbox.push(Event::FunctionActive);
    }

    /// Sets or clears `active_tick` for `soldier_id`, pushing `FunctionActive` only when `tick` is `Some`.
    pub fn set_function_active_tick_opt(&mut self, soldier_id: u32, tick: Option<u32>) {
        match tick {
            Some(t) => {
                self.active_tick.insert(soldier_id, t);
                self.outbox.push(Event::FunctionActive);
            }
            None => {
                self.active_tick.remove(&soldier_id);
            }
        }
    }

    /// Returns the launch activation tick for `soldier_id`.
    pub fn active_tick_of(&self, soldier_id: u32) -> Option<u32> {
        self.active_tick.get(&soldier_id).copied()
    }

    /// Records the trajectory endpoint `(x, y)` for `soldier_id` and pushes `FunctionPoints`.
    pub fn set_function_points(&mut self, soldier_id: u32, x: f64, y: f64) {
        self.points.insert(soldier_id, (x, y));
        self.outbox.push(Event::FunctionPoints);
    }

    /// Stores the full sampled trajectory for `soldier_id`, updating length/endpoint and pushing `FunctionPoints` when non-empty.
    pub fn set_function_points_vec(&mut self, soldier_id: u32, points: Vec<(f64, f64)>) {
        self.points_len.insert(soldier_id, points.len());
        if let Some(&last) = points.last() {
            self.points.insert(soldier_id, last);
            self.outbox.push(Event::FunctionPoints);
        } else {
            self.points.remove(&soldier_id);
        }
        self.full_points.insert(soldier_id, points);
    }

    /// Returns the full trajectory point slice stored by [`Self::set_function_points_vec`].
    pub fn get_function_points(&self, soldier_id: u32) -> Option<&[(f64, f64)]> {
        self.full_points.get(&soldier_id).map(Vec::as_slice)
    }

    /// Records the trajectory point count for `soldier_id`.
    pub fn set_function_points_len(&mut self, soldier_id: u32, len: usize) {
        self.points_len.insert(soldier_id, len);
    }

    /// Returns the trajectory point count for `soldier_id` (`0` if unset).
    pub fn points_len_of(&self, soldier_id: u32) -> usize {
        self.points_len.get(&soldier_id).copied().unwrap_or(0)
    }

    /// Returns the recorded trajectory endpoint for `soldier_id`.
    pub fn points_of(&self, soldier_id: u32) -> Option<(f64, f64)> {
        self.points.get(&soldier_id).copied()
    }

    /// Returns sorted entity IDs whose trajectories are revealing or fading at `tick`.
    pub fn get_active_functions_on_tick(&self, tick: u32) -> Vec<u32> {
        let mut ids: Vec<u32> = self
            .active_tick
            .iter()
            .filter(|&(&id, &active)| is_active_on_tick(tick, active, self.points_len_of(id)))
            .map(|(&id, _)| id)
            .collect();
        ids.sort_unstable();
        ids
    }

    /// Returns sorted entity IDs whose trajectories are still revealing at `tick`.
    pub fn get_active_functions_on_tick_no_fade(&self, tick: u32) -> Vec<u32> {
        let mut ids: Vec<u32> = self
            .active_tick
            .iter()
            .filter(|&(&id, &active)| {
                is_active_on_tick_no_fade(tick, active, self.points_len_of(id))
            })
            .map(|(&id, _)| id)
            .collect();
        ids.sort_unstable();
        ids
    }

    /// Returns the curve opacity (`0.0..=1.0`) for `soldier_id` at `tick`.
    pub fn get_function_fade_on_tick(&self, soldier_id: u32, tick: u32) -> f64 {
        let Some(&active) = self.active_tick.get(&soldier_id) else {
            return 1.0;
        };
        function_fade_on_tick(tick, active, self.points_len_of(soldier_id))
    }

    /// Returns the number of populated function slots.
    pub fn len(&self) -> usize {
        self.slots.len()
    }

    /// Returns `true` if no function slots are populated.
    pub fn is_empty(&self) -> bool {
        self.slots.is_empty()
    }

    /// Drains and returns all recorded outbox events.
    pub fn take_outbox(&mut self) -> Vec<Event> {
        std::mem::take(&mut self.outbox)
    }

    /// Returns the number of events currently queued in `outbox`.
    pub fn outbox_len(&self) -> usize {
        self.outbox.len()
    }
}

/// Classified action for a forwarded button command name.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CommandAction {
    /// Push `Event` onto the outbound client event queue.
    Queue(Event),
    /// Delegate to [`crate::graphwar_game_client::GraphwarGameClient::fire_function`].
    FireRequest,
    /// Ignore unrecognized button command names.
    Ignored,
}

/// Project a button command without constructing a client or sending an event.
pub fn on_command(name: &str) -> CommandAction {
    GraphwarBackend::classify_button(name)
}

impl GraphwarBackend {
    /// Classifies a UI button command into `"start_game"`, `"fire"`, or ignored.
    pub(crate) fn classify_button(name: &str) -> CommandAction {
        match name.len() {
            10 if name == CMD_START_GAME => CommandAction::Queue(Event::GameStartRequest),
            4 if name == CMD_FIRE => CommandAction::FireRequest,
            _ => CommandAction::Ignored,
        }
    }
}

/// Observe client calls without changing the backend's command return type.
#[derive(Debug, PartialEq, Eq)]
pub enum ButtonRequest {
    StartGame,
    Fire(String),
}

thread_local! {
    static BUTTON_CALLS: RefCell<Option<Vec<ButtonRequest>>> = const { RefCell::new(None) };
}

pub(crate) fn record_button(call: impl FnOnce() -> ButtonRequest) {
    BUTTON_CALLS.with_borrow_mut(|slot| {
        if let Some(calls) = slot {
            calls.push(call());
        }
    });
}

/// Include calls that do not emit a wire event, e.g. when no human can fire.
pub fn button_requests(
    backend: &mut crate::graphwar_backend::GraphwarBackend,
    command: &str,
) -> Vec<ButtonRequest> {
    struct Scope;
    impl Drop for Scope {
        fn drop(&mut self) {
            BUTTON_CALLS.take();
        }
    }
    BUTTON_CALLS.with_borrow_mut(|slot| {
        assert!(slot.is_none(), "nested button probe");
        *slot = Some(Vec::new());
    });
    let _scope = Scope;
    backend.button_pressed(command);
    BUTTON_CALLS.take().unwrap()
}

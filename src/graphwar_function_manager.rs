//! Soldier function state and trajectory lifecycle manager (`GraphwarFunctionManager`).
//! Stores per-soldier raw/corrected function expressions, parsed token streams, trajectory points, and active/fade windows.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use crate::events::Event;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::math_function::{self, MathFunction};
use crate::Token;

/// Per-soldier function record stored inside [`GraphwarFunctionData`].
#[repr(C)]
#[derive(Debug, Default, Clone)]
pub struct FunctionState {
    pub function: MathFunction,
    pub function_text: Option<String>,
    pub corrected_function_text: Option<String>,
    pub points: Option<Vec<(f64, f64)>>,
    pub update_tick: Option<u32>,
    pub active_tick: Option<u32>,
}

impl FunctionState {
    /// Size of [`FunctionState`] in bytes (`112`).
    pub const SIZE: usize = std::mem::size_of::<FunctionState>();
}

/// Shared mutex-protected map from soldier entity ID to [`FunctionState`].
#[derive(Debug, Default, Clone)]
pub struct GraphwarFunctionData {
    /// Map of soldier entity IDs to their function and trajectory state.
    pub functions: HashMap<u32, FunctionState>,
}

impl GraphwarFunctionData {
    /// Creates an empty [`GraphwarFunctionData`] map.
    pub fn new() -> Self {
        Self::default()
    }

    /// Replaces `owner_id`'s parsed function and clears text, trajectory points, and tick timestamps.
    pub fn set_function(&mut self, owner_id: u32, function: MathFunction) {
        self.functions.insert(
            owner_id,
            FunctionState {
                function,
                function_text: None,
                corrected_function_text: None,
                points: None,
                update_tick: None,
                active_tick: None,
            },
        );
    }

    /// Returns a clone of the parsed [`MathFunction`] for `owner_id`, if registered.
    pub fn get_function(&self, owner_id: u32) -> Option<MathFunction> {
        self.functions.get(&owner_id).map(|st| st.function.clone())
    }

    /// Clears all stored function records.
    pub fn clear_functions(&mut self) {
        self.functions.clear();
    }

    /// Returns a clone of the raw input function text for `owner_id`.
    pub fn get_function_text(&self, owner_id: u32) -> Option<String> {
        self.functions
            .get(&owner_id)
            .and_then(|st| st.function_text.clone())
    }

    /// Returns a clone of the corrected function text for `owner_id`.
    pub fn get_corrected_function_text(&self, owner_id: u32) -> Option<String> {
        self.functions
            .get(&owner_id)
            .and_then(|st| st.corrected_function_text.clone())
    }

    /// Returns the cached trajectory points for `owner_id`.
    pub fn get_function_points(&self, owner_id: u32) -> Option<&[(f64, f64)]> {
        self.functions
            .get(&owner_id)
            .and_then(|st| st.points.as_deref())
    }

    /// Returns the launch activation tick for `owner_id`.
    pub fn get_function_active_tick(&self, owner_id: u32) -> Option<u32> {
        self.functions.get(&owner_id).and_then(|st| st.active_tick)
    }

    /// Returns the tick at which `owner_id`'s function was last updated.
    pub fn get_function_update_tick(&self, owner_id: u32) -> Option<u32> {
        self.functions.get(&owner_id).and_then(|st| st.update_tick)
    }

    /// Returns the curve opacity (`0.0..=1.0`) for `owner_id` at `tick`, defaulting to `1.0` when inactive.
    pub fn get_function_fade_on_tick(&self, owner_id: u32, tick: u32) -> f64 {
        let Some(st) = self.functions.get(&owner_id) else {
            return 1.0;
        };
        let (Some(active_tick), Some(points)) = (st.active_tick, st.points.as_ref()) else {
            return 1.0;
        };
        function_fade_on_tick(tick, active_tick, points.len())
    }

    /// Collects all entity IDs whose trajectories are currently revealing or fading out at `tick`.
    pub fn get_active_functions_on_tick(&self, tick: u32) -> Vec<u32> {
        self.functions
            .iter()
            .filter_map(|(&id, st)| {
                let (Some(active), Some(pts)) = (st.active_tick, st.points.as_ref()) else {
                    return None;
                };
                is_active_on_tick(tick, active, pts.len()).then_some(id)
            })
            .collect()
    }

    /// Collects all entity IDs whose trajectories are still actively revealing (excluding the fade tail) at `tick`.
    pub fn get_active_functions_on_tick_no_fade(&self, tick: u32) -> Vec<u32> {
        self.functions
            .iter()
            .filter_map(|(&id, st)| {
                let (Some(active), Some(pts)) = (st.active_tick, st.points.as_ref()) else {
                    return None;
                };
                is_active_on_tick_no_fade(tick, active, pts.len()).then_some(id)
            })
            .collect()
    }
}

/// Manages soldier function expressions, trajectory points, and active/fade queries across client and server modules.
#[repr(C)]
pub struct GraphwarFunctionManager {
    /// Weak self-handle initialized via `Rc::new_cyclic`.
    pub self_weak: Weak<RefCell<GraphwarFunctionManager>>,
    /// Shared event queue receiving `FunctionInfo`, `FunctionActive`, and `FunctionPoints` events.
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    /// Weak handle to the owning module container (used to read `GraphwarTickHandler`).
    pub container: Weak<RefCell<GraphwarModuleContainer>>,
    /// Thread-safe function state map shared with background workers and drawers.
    pub data: Arc<Mutex<GraphwarFunctionData>>,
}

const _: () = assert!(std::mem::size_of::<GraphwarFunctionManager>() == 32);
const _: () = assert!(std::mem::size_of::<GraphwarFunctionData>() == 48);
const _: () = assert!(std::mem::size_of::<FunctionState>() == 112);

/// Number of trajectory points revealed per simulation tick.
pub const REVEAL_POINTS_PER_TICK: u32 = 30;

/// Additional point budget (`1800` points = `60` ticks = 1 second at 60 Hz) during which a finished curve fades out.
pub const ACTIVE_TAIL_POINTS: u64 = 1800;

/// Returns `true` if a trajectory with `points_len` points launched at `active_tick` is visible (revealing or fading) at `tick`.
pub fn is_active_on_tick(tick: u32, active_tick: u32, points_len: usize) -> bool {
    let Some(d) = tick.checked_sub(active_tick).filter(|&d| d > 0) else {
        return false;
    };
    let revealed = d.wrapping_mul(REVEAL_POINTS_PER_TICK);
    revealed < (points_len as u32).wrapping_add(ACTIVE_TAIL_POINTS as u32)
}

/// Returns `true` if a trajectory with `points_len` points launched at `active_tick` is still revealing points at `tick`.
pub fn is_active_on_tick_no_fade(tick: u32, active_tick: u32, points_len: usize) -> bool {
    let Some(d) = tick.checked_sub(active_tick).filter(|&d| d > 0) else {
        return false;
    };
    d.wrapping_mul(REVEAL_POINTS_PER_TICK) < points_len as u32
}

/// Returns the maximum non-wrapping elapsed tick offset `d = tick - active_tick` for which a curve of `points_len` points remains active.
pub fn active_window_ticks(points_len: usize) -> u64 {
    let n = (points_len as u64).saturating_add(ACTIVE_TAIL_POINTS - 1);
    n / REVEAL_POINTS_PER_TICK as u64
}

/// Computes the opacity (`0.0..=1.0`) of a trajectory at `tick` (`1.0` while revealing, then linearly fading over 60 ticks).
pub fn function_fade_on_tick(tick: u32, active_tick: u32, points_len: usize) -> f64 {
    let Some(d) = tick.checked_sub(active_tick).filter(|&d| d > 0) else {
        return 1.0;
    };
    let reveal_ticks = (points_len as u32) / REVEAL_POINTS_PER_TICK;
    let Some(d2) = d.checked_sub(reveal_ticks).filter(|&x| x > 0) else {
        return 1.0;
    };
    (1.0 - d2 as f64 / 60.0).max(0.0)
}

impl GraphwarFunctionManager {
    /// Size of [`GraphwarFunctionManager`] in bytes (`32`).
    pub const SIZE: usize = std::mem::size_of::<GraphwarFunctionManager>();

    /// Constructs a new [`GraphwarFunctionManager`] wrapped in `Rc<RefCell<Self>>`.
    pub fn new(
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        Rc::new_cyclic(|self_weak| {
            RefCell::new(Self {
                self_weak: self_weak.clone(),
                event_queue,
                container,
                data: Arc::new(Mutex::new(GraphwarFunctionData::new())),
            })
        })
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

    /// Clones the shared `Arc<Mutex<GraphwarFunctionData>>` handle.
    pub fn get_data(&self) -> Arc<Mutex<GraphwarFunctionData>> {
        Arc::clone(&self.data)
    }

    /// Parses `corrected_function` (or `""`), stores the updated [`FunctionState`] stamped with the current tick, and queues `FunctionInfo`.
    pub fn set_function(
        &mut self,
        owner_id: u32,
        function: &str,
        corrected_function: Option<&str>,
    ) {
        let tick = GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.container)
            .expect("GraphwarFunctionManager requires GraphwarTickHandler")
            .borrow()
            .current_tick;
        let state = FunctionState {
            function: MathFunction::from_text(corrected_function.unwrap_or("")),
            function_text: Some(function.to_owned()),
            corrected_function_text: corrected_function.map(str::to_owned),
            points: None,
            update_tick: Some(tick),
            active_tick: None,
        };
        let mut data = self.data.lock().expect("function data mutex poisoned");
        data.functions.insert(owner_id, state);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
                owner_id,
                function: function.to_owned(),
                corrected_function: corrected_function.map(str::to_owned),
            }));
    }

    /// Returns a clone of the parsed [`MathFunction`] for `owner_id`.
    pub fn get_function(&self, owner_id: u32) -> Option<MathFunction> {
        self.data
            .lock()
            .expect("function data mutex poisoned")
            .get_function(owner_id)
    }

    /// Returns a clone of the raw input function text for `owner_id`.
    pub fn get_function_text(&self, owner_id: u32) -> Option<String> {
        self.data
            .lock()
            .expect("function data mutex poisoned")
            .get_function_text(owner_id)
    }

    /// Returns a clone of the corrected function text for `owner_id`.
    pub fn get_corrected_function_text(&self, owner_id: u32) -> Option<String> {
        self.data
            .lock()
            .expect("function data mutex poisoned")
            .get_corrected_function_text(owner_id)
    }

    /// Returns a cloned vector of cached trajectory points for `owner_id`.
    pub fn get_function_points(&self, owner_id: u32) -> Option<Vec<(f64, f64)>> {
        self.data
            .lock()
            .expect("function data mutex poisoned")
            .get_function_points(owner_id)
            .map(|pts| pts.to_vec())
    }

    /// Returns the launch activation tick for `owner_id`.
    pub fn get_function_active_tick(&self, owner_id: u32) -> Option<u32> {
        self.data
            .lock()
            .expect("function data mutex poisoned")
            .get_function_active_tick(owner_id)
    }

    /// Returns the tick at which `owner_id`'s function was last updated.
    pub fn get_function_update_tick(&self, owner_id: u32) -> Option<u32> {
        self.data
            .lock()
            .expect("function data mutex poisoned")
            .get_function_update_tick(owner_id)
    }

    /// Updates trajectory points for an existing `owner_id`, emitting `FunctionPoints` when `points` is non-empty.
    pub fn set_function_points(
        &mut self,
        owner_id: u32,
        points: impl Into<Option<Vec<(f64, f64)>>>,
    ) {
        let points = points.into();
        let mut data = self.data.lock().expect("function data mutex poisoned");
        let Some(entry) = data.functions.get_mut(&owner_id) else {
            return;
        };
        if let Some(pts) = points.as_deref() {
            if let (Some(&(start_x, start_y)), Some(&(end_x, _))) = (pts.first(), pts.last()) {
                self.event_queue
                    .borrow_mut()
                    .add_event(GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
                        owner_id,
                        start_x,
                        start_y,
                        end_x,
                    }));
            }
        }
        entry.points = points;
    }

    /// Clears the trajectory points for `owner_id` without emitting an event.
    pub fn clear_function_points(&mut self, owner_id: u32) {
        self.set_function_points(owner_id, None::<Vec<(f64, f64)>>);
    }

    /// Updates `active_tick` for an existing `owner_id`, emitting `FunctionActive` when `active_tick` is `Some`.
    pub fn set_function_active_tick(&mut self, owner_id: u32, active_tick: Option<u32>) {
        let mut data = self.data.lock().expect("function data mutex poisoned");
        let Some(entry) = data.functions.get_mut(&owner_id) else {
            return;
        };
        entry.active_tick = active_tick;
        if let Some(tick) = active_tick {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::FunctionActive(ge::FunctionActiveEvent {
                    owner_id,
                    active_tick: tick,
                }));
        }
    }

    /// Collects all entity IDs whose trajectories are currently revealing or fading out at `tick`.
    pub fn get_active_functions_on_tick(&self, tick: u32) -> Vec<u32> {
        self.data
            .lock()
            .expect("function data mutex poisoned")
            .get_active_functions_on_tick(tick)
    }

    /// Collects all entity IDs whose trajectories are still actively revealing at `tick`.
    pub fn get_active_functions_on_tick_no_fade(&self, tick: u32) -> Vec<u32> {
        self.data
            .lock()
            .expect("function data mutex poisoned")
            .get_active_functions_on_tick_no_fade(tick)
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

    /// Returns all currently registered entity IDs in ascending order.
    pub fn all_owner_ids(&self) -> Vec<u32> {
        let mut ids: Vec<u32> = self
            .data
            .lock()
            .expect("function data mutex poisoned")
            .functions
            .keys()
            .copied()
            .collect();
        ids.sort_unstable();
        ids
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

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_function_manager.rs"]
mod tests;

//! Match function history recorder (`FunctionHistoryRecorder`).
//! Subscribes to `function_info_event` and appends each resolved soldier's corrected function text.

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_soldier_manager::SoldierTable;
use crate::weak_caller::WeakCaller;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::function_history_recorder::*;

/// Niche-encoded discriminant for `function_info_event`.
pub const EVENT_FUNCTION_INFO_TAG: u64 = 0x8000_0000_0000_0023;

/// Event name subscribed to by [`FunctionHistoryRecorder`].
pub const SUBSCRIPTION_NAME: &str = "function_info_event";

#[cfg(not(feature = "player-build"))]
pub use crate::_scaffold::history_probe::{FunctionRecorderEvent, History};

/// Recorded function entry storing corrected function text and resolved entity IDs.
#[repr(C)]
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FunctionData {
    /// Cloned `corrected_function` string from `FunctionInfoEvent`.
    pub text: String,
    /// Owning player ID resolved from `SoldierManager`.
    pub player_id: u32,
    /// Soldier entity ID (`FunctionInfoEvent.owner_id`).
    pub soldier_id: u32,
}

/// Client module recording all corrected function submissions in arrival order without deduplication or capacity cap.
#[repr(C)]
pub struct FunctionHistoryRecorder {
    pub(crate) entries: Vec<FunctionData>,
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
}

impl FunctionHistoryRecorder {
    /// Creates a new recorder and subscribes to [`SUBSCRIPTION_NAME`] via a weak callback.
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        let recorder = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                entries: Vec::new(),
                self_weak: weak.clone(),
                event_queue,
                container,
            })
        });
        recorder.borrow_mut().subscribe_to_events_event_handler(handler);
        recorder
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let caller = self.self_weak.clone();
        handler.subscribe_to_event(
            SUBSCRIPTION_NAME,
            Box::new(move |event| {
                WeakCaller::call(caller.clone(), Self::handle_function_fire_event, event);
            }),
        );
    }

    /// Appends a history entry when `corrected_function` is `Some` and the soldier has a known player owner.
    fn handle_function_fire_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id,
            corrected_function,
            ..
        }) = event
        else {
            panic!("FunctionHistoryRecorder expected FunctionInfo");
        };
        let Some(text) = corrected_function else {
            return;
        };
        let soldiers = GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container)
            .expect("FunctionHistoryRecorder requires SoldierManager");
        let Some(player_id) = soldiers.borrow().get_soldier_owner(*owner_id) else {
            return;
        };
        self.entries
            .push(FunctionData::new(text, player_id, *owner_id));
    }

    /// Returns recorded entries in chronological arrival order.
    pub fn entries(&self) -> &[FunctionData] {
        &self.entries
    }
}

impl FunctionData {
    /// Creates a history entry with resolved player and soldier IDs.
    pub fn new(text: impl Into<String>, player_id: u32, soldier_id: u32) -> Self {
        Self {
            text: text.into(),
            player_id,
            soldier_id,
        }
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/function_history_recorder__inline_tests.rs"]
mod inline_tests;

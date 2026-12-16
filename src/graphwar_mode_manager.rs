//! Manages match configuration modes (`AxisMode`, `FunctionMode`, and `TimeMode`)
//! and broadcasts mode info events to connected clients.

use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;
use std::cell::RefCell;
use std::rc::{Rc, Weak};

/// Coordinate axis and grid line density on the game plane.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default, serde::Serialize, serde::Deserialize)]
#[repr(u8)]
pub enum AxisMode {
    #[default]
    NoAxis = 0,
    OnlyMain = 1,
    EveryFive = 2,
    EveryUnit = 3,
}

/// Mathematical evaluation mode for fired trajectories.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default, serde::Serialize, serde::Deserialize)]
#[repr(u8)]
pub enum FunctionMode {
    #[default]
    NormalFunction = 0,
    DiffEqFunction = 1,
}

/// Per-turn countdown duration setting, ordered from shortest duration to unlimited.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Default, serde::Serialize, serde::Deserialize)]
#[repr(u8)]
pub enum TimeMode {
    #[default]
    Timer30s = 0,
    Timer1m = 1,
    Timer2m = 2,
    Timer3m = 3,
    Timer5m = 4,
    TimerInf = 5,
}

impl TimeMode {
    /// Returns the turn duration in seconds, or `None` for unlimited turns (`TimerInf`).
    pub const fn seconds(self) -> Option<u32> {
        match self {
            TimeMode::Timer30s => Some(30),
            TimeMode::Timer1m => Some(60),
            TimeMode::Timer2m => Some(120),
            TimeMode::Timer3m => Some(180),
            TimeMode::Timer5m => Some(300),
            TimeMode::TimerInf => None,
        }
    }

    /// Returns the Godot resource path for this time mode's UI icon.
    pub const fn icon(self) -> &'static str {
        match self {
            TimeMode::Timer30s => "res://turn_30s.svg",
            TimeMode::Timer1m => "res://turn_1m.svg",
            TimeMode::Timer2m => "res://turn_2m.svg",
            TimeMode::Timer3m => "res://turn_3m.svg",
            TimeMode::Timer5m => "res://turn_5m.svg",
            TimeMode::TimerInf => "res://turn_inf.svg",
        }
    }

    /// Returns the wire variant name used in serialized protocol events.
    pub const fn as_str(self) -> &'static str {
        match self {
            TimeMode::Timer30s => "Timer30s",
            TimeMode::Timer1m => "Timer1m",
            TimeMode::Timer2m => "Timer2m",
            TimeMode::Timer3m => "Timer3m",
            TimeMode::Timer5m => "Timer5m",
            TimeMode::TimerInf => "TimerInf",
        }
    }

    /// Parses a time mode from its serialized variant name.
    pub fn from_str(s: &str) -> Option<Self> {
        Some(match s {
            "Timer30s" => TimeMode::Timer30s,
            "Timer1m" => TimeMode::Timer1m,
            "Timer2m" => TimeMode::Timer2m,
            "Timer3m" => TimeMode::Timer3m,
            "Timer5m" => TimeMode::Timer5m,
            "TimerInf" => TimeMode::TimerInf,
            _ => return None,
        })
    }
}

impl AxisMode {
    /// Returns the wire variant name used in serialized protocol events.
    pub fn as_str(self) -> &'static str {
        match self {
            AxisMode::NoAxis => "NoAxis",
            AxisMode::OnlyMain => "OnlyMain",
            AxisMode::EveryFive => "EveryFive",
            AxisMode::EveryUnit => "EveryUnit",
        }
    }

    /// Parses an axis mode from its serialized variant name.
    pub fn from_str(s: &str) -> Option<Self> {
        Some(match s {
            "NoAxis" => AxisMode::NoAxis,
            "OnlyMain" => AxisMode::OnlyMain,
            "EveryFive" => AxisMode::EveryFive,
            "EveryUnit" => AxisMode::EveryUnit,
            _ => return None,
        })
    }
}

impl FunctionMode {
    /// Returns the wire variant name used in serialized protocol events.
    pub fn as_str(self) -> &'static str {
        match self {
            FunctionMode::NormalFunction => "NormalFunction",
            FunctionMode::DiffEqFunction => "DiffEqFunction",
        }
    }

    /// Parses a function mode from its serialized variant name.
    pub fn from_str(s: &str) -> Option<Self> {
        Some(match s {
            "NormalFunction" => FunctionMode::NormalFunction,
            "DiffEqFunction" => FunctionMode::DiffEqFunction,
            _ => return None,
        })
    }
}

/// Module holding the current time, axis, and function modes for a match.
///
/// Turn ordering (`TurnMode`) is owned separately by `GraphwarTurnManager`.
#[repr(C)]
#[derive(Default)]
pub struct GraphwarModeManager {
    pub self_weak: Weak<RefCell<Self>>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub container: Weak<RefCell<GraphwarModuleContainer>>,
    pub time_mode: TimeMode,
    pub axis_mode: AxisMode,
    pub function_mode: FunctionMode,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarModeManager>() == 32);
    assert!(std::mem::offset_of!(GraphwarModeManager, time_mode) == 0x18);
    assert!(std::mem::offset_of!(GraphwarModeManager, axis_mode) == 0x19);
    assert!(std::mem::offset_of!(GraphwarModeManager, function_mode) == 0x1a);
};

/// Events subscribed to by [`GraphwarModeManager::new`].
pub const SUBSCRIBED_EVENTS: [&str; 1] = ["new_connection_event"];

impl GraphwarModeManager {
    /// Creates a mode manager initialized to `Timer1m`, `EveryUnit`, and `NormalFunction`,
    /// and subscribes to new connection events to replay current mode settings.
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                container,
                time_mode: TimeMode::Timer1m,
                axis_mode: AxisMode::EveryUnit,
                function_mode: FunctionMode::NormalFunction,
            })
        });
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let caller = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIBED_EVENTS[0], Box::new(move |_| {
            WeakCaller::call_0(caller.clone(), Self::send_all_info_events);
        }));
    }

    /// Creates a standalone mode snapshot with an isolated event queue.
    pub fn with_modes(
        axis_mode: AxisMode,
        function_mode: FunctionMode,
        time_mode: TimeMode,
    ) -> Self {
        Self {
            axis_mode,
            function_mode,
            time_mode,
            ..Self::default()
        }
    }

    /// Updates `axis_mode` and enqueues an `AxisModeInfo` event.
    pub fn set_axis_mode(&mut self, axis_mode: AxisMode) {
        self.axis_mode = axis_mode;
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::AxisModeInfo(ge::AxisModeInfoEvent {
                axis_mode,
            }));
    }

    /// Updates `function_mode` and enqueues a `FunctionModeInfo` event.
    pub fn set_function_mode(&mut self, function_mode: FunctionMode) {
        self.function_mode = function_mode;
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent {
                function_mode,
            }));
    }

    /// Updates `time_mode` and enqueues a `TimeModeInfo` event.
    pub fn set_time_mode(&mut self, time_mode: TimeMode) {
        self.time_mode = time_mode;
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::TimeModeInfo(ge::TimeModeInfoEvent {
                time_mode,
            }));
    }

    pub const fn get_axis_mode(&self) -> AxisMode {
        self.axis_mode
    }

    /// Returns the active function evaluation mode.
    pub const fn get_function_mode(&self) -> FunctionMode {
        self.function_mode
    }

    /// Returns the active turn timer mode.
    pub const fn get_time_mode(&self) -> TimeMode {
        self.time_mode
    }

    /// Broadcasts `AxisModeInfo`, `FunctionModeInfo`, and `TimeModeInfo` in order.
    pub fn send_all_info_events(&mut self) {
        self.event_queue.borrow_mut().add_event(GraphwarEvent::AxisModeInfo(ge::AxisModeInfoEvent {
            axis_mode: self.axis_mode,
        }));
        self.event_queue.borrow_mut().add_event(GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent {
            function_mode: self.function_mode,
        }));
        self.event_queue.borrow_mut().add_event(GraphwarEvent::TimeModeInfo(ge::TimeModeInfoEvent {
            time_mode: self.time_mode,
        }));
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_mode_manager.rs"]
mod tests;

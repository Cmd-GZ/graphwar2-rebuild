//! Target entity ID registry, connection state rebroadcast, and campaign target reset predicate.

use std::cell::RefCell;
use std::collections::HashSet;
use std::rc::{Rc, Weak};

use crate::graphwar_event::{self as ge, Event, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

/// Subscribed event names for target state synchronization and cleanup.
pub const SUBSCRIPTIONS: [&str; 2] = ["new_connection_event", "entity_removed_event"];

/// Wire discriminant for `EntityRemoved`.
pub const ENTITY_REMOVED_TAG: u16 = Event::EntityRemoved.wire_tag();

/// Wire discriminant for `NewConnection`.
pub const NEW_CONNECTION_EVENT_TAG: u16 = Event::NewConnection.wire_tag();

/// Wire discriminant for `TargetInfo`.
pub const TARGET_INFO_TAG: u16 = Event::TargetInfo.wire_tag();

/// Tracks active target entity IDs without storing per-target life state.
#[repr(C)]
#[derive(Debug, Default)]
pub struct GraphwarTargetManager {
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    targets: HashSet<u32>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarTargetManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarTargetManager, targets) == 0x18);
};

impl GraphwarTargetManager {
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
                targets: Default::default(),
            })
        });
        manager
            .borrow_mut()
            .subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let replay = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[0], Box::new(move |_| {
            WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
        }));
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[1], Box::new(move |event| {
            WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
        }));
    }

    /// Allocate a fresh entity ID and register it as a target.
    pub fn add_new_target(&mut self) -> u32 {
        let target_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        self.add_target(target_id);
        target_id
    }

    /// Insert `target_id` into the set and emit `TargetInfo` unconditionally.
    pub fn add_target(&mut self, target_id: u32) {
        self.targets.insert(target_id);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::TargetInfo(ge::TargetInfoEvent { target_id }));
    }

    /// Iterate over registered target IDs in hash-set order.
    pub fn get_all_targets(&self) -> std::collections::hash_set::Iter<'_, u32> {
        self.targets.iter()
    }

    pub fn len(&self) -> usize {
        self.targets.len()
    }

    pub fn is_empty(&self) -> bool {
        self.targets.is_empty()
    }

    pub fn contains(&self, target_id: u32) -> bool {
        self.targets.contains(&target_id)
    }

    /// Rebroadcast `TargetInfo` for every registered target ID on a new connection.
    pub fn send_all_info_events(&mut self) {
        for target_id in &self.targets {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::TargetInfo(ge::TargetInfoEvent {
                    target_id: *target_id,
                }));
        }
    }

    /// Remove an entity ID from the target set when `EntityRemoved` arrives.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.targets.remove(&entity_id);
    }

    #[cfg(not(feature = "player-build"))]
    /// Drain queued event tags when the manager is detached for standalone unit tests.
    pub fn take_outbox(&mut self) -> Vec<Event> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut().drain_tags()
    }

    #[cfg(not(feature = "player-build"))]
    /// Number of pending events in the attached queue.
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }
}

/// End-of-turn target revival predicate evaluated by `GraphwarGameStateManager`:
/// revives all registered targets when the turn limit has not expired, both teams
/// remain alive, and the level's all-in-one-turn target reset flag is enabled.
pub fn should_reset_targets(
    turn_clamped: i32,
    team1_alive: bool,
    team2_alive: bool,
    reset_mode_flag: u8,
) -> bool {
    (turn_clamped & 1) == 0 && team1_alive && team2_alive && reset_mode_flag == 1
}

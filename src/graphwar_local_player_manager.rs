//! Local player ownership and profile request manager.
//! Tracks which `player_id` entities belong to the local connection and submits initial name, cosmetics, and campaign rank requests.

use crate::graphwar_computer_player_manager::ComputerPlayers;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_player_config::GraphwarPlayerConfig;
use crate::weak_caller::WeakCaller;
use std::cell::RefCell;
use std::rc::{Rc, Weak};

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_local_player_manager::*;

/// Tracks player entities owned by the local client connection and dispatches profile setup requests.
#[derive(Debug, Clone)]
pub struct GraphwarLocalPlayerManager {
    weak_self: Weak<RefCell<Self>>,
    queue: Rc<RefCell<GraphwarEventQueue>>,
    modules: Weak<RefCell<GraphwarModuleContainer>>,
    pub connection_id: Option<u32>,
    pub player_ids: Vec<u32>,
    pub config: Option<Rc<RefCell<GraphwarPlayerConfig>>>,
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    use std::mem::{offset_of, size_of};
    type M = GraphwarLocalPlayerManager;
    assert!(size_of::<M>() == 64);
    assert!(offset_of!(M, player_ids) == 0x00);
    assert!(offset_of!(M, connection_id) == 0x18);
    assert!(offset_of!(M, weak_self) == 0x20);
    assert!(offset_of!(M, queue) == 0x28);
    assert!(offset_of!(M, modules) == 0x30);
    assert!(offset_of!(M, config) == 0x38);
};

impl GraphwarLocalPlayerManager {
    pub fn new(
        handler: &mut GraphwarEventHandler,
        queue: Rc<RefCell<GraphwarEventQueue>>,
        modules: Weak<RefCell<GraphwarModuleContainer>>,
        config: Option<Rc<RefCell<GraphwarPlayerConfig>>>,
        #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))] level_override: Option<Box<dyn Fn() -> Option<u32>>>,
    ) -> Rc<RefCell<Self>> {
        let local = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                player_ids: Vec::new(),
                connection_id: None,
                weak_self: weak.clone(),
                queue,
                modules,
                config,
            })
        });
        local.borrow_mut().subscribe_to_events_event_handler(
            handler,
            #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
            level_override,
        );
        local
    }

    fn subscribe_to_events_event_handler(
        &mut self,
        handler: &mut GraphwarEventHandler,
        #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))] level_override: Option<Box<dyn Fn() -> Option<u32>>>,
    ) {
        let connected = self.weak_self.clone();
        handler.subscribe_to_event(
            "connected_to_server_event",
            Box::new(move |event| {
                WeakCaller::call(connected.clone(), Self::handle_connected_to_server, event);
            }),
        );
        let player = self.weak_self.clone();
        let callback = move |event: &GraphwarEvent| {
            WeakCaller::call(player.clone(), Self::handle_player_info, event);
        };
        #[cfg(all(feature = "player-build", any(not(test), feature = "standalone")))]
        let callback = Box::new(callback);
        #[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
        let callback = self.profile_callback(callback, level_override);
        handler.subscribe_to_event("player_info_event", callback);
        let removed = self.weak_self.clone();
        handler.subscribe_to_event(
            "entity_removed_event",
            Box::new(move |event| {
                WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
            }),
        );
    }

    /// Records the assigned `connection_id`, requests a new player entity, and clears any previous player IDs.
    pub fn handle_connected_to_server(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id }) = event
        else {
            panic!();
        };
        self.connection_id = Some(connection_id);
        self.queue
            .borrow_mut()
            .add_event(GraphwarEvent::NewPlayerRequest(ge::NewPlayerRequestEvent {
                connection_id,
            }));
        self.player_ids.clear();
    }

    /// Tracks newly announced players belonging to this connection and submits profile requests for the first human player.
    pub fn handle_player_info(&mut self, event: &GraphwarEvent) {
        #[cfg(feature = "gdext-bindings")]
        self.player_info(
            event,
            crate::graphwar_campaign_control::GraphwarCampaignControl::get_current_level,
        );
        #[cfg(not(feature = "gdext-bindings"))]
        self.player_info(event, || None);
    }

    fn player_info(&mut self, event: &GraphwarEvent, read: impl FnOnce() -> Option<u32>) {
        let Some(player_id) = self.record_player(event) else {
            return;
        };
        // Skip profile submission if this player entity is already registered as a computer player.
        let bots =
            GraphwarModuleContainer::get_module_wk::<ComputerPlayers>(&self.modules).unwrap();
        if bots.borrow().is_computer_player(player_id) {
            return;
        }
        self.request_profile(player_id, read);
    }

    fn record_player(&mut self, event: &GraphwarEvent) -> Option<u32> {
        let &GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id,
            connection_id,
        }) = event
        else {
            panic!();
        };
        if self.connection_id == Some(connection_id) {
            let first = self.player_ids.is_empty();
            self.player_ids.push(player_id);
            first.then_some(player_id)
        } else {
            None
        }
    }

    fn request_profile(&self, entity_id: u32, read: impl FnOnce() -> Option<u32>) {
        let Some(config) = &self.config else { return };
        self.queue
            .borrow_mut()
            .add_event(GraphwarEvent::NameRequest(ge::NameRequestEvent {
                entity_id,
                name: config.borrow().name.clone(),
            }));
        self.queue
            .borrow_mut()
            .add_event(GraphwarEvent::SkinGraphicsRequest(
                ge::SkinGraphicsRequestEvent {
                    entity_id,
                    graphics_str: config.borrow().saved_skin.clone(),
                },
            ));
        self.queue
            .borrow_mut()
            .add_event(GraphwarEvent::FaceGraphicsRequest(
                ge::FaceGraphicsRequestEvent {
                    entity_id,
                    graphics_str: config.borrow().saved_face.clone(),
                },
            ));
        self.queue
            .borrow_mut()
            .add_event(GraphwarEvent::HatGraphicsRequest(
                ge::HatGraphicsRequestEvent {
                    entity_id,
                    graphics_str: config.borrow().saved_hat.clone(),
                },
            ));
        let level = read().unwrap_or(0);
        self.queue
            .borrow_mut()
            .add_event(GraphwarEvent::RankRequest(ge::RankRequestEvent {
                entity_id,
                rank: Some(level),
            }));
    }

    /// Removes all occurrences of `entity_id` from `player_ids`.
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!();
        };
        self.player_ids.retain(|id| *id != entity_id);
    }

    /// Returns `true` if `player_id` belongs to the local client.
    pub fn is_local_player(&self, player_id: u32) -> bool {
        self.player_ids.contains(&player_id)
    }
}

#[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]
include!("../re/scaffold/graphwar_local_player_model.rs");

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_local_player_manager__inline_tests.rs"]
mod inline_tests;

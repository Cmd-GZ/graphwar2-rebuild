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

/// Event subscription descriptor for `GraphwarLocalPlayerManager`.
#[derive(Debug, Clone, Copy)]
pub struct Subscription {
    pub name: &'static str,
    pub tag: u16,
    pub handler: &'static str,
}

/// Subscriptions registered by `GraphwarLocalPlayerManager::new`.
pub const SUBSCRIPTIONS: [Subscription; 3] = [
    Subscription {
        name: "connected_to_server_event",
        tag: 7,
        handler: "handle_connected_to_server",
    },
    Subscription {
        name: "player_info_event",
        tag: 13,
        handler: "handle_player_info",
    },
    Subscription {
        name: "entity_removed_event",
        tag: 14,
        handler: "handle_entity_removed_event",
    },
];

/// Saved local player name and cosmetic identifiers.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct LocalPlayerProfile {
    pub name: String,
    pub skin: String,
    pub face: String,
    pub hat: String,
}

impl From<LocalPlayerProfile> for GraphwarPlayerConfig {
    fn from(profile: LocalPlayerProfile) -> Self {
        Self {
            name: profile.name,
            saved_skin: profile.skin.clone(),
            saved_face: profile.face.clone(),
            saved_hat: profile.hat.clone(),
            skin: profile.skin,
            face: profile.face,
            hat: profile.hat,
            ..Self::default()
        }
    }
}

/// Tracks player entities owned by the local client connection and dispatches profile setup requests.
#[repr(C)]
#[derive(Debug, Clone)]
pub struct GraphwarLocalPlayerManager {
    pub player_ids: Vec<u32>,
    pub connection_id: Option<u32>,
    weak_self: Weak<RefCell<Self>>,
    queue: Rc<RefCell<GraphwarEventQueue>>,
    modules: Weak<RefCell<GraphwarModuleContainer>>,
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

impl Default for GraphwarLocalPlayerManager {
    fn default() -> Self {
        Self::standalone(LocalPlayerProfile::default())
    }
}

impl GraphwarLocalPlayerManager {
    /// Creates an isolated instance with a private event queue for standalone tests.
    pub fn standalone(profile: LocalPlayerProfile) -> Self {
        Self {
            player_ids: Vec::new(),
            connection_id: None,
            weak_self: Weak::new(),
            queue: Rc::default(),
            modules: Weak::new(),
            config: Some(Rc::new(RefCell::new(profile.into()))),
        }
    }

    pub fn new(
        handler: &mut GraphwarEventHandler,
        queue: Rc<RefCell<GraphwarEventQueue>>,
        modules: Weak<RefCell<GraphwarModuleContainer>>,
        config: Option<Rc<RefCell<GraphwarPlayerConfig>>>,
    ) -> Rc<RefCell<Self>> {
        Self::with_level_override(handler, queue, modules, config, None)
    }

    /// Constructs a manager with an optional campaign-level reader override for offline tests.
    pub fn with_level_override(
        handler: &mut GraphwarEventHandler,
        queue: Rc<RefCell<GraphwarEventQueue>>,
        modules: Weak<RefCell<GraphwarModuleContainer>>,
        config: Option<Rc<RefCell<GraphwarPlayerConfig>>>,
        level_override: Option<Box<dyn Fn() -> Option<u32>>>,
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
        local
            .borrow_mut()
            .subscribe_to_events_event_handler(handler, level_override);
        local
    }

    fn subscribe_to_events_event_handler(
        &mut self,
        handler: &mut GraphwarEventHandler,
        level_override: Option<Box<dyn Fn() -> Option<u32>>>,
    ) {
        let connected = self.weak_self.clone();
        handler.subscribe_to_event(
            SUBSCRIPTIONS[0].name,
            Box::new(move |event| {
                WeakCaller::call(connected.clone(), Self::handle_connected_to_server, event);
            }),
        );
        let player = self.weak_self.clone();
        if let Some(read) = level_override {
            handler.subscribe_to_event(
                SUBSCRIPTIONS[1].name,
                Box::new(move |event| {
                    WeakCaller::call(
                        player.clone(),
                        |m, (ev, reader)| m.player_info(ev, reader),
                        (event, &read),
                    );
                }),
            );
        } else {
            handler.subscribe_to_event(
                SUBSCRIPTIONS[1].name,
                Box::new(move |event| {
                    WeakCaller::call(player.clone(), Self::handle_player_info, event);
                }),
            );
        }
        let removed = self.weak_self.clone();
        handler.subscribe_to_event(
            SUBSCRIPTIONS[2].name,
            Box::new(move |event| {
                WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
            }),
        );
    }

    pub fn local_profile(&self) -> LocalPlayerProfile {
        let Some(config) = &self.config else {
            return LocalPlayerProfile::default();
        };
        let config = config.borrow();
        LocalPlayerProfile {
            name: config.name.clone(),
            skin: config.saved_skin.clone(),
            face: config.saved_face.clone(),
            hat: config.saved_hat.clone(),
        }
    }

    /// Records the assigned `connection_id`, requests a new player entity, and clears any previous player IDs.
    pub fn handle_connected_to_server(&mut self, event: &GraphwarEvent) {
        let &GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id }) = event
        else {
            panic!("expected ConnectedToServer");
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
            crate::graphwar_campaign_control::LiveCampaignControl::get_current_level_from_disk,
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
            panic!("expected PlayerInfo");
        };
        if self.connection_id != Some(connection_id) {
            return None;
        }
        let first = self.player_ids.is_empty();
        self.player_ids.push(player_id);
        first.then_some(player_id)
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
            panic!("expected EntityRemoved");
        };
        self.player_ids.retain(|id| *id != entity_id);
    }

    /// Processes `PlayerInfo` on a standalone test instance without a module container.
    pub fn standalone_player_info(
        &mut self,
        event: &GraphwarEvent,
        read: impl FnOnce() -> Option<u32>,
    ) {
        assert!(self.weak_self.ptr_eq(&Weak::new()), "registered player");
        if let Some(player_id) = self.record_player(event) {
            self.request_profile(player_id, read);
        }
    }

    pub fn take_requests(&mut self) -> Vec<GraphwarEvent> {
        assert!(self.weak_self.ptr_eq(&Weak::new()), "shared player queue");
        self.queue.borrow_mut().drain_entries()
    }

    pub fn outbox_len(&self) -> usize {
        self.queue.borrow().len()
    }

    /// Returns `true` if `player_id` belongs to the local client.
    pub fn is_local_player(&self, player_id: u32) -> bool {
        self.player_ids.contains(&player_id)
    }

    /// Returns the first registered local `player_id`, if any.
    pub fn my_player_id(&self) -> Option<u32> {
        self.player_ids.first().copied()
    }

    /// Returns `true` once `ConnectedToServer` has recorded a `connection_id`.
    pub fn is_connected(&self) -> bool {
        self.connection_id.is_some()
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_local_player_manager__inline_tests.rs"]
mod inline_tests;

// Isolated profiles and campaign-level readers for offline tests.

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
        let mut queue = self.queue.borrow_mut();
        std::iter::from_fn(|| queue.get_event()).collect()
    }

    pub fn outbox_len(&self) -> usize {
        self.queue.borrow().len()
    }

    /// Returns the first registered local `player_id`, if any.
    pub fn my_player_id(&self) -> Option<u32> {
        self.player_ids.first().copied()
    }

    /// Returns `true` once `ConnectedToServer` has recorded a `connection_id`.
    pub fn is_connected(&self) -> bool {
        self.connection_id.is_some()
    }

    fn profile_callback(
        &self,
        direct: impl FnMut(&GraphwarEvent) + 'static,
        level_override: Option<Box<dyn Fn() -> Option<u32>>>,
    ) -> Box<dyn FnMut(&GraphwarEvent)> {
        let Some(read) = level_override else {
            return Box::new(direct);
        };
        let player = self.weak_self.clone();
        Box::new(move |event| {
            WeakCaller::call(
                player.clone(),
                |m, (ev, reader)| m.player_info(ev, reader),
                (event, &read),
            );
        })
    }
}

// Transport overrides for standalone clients and session diagnostics.

impl GraphwarBackend {
    /// Returns `(subscription_id, event_name)` pairs sorted by ID for inspection.
    pub fn subscription_names(&self) -> Vec<(u32, String)> {
        let mut names = self
            .subscriptions
            .borrow()
            .iter()
            .map(|(&id, (name, _))| (id, name.clone()))
            .collect::<Vec<_>>();
        names.sort_unstable_by_key(|v| v.0);
        names
    }

    /// Returns `true` if a game client is currently installed.
    pub fn has_client(&self) -> bool {
        self.client.is_some()
    }

    /// Returns `true` if both a game client and a replay player are currently installed.
    pub fn is_replay_active(&self) -> bool {
        self.client.is_some() && self.replay.is_some()
    }

    #[cfg(feature = "gdext-bindings")]
    pub(crate) fn network_client(
        addr: std::net::SocketAddr,
        config: Rc<RefCell<GraphwarPlayerConfig>>,
    ) -> GraphwarGameClient {
        let mut client = GraphwarGameClient::new(addr, Some(config));
        client.start_game_recorder();
        client.connect();
        client
    }

    pub(crate) fn try_local_client(
        &mut self,
        connect: impl FnOnce(
            std::net::SocketAddr,
            Rc<RefCell<GraphwarPlayerConfig>>,
        ) -> GraphwarGameClient,
    ) -> bool {
        let mut started = false;
        self.start_client_to_local_server(|addr, config| {
            let client = connect(addr, config);
            started = true;
            client
        });
        started
    }
}

#[cfg(not(feature = "player-build"))]
impl GraphwarBackend {
    pub fn is_live_broker_connected(&self) -> bool {
        self.broker.as_ref().is_some_and(|h| h.is_live_connected())
    }

    fn offline_client(
        addr: std::net::SocketAddr,
        config: Rc<RefCell<GraphwarPlayerConfig>>,
    ) -> GraphwarGameClient {
        let mut client = GraphwarGameClient::new(addr, Some(config));
        client.start_game_recorder();
        client
    }

    /// Exercise local installation without starting a TCP thread.
    pub fn connect_local_server(&mut self) -> bool {
        self.try_local_client(Self::offline_client)
    }

    /// Exercise remote installation without starting a TCP thread.
    pub fn connect_remote_server(&mut self, addr: &std::net::SocketAddr) {
        self.start_client_to_remote_server(*addr, Self::offline_client)
    }
}

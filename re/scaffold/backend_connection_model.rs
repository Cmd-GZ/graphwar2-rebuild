// Transport overrides for standalone clients and session diagnostics.

impl GraphwarBackend {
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

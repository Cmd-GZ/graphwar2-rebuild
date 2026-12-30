    use super::*;

    #[test]
    fn start_client_to_replay_installs_an_offline_client_with_shared_config() {
        let mut b = GraphwarBackend::default();
        b.start_client_to_replay(Vec::new(), |_| ());
        let client = b.client.as_ref().expect("replay client installed");
        assert!(b.replay.is_some(), "replay player installed");
        let conn = client.get_module::<crate::graphwar_client_connection_handler::GraphwarClientConnectionHandler<std::net::TcpStream>>();
        let addr = conn.borrow().addr;
        assert_eq!(addr, "[::1]:0".parse::<std::net::SocketAddr>().unwrap());
        let std::net::SocketAddr::V6(loopback) = addr else {
            panic!("expected IPv6 for a replay client");
        };
        assert_eq!(loopback.ip().octets()[15], 1, "IPv6 环回 ::1（0x19d440）");
        assert_eq!(loopback.port(), 0, "端口（0x514f38）");
        assert_eq!(Rc::strong_count(&b.player_config), 2, "0x514f4f + 0x5178d6");
    }

    #[test]
    fn start_client_to_replay_drops_old_live_player() {
        let mut b = GraphwarBackend::default();
        b.start_client_to_replay(Vec::new(), |_| ());
        let old = Rc::downgrade(&b.client.as_ref().unwrap().modules);
        b.replay.as_mut().unwrap().checkpoints.push(919);
        b.start_client_to_replay(Vec::new(), |_| {
            assert!(old.upgrade().is_none(), "replaced client registry survived");
        });
        assert!(b.replay.as_ref().unwrap().checkpoints.is_empty());
        assert_eq!(Rc::strong_count(&b.player_config), 2);
    }

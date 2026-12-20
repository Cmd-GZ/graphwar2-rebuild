    use super::*;

    #[test]
    fn start_client_to_replay_installs_an_offline_client_with_shared_config() {
        let mut b = GraphwarBackend::default();
        b.start_client_to_replay(Vec::new(), |_| {
            crate::graphwar_replay_player::NoInjectTarget
        });
        let client = b.client.as_ref().expect("replay client installed");
        assert!(b.replay.is_some(), "replay player installed");
        let conn = client.get_module::<crate::graphwar_client_connection_handler::GraphwarClientConnectionHandler<std::net::TcpStream>>();
        assert_eq!(
            conn.borrow().addr,
            std::net::SocketAddr::from((std::net::Ipv6Addr::from(REPLAY_CLIENT_ADDR.0), REPLAY_CLIENT_ADDR.1))
        );
        assert_eq!(
            REPLAY_CLIENT_ADDR.0[15], 1,
            "IPv6 环回 ::1（0x19d440 的 16 字节）"
        );
        assert_eq!(
            REPLAY_CLIENT_ADDR.1, 0,
            "端口 0（0x514f38 的 qword 0 覆盖出来）"
        );
        assert_eq!(Rc::strong_count(&b.player_config), 2, "0x514f4f + 0x5178d6");
    }

    #[test]
    fn start_client_to_replay_drops_old_live_player() {
        let mut b = GraphwarBackend::default();
        let target = |_| crate::graphwar_replay_player::NoInjectTarget;
        b.start_client_to_replay(Vec::new(), target);
        let old = Rc::downgrade(&b.client.as_ref().unwrap().modules);
        b.replay.as_mut().unwrap().checkpoints.push(919);
        b.start_client_to_replay(Vec::new(), |_| {
            assert!(old.upgrade().is_none(), "replaced client registry survived");
            crate::graphwar_replay_player::NoInjectTarget
        });
        assert!(b.replay.as_ref().unwrap().checkpoints.is_empty());
        assert_eq!(Rc::strong_count(&b.player_config), 2);
    }

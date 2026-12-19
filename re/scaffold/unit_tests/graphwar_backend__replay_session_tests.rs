    use super::*;

    #[test]
    fn start_client_to_replay_installs_in_binary_order() {
        let mut b = GraphwarBackend::default();
        let steps = b.start_client_to_replay(Vec::new(), |_| {
            crate::graphwar_replay_player::NoInjectTarget
        });
        assert_eq!(
            steps,
            vec![
                ReplayStartStep::NewClient,
                ReplayStartStep::NewReplayPlayer,
                ReplayStartStep::InstallClient,
                ReplayStartStep::InstallPlayer,
                ReplayStartStep::Resubscribe,
                ReplayStartStep::GoToNextCheckpoint,
            ],
            "第一次进入时播放器槽为空，跳过 DropOldPlayer"
        );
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
        b.replay = Some(crate::graphwar_replay_player::GraphwarReplayPlayer::default());
        let steps = b.start_client_to_replay(Vec::new(), |_| {
            crate::graphwar_replay_player::NoInjectTarget
        });
        assert_eq!(
            steps[2..5],
            [
                ReplayStartStep::InstallClient,
                ReplayStartStep::DropOldPlayer,
                ReplayStartStep::InstallPlayer,
            ],
            "0x514fe8 判据"
        );
    }

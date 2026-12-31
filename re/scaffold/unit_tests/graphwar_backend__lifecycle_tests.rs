    //! 槽位与客户端生命周期。服务端线程和通道见 tests/server_lifetime_truth.rs。
    //!
    //! **期望值来源**：全部来自 arm64 反汇编里读出来的**分支条件与调用点顺序**
    //! （`llvm-objdump -d --start-address=0x406b4c --stop-address=0x406d3c <arm64 so>`），
    //! **不来自**我方实现的输出（AGENTS.md §0.5）。
    use super::*;
    use crate::_scaffold::re_meta::graphwar_backend::{PLAYER_SLOT_EMPTY, SERVER_SLOT_EMPTY};

    /// `0x406be8 mov w8,#0x2` / `0x406c48 mov w8,#0x4`：两个槽的"空"判别字。
    /// 契约断言（不含语义）：钉住常量与指令立即数的对应关系。
    #[test]
    fn empty_slot_tags_match_the_instruction_immediates() {
        assert_eq!(PLAYER_SLOT_EMPTY, 2, "0x406be8 mov w8,#0x2；0x406bd4 cmp x8,#0x2");
        assert_eq!(SERVER_SLOT_EMPTY, 4, "0x406c48 mov w8,#0x4；0x406c20 cmp x8,#0x4");
    }

    /// `stop_client`：客户端那段是**有才拆**；播放器那段按判别字 2 决定 drop。
    #[test]
    fn stop_client_disconnects_then_clears_both_slots() {
        use crate::graphwar_client_connection_handler::{
            ConnectionState, GraphwarClientConnectionHandler,
        };
        use std::net::TcpStream;

        let mut b = GraphwarBackend::default();
        let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let modules = Rc::downgrade(&client.modules);
        let conn = client.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
        *conn.borrow().connection_state.lock().unwrap() = ConnectionState::Connected;
        b.client = Some(client);
        b.replay = Some(crate::graphwar_replay_player::GraphwarReplayPlayer::default());
        b.stop_client();
        assert_eq!(conn.borrow().get_connection_state(), ConnectionState::Disconnected);
        assert!(modules.upgrade().is_none(), "client modules released");
        assert!(b.client.is_none(), "0x406bd0 str xzr,[x19,#0x1e0]");
        assert!(b.replay.is_none(), "0x406be8");

        // ② 客户端为空：跳过前两步；播放器槽已经是 2 ⇒ 连 drop 也不做
        b.stop_client();
        assert!(b.client.is_none());
        assert!(b.replay.is_none());
    }

    #[test]
    #[cfg(target_pointer_width = "64")]
    fn inline_backend_slots_match_native_image() {
        use std::mem::{offset_of, size_of};
        assert_eq!(size_of::<Option<GraphwarGameServer>>(), 0x80);
        assert_eq!(offset_of!(GraphwarBackend, replay), 0);
        assert_eq!(offset_of!(GraphwarBackend, server), 0x60);
        assert_eq!(offset_of!(GraphwarBackend, function_text), 0xe0);
        assert_eq!(offset_of!(GraphwarBackend, room_name), 0xf8);
        assert_eq!(offset_of!(GraphwarBackend, lan_broadcaster), 0x110);
        // PE 0x12fed7, 0x12ff12..0x12ff3d. Exact native layout (0 B delta).
        let (config, subscriptions, client, broker, end) = if cfg!(windows) {
            (0x1d8, 0x1e0, 0x1e8, 0x230, 0x268)
        } else {
            (0x1d0, 0x1d8, 0x1e0, 0x228, 0x260)
        };
        assert_eq!(offset_of!(GraphwarBackend, player_config), config);
        assert_eq!(offset_of!(GraphwarBackend, subscriptions), subscriptions);
        assert_eq!(offset_of!(GraphwarBackend, client), client);
        assert_eq!(offset_of!(GraphwarBackend, broker), broker);
        assert_eq!(size_of::<GraphwarBackend>(), end);
    }
    #[test]
    fn subscription_layout_and_ownership() {
        use std::mem::{offset_of, size_of};
        assert_eq!(size_of::<(u32, Subscription)>(), 48);
        assert_eq!(size_of::<(Subscriptions, u32)>(), 16);
        assert_eq!(size_of::<Option<GraphwarGameClient>>(), 72);
        assert_eq!(
            offset_of!(GraphwarBackend, client),
            offset_of!(GraphwarBackend, player_config) + 16
        );
        let mut b = GraphwarBackend::default();
        b.subscribe_to_event("tick_event", Box::new(|_| {}));
        assert!(!b.has_client());
        assert_eq!(b.subscriptions.borrow().len(), 1);
        assert_eq!(Rc::strong_count(&b.subscriptions), 1);
        b.client = Some(GraphwarGameClient::new(
            (std::net::Ipv6Addr::LOCALHOST, 0).into(),
            Some(b.player_config.clone()),
        ));
        let ticks = |b: &GraphwarBackend| {
            b.client.as_ref().unwrap().event_handler.subscriber_count("tick_event")
        };
        let initial = ticks(&b);
        b.resubscribe_to_events();
        assert_eq!(ticks(&b), initial + 1);
        b.subscribe_to_event("tick_event", Box::new(|_| {}));
        assert_eq!(ticks(&b), initial + 2);
        assert_eq!(Rc::strong_count(&b.subscriptions), 3);
        b.resubscribe_to_events();
        assert_eq!(ticks(&b), initial + 4);
        assert_eq!(Rc::strong_count(&b.subscriptions), 5);
        b.stop_client();
        assert_eq!(Rc::strong_count(&b.subscriptions), 1);
        assert_eq!(Rc::strong_count(&b.player_config), 1);
        assert_eq!(b.subscriptions.borrow().len(), 2);
        let registered = b.subscription_names();
        b.resubscribe_to_events();
        assert!(!b.has_client());
        assert_eq!(Rc::strong_count(&b.subscriptions), 1);
        GraphwarBackend::subscribe_to_event_with_id(
            Rc::clone(&b.subscriptions), None, "tick_event", 999,
        );
        assert_eq!(b.subscription_names(), registered);
        assert_eq!(Rc::strong_count(&b.subscriptions), 1);
    }

    #[test]
    #[should_panic(expected = "already mutably borrowed")]
    fn resubscribe_borrows_even_without_a_client_or_entries() {
        let mut b = GraphwarBackend::default();
        let table = Rc::clone(&b.subscriptions);
        let _writer = table.borrow_mut();
        b.resubscribe_to_events();
    }

    #[test]
    fn proxy_holds_mutable_borrow_through_user_callback() {
        let mut b = GraphwarBackend::default();
        let weak = Rc::downgrade(&b.subscriptions);
        let hits = Rc::new(std::cell::Cell::new(0));
        let results = hits.clone();
        let callback: Box<dyn FnMut(&GraphwarEvent)> = Box::new(move |_| {
            assert!(weak.upgrade().unwrap().try_borrow().is_err());
            results.set(results.get() + 1);
        });
        let capture = std::ptr::from_ref(callback.as_ref());
        b.subscribe_to_event("tick_event", callback);
        {
            let table = b.subscriptions.borrow();
            let (_, stored) = table.values().next().unwrap();
            assert!(std::ptr::eq(capture, stored.as_ref()));
        }
        b.start_client_to_replay(vec![], |_| ());
        let client = b.client.as_mut().unwrap();
        client.tick();
        client.event_handler.process_events();
        assert_eq!(hits.get(), 1);
        assert!(b.subscriptions.try_borrow_mut().is_ok());
    }

    #[test]
    fn unknown_name_panics_only_when_attaching_a_client() {
        let mut b = GraphwarBackend::default();
        b.subscribe_to_event("unknown_event", Box::new(|_| {}));
        b.resubscribe_to_events();
        assert!(!b.has_client());
        assert_eq!(b.subscriptions.borrow().len(), 1);
        let err = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            b.start_client_to_replay(vec![], |_| ());
        }))
        .expect_err("attaching the unknown event should panic");
        assert_eq!(err.downcast_ref::<&str>(), Some(&"explicit panic"));
    }

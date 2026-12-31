    use super::*;
    use crate::_scaffold::re_meta::graphwar_game_client::{
        CONN_FACADE_ANCHORS, CONN_FACADE_TARGETS, CONN_FACADE_VIRTUAL_SLOTS,
        FN_GAMECLIENT_CONNECT, FN_GAMECLIENT_DISCONNECT, FN_GET_CONNECTION_HANDLER,
    };

    #[test]
    fn conn_facade_anchor_table_is_self_consistent() {
        assert_eq!(CONN_FACADE_ANCHORS.len(), 2);
        for (va, lo, hi, size, name) in CONN_FACADE_ANCHORS {
            assert_eq!(va, lo, "{name}");
            assert_eq!(hi - lo, *size as u64, "{name}");
            assert_eq!(*size, 0xdb, "{name}：两条都是 0xdb = 219 字节");
        }
        assert_ne!(CONN_FACADE_ANCHORS[0].0, CONN_FACADE_ANCHORS[1].0);
    }

    /// 两条门面各自**只**调一跳（`0x5183c7` / `0x5163c7`；别处没有内层调用）。
    #[test]
    fn each_facade_calls_exactly_one_inner_method() {
        assert_eq!(CONN_FACADE_TARGETS.len(), 2);
        for (_, target, _) in CONN_FACADE_TARGETS {
            assert!(*target == 0x45_a340 || *target == 0x45_92d0);
        }
        let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let handler = client
            .modules
            .borrow()
            .get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>()
            .unwrap();
        *handler.borrow().connection_state.lock().unwrap() =
            crate::graphwar_client_connection_handler::ConnectionState::Connected;
        client.disconnect();
        assert_eq!(
            handler.borrow().get_connection_state(),
            crate::graphwar_client_connection_handler::ConnectionState::Disconnected
        );
    }

    /// 虚表槽：`connect` 2 个引用点、`disconnect` 4 个引用点（`addr_probe.py callers`）。
    #[test]
    fn virtual_slot_usage_counts_match_the_binary() {
        assert_eq!(CONN_FACADE_VIRTUAL_SLOTS[0].2.len(), 2);
        assert_eq!(CONN_FACADE_VIRTUAL_SLOTS[1].2.len(), 4);
        assert_eq!(CONN_FACADE_VIRTUAL_SLOTS[0].1, 0x9b_c460);
        assert_eq!(CONN_FACADE_VIRTUAL_SLOTS[1].1, 0x9b_a958);
    }

    /// `0x5183a7` / `0x5163a7`：容器里没有这个模块 ⇒ `unwrap()` panic。
    #[test]
    #[should_panic(expected = "None")]
    fn missing_module_panics_like_the_original_unwrap() {
        let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        *client.modules.borrow_mut() = GraphwarModuleContainer::new();
        client.connect();
    }

    #[test]
    fn handler_borrow_conflicts_come_from_refcell_in_both_directions() {
        let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let handler = client
            .modules
            .borrow()
            .get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>()
            .unwrap();
        let conflict = |operation: fn(&GraphwarGameClient)| {
            let err = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| operation(&client)))
                .expect_err("the connection handler is borrowed");
            let text = err.downcast_ref::<String>().map(String::as_str)
                .or_else(|| err.downcast_ref::<&str>().copied()).unwrap();
            assert!(text.contains("already borrowed"), "{text}");
        };
        for op in [GraphwarGameClient::connect, GraphwarGameClient::disconnect] {
            let held = handler.borrow();
            conflict(op);
            drop(held);
            let _held = handler.borrow_mut();
            conflict(op);
        }
    }

    /// 取模块的地址 = `docs/02` §22.3 表里 `GraphwarClientConnectionHandler` 的 x86 `get`。
    #[test]
    fn connection_handler_getter_address_matches_the_module_table() {
        assert_eq!(FN_GET_CONNECTION_HANDLER, 0x46_b180);
        assert_eq!(FN_GAMECLIENT_CONNECT - FN_GAMECLIENT_DISCONNECT, 0x1f_b0);
    }

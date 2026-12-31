    use super::*;
    use crate::_scaffold::re_meta::graphwar_game_server::THREAD_NAME_PREFIX;

    /// 线程名与 `.rodata` 字面量：`Some(id)` ⇒ `room-{id}`；`None` ⇒ `room-auto`。
    #[test]
    fn thread_name_matches_the_rodata_literals() {
        assert_eq!(GraphwarGameServer::thread_name(None), "room-auto");
        assert_eq!(GraphwarGameServer::thread_name(Some(7)), "room-7");
        assert_eq!(GraphwarGameServer::thread_name(Some(0)), "room-0");
        for port in [0, 9, 10, 99, 100, 999, 1000, 9999, 10000, u16::MAX] {
            let name = GraphwarGameServer::thread_name(Some(port));
            assert_eq!(name, format!("{THREAD_NAME_PREFIX}{port}"));
        }
        assert_eq!(AUTO_THREAD_NAME.len(), 9);
        assert_eq!(THREAD_NAME_PREFIX, "room-");
        assert_eq!(SPAWN_FAILED_MSG.len(), 34);
    }

    #[test]
    fn stop_joins_even_after_a_failed_send_and_does_not_rethrow_a_panic() {
        let mut server = GraphwarGameServer::new(None, false);
        let (tx, rx) = mpsc::channel();
        server.start_on(move |channels| {
            drop(channels);
            tx.send(()).unwrap();
            panic!("worker failure");
        });
        rx.recv().unwrap();
        server.stop();
        assert!(server.thread.is_none());
        server.stop();
    }

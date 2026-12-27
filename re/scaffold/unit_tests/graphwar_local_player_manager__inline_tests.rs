    use super::*;

    /// `new` 的三条订阅在代码侧落地（顺序 = `0x5179d4` / `0x517a27` / `0x517a77`）。
    #[test]
    fn new_registers_the_three_subscriptions() {
        let mut handler = GraphwarEventHandler::default();
        let m = GraphwarLocalPlayerManager::new(&mut handler, Rc::default(), Weak::new(), None, None);
        assert_eq!(Rc::weak_count(&m), 4);
        assert_eq!(std::mem::size_of::<GraphwarLocalPlayerManager>(), 64);
        for name in [
            "connected_to_server_event",
            "player_info_event",
            "entity_removed_event",
        ] {
            assert_eq!(handler.subscriber_count(name), 1);
        }
        assert_eq!(m.borrow().outbox_len(), 0);
    }

    #[test]
    fn wrong_tag_panics_before_any_write() {
        use std::panic::{catch_unwind, AssertUnwindSafe};
        for callback in [
            GraphwarLocalPlayerManager::handle_connected_to_server,
            GraphwarLocalPlayerManager::handle_player_info,
            GraphwarLocalPlayerManager::handle_entity_removed_event,
        ] {
            let mut m = GraphwarLocalPlayerManager::default();
            m.connection_id = Some(42);
            m.player_ids = vec![42, 17, 42];
            let panic = catch_unwind(AssertUnwindSafe(|| {
                callback(&mut m, &GraphwarEvent::TickRequest(ge::TickRequestEvent {}))
            }))
            .unwrap_err();
            assert_eq!(panic.downcast_ref::<&str>(), Some(&"explicit panic"));
            assert_eq!(m.player_ids, [42, 17, 42]);
            assert_eq!(m.connection_id, Some(42));
            assert_eq!(m.outbox_len(), 0);
        }
    }

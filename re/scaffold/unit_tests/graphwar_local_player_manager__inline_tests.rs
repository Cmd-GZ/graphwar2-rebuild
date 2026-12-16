    use super::*;

    /// `new` 的三条订阅在代码侧落地（顺序 = `0x5179d4` / `0x517a27` / `0x517a77`）。
    #[test]
    fn new_registers_the_three_subscriptions() {
        let mut handler = GraphwarEventHandler::default();
        let m = GraphwarLocalPlayerManager::new(&mut handler, Rc::default(), Weak::new(), None);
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
            assert!(catch_unwind(AssertUnwindSafe(|| callback(
                &mut m,
                &GraphwarEvent::TickRequest(ge::TickRequestEvent {})
            )))
            .is_err());
            assert!(m.player_ids.is_empty());
            assert!(!m.is_connected());
            assert_eq!(m.outbox_len(), 0);
        }
    }

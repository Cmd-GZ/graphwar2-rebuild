    use super::*;
    use crate::graphwar_module_container::GraphwarModuleContainer;
    use crate::_scaffold::remote::ModuleContainerClientRemoteHost;

    fn table() -> (Rc<RefCell<GraphwarModuleContainer>>, Rc<RefCell<GraphwarPlayerManager>>) {
        let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let players = Rc::new(RefCell::new(GraphwarPlayerManager::default()));
        modules.borrow_mut().add_module(players.clone());
        (modules, players)
    }

    #[test]
    fn absent_or_borrowed_player_manager_follows_the_original_failure_paths() {
        use std::panic::{catch_unwind, AssertUnwindSafe};
        let empty = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let (modules, players) = table();
        let weak = Rc::downgrade(&modules);
        let held = players.borrow_mut();
        for unavailable in [Weak::new(), Rc::downgrade(&empty), weak.clone()] {
            assert!(catch_unwind(AssertUnwindSafe(|| {
                GraphwarRemoteEventHandler::is_leader(&unavailable, 1)
            }))
            .is_err());
        }
        drop(held);
        let read = players.borrow();
        assert!(!GraphwarRemoteEventHandler::is_leader(&weak, 1));
        drop(read);
        assert!(players.try_borrow_mut().is_ok());
        assert_eq!(Rc::strong_count(&players), 2);
        assert_eq!(Rc::strong_count(&modules), 1);
        drop(modules);
        assert!(
            catch_unwind(AssertUnwindSafe(|| { GraphwarRemoteEventHandler::is_leader(&weak, 1) })).is_err()
        );
    }

    /// 空表：**恒 false** —— 这是原版 `test r14,r14 / setne cl`（x86 `0x3e5a20`）那一条，
    /// arm64 同一条是 `cmp x20,#0` + `ccmp w21,w19,#0,ne` + `cset w0,eq`。
    #[test]
    fn an_empty_player_table_has_no_leader() {
        let (modules, _) = table();
        let weak = Rc::downgrade(&modules);
        for conn in [0u32, 1, 7, u32::MAX] {
            assert!(!GraphwarRemoteEventHandler::is_leader(&weak, conn), "conn = {conn}");
        }
    }

    /// 单人局：那个人就是 leader（`cmovb` 的初值就是第一个命中的槽）。
    #[test]
    fn a_single_player_is_the_leader() {
        let (modules, mgr) = table();
        let weak = Rc::downgrade(&modules);
        mgr.borrow_mut().add_player(233, 7042);
        assert!(GraphwarRemoteEventHandler::is_leader(&weak, 7042));
        assert!(!GraphwarRemoteEventHandler::is_leader(&weak, 7041));
        assert!(!GraphwarRemoteEventHandler::is_leader(&weak, 7043));
        let _ = mgr.borrow_mut().take_outbox();
    }

    /// 多人局：**只有连接 id 最小的那个是 leader**（`0x3e59dd cmovb` 的取小）。
    ///
    /// 注意入参是 **connection_id（表的 value）**，不是 player_id（表的 key）：
    /// 桶里取的是第 2 个 u32（x86 `[r8-4]`），而表的 (key,value) 次序已在
    /// `src/graphwar_player_manager.rs` 复原为 `(player_id, connection_id)`。
    #[test]
    fn only_the_smallest_connection_id_is_the_leader() {
        let (modules, mgr) = table();
        let weak = Rc::downgrade(&modules);
        mgr.borrow_mut().add_player(233, 704); // player 233 → conn 704
        mgr.borrow_mut().add_player(11, 5);
        mgr.borrow_mut().add_player(7, 900);
        let _ = mgr.borrow_mut().take_outbox();
        // 最小值 5 那条
        assert!(GraphwarRemoteEventHandler::is_leader(&weak, 5));
        // 其它连接都不是（即使是别的玩家自己的 connection_id）
        for conn in [704u32, 900, 4, 6, 901] {
            assert!(!GraphwarRemoteEventHandler::is_leader(&weak, conn), "conn = {conn}");
        }
        // 反面对照：把 player_id 当入参也不行（704 是 conn 但也可能是别人的 player id 量级）
        mgr.borrow_mut().add_player(704, 3); // 现在最小 conn = 3
        let _ = mgr.borrow_mut().take_outbox();
        assert!(GraphwarRemoteEventHandler::is_leader(&weak, 3));
        assert!(!GraphwarRemoteEventHandler::is_leader(&weak, 5), "被 3 顶掉了");
        assert!(!GraphwarRemoteEventHandler::is_leader(&weak, 704), "704 是 player id 不是最小 conn");
    }

    /// 使用同一个玩家表和队列，交叉核对 0x3e59dd 与 0x47572c 两处 min 扫描。
    #[test]
    fn agrees_with_request_remove_player_min_scan() {
        use crate::_scaffold::events::Event;
        let (modules, host) = ModuleContainerClientRemoteHost::with_default_modules();
        let players = modules.borrow().get_module::<crate::graphwar_player_manager::GraphwarPlayerManager>().unwrap();
        let weak = Rc::downgrade(&modules);
        for (id, conn) in [(1, 10), (2, 20), (3, 30), (4, 10)] {
            players.borrow_mut().add_player(id, conn);
        }
        let gsm = host.game_state_manager();
        host.event_queue().borrow_mut().clear();
        for (id, conn) in [(1, 10), (2, 20), (4, 10)] {
            let leader = GraphwarRemoteEventHandler::is_leader(&weak, conn);
            assert_eq!(leader, conn == 10);
            gsm.borrow_mut().request_remove_player(id);
            let mut tags = host.event_queue().borrow_mut().drain_tags();
            assert_eq!(tags.pop(), Some(Event::EntityRemoved));
            if !leader {
                assert_eq!(tags.pop(), Some(Event::BanConnectionRequest));
            }
            assert!(tags.is_empty());
        }
    }

    use super::*;
    use crate::graphwar_event::Event;
    fn match_new() -> GraphwarGameStateManager {
        GraphwarGameStateManager {
            game_name: "gw2".into(),
            state: GameState::Setup,
            ..Default::default()
        }
    }

    #[test]
    fn remove_all_players_emits_one_entity_removed_per_player() {
        let container = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let players = Rc::new(RefCell::new(GraphwarPlayerManager::default()));
        container.borrow_mut().add_module(players.clone());
        let mut state = match_new();
        state.modules = Rc::downgrade(&container);
        let queue = state.event_queue.clone();
        // 0x473857. With no keys there is no attempt to borrow the queue.
        let held = queue.borrow();
        state.remove_all_players();
        assert!(held.is_empty());
        assert!(state.removed_entities.is_empty());
        drop(held);

        for (id, owner) in [(10, 100), (20, 50), (30, 200)] {
            players.borrow_mut().add_player(id, owner);
        }
        let shared = players.borrow();
        let ids: Vec<_> = shared.get_all_players().copied().collect();
        state.remove_all_players();
        assert_eq!(state.removed_entities, ids);
        assert_eq!(state.take_outbox(), vec![Event::EntityRemoved; 3]);
    }

    #[test]
    fn remove_all_players_stops_at_the_first_failed_lookup_or_borrow() {
        use std::panic::{catch_unwind, AssertUnwindSafe};

        let mut state = match_new();
        let fails = |m: &mut GraphwarGameStateManager| {
            assert!(catch_unwind(AssertUnwindSafe(|| m.remove_all_players())).is_err());
        };
        fails(&mut state);
        let container = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let players = Rc::new(RefCell::new(GraphwarPlayerManager::default()));
        container.borrow_mut().add_module(players.clone());
        state.modules = Rc::downgrade(&container);
        let exclusive = players.borrow_mut();
        fails(&mut state);
        assert!(state.removed_entities.is_empty());
        drop(exclusive);

        // 0x4738a4 precedes the queue guard at 0x4738b2.
        players.borrow_mut().add_player(1234, 89);
        let queue = state.event_queue.clone();
        let held = queue.borrow();
        fails(&mut state);
        assert_eq!(state.removed_entities, [1234]);
        assert!(held.is_empty());
    }

    /// `remove_soldier_from_player`（`0x476830`）：**只播最后一条**，且收集为空时一条不发。
    ///
    /// 期望值来源：
    /// * `0x4768e3 ebp = [r14 + rax*4 - 4]` ⇒ 取**末**元素（不是第一个、不是全部）；
    /// * `0x4768d9 test rax,rax / je 0x476958` ⇒ 收集长度 0 时整段跳过；
    /// * `0x476948` 只有**一处** `add_event`（`call [slot 0x9bac80]`），中间无循环
    ///   （`0x4768d0`–`0x476953` 是直线代码）⇒ 报文条数 ≤ 1。
    #[test]
    fn remove_soldier_from_player_emits_only_the_last_owned_soldier() {
        use crate::graphwar_game_client::GraphwarGameClient;
        let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let mods = client.modules.borrow();
        let gsm = mods.get_module::<GraphwarGameStateManager>().unwrap();
        let soldiers = mods.get_module::<GraphwarSoldierManager>().unwrap();
        drop(mods);
        let mut m = gsm.borrow_mut();
        let mut st = soldiers.borrow_mut();
        st.set_silent(10, 7);
        st.set_silent(20, 7);
        st.set_silent(30, 8);
        let last = st.get_all_soldiers().copied().filter(|&sid| sid != 30).last().unwrap();
        drop(st);
        let drain = || client.event_queue.borrow_mut().drain_tags();
        drain();
        m.remove_soldier_from_player(7);
        assert_eq!(m.removed_entities, [last]);
        assert_eq!(drain(), [Event::EntityRemoved]);
        m.remove_soldier_from_player(8);
        assert_eq!(m.removed_entities, [last, 30]);
        assert_eq!(drain(), [Event::EntityRemoved]);
        m.remove_soldier_from_player(9);
        assert_eq!(m.removed_entities, [last, 30]);
        assert!(drain().is_empty());
    }

    /// `set_player_num_soldiers`（`0x476320`）：闸门是**状态 1 = Setup**，两个方向都要对。
    ///
    /// 期望值来源：`0x47632e cmpb $0x1,[rdi+0x120] / jne 0x476453` ⇒ 非 Setup 直接 ret；
    /// `0x4763fb cmp r12,r15 / jae` + `0x476403 r13 = want - have` ⇒ 加的次数 = `want − have`；
    /// `0x476421 sub r12,r15 / jbe` ⇒ 删的次数 = `have − want`。
    #[test]
    fn set_player_num_soldiers_is_setup_gated_and_counts_both_directions() {
        use crate::graphwar_game_client::GraphwarGameClient;
        let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        client.event_handler.process_events();
        let mods = client.modules.borrow();
        let gsm = mods.get_module::<GraphwarGameStateManager>().unwrap();
        let soldiers = mods.get_module::<GraphwarSoldierManager>().unwrap();
        drop(mods);
        let _ids = crate::_scaffold::id_probe::IdProbe::install(70);
        gsm.borrow_mut().set_state(GameState::Setup);
        let mut m = gsm.borrow_mut();
        let drain = || client.event_queue.borrow_mut().drain_tags();
        drain();
        let pair = [Event::SoldierInfo, Event::EntityEffectInfo];
        m.set_player_num_soldiers(7, 2);
        assert_eq!(drain(), pair.repeat(2));
        m.set_player_num_soldiers(7, 5);
        assert_eq!(drain(), pair.repeat(3));
        assert_eq!(soldiers.borrow().get_soldiers_from_owner(7).len(), 5);
        m.set_player_num_soldiers(7, 5);
        assert!(drain().is_empty());
        let last = soldiers.borrow().get_all_soldiers().copied().last().unwrap();
        m.set_player_num_soldiers(7, 4);
        assert_eq!(drain(), [Event::EntityRemoved]);
        assert_eq!(m.removed_entities, [last]);

        // 借用冲突可以捕捉非 Setup 时过早读取士兵表。
        let _guard = soldiers.borrow_mut();
        for phase in GameState::VARIANTS {
            if phase != GameState::Setup {
                m.state = phase;
                m.set_player_num_soldiers(7, 9);
                assert!(drain().is_empty());
                assert_eq!(m.removed_entities, [last]);
            }
        }
    }

    /// `request_remove_player`（`0x475590`）：tag 72 只在"找到 ∧ 不是 leader"时发，
    /// tag 14 **无条件**发。
    ///
    /// 期望值来源：
    /// * `0x475764 test dl,cl / je 0x4757a8` ⇒ 72 是**条件**发的（dl = 找到，cl = conn ≠ min）；
    /// * `0x47572c cmovb` 扫的是**最小值** ⇒ leader = 连接 id 最小者；
    /// * `0x47578f lea rax,[r12+0x49]` ⇒ 72（`0x7fffffffffffffff + 0x49 = 0x8000000000000048`）；
    /// * `0x475786/0x47578a` 载荷 = **两个 u32**（`+0x18`/`+0x1c`），顺序 = (自己的 conn, 最小的 conn)；
    /// * `0x4757f8 add r12,0xf` ⇒ 14 且这条在 `0x4757a8` 之后**无条件**执行。
    #[test]
    fn request_remove_player_bans_only_non_leaders_and_always_announces() {
        let client = room_with_players(0);
        let gsm = client.get_module::<GraphwarGameStateManager>();
        let pm = client.get_module::<GraphwarPlayerManager>();
        let mut m = gsm.borrow_mut();
        m.request_remove_player(5);
        assert_eq!(client.event_queue.borrow_mut().drain_tags(), [Event::EntityRemoved]);
        for (id, conn) in [(1, 100), (2, 50), (3, 200)] {
            pm.borrow_mut().add_player(id, conn);
        }
        client.event_queue.borrow_mut().clear();
        m.request_remove_player(1);
        let events = client.event_queue.borrow_mut().drain_entries();
        assert_eq!(events, [
            GraphwarEvent::BanConnectionRequest(ge::BanConnectionRequestEvent {
                player_connection_id: 100,
                leader_connection_id: 50,
            }),
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 1 }),
        ]);
        for player in [2, 99, 99] {
            m.request_remove_player(player);
            assert_eq!(client.event_queue.borrow_mut().drain_tags(), [Event::EntityRemoved]);
        }
        assert_eq!(pm.borrow().get_num_players(), 3);
        assert_eq!(m.removed_entities, [5, 1, 2, 99, 99]);
        m.state = GameState::WaitingForFunctions;
        m.request_remove_player(1);
        assert!(client.event_queue.borrow().is_empty());
        assert_eq!(m.removed_entities, [5, 1, 2, 99, 99]);
    }

    /// `handle_new_connection_event`（`0x477140`）的三条分支 + 10 人闸门。
    ///
    /// 期望值来源**全部是反汇编**，不是我方输出：
    /// * `0x477283 lea rax,[r15+0x1e]`（r15 = `0x8000000000000000`）⇒ tag `0x1e` = 30 `GameStateInfo`；
    /// * `0x4772d0 add r15,0x1d` ⇒ tag `0x1d` = 29 `GameNameInfo`；
    /// * `0x4771a6 add r15,6` ⇒ tag `6` = `ConnectionRemoved`；
    /// * `0x477253 cmp rcx,0xa / jae` ⇒ **`>= 10` 才跳过**，所以 9 人必须要发。
    fn room_with_players(n: u32) -> crate::graphwar_game_client::GraphwarGameClient {
        let client = crate::graphwar_game_client::GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let pm = client.get_module::<GraphwarPlayerManager>();
        for i in 0..n {
            pm.borrow_mut().add_player(i, i);
        }
        let gsm = client.get_module::<GraphwarGameStateManager>();
        gsm.borrow_mut().state = GameState::Setup;
        gsm.borrow_mut().is_server = true;
        client.event_queue.borrow_mut().drain_tags();
        client
    }

    #[test]
    fn new_connection_in_setup_unlocked_replays_state_then_name_then_books_it() {
        let client = room_with_players(3);
        let manager = client.get_module::<GraphwarGameStateManager>();
        let mut m = manager.borrow_mut();
        m.handle_new_connection_event(&GraphwarEvent::NewConnection(ge::NewConnectionEvent {
            connection_id: 7,
        }));
        assert_eq!(
            client.event_queue.borrow_mut().drain_tags(),
            [Event::GameStateInfo, Event::GameNameInfo]
        );
        assert_eq!(m.players, [7]);
    }

    #[test]
    fn new_connection_in_setup_locked_is_rejected() {
        // The rejection path must work even without a module container.
        let mut m = match_new();
        m.state = GameState::Setup;
        m.lock = true;
        m.handle_new_connection_event(&GraphwarEvent::NewConnection(ge::NewConnectionEvent {
            connection_id: 9,
        }));
        assert_eq!(m.take_outbox(), [Event::ConnectionRemoved]);
        assert!(m.players.is_empty());
    }

    #[test]
    fn new_connection_outside_setup_is_rejected_on_every_other_state() {
        for state in GameState::VARIANTS {
            if state == GameState::Setup {
                continue;
            }
            let mut m = match_new();
            m.state = state;
            m.handle_new_connection_event(&GraphwarEvent::NewConnection(ge::NewConnectionEvent {
                connection_id: 1,
            }));
            assert_eq!(m.take_outbox(), [Event::ConnectionRemoved], "{state:?}");
            assert!(m.players.is_empty(), "{state:?}");
        }
    }

    #[test]
    fn new_connection_ten_player_cap_is_exclusive() {
        for n in [9, 10, 11] {
            let client = room_with_players(n);
            let manager = client.get_module::<GraphwarGameStateManager>();
            let mut m = manager.borrow_mut();
            m.handle_new_connection_event(&GraphwarEvent::NewConnection(ge::NewConnectionEvent {
                connection_id: 22,
            }));
            let events = client.event_queue.borrow_mut().drain_tags();
            if n == 9 {
                assert_eq!(events, [Event::GameStateInfo, Event::GameNameInfo]);
                assert_eq!(m.players, [22]);
            } else {
                assert!(events.is_empty());
                assert!(m.players.is_empty());
            }
        }
    }

    #[test]
    fn connection_removed_emits_entity_removed_per_player_and_clear_bans_for_the_min_connection() {
        let client = room_with_players(0);
        let manager = client.get_module::<GraphwarGameStateManager>();
        let mut m = manager.borrow_mut();
        let pm = client.get_module::<GraphwarPlayerManager>();
        for (player, connection) in [(1, 7), (2, 7), (3, 9)] {
            pm.borrow_mut().add_player(player, connection);
        }
        let drain = || client.event_queue.borrow_mut().drain_tags();
        drain();
        m.players = vec![7, 9];
        m.sync_waiting = vec![7, 9];
        m.state = GameState::SynchronizingResults;
        let disconnect = |connection_id| GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id, reason: None,
        });
        m.handle_connection_removed_event(&disconnect(7));
        assert_eq!(drain(), [Event::EntityRemoved, Event::EntityRemoved, Event::ClearBansRequest]);
        let mut expected = pm.borrow().get_players_from_connection(7);
        assert_eq!(m.removed_entities, expected);
        assert_eq!(m.players, [9]);
        assert_eq!(m.sync_waiting, [9]);
        assert_eq!(m.state, GameState::SynchronizingResults);

        m.handle_connection_removed_event(&disconnect(9));
        assert_eq!(drain(), [Event::EntityRemoved, Event::GameStateInfo]);
        expected.push(3);
        assert_eq!(m.removed_entities, expected);
        assert!(m.sync_waiting.is_empty());
        assert_eq!(m.state, GameState::ExecutingResults);
    }

    #[test]
    fn connection_removed_with_empty_player_table_settles_without_removal_or_clear_bans() {
        let client = room_with_players(0);
        let manager = client.get_module::<GraphwarGameStateManager>();
        let mut m = manager.borrow_mut();
        m.players = vec![4];
        m.state = GameState::SynchronizingResults;
        m.handle_connection_removed_event(&GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id: 4, reason: None,
        }));
        assert_eq!(client.event_queue.borrow_mut().drain_tags(), [Event::GameStateInfo]);
        assert!(m.players.is_empty());
        assert!(m.sync_waiting.is_empty());
        assert_eq!(m.state, GameState::ExecutingResults);
    }

    /// tools/start_conditions.py 在生成地形入口停止。两侧均实际遍历士兵和靶子。
    #[test]
    fn setup_and_start_game_needs_both_teams_and_an_empty_removal_table() {
        use crate::graphwar_game_client::GraphwarGameClient;
        let mut checks = 0;
        let mut accepted = 0;
        for line in include_str!("../../fixtures/start_conditions_truth.jsonl").lines() {
            let row: serde_json::Value = serde_json::from_str(line).unwrap();
            if row.get("setters").is_some() {
                continue;
            }
            let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
            let teams = client.get_module::<GraphwarTeamManager>();
            let soldiers = client.get_module::<GraphwarSoldierManager>();
            let targets = client.get_module::<GraphwarTargetManager>();
            let gsm = client.get_module::<GraphwarGameStateManager>();
            let mut m = gsm.borrow_mut();
            m.state = GameState::VARIANTS[row["phase"].as_u64().unwrap() as usize];
            if row["pending"] == 1 {
                m.removed_entities.push(989);
            }
            teams.borrow_mut().add_to_team(10, GraphwarTeam::Team1);
            teams.borrow_mut().add_to_team(11, GraphwarTeam::Team2);
            for (kind, base) in [("soldiers", 50), ("targets", 100)] {
                for (i, team) in row[kind].as_array().unwrap().iter().enumerate() {
                    let id = base + i as u32;
                    if kind == "soldiers" {
                        soldiers.borrow_mut().set_silent(id, 10);
                    } else {
                        targets.borrow_mut().add_target(id);
                    }
                    if let Some(t) = team.as_u64() {
                        teams.borrow_mut().add_to_team(id, GraphwarTeam::from_byte(t as u8).unwrap());
                    }
                }
            }
            client.event_queue.borrow_mut().clear();
            let both = [0, 1].into_iter().all(|team| {
                ["soldiers", "targets"].into_iter().any(|key| {
                    row[key].as_array().unwrap().iter().any(|member| *member == team)
                })
            });
            assert_eq!(m.both_teams_present(), both, "{line}");
            let ok = m.can_start();
            assert_eq!(row["started"], ok, "{line}");
            if !ok {
                m.setup_and_start_game();
                assert!(client.event_queue.borrow().is_empty());
            }
            accepted += usize::from(ok);
            checks += 1;
        }
        assert_eq!((checks, accepted), (192, 48));
    }

    #[test]
    fn pending_removal_and_a_complete_pair_still_require_the_target_table() {
        use std::panic::{catch_unwind, AssertUnwindSafe};

        let client = room_with_players(0);
        let teams = client.get_module::<GraphwarTeamManager>();
        let soldiers = client.get_module::<GraphwarSoldierManager>();
        let targets = client.get_module::<GraphwarTargetManager>();
        let gsm = client.get_module::<GraphwarGameStateManager>();
        for (id, team) in [(50, GraphwarTeam::Team1), (51, GraphwarTeam::Team2)] {
            soldiers.borrow_mut().set_silent(id, 10);
            teams.borrow_mut().add_to_team(id, team);
        }
        let mut m = gsm.borrow_mut();
        m.state = GameState::Setup;
        m.removed_entities.push(989);
        client.event_queue.borrow_mut().clear();
        let readers = (teams.borrow(), soldiers.borrow(), targets.borrow());
        assert!(m.both_teams_present());
        assert!(!m.can_start());
        drop(readers);
        let writer = targets.borrow_mut();
        let result = catch_unwind(AssertUnwindSafe(|| m.request_start_game()));
        assert!(result.is_err());
        drop(writer);
        m.request_start_game();
        assert!(client.event_queue.borrow().is_empty());
        assert_eq!(m.removed_entities, [989]);
    }

    /// 原版 0x4748ea / 0x4748f7 / 0x474906 为容器查找失败的 panic 臂。
    #[test]
    #[should_panic(expected = "Option::unwrap")]
    fn setup_and_start_game_requires_live_modules() {
        let mut gsm = match_new();
        gsm.setup_and_start_game();
    }

    #[test]
    fn initial_event_borrow_failure_precedes_subscriptions() {
        use std::panic::{catch_unwind, AssertUnwindSafe};

        for is_server in [false, true] {
            let queue = Rc::new(RefCell::new(GraphwarEventQueue::default()));
            let mut handler = GraphwarEventHandler::new(queue.clone());
            let reader = queue.borrow();
            let result = catch_unwind(AssertUnwindSafe(|| {
                GraphwarGameStateManager::new(&mut handler, queue.clone(), Weak::new(), is_server)
            }));
            assert!(result.is_err());
            assert!(handler.subscribers().is_empty());
            assert!(reader.is_empty());
        }
    }

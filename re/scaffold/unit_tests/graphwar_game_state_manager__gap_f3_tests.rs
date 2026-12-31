    use super::*;
    use crate::graphwar_turn_manager::TurnMode;
    use crate::graphwar_event::Event;
    use crate::_scaffold::re_meta::graphwar_game_state_manager::SkipVote;
    fn match_with(name: &str) -> GraphwarGameStateManager {
        GraphwarGameStateManager {
            game_name: name.into(),
            state: GameState::Setup,
            ..Default::default()
        }
    }

    #[test]
    fn set_lock_writes_the_bit_and_emits_exactly_one_lock_info() {
        let mut m = match_with("gw2");
        assert!(!m.lock);
        m.set_lock(true);
        assert!(m.lock);
        assert_eq!(m.take_outbox(), vec![Event::LockInfo]);
        // 再置一次同一值：原版也照样写位 + 发信（没有"值没变就不发"的分支）
        m.set_lock(true);
        assert_eq!(m.take_outbox(), vec![Event::LockInfo]);
        // 解锁
        m.set_lock(false);
        assert_eq!(m.take_outbox(), vec![Event::LockInfo]);
        assert!(!m.lock);
    }

    /// `set_name`（`0x478010`）：换名字 + 发一条 `GameNameInfo`（tag 29）。
    ///
    /// 期望值来源：`0x47807f movabs rax,0x800000000000001d` ⇒ 判别值 `0x1d = 29`。
    #[test]
    fn set_name_replaces_the_name_and_emits_one_game_name_info() {
        let mut m = match_with("old");
        let name = String::from("Level 3");
        let data = name.as_ptr();
        m.set_name(name);
        assert_eq!(m.game_name.as_ptr(), data);
        assert_eq!(m.game_name, "Level 3");
        assert_eq!(m.take_outbox(), vec![Event::GameNameInfo]);
    }

    /// `handle_chat_message`（`0x473d00`）：`-skip` 全员投票 ⇒ 尾跳 `setup_and_start_game`。
    ///
    /// 期望值来源（逐条指令见函数文档）：
    /// * `0x473d1b cmp qword [rsi+0x18],5` ⇒ 长度必须 **5**；
    /// * `0x473d2f/…35` 比对 `"-ski"` + `'p'` ⇒ 文本必须 **`-skip`**；
    /// * `0x473df8 cmpb $0x2,[rdi+0x120]` ⇒ 状态必须 **`WaitingForFunctions`**；
    /// * `0x473e0c xor ecx,0x6576654c`（`"Leve"`）+ `xor eax,0x6c`（`'l'`）⇒ 局名以
    ///   **`Level`** 开头就不开局。
    ///
    /// 正/反面对照都在这一条里：每条闸门各给一个"过"和一个"不过"。
    #[test]
    fn chat_skip_starts_the_game_only_when_every_player_voted() {
        let mut m = match_with("gw2");
        m.players = vec![10, 11];
        let ready = GameState::WaitingForFunctions;

        // ① 文本不是 "-skip"：长度对但不是这 5 个字节 / 字节对但长度不对，都不算
        m.state = ready;
        m.is_server = true;
        assert_eq!(
            m.register_skip_vote(10, "hello"),
            SkipVote::Ignored
        );
        m.state = ready;
        m.is_server = true;
        assert_eq!(
            m.register_skip_vote(10, "-ski"),
            SkipVote::Ignored
        );
        m.state = ready;
        m.is_server = true;
        assert_eq!(
            m.register_skip_vote(10, "-skip!"),
            SkipVote::Ignored
        );
        assert!(m.skip_votes.is_empty(), "闸门没过 ⇒ 一票都不记");

        // ② is_server 位（+0x11c）为 0 ⇒ 不算（0x473d40 的闸门）
        m.state = ready;
        m.is_server = false;
        assert_eq!(
            m.register_skip_vote(10, "-skip"),
            SkipVote::Ignored
        );
        assert!(m.skip_votes.is_empty());

        // ③ 玩家 10 先投：只记一票，玩家 11 还没投 ⇒ Recorded
        m.state = ready;
        m.is_server = true;
        assert_eq!(
            m.register_skip_vote(10, "-skip"),
            SkipVote::Recorded
        );
        assert_eq!(m.skip_votes, vec![10]);
        // 幂等：同一个人再发一次不重复记（0x473d70 的线性查表）
        m.state = ready;
        m.is_server = true;
        assert_eq!(
            m.register_skip_vote(10, "-skip"),
            SkipVote::Recorded
        );
        assert_eq!(m.skip_votes, vec![10]);

        // ④ 玩家 11 也投 ⇒ 全票
        m.state = ready;
        m.is_server = true;
        assert_eq!(
            m.register_skip_vote(11, "-skip"),
            SkipVote::AllVoted
        );
        assert_eq!(m.skip_votes, vec![10, 11]);

        // ⑤ 全票但状态不是 WaitingForFunctions ⇒ 不开局
        for st in [GameState::Setup, GameState::CalculatingResults, GameState::EndingGame] {
            m.state = st;
            m.is_server = true;
            assert_eq!(
                m.register_skip_vote(10, "-skip"),
                SkipVote::Recorded,
                "{st:?}"
            );
        }

        // ⑥ 全票 + 状态对，但局名以 "Level" 开头 ⇒ 战役关卡，不开局
        let mut lvl = match_with("Level 7");
        lvl.players = vec![10];
        lvl.state = ready;
        lvl.is_server = true;
        assert_eq!(
            lvl.register_skip_vote(10, "-skip"),
            SkipVote::Recorded
        );
        // ⑦ 局名短于 5（`0x473e01 jb`）⇒ 直接开局，不比对 "Level"
        let mut short = match_with("gw2");
        short.players = vec![10];
        short.state = ready;
        short.is_server = true;
        assert_eq!(
            short.register_skip_vote(10, "-skip"),
            SkipVote::AllVoted
        );
        // 反向对照：把同一个短名字改成 "Level 7" 之后判决翻转
        short.set_name("Level 7".into());
        short.players = vec![10];
        short.state = ready;
        short.is_server = true;
        assert_eq!(
            short.register_skip_vote(10, "-skip"),
            SkipVote::Recorded
        );
    }

    /// `request_fire_function`（`0x4754c0`）：**闸门 2 → 摘掉该玩家的士兵 → 表空 ∧ 服务端就开火**。
    ///
    /// 期望值来源（逐条指到指令）：
    /// * `0x4754c9 cmp byte [rdi+0x120], 2` + `jne 0x47553b` ⇒ 非 `WaitingForFunctions` 时
    ///   **一个字节都不改、一条都不发**；
    /// * `0x4754eb lea rdi,[rbx+0x48]` + `0x475514 call`（`Vec::retain` 的单态化）⇒ 只摘
    ///   "士兵表[元素] == player_id"那些元素（谓词见函数文档），其余保留；
    /// * tag word `0x8000_0000_0000_0021`（arm64 `mov x9,#0x21` + `movk x9,#0x8000,lsl#48`；
    ///   x86 侧同一常量以 `0x7fff…ff + 0x22` 的形式出现）⇒ 每条命中发 1 条**判别值 33**；
    /// * `0x475519 cmp qword [rbx+0x58], 0`（len）+ `0x475520 cmp byte [rbx+0x11c], 0`
    ///   （is_server）⇒ `auto_fire = 表空 ∧ 服务端`。
    #[test]
    fn request_fire_function_drops_the_players_soldiers_and_fires_only_when_armed() {
        assert_eq!(Event::FunctionFire.wire_tag(), 33);
        let client = crate::graphwar_game_client::GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let gsm = client
            .modules
            .borrow()
            .get_module::<GraphwarGameStateManager>()
            .unwrap();
        let soldiers = client
            .modules
            .borrow()
            .get_module::<GraphwarSoldierManager>()
            .unwrap();
        soldiers.borrow_mut().set_silent(1, 10);
        soldiers.borrow_mut().set_silent(2, 10);
        soldiers.borrow_mut().set_silent(3, 11);
        client.event_queue.borrow_mut().clear();
        let mut m = gsm.borrow_mut();
        m.pending_fire = vec![1, 4, 2, 3];
        m.is_server = true;

        // 非等待状态直接返回，甚至不需要借用士兵管理器。
        let locked = soldiers.borrow_mut();
        for state in GameState::VARIANTS {
            if state != GameState::WaitingForFunctions {
                m.state = state;
                m.request_fire_function(10);
                assert_eq!(m.state, state);
            }
        }
        drop(locked);
        assert_eq!(m.pending_fire, vec![1, 4, 2, 3]);
        assert!(client.event_queue.borrow().is_empty());

        m.state = GameState::WaitingForFunctions;
        let buf = m.pending_fire.as_ptr();
        m.request_fire_function(10);
        assert_eq!(m.pending_fire.as_ptr(), buf);
        assert_eq!(m.pending_fire, vec![4, 3]);
        assert_eq!(
            client.event_queue.borrow_mut().drain_entries(),
            vec![
                GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: 1 }),
                GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: 2 }),
            ]
        );
        m.request_fire_function(11);
        assert_eq!(m.pending_fire, vec![4]);
        assert_eq!(
            client.event_queue.borrow_mut().drain_entries(),
            vec![GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: 3 })]
        );
        m.request_fire_function(11);
        assert_eq!(m.pending_fire, vec![4]);
        assert!(client.event_queue.borrow().is_empty());
        soldiers.borrow_mut().set_silent(4, 99);
        m.request_fire_function(10);
        assert_eq!(m.pending_fire, vec![4]);

        m.pending_fire.clear();
        m.is_server = false;
        m.request_fire_function(10);
        assert_eq!(m.state, GameState::WaitingForFunctions);
        assert!(client.event_queue.borrow().is_empty());
        m.is_server = true;
        m.request_fire_function(10);
        assert_eq!(m.state, GameState::ExecutingResults);
    }

    // Inspect the published event rather than a second return value. Insert
    // duplicate soldiers under different players to detect sorting or dedup.
    #[test]
    fn set_state_replaces_pending_fire_only_in_the_two_gated_states() {
        use crate::graphwar_game_client::GraphwarGameClient;
        let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let turns = client.get_module::<GraphwarTurnManager>();
        let manager = client.get_module::<GraphwarGameStateManager>();
        let mut m = manager.borrow_mut();
        turns.borrow_mut().set_turn_mode(TurnMode::SimultaneousTurns);
        for (id, soldier) in [(10, 7), (11, 3), (12, 7), (13, 9)] {
            turns.borrow_mut().set_turn(id, soldier);
        }
        let supplied = turns.borrow().get_current_turn_soldiers();
        assert_eq!(supplied.len(), 4);
        let _ = client.event_queue.borrow_mut().drain_entries();
        for state in GameState::VARIANTS {
            for _ in 0..2 {
                m.pending_fire = vec![99, 98];
                m.set_state(state);
                assert_eq!(m.state, state);
                let gated = matches!(state, GameState::WaitingForFunctions | GameState::SynchronizingResults);
                assert_eq!(m.pending_fire.as_slice(), if gated { &supplied[..] } else { &[99, 98] });
                let published = client.event_queue.borrow_mut().drain_entries();
                assert_eq!(
                    published,
                    [GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: state })]
                );
            }
        }
        for player in 10..=13 {
            turns.borrow_mut().set_turn(player, 0);
        }
        m.set_state(GameState::SynchronizingResults);
        assert!(m.pending_fire.is_empty());
    }

    /// `handle_function_points`（`0x4758b0` / arm64 `0x4abad4`）：**摘 owner，摘空发 38**。
    ///
    /// 期望值来源（逐条指到指令）：
    /// * `0x4abae8 mov x8,#0x25 + movk 0x8000,lsl#48` ⇒ 事件判别值 **37 `FunctionPoints`**；
    /// * `0x4abafc sub w9,w9,#3 / cmp w9,#2 / b.hs ret` ⇒ 状态 ∈ **{3 , 4}**
    ///   （`CalculatingResults` / `SynchronizingResults`，判别值来自 `GameState::index()`）；
    /// * `0x4abb78 add x8,x8,#0x1` + `0x4abb8c bl add_event` ⇒ 表空时发 **38 `FunctionsCalculated`**；
    /// * `0x4abb0c cbz x14`（len==0）**直接跳**到发 38 那一支 ⇒ **表本来空也发**；
    /// * `0x4abb24..0x4abb40` 首次命中后继续比较，`0x4abbb4..0x4abbc8` 保留所有不相等项。
    #[test]
    fn handle_function_points_removes_the_owner_and_announces_when_the_table_empties() {
        assert_eq!(Event::FunctionPoints.wire_tag(), 37);
        assert_eq!(Event::FunctionsCalculated.wire_tag(), 38);
        let mut m = match_with("gw2");
        let points = |owner_id| GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
            owner_id, start_x: -1., start_y: 0., end_x: 1.,
        });
        for state in GameState::VARIANTS {
            m.state = state;
            m.pending_fire = vec![5, 6];
            m.handle_function_points(&points(5));
            if matches!(state, GameState::CalculatingResults | GameState::SynchronizingResults) {
                assert_eq!(m.pending_fire, [6]);
                assert!(m.take_outbox().is_empty());
                m.handle_function_points(&points(6));
                assert!(m.pending_fire.is_empty());
                assert_eq!(m.take_outbox(), [Event::FunctionsCalculated]);
                m.handle_function_points(&points(1234));
                assert_eq!(m.take_outbox(), [Event::FunctionsCalculated]);
                m.pending_fire = vec![7, 7, 8];
                m.handle_function_points(&points(7));
                assert_eq!(m.pending_fire, [8]);
                m.handle_function_points(&points(7));
                assert_eq!(m.pending_fire, [8]);
            } else {
                assert_eq!(m.pending_fire, [5, 6], "{state:?}");
            }
            assert!(m.take_outbox().is_empty(), "{state:?}");
        }
    }

    /// `report_fired_function`（arm64 `0x4ab5dc`）：**摘这个士兵，并且无条件广播一条 33**。
    ///
    /// 期望值来源（逐条指到指令）：
    /// * `0x4ab630 mov x9,#0x21 + movk 0x8000,lsl#48` ⇒ 判别值 **33 `FunctionFire`**；
    /// * `0x4ab638 str w1,[sp,#0x10]` ⇒ 载荷 = **入参里的士兵 id**；
    /// * `0x4ab5f0 cbz x12, 0x4ab624` ⇒ **表空也照样**发 33（所以 ④ 是无条件的、函数**不幂等**）；
    /// * 函数开头**没有** `ldrb [#0x120]` ⇒ **没有状态闸门**（对比 `request_fire_function` 的第一步）。
    #[test]
    fn report_fired_function_drops_one_soldier_and_always_announces() {
        assert_eq!(Event::FunctionFire.wire_tag(), 33);

        let mut m = match_with("gw2");
        // ① 命中：摘掉 + 发一条 33
        m.pending_fire = vec![1, 2];
        m.report_fired_function(1);
        assert_eq!(m.pending_fire, vec![2]);
        assert_eq!(m.take_outbox(), vec![Event::FunctionFire]);

        // ② 不在表里：表不动，但 33 **照发**（`0x4ab5f0` 那条空/扫完分支直达 add_event）
        m.report_fired_function(9);
        assert_eq!(m.pending_fire, vec![2], "不在表里 ⇒ 表一格不动");
        assert_eq!(m.take_outbox(), vec![Event::FunctionFire], "但 33 无条件发");

        // ③ 重复项：三向二进制均为 `Vec::retain(|&x| x != soldier_id)`，一次摘除全部重复项；
        //    但再次上报仍无条件发一条 33（不幂等）
        m.pending_fire = vec![4, 5, 4];
        m.report_fired_function(4);
        assert_eq!(m.pending_fire, vec![5], "Vec::retain 摘除全部匹配项并保序");
        m.report_fired_function(4);
        assert_eq!(m.pending_fire, vec![5]);
        assert_eq!(m.take_outbox().len(), 2, "两次调用 = 两条 33（不幂等）");

        // ④ 空表：表仍是空，33 照发
        m.pending_fire.clear();
        m.report_fired_function(4);
        assert!(m.pending_fire.is_empty());
        assert_eq!(m.take_outbox(), vec![Event::FunctionFire]);
    }

    /// `request_change_team`（`0x473e50`）：**玩家翻面 + 换队色 + 名下士兵跟着翻面**，
    /// 队字节 = 2（没分队）时**整条函数什么都不做**。
    ///
    /// 期望值来源（逐条指到指令）：
    /// * `0x473e5e cmp byte [rdi+0x120], 1` + `jne` ⇒ 只在 `GameState::Setup` 里换边；
    /// * `0x473eb7 cmp al,2` + `0x473eb9 je` ⇒ 查不到队（字节 2）直接收尾 ⇒ 一条事件都不发；
    /// * `0x473ecf xor al,1` + `and ebp,1` ⇒ 队字节 **0 ↔ 1 翻转**；
    /// * 事件顺序 = `add_to_team`(0x473ee8) → `add_team_color`(0x473f29) → 循环 `add_to_team`
    ///   (0x474002) ⇒ `24(玩家) → 61(玩家) → 24(士兵)×N`；
    /// * `0x473fb6` 收的 key 是 `&player_id`（`[rsp+0x2c] = r14d`）⇒ 只有**该玩家名下**的士兵。
    #[test]
    fn request_change_team_flips_the_player_colors_him_and_flips_his_soldiers() {
        let client = crate::graphwar_game_client::GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let gsm = client.get_module::<GraphwarGameStateManager>();
        let teams = client.get_module::<GraphwarTeamManager>();
        let soldiers = client.get_module::<GraphwarSoldierManager>();
        let colors = client.get_module::<GraphwarColorManager>();
        soldiers.borrow_mut().set_silent(1, 10);
        soldiers.borrow_mut().set_silent(2, 10);
        soldiers.borrow_mut().set_silent(3, 11);
        teams.borrow_mut().add_to_team(10, GraphwarTeam::Team1);
        teams.borrow_mut().add_to_team(11, GraphwarTeam::Team2);
        client.event_queue.borrow_mut().clear();
        let mut m = gsm.borrow_mut();
        for state in [GameState::WaitingForFunctions, GameState::EndingGame] {
            m.state = state;
            m.request_change_team(10);
            assert_eq!(teams.borrow().get_team(10), Some(GraphwarTeam::Team1));
            assert!(colors.borrow().used.is_empty());
            assert!(client.event_queue.borrow().is_empty());
        }
        m.state = GameState::Setup;
        // 0x473eb9 找不到队伍时，连颜色和士兵管理器也没有借用。
        {
            let _colors = colors.borrow_mut();
            let _soldiers = soldiers.borrow_mut();
            m.request_change_team(999);
            assert!(client.event_queue.borrow().is_empty());
        }
        for to in [GraphwarTeam::Team2, GraphwarTeam::Team1] {
            m.request_change_team(10);
            let entries = client.event_queue.borrow_mut().drain_entries();
            let owned = soldiers.borrow().get_soldiers_from_owner(10);
            assert_eq!(owned.len(), 2);
            assert_eq!(entries.len(), 4);
            for (slot, id) in [(0, 10), (2, owned[0]), (3, owned[1])] {
                assert_eq!(teams.borrow().get_team(id), Some(to));
                assert_eq!(
                    entries[slot],
                    GraphwarEvent::TeamInfo(ge::TeamInfoEvent { entity_id: id, team: to })
                );
            }
            let color = *colors.borrow().get_color(10).unwrap();
            assert!(colors.borrow().pools[&to].contains(&color));
            assert_eq!(entries[1], GraphwarEvent::ColorInfo(ge::ColorInfoEvent { entity_id: 10, color }));
            assert_eq!(teams.borrow().get_team(11), Some(GraphwarTeam::Team2));
            assert_eq!(teams.borrow().get_team(3), None);
        }
    }

    /// 换档表本身钉死（`0x02010003` / `0x0504030201` 两个立即数的**逐字节展开**）。
    ///
    /// 这条是 §139 表里"立即数 ⇒ 表"的独立复算：即使函数的调用形态变了，
    /// 表错了这条也会红。
    #[test]
    fn the_two_change_tables_are_the_little_endian_bytes_of_the_two_immediates() {
        // 0x0201_0003 的 LE 字节 = [0x03, 0x00, 0x01, 0x02]
        let axis_bytes: Vec<u8> = AXIS_MODE_CHANGE.iter().map(|m| *m as u8).collect();
        assert_eq!(axis_bytes, 0x0201_0003u32.to_le_bytes().to_vec());
        // 0x05_0403_0201 的 LE 字节 = [0x01, 0x02, 0x03, 0x04, 0x05, 0x00]
        // （立即数只有 5 个非 0 字节 ⇒ 第 6 次 `shr` 读到的是 0 = Timer30s）
        let time_bytes: Vec<u8> = TIME_MODE_CHANGE.iter().map(|m| *m as u8).collect();
        assert_eq!(time_bytes, 0x0504_0302_01u64.to_le_bytes()[..6].to_vec());
    }

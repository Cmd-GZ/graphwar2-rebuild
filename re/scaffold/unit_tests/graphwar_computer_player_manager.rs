    use super::*;
    use crate::_scaffold::re_meta::graphwar_computer_player_manager::{
        add_computer_player_events, BotEvent, BotProfile,
    };

    /// `level` → 六档的**边界**逐个钉住：`0/3` 一档、`4/10` 一档、`11/25` 一档、
    /// `26/100` 一档、`101/250` 一档、`251` 起一档。
    #[test]
    fn level_bounds_map_to_six_tiers() {
        assert_eq!(tier_for_level(0), 0);
        assert_eq!(tier_for_level(3), 0);
        assert_eq!(tier_for_level(4), 1);
        assert_eq!(tier_for_level(10), 1);
        assert_eq!(tier_for_level(11), 2);
        assert_eq!(tier_for_level(25), 2);
        assert_eq!(tier_for_level(26), 3);
        assert_eq!(tier_for_level(100), 3);
        assert_eq!(tier_for_level(101), 4);
        assert_eq!(tier_for_level(250), 4);
        assert_eq!(tier_for_level(251), 5);
        assert_eq!(tier_for_level(1_000_000), 5);
        // 阈值 = docs/13-ai.md §1 的"代数"列 + 1
        for (bound, generations) in LEVEL_BOUNDS.iter().zip([3u32, 10, 25, 100, 250]) {
            assert_eq!(*bound, generations, "上界 = 代数上限");
            assert_eq!(
                tier_for_level(generations) + 1,
                tier_for_level(generations + 1)
            );
        }
    }

    /// 精英数 = `docs/13-ai.md` §1 的"种群"列 / 5，且第五条与第六条相同。
    #[test]
    fn elite_is_population_over_five() {
        let population = [50u32, 100, 150, 200, 250, 250];
        for (tier, pop) in population.iter().enumerate() {
            let level = match tier {
                0 => 0,
                1 => 4,
                2 => 11,
                3 => 26,
                4 => 101,
                _ => 251,
            };
            assert_eq!(tier_for_level(level) as usize, tier);
            assert_eq!(elite_for_level(level), pop / 5);
            assert_eq!(ELITE_PER_TIER[tier], pop / 5);
        }
        assert_eq!(PER_SLOT_INDIVIDUALS, 5, "第 4 个实参是常数 5");
    }

    /// `limit` 六档 = `docs/13-ai.md` §1 的 `limit` 列（调用点直接读到的立即数）。
    #[test]
    fn limit_matches_the_documented_column() {
        let probe = [0u32, 4, 11, 26, 101, 251];
        let documented = [5u32, 5, 10, 15, 25, 200];
        for (tier, level) in probe.iter().enumerate() {
            assert_eq!(limit_for_level(*level), documented[tier], "tier {tier}");
            assert_eq!(LIMIT_PER_TIER[tier], documented[tier]);
            assert_eq!(NewBot::from_level(1, *level).limit, documented[tier]);
        }
    }

    /// 名字池 6 项、与 `level` **无数据流**：同一个 level 换下标就换名字。
    #[test]
    fn name_is_independent_of_level() {
        assert_eq!(BOT_NAMES.len(), 10);
        assert_eq!(bot_name(0), "Deep Thought");
        assert_eq!(bot_name(5), "Deep Blue");
        assert_eq!(bot_name(9), "ChatGPT");
        assert_eq!(bot_name(10), "Deep Thought", "% 10 回绕");
        let a = BotProfile::new(0, 0);
        let b = BotProfile::new(0, 5);
        assert_eq!(a.skin, b.skin, "同一个 level ⇒ 同一个皮肤");
        assert_ne!(a.name, b.name);
        assert_eq!(a.face, BOT_FACE);
        assert_eq!(a.hat, BOT_HAT);
    }

    /// 建档会按顺序发 5 条 request；tag 的低 8 位就是判别值。
    #[test]
    fn profile_events_cover_five_requests() {
        let profile = BotProfile::new(26, 4);
        assert_eq!(profile.skin, "bot_3");
        let events = add_computer_player_events(42, &profile);
        let tags: Vec<u8> = events.iter().map(|e| e.discriminant()).collect();
        assert_eq!(tags, vec![59, 50, 52, 54, 66]);
        assert_eq!(
            events[0],
            BotEvent::NameRequest {
                player_id: 42,
                name: "Multivac"
            }
        );
        assert_eq!(events[1].tag(), 0x8000_0000_0000_0032);
    }

    #[test]
    fn only_an_idle_bot_needs_the_turn_dependencies() {
        let mut bots = ComputerPlayers::default();
        let event = GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
            player_id: 7,
            soldier_id: 11,
        });
        bots.handle_turn_info_event(&event);
        bots.add_with_name_word(NewBot::from_level(7, 3), 0);
        let error = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            bots.handle_turn_info_event(&event);
        }))
        .unwrap_err();
        let text = error
            .downcast_ref::<&str>()
            .copied()
            .or_else(|| error.downcast_ref::<String>().map(String::as_str));
        assert_eq!(text, Some("called `Option::unwrap()` on a `None` value"));
        assert!(bots.get(7).unwrap().can_think());
        let turn = TurnInfo { player_id: 7, soldier_id: 11 };
        assert!(bots.start_turn(turn, |_, _, _, _| None));
        bots.handle_turn_info_event(&event);
    }

    #[test]
    fn turn_captures_handles_and_worker_copies_current_state() {
        use crate::_scaffold::remote::assemble_remote_modules;

        let queue = Rc::default();
        let modules = assemble_remote_modules(Rc::clone(&queue));
        let manager = modules.borrow().get_module::<ComputerPlayers>().unwrap();
        let mut bots = manager.borrow_mut();
        let life = modules.borrow().get_module::<LifeState>().unwrap();
        use crate::graphwar_team_manager::GraphwarTeam;
        let teams = modules.borrow().get_module::<GraphwarTeamManager>().unwrap();
        bots.add_with_name_word(NewBot::from_level(7, 3), 0);
        let obstacles = modules.borrow().get_module::<GraphwarObstacleManager>().unwrap().borrow().get_data();
        let mask_ref = Arc::downgrade(&obstacles);
        let before = mask_ref.strong_count();
        let saved = Rc::new(RefCell::new(None));
        let out = saved.clone();
        let _worker = crate::_scaffold::offline_evolution::WorkerProbe::attach(&manager, move |job| {
            assert_eq!(mask_ref.strong_count(), before + 1);
            assert!(mask_ref.upgrade().unwrap().try_lock().is_ok());
            out.replace(Some(job));
            None
        });
        bots.handle_turn_info_event(&GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
            player_id: 7, soldier_id: 11,
        }));
        let job = saved.take().unwrap();
        assert_eq!(Arc::strong_count(&obstacles), before);
        assert!(Arc::ptr_eq(&job.life, &life.borrow().data));
        assert!(Arc::ptr_eq(&job.teams, &teams.borrow().data));
        life.borrow_mut().set_alive(11, false, Some(23));
        teams.borrow_mut().add_to_team(11, GraphwarTeam::Team2);
        let ai = GraphwarFunctionEvolutionator::new(
            job.mask, job.positions, job.life, job.turn_data, job.functions, job.teams,
            job.mode, job.params.limit, job.through_obstacles,
        );
        life.borrow_mut().set_alive(11, true, None);
        teams.borrow_mut().remove_from_team(11);
        let snapshot = ai.config.life.lock().unwrap();
        assert_eq!(snapshot.get_alive(11), Some(false));
        assert_eq!(snapshot.actual_death_tick.get(&11), Some(&23));
        assert_eq!(ai.teams.lock().unwrap().get_team(11), Some(GraphwarTeam::Team2));
    }


    #[test]
    fn manual_launch_takes_only_its_population_after_the_ready_check() {
        let turn = TurnInfo { player_id: 7, soldier_id: 101 };
        let mut manager = ComputerPlayers::default();
        manager.add_with_name_word(NewBot::from_level(7, 3), 0);
        let winner = FunctionResult::new(vec![crate::Token::constant(1.)]);
        let population = vec![winner.clone(), winner.clone()];
        let ptr = population.as_ptr();
        let bot = manager.bots.get_mut(&7).unwrap();
        bot.soldiers.insert(
            101,
            SoldierBotData {
                winner: winner.clone(),
                population,
                through_obstacles: true,
            },
        );
        // Without a container the event fails before either soldier lookup.
        let event = GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
            player_id: turn.player_id,
            soldier_id: turn.soldier_id,
        });
        let failure = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            manager.handle_turn_info_event(&event);
        }));
        assert!(failure.is_err());
        assert!(manager.get(7).unwrap().can_think());
        assert!(manager.start_turn(TurnInfo { soldier_id: 102, ..turn }, |_, _, empty, through| {
            assert!(empty.is_empty() && !through);
            None
        }));
        manager.handle_turn_info_event(&event);
        assert!(!manager.start_turn(turn, |_, _, _, _| unreachable!()));
        assert_eq!(manager.bots[&7].soldiers.len(), 1);
        assert_eq!(manager.bots[&7].soldiers[&101].population.as_ptr(), ptr);
        manager.bots.get_mut(&7).unwrap().thread.take();
        let mut called = false;
        assert!(manager.start_turn(turn, |tx, params, old, through| {
            called = true;
            assert_eq!(params.level, 3);
            assert!(through);
            assert_eq!(old.as_ptr(), ptr);
            tx.send(old).unwrap();
            None
        }));
        assert!(called);
        let bot = manager.get(7).unwrap();
        assert!(bot.soldiers[&101].population.is_empty());
        assert_eq!(bot.soldiers[&101].winner, winner);
        assert!(bot.soldiers[&101].through_obstacles);
        let thread = bot.thread.as_ref().unwrap();
        assert_eq!(thread.soldier_id, 101);
        let sent = thread.receiver.try_recv().unwrap();
        assert_eq!(sent.as_ptr(), ptr);
    }

    #[test]
    fn state_waits_for_a_result() {
        let mut bots = ComputerPlayers::default();
        let turn = TurnInfo {
            player_id: 232,
            soldier_id: 70,
        };
        assert!(!bots.start_turn(turn, |_, _, _, _| unreachable!()));
        bots.add_with_name_word(NewBot::from_level(232, 1000), 0);
        assert_eq!(bots.get(232).unwrap().state(), BOT_STATE_READY);
        let mut result = None;
        assert!(bots.start_turn(turn, |tx, params, previous, through| {
            assert_eq!(params.limit, 200);
            assert!(previous.is_empty() && !through);
            result = Some(tx);
            None
        }));
        assert_eq!(bots.get(232).unwrap().state(), BOT_STATE_RUNNING);
        let tick = GraphwarEvent::Tick(ge::TickEvent { current_tick: 1 });
        bots.handle_tick(&tick);
        assert!(!bots.start_turn(turn, |_, _, _, _| unreachable!()));
        result
            .unwrap()
            .send(vec![FunctionResult::new(vec![crate::Token::constant(1.)])])
            .unwrap();
        bots.handle_tick(&tick);
        assert_eq!(bots.get(232).unwrap().state(), BOT_STATE_READY);
        bots.event_queue.borrow_mut().drain_entries();
        bots.handle_tick(&tick);
        assert!(bots.event_queue.borrow_mut().drain_entries().is_empty());
    }

    #[test]
    fn mode_selects_candidate_count_and_branch() {
        let p = BotData::new(NewBot::from_level(7, 26)).params;
        assert_eq!(p.search(VarMode::Normal).population, 200);
        assert_eq!(p.search(VarMode::DiffEq).population, 40);
    }

    #[test]
    fn entity_removed_erases_the_bot() {
        let mut bots = ComputerPlayers::default();
        bots.add_with_name_word(NewBot::from_level(7, 4), 0);
        assert_eq!(bots.len(), 1);
        let removed = GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 7 });
        bots.handle_entity_removed_event(&removed);
        assert!(bots.is_empty());
        bots.handle_entity_removed_event(&removed);
        assert!(bots.is_empty());
    }

    /// 订阅的三条事件，名字与长度对得上（长度就是 strlen）。
    #[test]
    fn subscription_names_and_lengths() {
        for (name, len) in SUBSCRIBED_EVENTS {
            assert_eq!(name.len(), len, "{name}");
        }
    }

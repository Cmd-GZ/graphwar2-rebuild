    use super::*;
    use crate::graphwar_event as ge;
    use crate::_scaffold::re_meta::graphwar_game_server::{
        ROOM_INFO_LOCAL_ADDR, ROOM_INFO_UPDATE_CLOSURE_ARM64_SIZE, ROOM_INFO_UPDATE_CLOSURE_X86_SIZE,
    };
    use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use crate::graphwar_turn_manager::TurnMode;

    /// 使用完整服务器容器，在连接管理器里设置本地端口，通过订阅事件触发更新闭包。
    struct Fixture {
        data: GameServerData,
        game_state_manager: Rc<RefCell<GraphwarGameStateManager>>,
        player_manager: Rc<RefCell<GraphwarPlayerManager>>,
        mode_manager: Rc<RefCell<GraphwarModeManager>>,
        turn_manager: Rc<RefCell<GraphwarTurnManager>>,
        state: Arc<Mutex<bool>>,
        room_info: Arc<Mutex<GameInfo>>,
    }

    fn fixture() -> Fixture {
        let mut gsm = GraphwarGameStateManager::default();
        gsm.game_name = "Alpha".into();
        gsm.lock = true;
        gsm.state = GameState::WaitingForFunctions;
        let game_state_manager = Rc::new(RefCell::new(gsm));
        let player_manager = Rc::new(RefCell::new(GraphwarPlayerManager::default()));
        player_manager.borrow_mut().add_player(1, 10);
        player_manager.borrow_mut().add_player(2, 20);
        let mode_manager = Rc::new(RefCell::new(GraphwarModeManager::with_modes(
            AxisMode::OnlyMain,
            FunctionMode::DiffEqFunction,
            TimeMode::Timer2m,
        )));
        let turn_manager = Rc::new(RefCell::new(GraphwarTurnManager::default()));
        turn_manager
            .borrow_mut()
            .set_turn_mode(TurnMode::SimultaneousTurns);

        let state = Arc::new(Mutex::new(false));
        let room_info = Arc::new(Mutex::new(GameInfo::default()));
        let mut data = GameServerData::new(Arc::clone(&state), Arc::clone(&room_info));
        let modules = Rc::clone(&data.modules);
        {
            let mut container = modules.borrow_mut();
            container.add_module(Rc::clone(&game_state_manager));
            container.add_module(Rc::clone(&player_manager));
            container.add_module(Rc::clone(&mode_manager));
            container.add_module(Rc::clone(&turn_manager));
        }

        let (connection, _) = GraphwarServerConnectionHandler::new(
            &mut GraphwarEventHandler::default(),
            data.event_queue.clone(),
            Rc::downgrade(&modules),
            || TcpListener::bind("127.0.0.1:0"),
            false,
        ).unwrap();
        connection.borrow_mut().local_port = 35245;
        modules.borrow_mut().add_module(connection);
        let before = Rc::strong_count(&modules);
        data.subscribe_to_room_info_updates::<TcpListener>();
        assert_eq!(Rc::strong_count(&modules), before + 9);
        assert_eq!(Arc::strong_count(&state), 11);
        assert_eq!(Arc::strong_count(&room_info), 11);

        Fixture {
            data,
            game_state_manager,
            player_manager,
            mode_manager,
            turn_manager,
            state,
            room_info,
        }
    }

    /// 闭包体把 `GameInfo` 的 **9 个字段**逐项写成管理器快照：
    /// `::1` 地址、房名、锁位、玩家数、`game_state`、四项模式。
    #[test]
    fn closure_syncs_all_nine_game_info_fields_from_manager_snapshots() {
        let mut f = fixture();
        assert!(f.data.event_handler.dispatch(&GraphwarEvent::LockInfo(ge::LockInfoEvent { lock: false })));

        let info = f.room_info.lock().expect("GameInfo");
        assert_eq!(info.room_name, "Alpha");
        assert_eq!(info.game_state, GameState::WaitingForFunctions);
        assert_eq!(info.current_player_count, 2);
        assert_eq!(info.address.to_string(), "[::1]:35245");
        assert_eq!(info.axis_mode, AxisMode::OnlyMain);
        assert_eq!(info.function_mode, FunctionMode::DiffEqFunction);
        assert_eq!(info.turn_mode, TurnMode::SimultaneousTurns);
        assert_eq!(info.time_mode, TimeMode::Timer2m);
        assert!(info.locked);
        drop(info);

        // 捕获 `+0x08` 的"有更新"字节：每次整播都置 1。
        assert!(*f.state.lock().unwrap());
    }

    /// 管理器状态改了之后再触发一次，`GameInfo` **整份覆盖**（不是只改变化的字段）。
    #[test]
    fn second_trigger_overwrites_the_whole_game_info() {
        let mut f = fixture();
        assert!(f.data.event_handler.dispatch(&GraphwarEvent::LockInfo(ge::LockInfoEvent { lock: false })));
        assert_eq!(f.room_info.lock().unwrap().room_name, "Alpha");

        // ① 改 4 个管理器。
        {
            let mut gsm = f.game_state_manager.borrow_mut();
            gsm.game_name = "Beta".into();
            gsm.lock = false;
            gsm.state = GameState::ExecutingResults;
        }
        f.player_manager.borrow_mut().add_player(3, 30);
        f.player_manager.borrow_mut().add_player(4, 40);
        f.player_manager.borrow_mut().add_player(5, 50);
        {
            let mut modes = f.mode_manager.borrow_mut();
            modes.axis_mode = AxisMode::EveryFive;
            modes.function_mode = FunctionMode::NormalFunction;
            modes.time_mode = TimeMode::TimerInf;
        }
        f.turn_manager
            .borrow_mut()
            .set_turn_mode(TurnMode::SequentialTurns);

        // ② 连接管理器提供新端口，共享更新位从 false 起步。
        {
            let connection = f.data.modules.borrow().get_module::<GraphwarServerConnectionHandler>().unwrap();
            connection.borrow_mut().local_port = 40000;
            *f.state.lock().unwrap() = false;
        }

        // ③ 第二次触发。
        assert!(f.data.event_handler.dispatch(&GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: 5,
            connection_id: 50,
        })));

        let info = f.room_info.lock().expect("GameInfo");
        assert_eq!(info.room_name, "Beta");
        assert_eq!(info.game_state, GameState::ExecutingResults);
        assert_eq!(info.current_player_count, 5);
        assert_eq!(info.address.to_string(), "[::1]:40000");
        assert_eq!(info.axis_mode, AxisMode::EveryFive);
        assert_eq!(info.function_mode, FunctionMode::NormalFunction);
        assert_eq!(info.turn_mode, TurnMode::SequentialTurns);
        assert_eq!(info.time_mode, TimeMode::TimerInf);
        assert!(!info.locked);
        drop(info);

        assert!(*f.state.lock().unwrap());
    }

    /// 9 条事件名逐条登记（与 arm64 `0x484624..0x484a3c` / x86 `0x451560..0x451913` 同序）。
    #[test]
    fn subscription_registers_the_nine_observed_events_in_order() {
        let f = fixture();
        assert_eq!(ROOM_INFO_UPDATE_EVENTS.len(), 9);
        for name in ROOM_INFO_UPDATE_EVENTS {
            assert_eq!(
                f.data.room_info_subscriber_count(name),
                1,
                "{name} 应恰好注册一次"
            );
        }
        // 事件名长度 = 反汇编里 `mov w2,#imm` / `mov edx,imm` 的立即数。
        let expected = [20usize, 17, 21, 20, 24, 20, 20, 20, 15];
        for (name, len) in ROOM_INFO_UPDATE_EVENTS.iter().zip(expected) {
            assert_eq!(name.len(), len, "{name}");
        }
        assert_eq!(ROOM_INFO_LOCAL_ADDR, "::1");
        assert_eq!(ROOM_INFO_UPDATE_CLOSURE_X86_SIZE, 0x8f9);
        assert_eq!(ROOM_INFO_UPDATE_CLOSURE_ARM64_SIZE, 0x8d4);
    }

    #[test]
    fn room_snapshots_are_published_by_nine_independent_subscriptions() {
        let mut f = fixture();
        let events = [
            GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent { game_name: String::new() }),
            GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent { player_id: 99, connection_id: 100 }),
            GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GameState::Connecting }),
            GraphwarEvent::AxisModeInfo(ge::AxisModeInfoEvent { axis_mode: AxisMode::NoAxis }),
            GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent { function_mode: FunctionMode::NormalFunction }),
            GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent { turn_mode: TurnMode::SequentialTurns }),
            GraphwarEvent::TimeModeInfo(ge::TimeModeInfoEvent { time_mode: TimeMode::Timer30s }),
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 42 }),
            GraphwarEvent::LockInfo(ge::LockInfoEvent { lock: false }),
        ];
        for (i, event) in events.iter().enumerate() {
            *f.state.lock().unwrap() = false;
            let label = format!("Room {i}");
            f.game_state_manager.borrow_mut().game_name = label.clone();
            assert!(f.data.event_handler.dispatch(event));
            assert!(*f.state.lock().unwrap());
            let info = f.room_info.lock().unwrap();
            assert_eq!(info.room_name, label);
            assert_eq!(info.current_player_count, 2);
            assert!(info.locked);
        }

        let before = Rc::strong_count(&f.data.modules);
        drop(f.data.event_handler);
        assert_eq!(Rc::strong_count(&f.data.modules), before - 9);
        assert_eq!(Arc::strong_count(&f.state), 2);
        assert_eq!(Arc::strong_count(&f.room_info), 2);
    }

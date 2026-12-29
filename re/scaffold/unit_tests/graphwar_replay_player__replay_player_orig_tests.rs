    use super::*;

    use std::cell::RefCell;
    use std::rc::Rc;
    use crate::_scaffold::re_meta::graphwar_replay_player::{
        REPLAY_EVENT_STRIDE, REPLAY_EVENT_TICK_OFFSET, TICK_HANDLER_TICK_OFFSET,
    };
    use crate::_scaffold::replay::probe::{ClockOp, Observer, Subscription};
    use crate::graphwar_game_state_manager::GraphwarGameState;

    #[derive(Debug, PartialEq, Eq)]
    enum Call {
        Dispatch(u32),
        Pump(u32),
        SetTick(u32),
        ClientTick(u32),
        Sync(u32),
        Freeze,
        Toggle,
    }

    #[derive(Default)]
    struct Trace {
        dispatched: Vec<u32>,
        tick_handler_tick: Vec<u32>,
        tick_reads: usize,
        state_after_pump: Option<u8>,
        counter_after_dispatch: Option<u32>,
        panic_on_dispatch: Option<u32>,
        freezes: usize,
        calls: Vec<Call>,
    }

    struct Watch {
        trace: Rc<RefCell<Trace>>,
        clock: Rc<RefCell<GraphwarTickHandler>>,
    }

    impl Observer for Watch {
        fn delivery(&self, ev: &EventInfo) {
            let mut t = self.trace.borrow_mut();
            t.dispatched.push(ev.tick);
            t.calls.push(Call::Dispatch(ev.tick));
            if let Some(tick) = t.counter_after_dispatch {
                self.clock.borrow_mut().current_tick = tick;
            }
            assert_ne!(t.panic_on_dispatch, Some(ev.tick), "dispatch interrupted");
        }

        fn pumped(&self, client: &GraphwarGameClient) {
            let mut t = self.trace.borrow_mut();
            t.calls.push(Call::Pump(self.clock.borrow().current_tick));
            if let Some(state) = t.state_after_pump {
                client.get_module::<GraphwarGameStateManager>().borrow_mut().state =
                    GraphwarGameState::from_u8(state).unwrap();
            }
        }

        fn step(&self) {
            let tick = self.clock.borrow().current_tick;
            self.trace.borrow_mut().calls.push(Call::ClientTick(tick));
        }

        fn clock(&self, op: ClockOp) {
            let mut t = self.trace.borrow_mut();
            let call = match op {
                ClockOp::Read => {
                    t.tick_reads += 1;
                    return;
                }
                ClockOp::SetTick(tick) => {
                    t.tick_handler_tick.push(tick);
                    Call::SetTick(tick)
                }
                ClockOp::Sync(tick) => Call::Sync(tick),
                ClockOp::Freeze => {
                    t.freezes += 1;
                    Call::Freeze
                }
                ClockOp::Toggle => Call::Toggle,
            };
            t.calls.push(call);
        }
    }

    // Use the registered client and its real clock for both catch-up loops.
    struct Recorder {
        client: GraphwarGameClient,
        clock: Rc<RefCell<GraphwarTickHandler>>,
        trace: Rc<RefCell<Trace>>,
        _watch: Subscription,
    }

    impl Recorder {
        fn new(state_byte: u8) -> Self {
            let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
            let clock = client.get_module::<GraphwarTickHandler>();
            client.get_module::<GraphwarGameStateManager>().borrow_mut().state =
                GraphwarGameState::from_u8(state_byte).unwrap();
            let trace = Rc::new(RefCell::new(Trace::default()));
            let watch = Watch { trace: trace.clone(), clock: clock.clone() };
            let _watch = Subscription::new(&client, watch);
            Self { client, clock, trace, _watch }
        }
    }

    fn ev(tick: u32) -> EventInfo {
        use crate::graphwar_event::{GraphwarEvent, TickEvent};
        EventInfo {
            tick,
            event: GraphwarEvent::Tick(TickEvent { current_tick: tick }),
        }
    }

    fn player(ticks: &[u32], checkpoints: &[u32]) -> GraphwarReplayPlayer {
        GraphwarReplayPlayer {
            cursor: None,
            events: ticks.iter().map(|&t| ev(t)).collect(),
            checkpoints: checkpoints.to_vec(),
            clip_checkpoints: Vec::new(),
            tick: 0,
        }
    }

    /// `inject_events` 的上界是**开区间**：`0x3d62b4 cmp ecx,[rsp]` + `jae` ⇒ `tick == until` 不注入。
    #[test]
    fn inject_events_stops_before_until_tick() {
        let mut p = player(&[10, 20, 30, 40], &[]);
        let mut t = Recorder::new(0);
        p.inject_events(0, 30, &mut t.client);
        assert_eq!(t.trace.borrow().dispatched, vec![10, 20], "tick 30 是上界，不含");
        // Windows 0x18018e33d：尾段写 until=30，不停在最后注入事件的 20。
        assert_eq!(p.tick, 30);
        assert_eq!(t.clock.borrow().current_tick, 30);
        assert_eq!(t.trace.borrow().calls.last(), Some(&Call::Sync(30)));
        assert_eq!(p.cursor, Some(1), "cursor = 最后注入的下标");
    }

    /// Windows 0x18018e077/e08f：状态 <2 只写计数器，>=2 则强制 tick + 泵追赶。
    #[test]
    fn tick_handler_sync_is_gated_by_state_byte() {
        for state in [0, 1] {
            let mut p = player(&[2, 4], &[]);
            let mut t = Recorder::new(state);
            p.inject_events(0, 6, &mut t.client);
            assert_eq!(t.trace.borrow().tick_handler_tick, vec![2, 4]);
            assert_eq!(
                t.trace.borrow().calls,
                vec![
                    Call::Dispatch(2),
                    Call::Pump(0),
                    Call::SetTick(2),
                    Call::Dispatch(4),
                    Call::Pump(2),
                    Call::SetTick(4),
                    Call::ClientTick(5),
                    Call::Pump(5),
                    Call::ClientTick(6),
                    Call::Pump(6),
                    Call::Sync(6),
                ]
            );
            assert_eq!(p.tick, 6);
        }
        for state in 2..=7 {
            let mut p = player(&[2, 4], &[]);
            let mut t = Recorder::new(state);
            t.clock.borrow_mut().frozen_now = Some(std::time::Instant::now()); // 已暂停也必须强制追赶。
            p.inject_events(0, 6, &mut t.client);
            assert!(t.trace.borrow().tick_handler_tick.is_empty());
            assert_eq!(
                t.trace.borrow().calls,
                vec![
                    Call::Dispatch(2),
                    Call::Pump(0),
                    Call::ClientTick(1),
                    Call::Pump(1),
                    Call::ClientTick(2),
                    Call::Pump(2),
                    Call::Dispatch(4),
                    Call::Pump(2),
                    Call::ClientTick(3),
                    Call::Pump(3),
                    Call::ClientTick(4),
                    Call::Pump(4),
                    Call::ClientTick(5),
                    Call::Pump(5),
                    Call::ClientTick(6),
                    Call::Pump(6),
                    Call::Sync(6),
                ]
            );
            assert_eq!(p.tick, 6);
            assert_eq!(t.trace.borrow().freezes, 0);
        }
    }

    /// Windows 0x18018e31d/e329/e331/e33d/e351：from 越界只跳事件循环，仍走尾段。
    #[test]
    fn inject_events_from_past_end_runs_final_tail() {
        let mut p = player(&[10], &[]);
        let mut t = Recorder::new(0);
        p.inject_events(1, 3, &mut t.client);
        assert!(t.trace.borrow().dispatched.is_empty());
        assert_eq!(p.cursor, None);
        assert_eq!(p.tick, 3);
        assert_eq!(
            t.trace.borrow().calls,
            vec![
                Call::ClientTick(1),
                Call::Pump(1),
                Call::ClientTick(2),
                Call::Pump(2),
                Call::ClientTick(3),
                Call::Pump(3),
                Call::Sync(3),
            ]
        );
    }

    /// 首检查点：空表 ⇒ tick 0（`0x3d6b20 xor edx,edx`）；非空 ⇒ `checkpoints[0]`（`0x3d6aa2`）。
    #[test]
    fn first_checkpoint_uses_head_or_zero() {
        let mut p = player(&[5, 50, 500], &[100, 300]);
        let mut t = Recorder::new(0);
        p.go_to_first_checkpoint(&mut t.client);
        assert_eq!(t.trace.borrow().tick_handler_tick.first(), Some(&100));
        assert_eq!(t.trace.borrow().dispatched, vec![5, 50], "注入到 100 之前");
        assert_eq!(t.trace.borrow().freezes, 1, "尾部冻结一次");

        let mut p = player(&[5, 50], &[]);
        let mut t = Recorder::new(0);
        p.go_to_first_checkpoint(&mut t.client);
        assert_eq!(t.trace.borrow().tick_handler_tick.first(), Some(&0));
        assert!(t.trace.borrow().dispatched.is_empty(), "until=0 ⇒ 一条都不注入");
        assert_eq!(t.trace.borrow().freezes, 1);
    }

    /// 「下一个检查点」= 第一个**严格大于**当前 tick 的检查点；起点 = 已注入过则 cursor+1。
    #[test]
    fn next_checkpoint_is_upper_bound_and_resumes_after_cursor() {
        let mut p = player(&[5, 50, 150, 250, 350], &[100, 200, 300]);
        p.tick = 200; // 正好在一个检查点上 ⇒ 目标应是 300（严格大于）

        p.cursor = Some(1); // 已注入到下标 1（tick 50）
        let mut t = Recorder::new(0);
        p.go_to_next_checkpoint(&mut t.client);
        assert_eq!(
            t.trace.borrow().dispatched,
            vec![150, 250],
            "从 cursor+1=2 起，注入到 300 之前"
        );
        assert_eq!(t.trace.borrow().freezes, 1);
    }

    /// 没有更大的检查点：不注入、不写 tick（`0x3d6914 jae`），但仍然冻结时钟。
    #[test]
    fn next_checkpoint_absent_still_freezes_clock() {
        let mut p = player(&[5, 50, 150], &[100, 200]);
        p.tick = 900;
        let mut t = Recorder::new(0);
        p.go_to_next_checkpoint(&mut t.client);
        assert!(t.trace.borrow().dispatched.is_empty());
        assert!(t.trace.borrow().tick_handler_tick.is_empty());
        assert_eq!(t.trace.borrow().freezes, 1);
    }

    /// 「上一个检查点」= 最后一个**严格小于**当前 tick 的检查点；TickHandler 的 tick 写成**首项**。
    #[test]
    fn previous_checkpoint_writes_head_tick_not_target() {
        let mut p = player(&[50, 150, 250, 350], &[100, 200, 300]);
        p.tick = 250;
        let mut t = Recorder::new(0);
        p.go_to_previous_checkpoint(&mut t.client);
        // 目标 = 200（严格小于 250 的最后一个）；TickHandler tick 写首项 100（0x3d6c78）
        assert_eq!(
            t.trace.borrow().tick_handler_tick.first(),
            Some(&100),
            "写的是 checkpoints[0]"
        );
        assert_eq!(t.trace.borrow().dispatched, vec![50, 150], "从 0 号事件注入到 200 之前");
        assert_eq!(t.trace.borrow().freezes, 1);
    }

    /// Windows 0x18018e9b7/e9bb：查找下标饱和减一，早于或等于首项仍回到首项。
    #[test]
    fn previous_checkpoint_clamps_to_first_before_or_at_head() {
        for current in [0, 10, 100] {
            let mut p = player(&[5, 50], &[100, 200]);
            p.tick = current;

            p.cursor = Some(1);
            let mut t = Recorder::new(0);
            p.go_to_previous_checkpoint(&mut t.client);
            assert_eq!(t.trace.borrow().dispatched, vec![5, 50], "始终从文件第 0 项重新注入");
            assert_eq!(t.trace.borrow().tick_handler_tick.first(), Some(&100));
            assert_eq!(p.tick, 100);
            assert_eq!(t.clock.borrow().current_tick, 100);
            assert_eq!(t.trace.borrow().calls.last(), Some(&Call::Freeze));
            assert_eq!(t.trace.borrow().freezes, 1);
        }
    }

    /// Windows 0x18018e9bf/e9c2：只有空表才没有 previous 目标，仍执行冻结尾巴。
    #[test]
    fn previous_checkpoint_empty_still_freezes_clock() {
        let mut p = player(&[5, 50], &[]);
        p.tick = 10;
        let mut t = Recorder::new(0);
        p.go_to_previous_checkpoint(&mut t.client);
        assert!(t.trace.borrow().dispatched.is_empty());
        assert!(t.trace.borrow().tick_handler_tick.is_empty());
        assert_eq!(p.tick, 10);
        assert_eq!(p.cursor, None);
        assert_eq!(t.trace.borrow().calls, vec![Call::Freeze]);
    }

    /// 已暂停时不重复冻结（`0x3d6981 jne` 跳过整段）。
    #[test]
    fn already_frozen_clock_is_not_frozen_again() {
        let mut p = player(&[5], &[100]);
        let mut t = Recorder::new(0);
        t.clock.borrow_mut().frozen_now = Some(std::time::Instant::now());
        p.go_to_first_checkpoint(&mut t.client);
        assert_eq!(t.trace.borrow().freezes, 0);
    }

    /// Windows new 0x18018eb60/ebd6/ebdb/ec3a/ec5a/ec80：两表分流、末条、wrapping +9。
    #[test]
    fn new_builds_distinct_sorted_checkpoint_tables_in_file_order() {
        use crate::graphwar_effect_manager::EffectType;
        use crate::graphwar_event::{GraphwarEvent, GameStateInfoEvent, EffectInfoEvent};
        use crate::graphwar_game_state_manager::GraphwarGameState as GameState;
        let state = |tick, game_state| EventInfo {
            tick,
            event: GraphwarEvent::GameStateInfo(GameStateInfoEvent { game_state }),
        };
        let effect = |tick, effect_type, start_tick| EventInfo {
            tick,
            event: GraphwarEvent::EffectInfo(EffectInfoEvent {
                effect_id: 1,
                pos_x: 0.,
                pos_y: 0.,
                effect_type,
                start_tick,
            }),
        };
        let events = vec![
            ev(900),
            state(30, GameState::ExecutingResults),
            state(12, GameState::WaitingForFunctions),
            effect(90, EffectType::Explosion, 21),
            effect(91, EffectType::Explosion, 4294967292),
            effect(92, EffectType::Death, 90),
            state(93, GameState::Setup),
            state(12, GameState::WaitingForFunctions),
            ev(20),
        ];
        let p = GraphwarReplayPlayer::new(events.clone());
        assert_eq!(p.events, events, "事件不排序，保留文件回退和同 tick 内顺序");
        assert_eq!(p.checkpoints, vec![5, 20, 30]);
        assert_eq!(p.clip_checkpoints, vec![12, 20]);
        assert_eq!((p.cursor, p.tick), (None, 0));
    }

    #[test]
    fn constructors_keep_empty_tables_and_zero_progress_for_empty_events() {
        for p in [
            GraphwarReplayPlayer::default(),
            GraphwarReplayPlayer::new(Vec::new()),
        ] {
            assert!(p.events.is_empty());
            assert!(p.checkpoints.is_empty());
            assert!(p.clip_checkpoints.is_empty());
            assert_eq!((p.cursor, p.tick), (None, 0));
        }
        let p = GraphwarReplayPlayer::new(vec![ev(7)]);
        assert_eq!(p.checkpoints, vec![7]);
        assert_eq!(p.clip_checkpoints, vec![7]);
    }

    /// Windows process 0x18018f158/1b0/1b4/2f8：采样一次、含上界、文件顺序、只分发。
    #[test]
    fn process_is_inclusive_in_file_order_and_captures_counter_once() {
        let mut p = player(&[2, 2, 1, 6, 3], &[]);
        let mut t = Recorder::new(0);
        t.clock.borrow_mut().current_tick = 2;
        t.trace.borrow_mut().counter_after_dispatch = Some(100);
        p.process(&mut t.client);
        assert_eq!(t.trace.borrow().dispatched, vec![2, 2, 1]);
        assert_eq!(
            t.trace.borrow().calls,
            vec![Call::Dispatch(2), Call::Dispatch(2), Call::Dispatch(1)]
        );
        assert_eq!(t.trace.borrow().tick_reads, 1);
        assert_eq!((p.cursor, p.tick), (Some(2), 2));
        assert_eq!(
            t.clock.borrow().current_tick, 100,
            "dispatch 后计数器改变不改变本轮的截止 tick"
        );

        t.trace.borrow_mut().counter_after_dispatch = None;
        t.clock.borrow_mut().current_tick = 6;
        t.trace.borrow_mut().calls.clear();
        p.process(&mut t.client);
        assert_eq!(t.trace.borrow().dispatched, vec![2, 2, 1, 6, 3]);
        assert_eq!(t.trace.borrow().calls, vec![Call::Dispatch(6), Call::Dispatch(3)]);
        assert_eq!(t.trace.borrow().tick_reads, 2);
        assert_eq!((p.cursor, p.tick), (Some(4), 6));
    }

    /// Windows 0x18018f1ba/1c1 在 clone/dispatch 前写游标。
    #[test]
    fn process_commits_cursor_before_dispatch() {
        let mut p = player(&[10, 20], &[]);
        p.tick = 77;
        let mut t = Recorder::new(0);
        t.clock.borrow_mut().current_tick = 100;
        t.trace.borrow_mut().panic_on_dispatch = Some(20);
        let interrupted =
            std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| p.process(&mut t.client)));
        assert!(interrupted.is_err());
        assert_eq!(p.cursor, Some(1));
        assert_eq!(p.tick, 77, "播放器 tick 只在 process 尾部写采样值");
    }

    /// Windows 0x18018f174/2f8：EOF / 空表都更新 self.tick，没有自动暂停或重播分支。
    #[test]
    fn process_does_not_pause_or_restart_at_eof_and_updates_empty_player() {
        let mut p = player(&[1], &[]);
        let mut t = Recorder::new(0);
        for tick in [10, 20, 0] {
            t.clock.borrow_mut().current_tick = tick;
            p.process(&mut t.client);
            assert_eq!(p.tick, tick);
            assert_eq!(p.cursor, Some(0));
            assert!(!p.is_paused(&t.client));
        }
        assert_eq!(
            t.trace.borrow().calls,
            vec![Call::Dispatch(1)],
            "EOF 后不重启、不泵、不冻结或同步"
        );
        assert_eq!(t.trace.borrow().tick_reads, 3);

        let mut p = GraphwarReplayPlayer::default();
        t.clock.borrow_mut().current_tick = 55;
        t.trace.borrow_mut().calls.clear();
        p.process(&mut t.client);
        assert_eq!((p.cursor, p.tick), (None, 55));
        assert!(t.trace.borrow().calls.is_empty());
    }

    /// Windows 0x18018e063 在 e077 前：读到的是 pump 后的状态。
    #[test]
    fn inject_events_uses_state_after_event_pump() {
        let mut p = player(&[2], &[]);
        let mut t = Recorder::new(0);
        t.trace.borrow_mut().state_after_pump = Some(2);
        p.inject_events(0, 3, &mut t.client);
        assert_eq!(
            t.trace.borrow().calls,
            vec![
                Call::Dispatch(2),
                Call::Pump(0),
                Call::ClientTick(1),
                Call::Pump(1),
                Call::ClientTick(2),
                Call::Pump(2),
                Call::ClientTick(3),
                Call::Pump(3),
                Call::Sync(3),
            ]
        );

        let mut p = player(&[2], &[]);
        let mut t = Recorder::new(2);
        t.trace.borrow_mut().state_after_pump = Some(0);
        p.inject_events(0, 3, &mut t.client);
        assert_eq!(
            t.trace.borrow().calls,
            vec![
                Call::Dispatch(2),
                Call::Pump(0),
                Call::SetTick(2),
                Call::ClientTick(3),
                Call::Pump(3),
                Call::Sync(3),
            ]
        );
    }

    /// Windows 0x18018e31d..e37f：空文件也推进到 until，计数器已在目标之后则只同步。
    #[test]
    fn empty_injection_keeps_unconditional_tail_without_rewinding_clock() {
        let mut p = GraphwarReplayPlayer::default();
        let mut t = Recorder::new(2);
        p.inject_events(0, 2, &mut t.client);
        assert_eq!(
            t.trace.borrow().calls,
            vec![
                Call::ClientTick(1),
                Call::Pump(1),
                Call::ClientTick(2),
                Call::Pump(2),
                Call::Sync(2),
            ]
        );
        assert_eq!((p.cursor, p.tick), (None, 2));

        t.trace.borrow_mut().calls.clear();
        t.clock.borrow_mut().current_tick = 7;

        p.cursor = Some(9);
        p.inject_events(usize::MAX, 0, &mut t.client);
        assert_eq!(t.trace.borrow().calls, vec![Call::Sync(7)]);
        assert_eq!((p.cursor, p.tick), (Some(9), 0));
        assert_eq!(t.clock.borrow().current_tick, 7);
    }

    /// Windows 0x18018e0b9：高状态事件 tick 回退时不倒退计数器；尾段仍按 until 推进。
    #[test]
    fn injection_keeps_file_order_for_regressing_ticks_and_does_not_clamp_eof() {
        let mut p = player(&[3, 1], &[]);
        let mut t = Recorder::new(2);
        p.inject_events(0, 5, &mut t.client);
        assert_eq!(t.trace.borrow().dispatched, vec![3, 1]);
        assert_eq!((p.cursor, p.tick), (Some(1), 5));
        assert!(t.trace.borrow().tick_handler_tick.is_empty());
        assert_eq!(
            t.trace.borrow().calls,
            vec![
                Call::Dispatch(3),
                Call::Pump(0),
                Call::ClientTick(1),
                Call::Pump(1),
                Call::ClientTick(2),
                Call::Pump(2),
                Call::ClientTick(3),
                Call::Pump(3),
                Call::Dispatch(1),
                Call::Pump(3),
                Call::ClientTick(4),
                Call::Pump(4),
                Call::ClientTick(5),
                Call::Pump(5),
                Call::Sync(5),
            ]
        );
    }

    /// Windows previous 0x18018e9ad：相等检查点的目标是前一项。
    #[test]
    fn previous_checkpoint_at_interior_checkpoint_selects_preceding_entry() {
        let mut p = player(&[50, 150, 250], &[100, 200, 300]);
        p.tick = 200;
        let mut t = Recorder::new(0);
        p.go_to_previous_checkpoint(&mut t.client);
        assert_eq!(t.trace.borrow().dispatched, vec![50]);
        assert_eq!(p.tick, 100);
        assert_eq!(t.trace.borrow().tick_handler_tick.first(), Some(&100));
    }

    /// Windows 0x18018e580：+1 包裹，cursor 续播，只有 inject 尾段，没有 pause。
    #[test]
    fn next_tick_resumes_without_pausing_and_wraps_u32() {
        let mut p = player(&[5, 6], &[]);
        p.tick = 5;
        let mut t = Recorder::new(0);
        t.clock.borrow_mut().current_tick = 5;
        p.go_to_next_tick(&mut t.client);
        assert_eq!(t.trace.borrow().dispatched, vec![5], "严格到 6，tick 6 留给下轮");
        assert_eq!((p.cursor, p.tick), (Some(0), 6));
        p.go_to_next_tick(&mut t.client);
        assert_eq!(t.trace.borrow().dispatched, vec![5, 6]);
        assert_eq!((p.cursor, p.tick), (Some(1), 7));
        assert!(!p.is_paused(&t.client));
        assert_eq!(t.trace.borrow().freezes, 0);

        let mut p = GraphwarReplayPlayer::default();
        p.tick = u32::MAX;
        let mut t = Recorder::new(2);
        t.clock.borrow_mut().current_tick = u32::MAX;
        p.go_to_next_tick(&mut t.client);
        assert_eq!(p.tick, 0);
        assert_eq!(t.trace.borrow().calls, vec![Call::Sync(u32::MAX)]);
    }


    /// Windows pause/is_paused/toggle_pause：共享 TickHandler 的暂停状态，不造第二份状态机。
    #[test]
    fn pause_wrappers_delegate_and_pause_is_idempotent() {
        let p = GraphwarReplayPlayer::default();
        let t = Recorder::new(0);
        assert!(!p.is_paused(&t.client));
        p.pause(&t.client);
        p.pause(&t.client);
        assert!(p.is_paused(&t.client));
        assert_eq!(t.trace.borrow().freezes, 1);
        p.toggle_pause(&t.client);
        assert!(!p.is_paused(&t.client));
        p.toggle_pause(&t.client);
        assert!(p.is_paused(&t.client));
        assert_eq!(t.trace.borrow().calls, vec![Call::Freeze, Call::Toggle, Call::Toggle]);
        assert_eq!((p.cursor, p.tick), (None, 0));
    }

    #[test]
    fn frozen_seeks_read_the_clock_before_requesting_an_exclusive_borrow() {
        let mut player = GraphwarReplayPlayer::default();
        let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let clock = client.get_module::<GraphwarTickHandler>();
        player.pause(&client);
        let reader = clock.borrow();
        let frozen = reader.frozen_now.unwrap();
        player.pause(&client);
        player.go_to_previous_checkpoint(&mut client);
        player.go_to_next_checkpoint(&mut client);
        assert!(player.is_paused(&client));
        assert_eq!(reader.frozen_now, Some(frozen));
    }

    #[test]
    fn an_empty_range_does_not_borrow_the_state() {
        let mut player = GraphwarReplayPlayer::default();
        let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let state = client.get_module::<GraphwarGameStateManager>();
        let _writer = state.borrow_mut();
        let clock = client.get_module::<GraphwarTickHandler>();
        let before = (Rc::strong_count(&state), Rc::strong_count(&clock));
        player.inject_events(0, 0, &mut client);
        assert_eq!((Rc::strong_count(&state), Rc::strong_count(&clock)), before);
        assert!(client.modules.try_borrow_mut().is_ok());
    }

    #[test]
    fn callbacks_see_the_expected_owners_but_no_outstanding_borrows() {
        use crate::graphwar_event::{GraphwarEvent, GameStateInfoEvent};
        for (jump, depth) in [("inject", 2), ("first", 3), ("previous", 3), ("next", 2)] {
            let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
            client.process_events();
            let clock = Rc::downgrade(&client.get_module::<GraphwarTickHandler>());
            let state = Rc::downgrade(&client.get_module::<GraphwarGameStateManager>());
            let registry = Rc::downgrade(&client.modules);
            let seen = Rc::new(RefCell::new(Vec::new()));
            let (observed, time, game) = (seen.clone(), clock.clone(), state.clone());
            client.subscribe_to_event("game_state_info_event", Box::new(move |_| {
                observed.borrow_mut().push((time.strong_count(), game.strong_count()));
                assert!(registry.upgrade().unwrap().try_borrow_mut().is_ok());
                assert!(time.upgrade().unwrap().try_borrow_mut().is_ok());
                assert!(game.upgrade().unwrap().try_borrow_mut().is_ok());
            }));
            let mut player = GraphwarReplayPlayer::new(vec![
                EventInfo {
                    tick: 0,
                    event: GraphwarEvent::GameStateInfo(GameStateInfoEvent {
                        game_state: GraphwarGameState::Setup,
                    }),
                },
                ev(2),
            ]);
            match jump {
                "inject" => player.inject_events(0, 2, &mut client),
                "first" => player.go_to_first_checkpoint(&mut client),
                "previous" => player.go_to_previous_checkpoint(&mut client),
                "next" => player.go_to_next_checkpoint(&mut client),
                _ => unreachable!(),
            }
            assert_eq!(*seen.borrow(), [(depth, 2)], "{jump}");
            assert_eq!((clock.strong_count(), state.strong_count()), (1, 1));
        }
    }

    /// 元素步长与 tick 偏移是反汇编里的立即数（`0x50` / `0x48`）。
    #[test]
    fn event_stride_and_tick_offset_match_the_binary() {
        assert_eq!(REPLAY_EVENT_STRIDE, 0x50);
        assert_eq!(REPLAY_EVENT_TICK_OFFSET, 0x48);
        assert_eq!(GAME_STATE_GATE_LIMIT, 2);
        assert_eq!(TICK_HANDLER_TICK_OFFSET, 0x58);
    }

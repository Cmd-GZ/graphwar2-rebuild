    use super::*;
    use crate::_scaffold::re_meta::graphwar_tick_handler::TICK_SECONDS_BITS;
    use crate::_scaffold::replay::player_truth::with_samples;
    use crate::_scaffold::server::tick_at;

    /// 常量与订阅名：16 666 666 = `0xfe502a`、1e9 = `0x3b9aca00`、60 = 那个整除判据。
    #[test]
    fn constants_are_the_ones_in_the_two_functions() {
        assert_eq!(NANOS_PER_TICK, 0xfe502a);
        assert_eq!(NANOS_PER_SECOND, 0x3b9aca00);
        assert_eq!(TICKS_PER_REQUEST, 60);
        assert_eq!(SUBSCRIPTION, "connected_to_server_event");
        let h = GraphwarTickHandler::default();

        assert_eq!(h.current_tick, 0);
    }

    /// 一次最小交互：`tick()` 三次 ⇒ 计数 3、发件箱 3 条 `TickEvent`，没有 `TickRequest`。
    #[test]
    fn three_ticks_make_three_tick_events() {
        let _: fn(&mut GraphwarTickHandler) = GraphwarTickHandler::tick;
        let mut h = GraphwarTickHandler::default();
        h.tick();
        assert_eq!(h.current_tick(), 1);
        h.tick();
        assert_eq!(h.current_tick(), 2);
        h.tick();
        assert_eq!(h.current_tick(), 3);
        assert_eq!(h.current_tick, 3);
        assert_eq!(h.take_outbox(), vec![Event::TickEvent; 3]);
        assert_eq!(h.elapsed, 3 * TICK);
        assert_eq!(h.elapsed.as_nanos(), 49_999_998);
    }

    /// 第 60 个 tick 多一条 `TickRequest`（`tick` 里那个判 60 整除的分支）。
    #[test]
    fn every_sixtieth_tick_also_requests() {
        let mut h = GraphwarTickHandler::default();
        for _ in 0..59 {
            h.tick();
        }
        assert_eq!(h.outbox_len(), 59, "前 59 个只有 TickEvent");
        let _ = h.take_outbox();
        h.tick();
        assert_eq!(h.current_tick(), 60);
        assert_eq!(h.take_outbox(), vec![Event::TickEvent, Event::TickRequest]);
    }

    /// `handle_connected_to_server_event` 只发一条 `TickRequest`，不动计数。
    #[test]
    fn connected_to_server_requests_a_tick() {
        let mut h = GraphwarTickHandler::default();
        let callback: fn(&mut GraphwarTickHandler, &GraphwarEvent) =
            GraphwarTickHandler::handle_connected_to_server_event;
        callback(&mut h, &GraphwarEvent::ConnectedToServer(
            ge::ConnectedToServerEvent { connection_id: 0 },
        ));
        assert_eq!(h.current_tick, 0);
        assert_eq!(h.take_outbox(), vec![Event::TickRequest]);

        // 订阅表筛选事件类型，回调本身不读取载荷。
        callback(&mut h, &GraphwarEvent::TickReply(ge::TickReplyEvent { current_tick: 91 }));
        assert_eq!(h.current_tick, 0);
        assert_eq!(h.take_outbox(), vec![Event::TickRequest]);
    }

    #[test]
    fn connected_subscription_stages_one_request_while_the_clock_is_alive() {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(queue.clone());
        let clock = GraphwarTickHandler::new(&mut handler, queue.clone());
        let connected = GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent {
            connection_id: u32::MAX,
        });
        queue.borrow_mut().set_buffering(true);
        assert!(handler.dispatch(&connected));
        assert_eq!((Rc::strong_count(&clock), Rc::weak_count(&clock)), (1, 2));
        assert_eq!(clock.borrow().current_tick(), 0);
        drop(clock);
        assert!(handler.dispatch(&connected));
        let mut queue = queue.borrow_mut();
        assert!(queue.get_event().is_none());
        assert_eq!(queue.staged_len(), 1);
        queue.send_buffer();
        assert!(matches!(queue.get_event(), Some(GraphwarEvent::TickRequest(_))));
        assert!(queue.get_event().is_none());
    }

    #[test]
    fn request_period_follows_the_wrapped_counter_in_both_queues() {
        for buffered in [false, true] {
            let mut h = GraphwarTickHandler::default();
            h.current_tick = u32::MAX - 16;
            h.queue.borrow_mut().set_buffering(buffered);
            let mut requests = vec![];
            for step in 1..=78 {
                h.tick();
                let mut queue = h.queue.borrow_mut();
                if buffered {
                    assert!(queue.get_event().is_none());
                    queue.send_buffer();
                }
                let Some(GraphwarEvent::Tick(tick)) = queue.get_event() else {
                    panic!("expected tick at step {step}");
                };
                if let Some(event) = queue.get_event() {
                    assert!(matches!(event, GraphwarEvent::TickRequest(_)));
                    requests.push((step, tick.current_tick));
                }
                assert!(queue.get_event().is_none());
            }
            assert_eq!(h.elapsed, 78 * TICK);
            assert_eq!(requests, [(1, u32::MAX - 15), (17, 0), (77, 60)]);
        }
    }

    /// The offline packet fit rounds to the nearest nominal tick.
    #[test]
    fn offline_estimate_at_half_a_second() {
        assert_eq!(tick_at(5, 0, 500), 35);
        assert_eq!(tick_at(5, 0, 0), 5);
        assert_eq!(tick_at(0, 0, 1000), 60);
    }

    #[test]
    fn offline_estimate_can_lead_the_live_clock() {
        let mut clock = GraphwarTickHandler::default();
        clock.set_tick(13_116);
        for ms in [8, 9, 16, 17] {
            clock.set_elapsed_time(Duration::from_millis(ms));
            let estimated = tick_at(13_116, 0, ms as i64);
            assert_eq!(estimated, if ms < 9 { 13_116 } else { 13_117 });
            assert_eq!(clock.should_tick(), ms == 17);
            assert_eq!(clock.current_tick(), 13_116);
        }
        clock.tick();
        assert!(!clock.should_tick());
        assert_eq!(clock.current_tick(), 13_117);
    }

    // -----------------------------------------------------------------
    // `get_fractional_tick`（0x519530）/ `get_time_to_tick`（0x519450）
    // -----------------------------------------------------------------

    /// **逐位**：除数就是 `.rodata 0x19f7f8` 那 8 个字节，不是 `1.0/60.0`。
    #[test]
    fn divisor_is_the_bit_exact_rodata_constant() {
        assert_eq!(tick_seconds().to_bits(), TICK_SECONDS_BITS);
        assert_eq!(TICK_SECONDS_BITS, 0x3f91_1111_059d_0921);
        // 与 1/60 差在最后几位 —— 光看十进制 0.016666666 是看不出来的
        assert_ne!(tick_seconds().to_bits(), (1.0f64 / 60.0).to_bits());
        assert!((tick_seconds() - 1.0 / 60.0).abs() < 1e-8);
        // 也等于「一 tick 的纳秒数 / 一秒的纳秒数」
        assert_eq!(tick_seconds(), 16_666_666.0f64 / 1_000_000_000.0f64);
    }

    /// 恰好踩在 tick 边界 ⇒ 小数部分为 0（`(now-base) - accum == 0`）。
    #[test]
    fn fractional_tick_is_integral_on_the_boundary() {
        let mut h = GraphwarTickHandler::default();
        for _ in 0..7 {
            h.tick();
        }
        // now == base + accum（base 是 0，accum = 7 × 16666666 ns）
        h.set_elapsed_time(Duration::new(0, h.elapsed.subsec_nanos()));
        assert_eq!(h.get_fractional_tick(), 7.0);
    }

    /// 半个 tick 之后 ⇒ `.5`；`tick_seconds()` 与 `NANOS_PER_TICK` 同源，所以这里能精确到 1e-9。
    #[test]
    fn fractional_tick_reports_the_sub_tick_part() {
        let mut h = GraphwarTickHandler::default();
        h.tick();
        let accum = h.elapsed.subsec_nanos(); // 16_666_666
        for (extra, want) in [
            (0u32, 1.0f64),
            (8_333_333, 1.5),
            (16_666_666, 2.0), // 一整个 tick 之后（注意：这里**没有**真的调 tick()）
        ] {
            h.set_elapsed_time(Duration::new(0, accum + extra));
            let got = h.get_fractional_tick();
            assert!(
                (got - want).abs() < 1e-6,
                "extra={extra} ⇒ 期望 {want}，得到 {got}"
            );
        }
    }

    /// `get_time_to_tick` = `(accum + 1 tick) - (now - base)`：边界上正好一 tick，半 tick 后剩一半。
    #[test]
    fn time_to_tick_counts_down_to_the_next_boundary() {
        let mut h = GraphwarTickHandler::default();
        h.tick();
        let accum = h.elapsed.subsec_nanos();
        h.set_elapsed_time(Duration::new(0, accum));
        assert_eq!(h.get_time_to_tick(), Some(TICK));
        h.set_elapsed_time(Duration::new(0, accum + NANOS_PER_TICK / 2));
        assert_eq!(h.get_time_to_tick(), Some(TICK / 2));
    }

    /// 固定时间优先于读钟，清除后恢复读钟。
    #[test]
    fn now_override_is_optional() {
        let mut h = GraphwarTickHandler::default();
        assert_eq!(h.frozen_now, None, "构造后 == 哨兵（读 raw 单调时钟）");
        h.set_elapsed_time(Duration::new(12, 34));
        assert_eq!(h.now(), h.base + Duration::new(12, 34));
        let want = 12.0 / tick_seconds();
        let got = h.get_fractional_tick();
        assert!((got / want - 1.0).abs() < 1e-6, "got {got}, want {want}");
        h.clear_now();
        assert_eq!(h.frozen_now, None);
    }

    /// Windows `0x180134294..0x180134353`：elapsed - accum 下溢必须 panic。
    #[test]
    fn fractional_tick_panics_when_elapsed_is_below_accum() {
        fn panic_message(payload: Box<dyn std::any::Any + Send>) -> String {
            if let Some(s) = payload.downcast_ref::<String>() {
                s.clone()
            } else {
                (*payload
                    .downcast_ref::<&str>()
                    .expect("expected string panic payload"))
                .to_string()
            }
        }

        let expected = panic_message(
            std::panic::catch_unwind(|| {
                let _ = std::hint::black_box(Duration::ZERO) - Duration::from_nanos(1);
            })
            .expect_err("Duration::sub underflow must panic"),
        );
        let mut h = GraphwarTickHandler::default();
        for _ in 0..5 {
            h.tick();
        }
        h.set_elapsed_time(Duration::new(0, 0)); // Instant 差为零，但 Duration 累加器已非零
        assert_eq!(h.get_time_to_tick(), Some(TICK * 6));
        let got = panic_message(
            std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                h.get_fractional_tick();
            }))
            .expect_err("get_fractional_tick must panic when elapsed < accum"),
        );
        assert_eq!(got, expected);
    }

    /// Windows should_tick `0x1801340b4/b9/bf`：Some(ZERO) 与 None 的 nanos 哨兵不同。
    #[test]
    fn due_is_strict_at_nanosecond_boundaries_and_second_carries() {
        for (base, accum, boundary) in [
            ((0, 0), 0, (0, NANOS_PER_TICK)),
            ((4, 990_000_000), 0, (5, 6_666_666)),
            ((4, 990_000_000), 983_333_334, (5, 990_000_000)),
        ] {
            let mut h = GraphwarTickHandler::default();
            let start = h.base;
            h.base += Duration::new(base.0, base.1);
            h.elapsed = Duration::from_nanos(accum);
            h.current_tick = 17;
            h.frozen_now = Some(start + Duration::new(boundary.0, boundary.1 - 1));
            assert_eq!(h.get_time_to_tick(), Some(Duration::from_nanos(1)));
            h.frozen_now = Some(start + Duration::new(boundary.0, boundary.1));
            assert_eq!(h.get_time_to_tick(), Some(Duration::ZERO));
            assert_eq!(h.get_fractional_tick(), 18.0);
            h.frozen_now = Some(start + Duration::new(boundary.0, boundary.1 + 1));
            assert_eq!(h.get_time_to_tick(), None);
        }
    }

    /// Instant - Instant 钳零，随后 Duration - accum 仍独立执行下溢检查。
    #[test]
    fn a_time_before_base_clamps_only_the_instant_difference() {
        let mut h = GraphwarTickHandler::default();
        h.frozen_now = Some(h.base);
        h.base += Duration::from_nanos(1);
        assert_eq!(h.get_time_to_tick(), Some(TICK));
        assert_eq!(h.get_fractional_tick(), 0.0);
        assert!(h.get_time_to_tick().is_some());
        h.tick();
        assert_eq!(h.get_time_to_tick(), Some(TICK * 2));
        assert!(std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| h.get_fractional_tick())).is_err());
    }

    /// 下一边界仍是 Duration 加法，不把 u64 总纳秒范围的上沿饱和成旧值。
    #[test]
    fn the_next_deadline_can_exceed_the_total_nanos_storage_range() {
        let mut h = GraphwarTickHandler::default();
        h.elapsed = Duration::from_nanos(u64::MAX);
        h.set_elapsed_time(Duration::ZERO);
        assert_eq!(h.get_time_to_tick(), Some(Duration::new(18_446_744_073, 726_218_281)));
    }

    /// Windows `0x180134570`：累加器先 checked add，溢出不能吞掉也不能先发事件。
    #[test]
    fn tick_accumulator_overflow_panics_before_other_mutations() {
        let mut h = GraphwarTickHandler::default();
        h.elapsed = Duration::MAX - TICK;
        h.tick();
        assert_eq!(h.current_tick(), 1);
        assert_eq!(h.elapsed, Duration::MAX);
        h.take_outbox();
        let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| h.tick()));
        assert!(result.is_err());
        assert_eq!(h.elapsed, Duration::MAX);
        assert_eq!(h.current_tick, 1);
        assert_eq!(h.outbox_len(), 0);
    }

    /// Windows `0x1801345a9 inc ebp`：计数 wrapping，累加器不随计数跳转或回绕重算。
    #[test]
    fn tick_counter_wraps_independently_of_the_accumulator() {
        let mut h = GraphwarTickHandler::default();
        h.elapsed = 3 * TICK;
        h.current_tick = u32::MAX;
        h.tick();
        assert_eq!(h.current_tick(), 0);
        assert_eq!(h.elapsed, 4 * TICK);
        assert_eq!(h.take_outbox(), vec![Event::TickEvent, Event::TickRequest]);
        h.current_tick = 1_000_000;
        h.tick();
        assert_eq!(h.current_tick(), 1_000_001);
        assert_eq!(h.elapsed, 5 * TICK);
    }

    #[test]
    fn monotonic_time_is_independent_of_the_frozen_sample() {
        let before = Instant::now();
        let mut h = GraphwarTickHandler::default();
        let raw = h.now();
        assert!(before <= h.base && h.base <= raw && raw <= Instant::now());
        assert!(!h.is_paused());
        h.set_elapsed_time(Duration::new(10, 7));
        assert_eq!(h.now(), h.base + Duration::new(10, 7));
        assert!(h.is_paused());
        h.clear_now();
        let resumed = h.now();
        assert!(resumed >= raw && resumed <= Instant::now());
    }

    #[test]
    fn pause_is_idempotent_and_resume_preserves_the_elapsed_phase() {
        let mut h = GraphwarTickHandler::default();
        let start = h.base;
        h.base += Duration::from_millis(10_900);
        let pause = start + Duration::from_millis(10_910);
        with_samples([pause], || h.toggle_pause());
        let remaining = h.get_time_to_tick();
        let fractional = h.get_fractional_tick();
        with_samples([], || h.pause());
        assert_eq!(h.frozen_now, Some(pause));
        let resume = start + Duration::from_millis(13_010);
        with_samples([resume], || h.toggle_pause());
        assert!(!h.is_paused());
        assert_eq!(h.base, start + Duration::from_secs(13));
        with_samples([resume], || h.toggle_pause());
        assert_eq!(h.frozen_now, Some(resume));
        assert_eq!(h.get_time_to_tick(), remaining);
        assert_eq!(h.get_fractional_tick(), fractional);
        assert_eq!((h.current_tick, h.elapsed), (0, Duration::ZERO));
        assert_eq!(h.outbox_len(), 0);
    }

    #[test]
    fn resume_clamps_a_raw_time_before_the_frozen_time() {
        let mut h = GraphwarTickHandler::default();
        let base = h.base;
        h.set_elapsed_time(Duration::from_secs(2));
        with_samples([base + Duration::from_secs(1)], || h.toggle_pause());
        assert_eq!(h.base, base);
        assert!(!h.is_paused());
    }

    #[test]
    fn pausing_does_not_discard_a_preexisting_tick_backlog() {
        let mut h = GraphwarTickHandler::default();
        with_samples([h.base + 2 * TICK + Duration::from_nanos(1)], || h.toggle_pause());
        assert!(h.get_time_to_tick().is_none());
        h.tick();
        assert!(h.get_time_to_tick().is_none());
        h.tick();
        assert!(h.get_time_to_tick().is_some());
        assert!(h.is_paused());
        assert_eq!(h.get_time_to_tick(), Some(TICK - Duration::from_nanos(1)));
    }

    #[test]
    fn sync_uses_raw_time_and_refreshes_an_existing_freeze() {
        let mut h = GraphwarTickHandler::default();
        let start = h.base;
        h.tick();
        h.current_tick = 12345;
        with_samples([start + Duration::new(5, 5)], || h.sync_to_now());
        assert_eq!(h.base, start + Duration::new(4, 983_333_339));
        assert!(!h.is_paused());
        h.frozen_now = Some(start + Duration::new(3, 7));
        let samples = [2, 3].map(|n| start + Duration::new(6, n));
        with_samples(samples, || h.sync_to_now());
        assert_eq!(h.base, start + Duration::new(5, 983_333_336));
        assert_eq!(h.frozen_now, Some(start + Duration::new(6, 3)));
        assert!(h.is_paused());
        assert_eq!(h.get_fractional_tick(), 12345.0 + 1e-9 / tick_seconds());
        assert_eq!(h.get_time_to_tick(), Some(TICK - Duration::from_nanos(1)));
        assert_eq!(h.current_tick, 12345);
        assert_eq!(h.elapsed, TICK);
        assert_eq!(h.take_outbox(), vec![Event::TickEvent]);
    }

    #[test]
    #[should_panic(expected = "overflow when subtracting duration from instant")]
    fn sync_retains_the_checked_instant_subtraction() {
        let mut h = GraphwarTickHandler::default();
        h.elapsed = Duration::MAX;
        h.sync_to_now();
    }

    #[test]
    fn live_clock_owns_only_its_queue_and_borrows_it_after_updating_the_tick() {
        use std::mem::{offset_of, size_of};
        type H = GraphwarTickHandler;
        assert_eq!(size_of::<H>(), 72);
        assert_eq!([offset_of!(H, base), offset_of!(H, elapsed), offset_of!(H, frozen_now),
                    offset_of!(H, weak_self), offset_of!(H, queue), offset_of!(H, current_tick)],
                   [0, 16, 32, 48, 56, 64]);
        let q = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(q.clone());
        let h = H::new(&mut handler, q.clone());
        assert_eq!(handler.subscriber_count(SUBSCRIPTION), 1);
        assert_eq!(Rc::weak_count(&h), 2);
        let lock = q.borrow();
        assert!(std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| h.borrow_mut().tick())).is_err());
        assert_eq!((h.borrow().current_tick, h.borrow().elapsed), (1, TICK));
        assert!(lock.is_empty());
        drop(lock);
        drop(h);
        q.borrow_mut().add_event(GraphwarEvent::ConnectedToServer(
            ge::ConnectedToServerEvent { connection_id: 13 },
        ));
        handler.process_events();
        assert_eq!(Rc::strong_count(&q), 2);
    }

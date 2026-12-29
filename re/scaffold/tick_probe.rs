//! 定时测试和离线回放使用的两种驱动方式。玩家端由 GraphwarGameClient
//! 读取时钟模块，在每个到期步后派发队列。这里的 delta 只用于离线回放。

use crate::graphwar_tick_handler::{NANOS_PER_SECOND, NANOS_PER_TICK};

impl crate::graphwar_tick_handler::GraphwarTickHandler {
    pub fn accum(&self) -> (u64, u32) {
        (self.elapsed.as_secs(), self.elapsed.subsec_nanos())
    }

    /// Freezes the clock at `base + duration` for deterministic frame and virtual-clock stepping.
    pub fn set_elapsed_time(&mut self, duration: std::time::Duration) {
        self.frozen_now = Some(self.base + duration);
    }

    pub fn clear_now(&mut self) {
        self.frozen_now = None;
    }
}

/// 两个离线驱动共用整数纳秒余量，避免用浮点 tick 累计时漂移。
pub(crate) fn fold_dt_into_ticks(dt_seconds: f64, carry_ns: &mut u64) -> u64 {
    if !dt_seconds.is_finite() || dt_seconds <= 0.0 {
        return 0;
    }
    let ns = (dt_seconds * NANOS_PER_SECOND as f64).round();
    if ns <= 0.0 {
        return 0;
    }
    let ns = if ns >= u64::MAX as f64 { u64::MAX } else { ns as u64 };
    *carry_ns = carry_ns.saturating_add(ns);
    let n = *carry_ns / NANOS_PER_TICK as u64;
    *carry_ns %= NANOS_PER_TICK as u64;
    n
}

#[cfg(any(test, feature = "gdext-bindings"))]
use crate::_scaffold::live_runtime::FrameTicks;

/// KernelBus 的测试接线，允许逐次检查时钟、tick 与派发的先后。
#[cfg(any(test, feature = "gdext-bindings"))]
pub(crate) trait ProcessLoop {
    fn time_to_tick(&mut self) -> Option<std::time::Duration>;
    fn tick(&mut self);
    fn process_events(&mut self) -> usize;
}

#[cfg(any(test, feature = "gdext-bindings"))]
pub(crate) fn process(host: &mut impl ProcessLoop, _delta: f64) -> FrameTicks {
    let mut out = FrameTicks::default();
    loop {
        out.probes += 1;
        if host.time_to_tick().is_some() {
            return out;
        }
        host.tick();
        out.ticks += 1;
        host.process_events();
        out.pumps += 1;
    }
}

#[cfg(test)]
mod process_loop_tests {
    use super::*;
    use crate::graphwar_tick_handler::GraphwarTickHandler;
    use std::time::Duration;

    /// 一个假宿主：墙钟用一个可以随便摆的纳秒计数器，tick/pump 都记序。
    struct Host {
        handler: GraphwarTickHandler,
        clock_ns: u64,
        /// 按发生顺序记 `'T'`（tick）/ `'P'`（process_events）。
        trace: Vec<char>,
        /// 每次 `process_events` 时"已经 tick 过几次"，用来证明**同一次** tick 先发生。
        ticks_seen_by_pump: Vec<u32>,
        /// 每次 `process_events` 时发件箱里有几条（原版 tick 直接 push 进共享队列）。
        outbox_seen_by_pump: Vec<usize>,
        ticks: u32,
        frames: u32,
        probes: u32,
    }

    impl Host {
        fn new() -> Self {
            Self {
                // 由 clock_ns 设置相对于基准时刻的纳秒数。
                handler: GraphwarTickHandler::default(),
                clock_ns: 0,
                trace: Vec::new(),
                ticks_seen_by_pump: Vec::new(),
                outbox_seen_by_pump: Vec::new(),
                ticks: 0,
                frames: 0,
                probes: 0,
            }
        }

        /// 把墙钟摆到基准之后 `ns` 纳秒（= 原版 `now - base`）。
        fn set_clock_ns(&mut self, ns: u64) {
            self.clock_ns = ns;
            self.handler
                .set_elapsed_time(std::time::Duration::from_nanos(ns));
        }

        /// 走一帧。
        fn frame(&mut self, delta: f64) -> FrameTicks {
            self.frames += 1;
            let out = process(self, delta);
            assert_eq!(out.pumps, out.ticks, "每个 tick 后恰好一次泵");
            out
        }
    }

    impl ProcessLoop for Host {
        fn time_to_tick(&mut self) -> Option<Duration> {
            self.probes += 1;
            self.handler.get_time_to_tick()
        }

        fn tick(&mut self) {
            self.handler.tick();
            self.ticks += 1;
            self.trace.push('T');
        }

        fn process_events(&mut self) -> usize {
            self.trace.push('P');
            self.ticks_seen_by_pump.push(self.ticks);
            self.outbox_seen_by_pump.push(self.handler.outbox_len());
            // 独立测试从时钟的私有队列取出 tick 产出。
            self.handler.take_outbox().len()
        }
    }

    #[test]
    fn wait_zero_stops_until_past_the_boundary() {
        let mut host = Host::new();
        host.set_clock_ns(NANOS_PER_TICK as u64);
        assert_eq!(host.time_to_tick(), Some(Duration::ZERO));
        assert_eq!(host.frame(1.0).ticks, 0);
        host.set_clock_ns(NANOS_PER_TICK as u64 + 1);
        assert_eq!(host.time_to_tick(), None);
        assert_eq!(host.frame(0.0).ticks, 1);
    }

    /// 一帧不欠 ⇒ 一次都不转，`get_time_to_tick` 只调 1 次（循环头那次）。
    #[test]
    fn a_frame_that_is_not_due_does_nothing() {
        let mut host = Host::new();
        // 冻结在构造瞬间，避免调度耗时改变本帧欠账。
        host.set_clock_ns(0);
        let out = host.frame(0.0);
        assert_eq!(out, FrameTicks { probes: 1, ticks: 0, pumps: 0 });
        assert_eq!(host.handler.current_tick, 0);
        assert!(host.trace.is_empty());
    }

    /// **喂 1 秒 ⇒ 恰好 60 个 tick**（一次 `process` 里追完，`probes = 1 + 60`）。
    ///
    /// 60 来自 `0xfe502a` = 16 666 666 ns（`GraphwarTickHandler::tick` 的加法）：
    /// 60 × 16 666 666 = 999 999 960 ≤ 1e9 < 61 个。
    #[test]
    fn one_second_in_one_frame_is_exactly_sixty_ticks() {
        let mut host = Host::new();
        host.set_clock_ns(NANOS_PER_SECOND as u64);
        let out = host.frame(0.0);
        assert_eq!(host.frames, 1);
        assert_eq!(host.probes, out.probes, "循环体只调 get_time_to_tick，不多不少");
        assert_eq!(out.ticks, 60, "定步 60 Hz");
        assert_eq!(out.pumps, 60);
        assert_eq!(out.probes, 61, "帧数 + due tick 数（§48.4 的 112 = 52 + 60 同口径）");
        assert_eq!(host.handler.current_tick, 60);
        // `get_time_to_tick` 读的是**离下一个边界**还有多久：1e9 - 999 999 960 = 40 ns 已过，
        // 所以离第 61 个 tick 还有 16 666 666 - 40 = 16 666 626 ns（不是 0，也不是 1e9 哨兵）。
        assert_eq!(host.handler.get_time_to_tick(), Some(Duration::from_nanos(16_666_626)));
    }

    /// **喂 2.5 个 tick ⇒ 转 2 圈并留下 0.5 个 tick**。
    #[test]
    fn two_and_a_half_ticks_tick_twice_and_keep_the_remainder() {
        let mut host = Host::new();
        // 2.5 tick = 41 666 665 ns（2 × 16 666 666 + 8 333 333）。
        host.set_clock_ns(2 * NANOS_PER_TICK as u64 + 8_333_333);
        let out = host.frame(0.0);
        assert_eq!((out.ticks, out.pumps), (2, 2));
        assert_eq!(host.handler.current_tick, 2);
        assert_eq!(
            host.handler.get_time_to_tick(),
            Some(Duration::from_nanos(8_333_333)),
            "留下 0.5 个 tick（= 16 666 666 - 8 333 333）"
        );
    }

    /// 采样频率不同，时间刚好等于边界时仍需等待。
    ///
    /// 这就是 §48.4 实测的"帧 52/s 时 tick 仍 60/s"的可执行版本。
    #[test]
    fn tick_rate_does_not_follow_the_frame_rate() {
        let mut fast = Host::new();
        for k in 1..=60u64 {
            fast.set_clock_ns(k * 8_333_333); // 1/120 s
            fast.frame(1.0 / 120.0);
        }
        assert_eq!(fast.handler.current_tick, 29, "最后一次恰好等于第 30 个边界");
        fast.set_clock_ns(30 * NANOS_PER_TICK as u64 + 1);
        assert_eq!(fast.frame(0.0).ticks, 1, "再过 1 ns 补到 30");

        let mut slower = Host::new();
        for k in 1..=120u64 {
            slower.set_clock_ns(k * 4_166_667); // ≈1/240 s（向上取整，120 帧正好 0.5 s）
            slower.frame(1.0 / 240.0);
        }
        assert_eq!(slower.handler.current_tick, 30, "120 帧 × 1/4 tick = 30 tick");
    }

    /// 掉帧要**在下一帧补回来**（`0x5184a1 jmp 0x518470`），不是丢掉。
    #[test]
    fn dropped_frames_are_caught_up_in_the_next_frame() {
        let mut host = Host::new();
        // 第一帧掉 3 个 tick 的时间，只走一帧。
        host.set_clock_ns(3 * NANOS_PER_TICK as u64 + 1);
        assert_eq!(host.frame(0.0).ticks, 3);
        // 之后每帧 1 tick 的墙钟 ⇒ 每帧正好 1 个。
        for k in 4..=8u64 {
            host.set_clock_ns(k * NANOS_PER_TICK as u64 + 1);
            assert_eq!(host.frame(0.0).ticks, 1, "第 {k} 个 tick 的墙钟");
        }
        assert_eq!(host.handler.current_tick, 8);
    }

    /// **先 tick 后泵**（`0x518496` → `0x51849c`）：泵看到的已经是"刚 tick 过"的世界，
    /// 且发件箱里已经有这条 tick 的 `TickEvent`。
    #[test]
    fn tick_runs_before_process_events() {
        let mut host = Host::new();
        host.set_clock_ns(3 * NANOS_PER_TICK as u64 + 1);
        host.frame(0.0);
        assert_eq!(host.trace, vec!['T', 'P', 'T', 'P', 'T', 'P'], "每圈都是 T 然后 P");
        assert_eq!(host.ticks_seen_by_pump, vec![1, 2, 3], "泵看到 tick 计数已经涨过");
        assert_eq!(host.outbox_seen_by_pump, vec![1, 1, 1], "泵前发件箱里已有 tick 产出");
        assert_eq!(host.handler.outbox_len(), 0, "泵把发件箱取走了");
    }

    /// 第 60 个 tick 会**再**发一条 `TickRequest`（`tick` 里的整除分支）——
    /// 它必须也在**同一次**泵之前进队列。
    #[test]
    fn the_sixtieth_tick_queues_a_tick_request_before_the_pump() {
        let mut host = Host::new();
        host.set_clock_ns(60 * NANOS_PER_TICK as u64 + 1);
        host.frame(0.0);
        assert_eq!(host.outbox_seen_by_pump.len(), 60);
        assert_eq!(
            host.outbox_seen_by_pump[59], 2,
            "第 60 个 tick 一口气产 TickEvent + TickRequest"
        );
        assert_eq!(host.outbox_seen_by_pump[58], 1, "其余每个 tick 只产 TickEvent");
    }

    /// `delta` **不被使用**（两架构都不读 delta 寄存器）：同样的墙钟、不同的 delta ⇒ 同样结果。
    #[test]
    fn delta_is_not_used_by_the_loop() {
        let mut a = Host::new();
        let mut b = Host::new();
        a.set_clock_ns(7 * NANOS_PER_TICK as u64 + 10);
        b.set_clock_ns(7 * NANOS_PER_TICK as u64 + 10);
        let ra = a.frame(0.0);
        let rb = b.frame(1.0);
        assert_eq!(ra, rb);
        assert_eq!(ra.ticks, 7);
        // 一个巨大的 delta 也不会多转一圈。
        assert_eq!(b.frame(1e9).ticks, 0);
    }

    /// 本帧的 `probes` 恒等于 `1 + ticks`（`0x518484` 在循环头、每圈一次）。
    #[test]
    fn probes_equal_one_plus_ticks() {
        for ns in [0u64, 1, NANOS_PER_TICK as u64, 5 * NANOS_PER_TICK as u64 + 7] {
            let mut host = Host::new();
            host.set_clock_ns(ns);
            let out = host.frame(0.0);
            assert_eq!(out.probes, out.ticks + 1, "ns = {ns}");
        }
    }
}

//! tick 时钟：`current_tick` 与真实时间的关系。
//!
//! 依据：真实对局抓包（`fixtures/ticks.tsv`，113 个 `TickReply` 样本，
//! 每个样本都有抓包时间戳与 `current_tick` 值）。
//!
//! 拟合结果是**精确的 60 ticks/秒**：
//!
//! ```text
//! current_tick = base_tick + round((now_ms - base_ms) * 60 / 1000)
//! ```
//!
//! 113 个样本里 110 个完全吻合，2 个差 1，1 个差 7
//! —— 差异来自抓包时间戳的抖动（socket 缓冲会让时间戳晚于真实发送时刻），
//! 不是公式本身的问题。
//!
//! 还没确定：`TickRequest` 由客户端按什么周期发出（实测间隔噪声很大：
//! 1ms/45ms/955ms 混杂），以及服务端何时推进状态机。

use std::time::{Duration, Instant};

use crate::events::Event;
use crate::graphwar_event_queue::QueuedEvent;

/// 一秒多少个 tick（实测）。
pub const TICKS_PER_SECOND: i64 = 60;

/// 由基准点推算 `now_ms` 时刻的 tick 值。
pub fn tick_at(base_tick: i64, base_ms: i64, now_ms: i64) -> i64 {
    let dt = now_ms - base_ms;
    let ticks = (dt as f64) * (TICKS_PER_SECOND as f64) / 1000.0;
    base_tick + ticks.round() as i64
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 真实抓包样本：`(距基准的毫秒数, current_tick)`。
    fn samples() -> Vec<(i64, i64)> {
        include_str!("../fixtures/ticks.tsv")
            .lines()
            .filter(|l| !l.starts_with('#') && !l.trim().is_empty())
            .map(|l| {
                let mut it = l.split('\t');
                (it.next().unwrap().parse().unwrap(), it.next().unwrap().parse().unwrap())
            })
            .collect()
    }

    #[test]
    fn sixty_hertz_holds_for_captured_samples() {
        let s = samples();
        assert!(s.len() > 100, "样本太少");
        let base_tick = s[0].1;
        let mut exact = 0;
        let mut worst = 0i64;
        for (ms, tick) in s {
            let pred = tick_at(base_tick, 0, ms);
            let err = (pred - tick).abs();
            if err == 0 {
                exact += 1;
            }
            worst = worst.max(err);
        }
        // 抓包时间戳有抖动，所以允许个别偏差；但绝大多数必须精确命中
        assert!(exact >= 105, "精确命中 {exact} 个，低于预期（应为 ~110）");
        assert!(worst <= 8, "最大偏差 {worst} 过大，公式可能不对");
    }

    #[test]
    fn rate_is_sixty_per_second() {
        assert_eq!(tick_at(0, 0, 1000), 60);
        assert_eq!(tick_at(0, 0, 2000), 120);
        assert_eq!(tick_at(5, 0, 500), 35, "0.5 秒 = 30 tick");
        assert_eq!(tick_at(0, 1000, 0), -60, "负时间也要线性");
    }
}

/// 时间模式对应的回合时长（tick 数）。
///
/// **已验证**（真实抓包，见 `docs/42`）：`Timer1m` / `Timer2m` / `Timer3m` / `Timer5m`
/// 分别是 `60 / 120 / 180 / 300` 秒 × 60 tick。验法：把 harness 的回合时间按钮按不同次数，
/// 抓 `EndOfTurnInfo` 与同时刻的 `current_tick`，其差值应为 `时长 - 采样偏移`。
///
/// `Timer30s` 也已实测（1800）。`TimerInf` 表示无限时，返回 `None`；
/// **注意**：线上它把 `end_of_turn_tick` 发成 `0`（实测 `end - current_tick = -66`，
/// 而当时 `current_tick = 66`），所以写报文时要用 `end_of_turn_tick_wire`。
pub fn turn_duration_ticks(time_mode: &str) -> Option<i64> {
    Some(match time_mode {
        "Timer30s" => 30 * TICKS_PER_SECOND,
        "Timer1m" => 60 * TICKS_PER_SECOND,
        "Timer2m" => 120 * TICKS_PER_SECOND,
        "Timer3m" => 180 * TICKS_PER_SECOND, // 已验证
        "Timer5m" => 300 * TICKS_PER_SECOND,
        _ => return None, // TimerInf / 未知模式：没有截止时刻
    })
}

/// 回合截止 tick = 回合开始时的 tick + 时长。
pub fn end_of_turn_tick(turn_start_tick: i64, time_mode: &str) -> Option<i64> {
    turn_duration_ticks(time_mode).map(|d| turn_start_tick + d)
}

/// 线上表示：有限时给截止 tick，无限时（`TimerInf`）发 `0`。
pub fn end_of_turn_tick_wire(turn_start_tick: i64, time_mode: &str) -> i64 {
    end_of_turn_tick(turn_start_tick, time_mode).unwrap_or(0)
}

#[cfg(test)]
mod end_of_turn_tests {
    use super::*;

    /// 真实抓包里的 `(当时 current_tick, end_of_turn_tick, time_mode)`。
    ///
    /// `Timer1m/2m/5m` 三档是通过改变 harness 的回合时间按钮抓到的（见 docs/42），
    /// `Timer3m` 是默认档位。
    const SAMPLES: [(i64, i64, &str); 12] = [
        (65, 10885, "Timer3m"),
        (606, 11432, "Timer3m"),
        (1086, 11945, "Timer3m"),
        (66, 3686, "Timer1m"),
        (362, 4021, "Timer1m"),
        (61, 7288, "Timer2m"),
        (426, 7631, "Timer2m"),
        (66, 18085, "Timer5m"),
        (301, 18342, "Timer5m"),
        (1146, 11945, "Timer3m"),
        (66, 1866, "Timer30s"),
        (66, 0, "TimerInf"), // 无限时：线上发 0
    ];

    #[test]
    fn end_of_turn_is_start_plus_duration() {
        for (cur, end, mode) in SAMPLES {
            if mode == "TimerInf" {
                // 无限时：线上就是 0，不存在"开始 + 时长"
                assert_eq!(end, 0, "TimerInf 应发 0");
                assert_eq!(turn_duration_ticks(mode), None);
                continue;
            }
            let implied_start = end - turn_duration_ticks(mode).unwrap();
            let delta = implied_start - cur;
            // 抓包时刻与"回合开始"不完全同步，允许一秒（60 tick）的偏差
            assert!(
                delta.abs() <= 60,
                "mode={mode} end={end} cur={cur} 推出的开始 tick={implied_start}，偏离 {delta}"
            );
        }
    }

    #[test]
    fn timer3m_is_10800_ticks() {
        assert_eq!(turn_duration_ticks("Timer3m"), Some(10800));
        assert_eq!(turn_duration_ticks("Timer1m"), Some(3600));
        assert_eq!(turn_duration_ticks("TimerInf"), None);
        assert_eq!(turn_duration_ticks("Timer30s"), Some(1800));
        assert_eq!(end_of_turn_tick_wire(100, "TimerInf"), 0, "无限时应发 0");
        assert_eq!(end_of_turn_tick_wire(100, "Timer30s"), 1900);
        assert_eq!(end_of_turn_tick(100, "Timer3m"), Some(10900));
    }
}

// ---------------------------------------------------------------------------
// 容器里那个类型：`GraphwarTickHandler`（2026-11 任务 19 的接线层）
// ---------------------------------------------------------------------------
//
// 本文件原来只有两个自由函数（`tick_at` / `turn_duration_ticks`）。容器里要装
// "72 字节的那个结构体"，所以这里补一个**类型**。字段只落**有地址证据**的那几个，
// **不**按字节复原（原版 72 字节，我方尺寸不等，`docs/16-client.md` §41.4 的口径）。
//
// 证据（x86 2026-08-28，全部 `观测`；`tools/addr_probe.py dis <vaddr>` 可复算）：
//
// ```text
// new        0x519690  alloc 0x60 = 16(Rc 头) + 8(RefCell) + 72(M)
//                      M+0x00..0x0f = Instant::now()（call 0x8f3a10）
//                      M+0x10 = 0 (u64) / M+0x18 = 0 (u32)   ← 后面被 `tick` 当 Duration 累加器
//                      M+0x28 = 0x3b9aca00 (1e9，Option<Instant>::None 的 nanos 哨兵)
//                      M+0x38 = 参数传进来的 Rc<RefCell<GraphwarEventQueue>>
//                      M+0x40 = 0 (u32)                     ← `tick` 里 +1 的 tick 计数
//                      末尾一条 subscribe：'connected_to_server_event'（len 0x19，handler 0x520840）
//
// tick       0x519840  ① 把 M+0x10/+0x18 那对 (secs, nanos) 加上 0xfe502a = 16,666,666 ns
//                        （= 1e9/60 ⇒ 一 tick = 1/60 秒），溢出路径的串是
//                        'overflow when adding durations'（`Duration` 的加法，0x51990d）
//                      ② M+0x40 += 1（ebp），发 tag 0（`TickEvent`），payload [+8] = 新计数
//                      ③ (计数 % 60 == 0) 时**再发** tag 1（`TickRequest`）
//                        （幻数 `imul 0xeeeeeeef` + `ror 2` + `cmp 0x4444444` = 判 60 的整除）
//
// handle_connected_to_server_event  0x519630
//                      不看事件载荷，直接往队列里发 tag 1（`TickRequest`）
// ```
//
// ## `get_fractional_tick`（`0x519530`）与 `get_time_to_tick`（`0x519450`）：已逐条解出
//
// 两个函数读的是**同一组字段**（`self` = `M`，72 字节）；先看 `get_fractional_tick` 的全文
// （`tools/addr_probe.py dis 0x519530`，`0x519530`–`0x5195f2` 是函数体，其余是下溢 panic 分支）：
//
// ```text
// 519534  mov  esi,[rdi+0x28]        ; esi = M+0x28（"now" 的纳秒分量）
// 519537  cmp  esi,0x3b9aca00        ; == 1e9 ?  ⇒ 这是**哨兵值**（合法纳秒 < 1e9）
// 51953d  jne  519555                ; 有覆盖值 ⇒ 用 (M+0x20, M+0x28) 当"现在"
// 51953f  call *0x9ba8f8 (0x8f3a10)  ; 否则 Instant::now() → (rax=secs, edx=nanos)
// 519545  mov  r8,[rbx]              ; base.secs   = M+0x00
// 519548  mov  ecx,[rbx+8]           ; base.nanos  = M+0x08
// 51955f  call *0x9baf28 (0x90cdd0)  ; Instant 差 → Duration (rax,rdx)
// 519565  sub  rax,[rbx+0x10]        ; - accum.secs  = M+0x10   （jb ⇒ panic "overflow when
// 519588  sub  edx,ecx               ; - accum.nanos = M+0x18     subtracting durations"）
// 5195a9  ...                        ; secs → f64（punpckldq 0x43300000/0x45300000 那一套）
// 5195ce  divsd xmm2,[0x19eff8]      ; nanos / 1e9
// 5195d6  addsd xmm2,xmm1            ; + secs        ⇒ 秒（f64）
// 5195da  divsd xmm2,[0x19f7f8]      ; / 0.016666666  ⇒ 不足一 tick 的小数部分
// 5195e2  mov  eax,[rbx+0x40]        ; M+0x40 = u32 tick
// 5195ed  addsd xmm0,xmm2            ; tick + 小数部分  ← 返回值
// ```
//
// ⇒ **算式**（`elapsed = (now - base) - accum`）：
//
// ```text
// get_fractional_tick() = tick as f64 + elapsed.as_secs_f64() / 0.016666666
// ```
//
// 其中 `0.016666666`（`.rodata 0x19f7f8` = `0x3f911111059d0921`）**不是** `1/60`
// （`1/60` 的位型是 `0x3f91111111111111`），而是 `f64(16_666_666) / 1e9`
// ——与 `tick()` 每次累加的 `NANOS_PER_TICK` **同一个数**（见 [`tick_seconds`]）。
//
// `get_time_to_tick`（`0x519450`）反过来算**离下一个 tick 还有多久**：
//
// ```text
// 51947f  call Instant 差(now, base)
// 51948f  cmp  edi,0x3a9c79d6         ; accum.nanos >= 1e9 - 16666666 ⇒ 加一 tick 要进位
// 5194b2  add  edi,0xfe502a           ; accum += 16666666 ns（= NANOS_PER_TICK）
// 5194ab  sub  rax,rcx                ; 再减掉 (now - base)
// 5194f2  ret                         ; 返回 Option<Duration>（nanos=1e9 表示 None）
// get_time_to_tick() = (accum + 1 tick).checked_sub(now - base)
// ```
//
// **字段归属**（`new` 的写法 + 上面两处读取，72 = `0x48` 字节全对得上）：
//
// | 偏移 | 内容 | 证据 |
// |---|---|---|
// | `+0x00`/`+0x08` | `base: Instant`（构造时刻） | `0x5196df`/`0x5196e3` 写入；`0x519545` 读 |
// | `+0x10`/`+0x18` | `accum: Duration`（`tick()` 每次 +16 666 666 ns） | `0x519871`/`0x519875` 写；`0x519565` 读 |
// | `+0x20`/`+0x28` | `now` 的**覆盖值**；`+0x28 == 1e9` 表示"没设" | `0x5196f5` 只写 `+0x28 = 1e9`（`+0x20` 从不初始化 ⇒ 哨兵为真时也不读）；`0x519555` 读 |
// | `+0x30` | 自身指针（`0x5196fc` 的 `mov [rbx+0x48],rbx`） | 观测；用途未知 |
// | `+0x38` | `Rc<RefCell<GraphwarEventQueue>>` | `0x519700` |
// | `+0x40` | `u32 tick`（`tick()` 里 `inc`，`TickEvent` 的载荷） | `0x51987d` 写；`0x5195e2` 读 |
//
// ⚠️ **本节就地更正两处旧推断**：
// 1. 旧文把 `+0x28` 的 `1e9` 读成"一秒的纳秒数"；`0x519537` 的 `cmp …/jne` 表明它是
//    **"now 覆盖值无效"的哨兵**（合法纳秒 < 1e9，所以 1e9 可当"空"）。
// 2. 旧文说这两个函数的算式"未解"——现在解出来了，见上。
//
// Windows `gw2/graphwarrust.dll` 的静态观测补证：`tick` VA `0x180134570`；
// 严格到期判据在 `0x1801340b4` 调 `get_time_to_tick`，`0x1801340b9` 比较返回 nanos 与
// `1e9`，`0x1801340bf sete`。因此超时是 `None` 的哨兵 `(0, 1e9)`，恰好相等是
// `Some(Duration::ZERO)` 的 `(0, 0)`，不能混为一谈。`now - base` 是 Instant 差，钳到零；
// 随后 fractional 的 `elapsed - accum` 是 Duration 减法，下溢必须 panic。
// 数字时间戳的 Instant 锚和可注入 raw now 是我方接线形状，不是原版字段布局。

/// 本模块唯一订阅的事件名（`new` 末尾那条 `subscribe` 的字面量，长度 `0x19`）。
pub const SUBSCRIPTION: &'static str = "connected_to_server_event";

/// 一 tick 的纳秒数：`0xfe502a` = **16 666 666**（`tick` 里那条 `add eax, 0xfe502a`）。
///
/// 注意它**不是** `1e9/60` 的四舍五入（16 666 667），原版就是截断的 16 666 666；
/// 每 60 tick 少 40 ns，与原版的进位分支（`cmp eax, 0x3a9c79d6`）配套。
pub const NANOS_PER_TICK: u32 = 16_666_666;

/// 一秒的纳秒数：`0x3b9aca00`（`new` 里写到 `M+0x28` 的那个常量）。
pub const NANOS_PER_SECOND: u32 = 1_000_000_000;

/// 每多少个 tick 再发一条 `TickRequest`（`tick` 里那个"判 60 整除"的分支）。
pub const TICKS_PER_REQUEST: u32 = 60;

/// `get_fractional_tick` 里那个除数的**位型**：`.rodata 0x19f7f8` = `0x3f911111059d0921`
/// = f64 **0.016666666**（`0x5195da` 的 `divsd xmm2,[0x19f7f8]`）。
///
/// 它**不是** `1/60`（`0x3f91111111111111`），而是 `f64(16_666_666) / 1e9`
/// ——与 [`NANOS_PER_TICK`] 同源。逐位证：`tick_seconds().to_bits() == TICK_SECONDS_BITS`。
pub const TICK_SECONDS_BITS: u64 = 0x3f91_1111_059d_0921;

/// 一 tick 的秒数（f64）。**算式不是 `1.0/60.0`**：原版是 `16_666_666 as f64 / 1e9 as f64`，
/// 两条路径的最后一位不同（见 [`TICK_SECONDS_BITS`]）。
pub fn tick_seconds() -> f64 {
    NANOS_PER_TICK as f64 / NANOS_PER_SECOND as f64
}

/// 一对 `(u64 secs, u32 nanos)` 的 `Duration` 减法：`a - b`，下溢返回 `None`。
///
/// 我方元组接口；Duration 的下溢保留为 `None`。原版 fractional 随后对 None
/// panic，而 time-to-tick 把 None 返回给严格到期判据，二者不能共用钳零处理。
pub fn duration_sub(a: (u64, u32), b: (u64, u32)) -> Option<(u64, u32)> {
    let (mut secs, mut nanos) = a;
    if secs < b.0 {
        return None;
    }
    secs -= b.0;
    if nanos < b.1 {
        if secs == 0 {
            return None;
        }
        secs -= 1;
        nanos += NANOS_PER_SECOND;
    }
    let nanos = nanos - b.1;
    if nanos >= NANOS_PER_SECOND {
        // 与原版 `0x519598`（`add edx, 0xc4653600` = -1e9 + inc rax）同一套归一化。
        secs = secs.checked_add(1)?;
        Some((secs, nanos - NANOS_PER_SECOND))
    } else {
        Some((secs, nanos))
    }
}

/// `GraphwarTickHandler` 的我方形状（**字段按 `M` 的偏移逐个对上**，见文件头那张表）。
///
/// * `base_secs`/`base_nanos` ⇐ 原版 `M+0x00`/`M+0x08`（构造时刻的 `Instant`）；
/// * `elapsed_nanos` ⇐ 原版 `M+0x10`(secs) / `M+0x18`(nanos) 那一对 `Duration` 累加器
///   （这里保留既有 u64 纳秒接口，能表示的范围小于原版 Duration）；
/// * `frozen_now` ⇐ 原版 `M+0x20`/`M+0x28`（暂停时刻；`None` = `+0x28` 的哨兵 `1e9`）；
/// * `current_tick` ⇐ 原版 `M+0x40`（`tick` 里 `inc`、并作为 `TickEvent` 的载荷发出去）；
/// * `base_tick` / `base_ms` ⇐ **我方**为接 [`tick_at`]（抓包拟合出来的那条公式）加的两个基准。
///   私有 `origin` / `origin_stamp` 把 Instant 的单调增量接到这个数字时间域；原版没有这层锚。
#[derive(Debug, Clone)]
pub struct GraphwarTickHandler {
    /// 原版 `M+0x00`/`M+0x08`：构造时刻（`base: Instant`）。
    pub base_secs: u64,
    pub base_nanos: u32,
    /// 累计走掉的纳秒（原版那一对 `Duration` 字段，`M+0x10`/`M+0x18`）。
    pub elapsed_nanos: u64,
    /// 暂停时的有效时刻（原版 `M+0x20`/`M+0x28`；`None` ⇔ nanos 哨兵 `1_000_000_000`）。
    ///
    /// Windows `toggle_pause` VA `0x180134110` 写入/清掉它；`sync_to_now` VA
    /// `0x1801340d0` 在已暂停时刷新它。`set_now` 保留为既有显式冻结接口。
    pub frozen_now: Option<(u64, u32)>,
    /// 走到第几个 tick（原版 `M+0x40`，从 0 起）。
    pub current_tick: u32,
    /// [`tick_at`] 的基准 tick / 基准毫秒（**我方形状**）。
    pub base_tick: i64,
    pub base_ms: i64,
    /// 发件箱（原版 `GraphwarEventQueue`）。
    pub outbox: Vec<QueuedEvent>,
    /// 订阅名（`new` 里写进去的那一条）。
    pub subscribed: Vec<&'static str>,
    // 我方接线：数字时刻 = origin_stamp + origin.elapsed()，不取墙钟/Unix 时间。
    origin: Instant,
    origin_stamp: (u64, u32),
    // 测试/回放注入的 raw 时刻，与原版的暂停 frozen_now 分开。
    clock_override: Option<(u64, u32)>,
}

impl Default for GraphwarTickHandler {
    fn default() -> Self {
        Self::new(0, 0)
    }
}

impl GraphwarTickHandler {
    /// `new`（x86 `0x519690`；Windows VA `0x1801343c0`）：`base = Instant::now()`、
    /// 累加器与 tick 计数都从 0 起、`+0x28` 写哨兵 `1e9`、记下唯一那条订阅名。
    ///
    /// 我方保留数字 `base_ms` 接口，以其 `(secs, nanos)` 作为单调时钟的坐标原点；
    /// `new(0, 0)` 从数字零开始增长，不与任何墙钟纪元混用。
    pub fn new(base_tick: i64, base_ms: i64) -> Self {
        let origin_stamp = (
            base_ms.div_euclid(1000).max(0) as u64,
            (base_ms.rem_euclid(1000) * 1_000_000) as u32,
        );
        Self {
            base_secs: origin_stamp.0,
            base_nanos: origin_stamp.1,
            elapsed_nanos: 0,
            frozen_now: None,
            current_tick: 0,
            base_tick,
            base_ms,
            outbox: Vec::new(),
            subscribed: vec![SUBSCRIPTION],
            origin: Instant::now(),
            origin_stamp,
            clock_override: None,
        }
    }

    /// 原版 `M+0x10`/`M+0x18` 那一对：累加器拆成 `(secs, nanos)`。
    pub fn accum(&self) -> (u64, u32) {
        (
            self.elapsed_nanos / NANOS_PER_SECOND as u64,
            (self.elapsed_nanos % NANOS_PER_SECOND as u64) as u32,
        )
    }

    /// 未冻结的单调时刻；数字原点与 raw 覆盖都是我方接线，非原版字段。
    pub fn raw_now(&self) -> (u64, u32) {
        if let Some(now) = self.clock_override {
            return now;
        }
        let now = Duration::new(self.origin_stamp.0, self.origin_stamp.1)
            .checked_add(self.origin.elapsed())
            .expect("overflow when adding duration to instant");
        (now.as_secs(), now.subsec_nanos())
    }

    /// 测试/确定性回放注入 raw 时刻；不改变暂停状态。`None` 恢复 Instant 的单调采样。
    pub fn set_clock_override(&mut self, now: Option<(u64, u32)>) {
        debug_assert!(now.map_or(true, |(_, nanos)| nanos < NANOS_PER_SECOND));
        self.clock_override = now;
    }

    /// 有效时刻：原版 `frozen.unwrap_or_else(Instant::now)`。
    pub fn now(&self) -> (u64, u32) {
        self.frozen_now.unwrap_or_else(|| self.raw_now())
    }

    /// 设冻结时刻（原版 `M+0x20`/`M+0x28`；`nanos` 必须 < 1e9）。
    /// 保留旧接线接口；原版写入者是 `toggle_pause` 和已暂停时的 `sync_to_now`。
    pub fn set_now(&mut self, secs: u64, nanos: u32) {
        debug_assert!(nanos < NANOS_PER_SECOND, "原版哨兵 1e9 表示'没设'");
        self.frozen_now = Some((secs, nanos.min(NANOS_PER_SECOND - 1)));
    }

    /// 清掉冻结值 ⇒ 回到 raw 单调时钟（写回原版 `M+0x28` 的哨兵 `1e9`）。
    pub fn clear_now(&mut self) {
        self.frozen_now = None;
    }

    pub fn is_paused(&self) -> bool {
        self.frozen_now.is_some()
    }

    /// 我方幂等便利入口：仅在未暂停时冻结 raw 时刻，不消除已有 tick 积压。
    pub fn pause(&mut self) {
        if !self.is_paused() {
            let now = self.raw_now();
            self.set_now(now.0, now.1);
        }
    }

    /// Windows VA `0x180134110`：恢复时 base += raw_now - frozen，再清掉冻结值。
    pub fn toggle_pause(&mut self) {
        match self.frozen_now {
            None => self.pause(),
            Some(frozen) => {
                let now = self.raw_now();
                let paused = Duration::new(now.0, now.1)
                    .saturating_sub(Duration::new(frozen.0, frozen.1));
                let base = Duration::new(self.base_secs, self.base_nanos)
                    .checked_add(paused)
                    .expect("overflow when adding duration to instant");
                self.base_secs = base.as_secs();
                self.base_nanos = base.subsec_nanos();
                self.clear_now();
            }
        }
    }

    /// Windows VA `0x1801340d0`：base = raw_now - accum；已暂停则独立再采样一次刷新冻结值。
    /// 数字坐标不能表示原点以前的 base；该情形会 panic，是我方时间域的表示范围限制。
    pub fn sync_to_now(&mut self) {
        let now = self.raw_now();
        let base = Duration::new(now.0, now.1)
            .checked_sub(Duration::from_nanos(self.elapsed_nanos))
            .expect("overflow when subtracting duration from instant");
        self.base_secs = base.as_secs();
        self.base_nanos = base.subsec_nanos();
        if self.is_paused() {
            let now = self.raw_now();
            self.set_now(now.0, now.1);
        }
    }

    /// 原版 Instant - Instant（Windows `0x1813267c0`）的负差钳为零。
    fn elapsed_since_base(&self) -> Duration {
        let now = self.now();
        Duration::new(now.0, now.1)
            .saturating_sub(Duration::new(self.base_secs, self.base_nanos))
    }

    /// `tick`（x86 `0x519840`）：累加 `NANOS_PER_TICK` 纳秒、`current_tick += 1`，
    /// 发一条 `TickEvent`；`current_tick % 60 == 0` 时**再发**一条 `TickRequest`。
    ///
    /// 返回新的 `current_tick`（= 刚发出的 `TickEvent` 载荷）。
    pub fn tick(&mut self) -> u32 {
        self.elapsed_nanos = self.elapsed_nanos
            .checked_add(NANOS_PER_TICK as u64)
            .expect("overflow when adding durations");
        self.current_tick = self.current_tick.wrapping_add(1);
        // 0x5198a1 写入刚递增的 u32，随后 0x5198af 入队。
        self.outbox.push(QueuedEvent::TickEvent { current_tick: self.current_tick });
        if self.current_tick % TICKS_PER_REQUEST == 0 {
            self.outbox.push(QueuedEvent::TickRequest);
        }
        self.current_tick
    }

    /// `get_fractional_tick`（x86 `0x519530`；Windows VA `0x180134260`）：
    ///
    /// ```text
    /// elapsed = effective_now.saturating_duration_since(base)
    /// remainder = elapsed - accum            ; Duration 下溢 panic（Windows 0x180134340）
    /// return tick as f64 + remainder.as_secs_f64() / 0.016666666
    /// ```
    ///
    /// `0.016666666` = `.rodata 0x19f7f8`（Windows `0x1814dbba8`，见 [`tick_seconds`]）。
    /// 小数部分不取模、不钳到 [0, 1)。
    pub fn get_fractional_tick(&self) -> f64 {
        let remainder = self.elapsed_since_base()
            .checked_sub(Duration::from_nanos(self.elapsed_nanos))
            .expect("overflow when subtracting durations");
        self.current_tick as f64 + remainder.as_secs_f64() / tick_seconds()
    }

    /// `get_time_to_tick`（x86 `0x519450`；Windows VA `0x180134170`）：
    /// `(accum + NANOS_PER_TICK).checked_sub(effective_now - base)`。
    ///
    /// 正差返回剩余 Duration；相等返回 `(0, 0)`，仍未到期；负差返回 `None` 的
    /// nanos 哨兵 `(0, 1e9)`。原版 None 的 secs 无语义，我方固定为 0 以保留元组接口。
    pub fn get_time_to_tick(&self) -> (u64, u32) {
        let elapsed = self.elapsed_since_base();
        let target = Duration::from_nanos(self.elapsed_nanos)
            .checked_add(Duration::from_nanos(NANOS_PER_TICK as u64))
            .expect("overflow when adding durations");
        match target.checked_sub(elapsed) {
            Some(remaining) => (remaining.as_secs(), remaining.subsec_nanos()),
            None => (0, NANOS_PER_SECOND),
        }
    }

    /// Windows VA `0x1801340b0`：仅 `None` 到期，elapsed 必须严格大于下一边界。
    pub fn should_tick(&self) -> bool {
        self.get_time_to_tick().1 == NANOS_PER_SECOND
    }

    /// 对应服务端 `TickReply` 下行同步：直接覆盖 `current_tick`，不改动累加器也不发事件。
    pub fn set_tick(&mut self, tick: u32) {
        self.current_tick = tick;
    }

    /// 读取当前 tick 计数。
    pub const fn current_tick(&self) -> u32 {
        self.current_tick
    }

    /// `handle_connected_to_server_event`（x86 `0x519630`）：**不看**事件载荷，
    /// 直接发一条 `TickRequest`（判别值 1）。
    pub fn handle_connected_to_server_event(&mut self) {
        self.outbox.push(QueuedEvent::TickRequest);
    }

    /// **已有纯逻辑**（[`tick_at`]，113 个真实抓包样本拟合出的 60 Hz 公式）的接线口：
    /// 由基准点推算 `now_ms` 时刻的 tick。
    pub fn tick_at_now(&self, now_ms: i64) -> i64 {
        tick_at(self.base_tick, self.base_ms, now_ms)
    }

    /// 累计时间换成的"tick 数"（含小数）：`elapsed_nanos / 1e9 * 60`。
    ///
    /// ⚠️ 这是**我方**从两个常量算出来的派生量（**只看累加器**，不看单调时钟）；
    /// 原版的 [`GraphwarTickHandler::get_fractional_tick`]（`0x519530`）读的是
    /// `(now - base) - accum`。两者在"`now` 刚好落在 tick 边界"时相等。
    /// 保留它只为旧接线（`root_wiring`）不炸；新代码请用 `get_fractional_tick()`。
    pub fn elapsed_tick_units(&self) -> f64 {
        self.elapsed_nanos as f64 / NANOS_PER_SECOND as f64 * TICKS_PER_SECOND as f64
    }

    /// 取走发件箱（验收用；原版直接把事件塞进 `GraphwarEventQueue`）。
    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.take_events().iter().map(QueuedEvent::event).collect()
    }

    /// 保留 tick 载荷，供客户端与服务端共用的分派路径使用。
    pub fn take_events(&mut self) -> Vec<QueuedEvent> {
        std::mem::take(&mut self.outbox)
    }

    /// 发件箱里有几条。
    pub fn outbox_len(&self) -> usize {
        self.outbox.len()
    }
}

// ---------------------------------------------------------------------------
// 定步折叠：由"一帧的时间增量"折算成整数个 tick（T72 归一）
// ---------------------------------------------------------------------------

/// 把一帧的时间增量 `dt_seconds` 折成**整数个 tick**：定步 [`NANOS_PER_TICK`]，
/// 不足一 tick 的余数留在 `carry_ns` 里带到下一帧。
///
/// # 为什么在模块里（T72 归一，不是原版的原样函数）
///
/// **原版没有这个函数**：它读 **Instant 单调时钟**，用
/// [`GraphwarTickHandler::get_time_to_tick`]（`0x519450`）的 while 循环一圈一圈
/// [`GraphwarTickHandler::tick`]（`docs/06-verification.md` (6-63.2) 的③；6-44.5 实测原版**不读** `delta`）。
/// 我方旧 headless 驱动用 delta 替代单调采样，曾各自折成 tick 数，而它们**折法不同**：
///
/// * `_scaffold/replay_driver.rs`（回放屏驱动）原本就是**整数纳秒**累加（对，与
///   `add eax,0xfe502a` + `cmp edi,0x3a9c79d6` 的进位分支同源）；
/// * `graphwar_replay_player.rs::advance_dt`（旧 `.gd` 的模型）原本是
///   `tick += dt × 60` 的 **f64 累加**（会漂：`1/60` 与 `16 666 666 ns` 不是同一个数）。
///
/// 台账 C 档 `replay_driver::drive_frame`（与 `advance_dt` 两条时钟）就是这个问题。
/// 本函数保留这层定步规则：整数纳秒、余数进位、每 tick 恰好
/// `NANOS_PER_TICK`（`0xfe502a`）。速率因此是 `1e9 / 16 666 666 = 60.0000024 /s`；
/// 原版每 60 tick 的累加器增量是 999 999 960 ns，进位分支只归一化、不补 40 ns。
///
/// 档位：**推断**（形状来自 §63.2 的指令证据 + §44 的观测；"由 delta 折 tick"这层
/// 是我方的单调时钟替身，原版没有）。
pub fn fold_dt_into_ticks(dt_seconds: f64, carry_ns: &mut u64) -> u64 {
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

#[cfg(test)]
mod handler_tests {
    use super::*;

    /// 常量与订阅名：16 666 666 = `0xfe502a`、1e9 = `0x3b9aca00`、60 = 那个整除判据。
    #[test]
    fn constants_are_the_ones_in_the_two_functions() {
        assert_eq!(NANOS_PER_TICK, 0xfe502a);
        assert_eq!(NANOS_PER_SECOND, 0x3b9aca00);
        assert_eq!(TICKS_PER_REQUEST, 60);
        assert_eq!(SUBSCRIPTION, "connected_to_server_event");
        let h = GraphwarTickHandler::default();
        assert_eq!(h.subscribed, vec![SUBSCRIPTION]);
        assert_eq!(h.current_tick, 0);
    }

    /// 一次最小交互：`tick()` 三次 ⇒ 计数 3、发件箱 3 条 `TickEvent`，没有 `TickRequest`。
    #[test]
    fn three_ticks_make_three_tick_events() {
        let mut h = GraphwarTickHandler::new(0, 0);
        assert_eq!(h.tick(), 1);
        assert_eq!(h.tick(), 2);
        assert_eq!(h.tick(), 3);
        assert_eq!(h.current_tick, 3);
        assert_eq!(h.take_outbox(), vec![Event::TickEvent; 3]);
        assert_eq!(h.elapsed_nanos, 3 * NANOS_PER_TICK as u64);
        // 3 tick 的累计时间 ≈ 0.05 秒
        assert!((h.elapsed_tick_units() - 3.0).abs() < 1e-3);
    }

    /// 第 60 个 tick 多一条 `TickRequest`（`tick` 里那个判 60 整除的分支）。
    #[test]
    fn every_sixtieth_tick_also_requests() {
        let mut h = GraphwarTickHandler::new(0, 0);
        for _ in 0..59 {
            h.tick();
        }
        assert_eq!(h.outbox_len(), 59, "前 59 个只有 TickEvent");
        let _ = h.take_outbox();
        assert_eq!(h.tick(), 60);
        assert_eq!(h.take_outbox(), vec![Event::TickEvent, Event::TickRequest]);
    }

    /// `handle_connected_to_server_event` 只发一条 `TickRequest`，不动计数。
    #[test]
    fn connected_to_server_requests_a_tick() {
        let mut h = GraphwarTickHandler::new(0, 0);
        h.handle_connected_to_server_event();
        assert_eq!(h.current_tick, 0);
        assert_eq!(h.take_outbox(), vec![Event::TickRequest]);
    }

    /// 接线：`tick_at_now` 就是那条抓包拟合公式（500 ms ⇒ 30 tick）。
    #[test]
    fn tick_at_now_delegates_to_the_captured_formula() {
        let h = GraphwarTickHandler::new(5, 0);
        assert_eq!(h.tick_at_now(500), 35);
        assert_eq!(h.tick_at_now(0), 5);
        assert_eq!(tick_at(0, 0, 1000), 60);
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
        let mut h = GraphwarTickHandler::new(0, 0);
        for _ in 0..7 {
            h.tick();
        }
        // now == base + accum（base 是 0，accum = 7 × 16666666 ns）
        h.set_now(0, h.elapsed_nanos as u32);
        assert_eq!(h.get_fractional_tick(), 7.0);
    }

    /// 半个 tick 之后 ⇒ `.5`；`tick_seconds()` 与 `NANOS_PER_TICK` 同源，所以这里能精确到 1e-9。
    #[test]
    fn fractional_tick_reports_the_sub_tick_part() {
        let mut h = GraphwarTickHandler::new(0, 0);
        h.tick();
        let accum = h.elapsed_nanos as u32; // 16_666_666
        for (extra, want) in [
            (0u32, 1.0f64),
            (8_333_333, 1.5),
            (16_666_666, 2.0), // 一整个 tick 之后（注意：这里**没有**真的调 tick()）
        ] {
            h.set_now(0, accum + extra);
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
        let mut h = GraphwarTickHandler::new(0, 0);
        h.tick();
        let accum = h.elapsed_nanos as u32;
        h.set_now(0, accum);
        assert_eq!(h.get_time_to_tick(), (0, NANOS_PER_TICK));
        h.set_now(0, accum + NANOS_PER_TICK / 2);
        let (s, ns) = h.get_time_to_tick();
        assert_eq!(s, 0);
        assert!((ns as i64 - (NANOS_PER_TICK / 2) as i64).abs() <= 1, "剩 {ns} ns");
    }

    /// 覆盖值的进出：`set_now` / `clear_now`（原版 `M+0x28` 的哨兵 1e9）。
    #[test]
    fn now_override_is_the_1e9_sentinel() {
        let mut h = GraphwarTickHandler::new(0, 0);
        assert_eq!(h.frozen_now, None, "构造后 == 哨兵（读 raw 单调时钟）");
        h.set_now(12, 34);
        assert_eq!(h.now(), (12, 34));
        let want = 12.0 / tick_seconds();
        let got = h.get_fractional_tick();
        assert!((got / want - 1.0).abs() < 1e-6, "got {got}, want {want}");
        h.clear_now();
        assert_eq!(h.frozen_now, None);
    }

    /// Windows `0x180134294..0x180134353`：elapsed - accum 下溢必须 panic。
    #[test]
    #[should_panic(expected = "overflow when subtracting durations")]
    fn fractional_tick_panics_when_elapsed_is_below_accum() {
        let mut h = GraphwarTickHandler::new(0, 0);
        for _ in 0..5 {
            h.tick();
        }
        h.set_now(0, 0); // Instant 差为零，但 Duration 累加器已非零
        assert_eq!(h.get_time_to_tick(), (0, 6 * NANOS_PER_TICK));
        h.get_fractional_tick();
    }

    /// Windows should_tick `0x1801340b4/b9/bf`：Some(ZERO) 与 None 的 nanos 哨兵不同。
    #[test]
    fn due_is_strict_at_nanosecond_boundaries_and_second_carries() {
        for (base, accum, boundary) in [
            ((0, 0), 0, (0, NANOS_PER_TICK)),
            ((4, 990_000_000), 0, (5, 6_666_666)),
            ((4, 990_000_000), 983_333_334, (5, 990_000_000)),
        ] {
            let mut h = GraphwarTickHandler::new(0, 0);
            h.base_secs = base.0;
            h.base_nanos = base.1;
            h.elapsed_nanos = accum;
            h.current_tick = 17;
            h.set_now(boundary.0, boundary.1 - 1);
            assert_eq!(h.get_time_to_tick(), (0, 1));
            assert!(!h.should_tick());
            h.set_now(boundary.0, boundary.1);
            assert_eq!(h.get_time_to_tick(), (0, 0));
            assert!(!h.should_tick());
            assert_eq!(h.get_fractional_tick(), 18.0);
            h.set_now(boundary.0, boundary.1 + 1);
            assert_eq!(h.get_time_to_tick(), (0, NANOS_PER_SECOND));
            assert!(h.should_tick());
        }
    }

    /// Instant - Instant 钳零，随后 Duration - accum 仍独立执行下溢检查。
    #[test]
    fn a_time_before_base_clamps_only_the_instant_difference() {
        let mut h = GraphwarTickHandler::new(0, 5000);
        h.set_clock_override(Some((4, 999_999_999)));
        assert_eq!(h.get_time_to_tick(), (0, NANOS_PER_TICK));
        assert_eq!(h.get_fractional_tick(), 0.0);
        assert!(!h.should_tick());
        h.tick();
        assert_eq!(h.get_time_to_tick(), (0, 2 * NANOS_PER_TICK));
        assert!(std::panic::catch_unwind(|| h.get_fractional_tick()).is_err());
    }

    /// 下一边界仍是 Duration 加法，不把 u64 总纳秒范围的上沿饱和成旧值。
    #[test]
    fn the_next_deadline_can_exceed_the_total_nanos_storage_range() {
        let mut h = GraphwarTickHandler::new(0, 0);
        h.elapsed_nanos = u64::MAX;
        h.set_clock_override(Some((0, 0)));
        assert_eq!(h.get_time_to_tick(), (18_446_744_073, 726_218_281));
        assert!(!h.should_tick());
    }

    /// Windows `0x180134570`：累加器先 checked add，溢出不能吞掉也不能先发事件。
    #[test]
    fn tick_accumulator_overflow_panics_before_other_mutations() {
        let mut h = GraphwarTickHandler::new(0, 0);
        h.elapsed_nanos = u64::MAX - NANOS_PER_TICK as u64;
        assert_eq!(h.tick(), 1);
        assert_eq!(h.elapsed_nanos, u64::MAX);
        h.take_outbox();
        let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| h.tick()));
        assert!(result.is_err());
        assert_eq!(h.elapsed_nanos, u64::MAX);
        assert_eq!(h.current_tick, 1);
        assert!(h.outbox.is_empty());
    }

    /// Windows `0x1801345a9 inc ebp`：计数 wrapping，累加器不随计数跳转或回绕重算。
    #[test]
    fn tick_counter_wraps_independently_of_the_accumulator() {
        let mut h = GraphwarTickHandler::new(0, 0);
        h.elapsed_nanos = 3 * NANOS_PER_TICK as u64;
        h.current_tick = u32::MAX;
        assert_eq!(h.tick(), 0);
        assert_eq!(h.elapsed_nanos, 4 * NANOS_PER_TICK as u64);
        assert_eq!(h.take_outbox(), vec![Event::TickEvent, Event::TickRequest]);
        h.current_tick = 1_000_000;
        assert_eq!(h.tick(), 1_000_001);
        assert_eq!(h.elapsed_nanos, 5 * NANOS_PER_TICK as u64);
    }

    /// 我方数字坐标只叠加 Instant 增量；注入 raw 时刻不等于冻结有效时刻。
    #[test]
    fn monotonic_anchor_and_raw_override_are_separate_from_freezing() {
        let mut h = GraphwarTickHandler::new(7, 1234);
        assert_eq!(h.origin_stamp, (1, 234_000_000));
        let anchor = Duration::new(1, 234_000_000);
        let before = h.origin.elapsed();
        let raw = h.raw_now();
        let after = h.origin.elapsed();
        let raw = Duration::new(raw.0, raw.1);
        assert!(raw >= anchor + before && raw <= anchor + after);
        h.set_clock_override(Some((99, 3)));
        assert_eq!(h.raw_now(), (99, 3));
        assert_eq!(h.now(), (99, 3));
        assert!(!h.is_paused());
        h.set_now(10, 7);
        h.set_clock_override(Some((100, 4)));
        assert_eq!(h.raw_now(), (100, 4));
        assert_eq!(h.now(), (10, 7));
        assert!(h.is_paused());
        h.clear_now();
        assert_eq!(h.now(), (100, 4));
        h.set_clock_override(None);
        let resumed = h.raw_now();
        assert!(Duration::new(resumed.0, resumed.1) >= raw);
    }

    /// Windows toggle_pause `0x180134130..0x18013415a` 补偿 base，含纳秒进位。
    #[test]
    fn pause_is_idempotent_and_resume_preserves_the_elapsed_phase() {
        let mut h = GraphwarTickHandler::new(0, 10_900);
        h.set_clock_override(Some((10, 910_000_000)));
        let remaining = h.get_time_to_tick();
        let fractional = h.get_fractional_tick();
        h.pause();
        assert!(h.is_paused());
        assert_eq!(h.frozen_now, Some((10, 910_000_000)));
        h.set_clock_override(Some((13, 10_000_000)));
        h.pause();
        assert_eq!(h.frozen_now, Some((10, 910_000_000)));
        h.toggle_pause();
        assert!(!h.is_paused());
        assert_eq!((h.base_secs, h.base_nanos), (13, 0));
        assert_eq!(h.get_time_to_tick(), remaining);
        assert_eq!(h.get_fractional_tick(), fractional);
        assert_eq!((h.current_tick, h.elapsed_nanos), (0, 0));
        assert!(h.outbox.is_empty());
        h.toggle_pause();
        assert_eq!(h.frozen_now, Some((13, 10_000_000)));
    }

    /// Resume 的 raw - frozen 同样是 Instant 差，倒退的测试时刻不能变成负暂停时间。
    #[test]
    fn resume_clamps_a_raw_time_before_the_frozen_time() {
        let mut h = GraphwarTickHandler::new(0, 10_000);
        h.set_now(12, 0);
        h.set_clock_override(Some((11, 0)));
        h.toggle_pause();
        assert_eq!((h.base_secs, h.base_nanos), (10, 0));
        assert!(!h.is_paused());
    }

    /// 暂停只冻结 now，原版已有积压仍可追到 frozen 时刻。
    #[test]
    fn pausing_does_not_discard_a_preexisting_tick_backlog() {
        let mut h = GraphwarTickHandler::new(0, 0);
        h.set_clock_override(Some((0, 2 * NANOS_PER_TICK + 1)));
        h.pause();
        h.set_clock_override(Some((9, 0)));
        assert!(h.should_tick());
        h.tick();
        assert!(h.should_tick());
        h.tick();
        assert!(!h.should_tick());
        assert!(h.is_paused());
        assert_eq!(h.get_time_to_tick(), (0, NANOS_PER_TICK - 1));
    }

    /// Windows sync `0x1801340d8..0x180134105`：取 raw，保持计数/累加器/队列/暂停状态。
    #[test]
    fn sync_uses_raw_time_and_refreshes_an_existing_freeze() {
        let mut h = GraphwarTickHandler::new(5, 2000);
        h.tick();
        h.current_tick = 12345;
        h.set_clock_override(Some((5, 5)));
        h.sync_to_now();
        assert_eq!((h.base_secs, h.base_nanos), (4, 983_333_339));
        assert!(!h.is_paused());
        assert_eq!(h.get_fractional_tick(), 12345.0);
        h.set_now(3, 7);
        h.set_clock_override(Some((6, 2)));
        h.sync_to_now();
        assert_eq!((h.base_secs, h.base_nanos), (5, 983_333_336));
        assert_eq!(h.frozen_now, Some((6, 2)));
        assert!(h.is_paused());
        assert_eq!(h.get_fractional_tick(), 12345.0);
        assert_eq!(h.get_time_to_tick(), (0, NANOS_PER_TICK));
        assert_eq!(h.current_tick, 12345);
        assert_eq!(h.elapsed_nanos, NANOS_PER_TICK as u64);
        assert_eq!((h.base_tick, h.base_ms), (5, 2000));
        assert_eq!(h.subscribed, vec![SUBSCRIPTION]);
        assert_eq!(h.take_outbox(), vec![Event::TickEvent]);
    }

    /// 我方数字原点的表示限制：sync 的 Instant - Duration 不允许用钳零伪造 base。
    #[test]
    #[should_panic(expected = "overflow when subtracting duration from instant")]
    fn sync_panics_when_the_numeric_base_would_precede_zero() {
        let mut h = GraphwarTickHandler::new(0, 0);
        h.tick();
        h.set_clock_override(Some((0, 0)));
        h.sync_to_now();
    }
}

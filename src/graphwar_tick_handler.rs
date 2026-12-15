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
//! 〔观测〕`0x519630` 在连接时发 TickRequest，`0x519840` 在自增后每逢 60 的倍数再发一次。
//! 原版 60 次增量合计 999,999,960 ns。抓包公式用于近似估时。

use std::time::{Duration, Instant};

use crate::events::Event;
use std::cell::RefCell;
use std::rc::{Rc, Weak};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::weak_caller::WeakCaller;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;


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
// 客户端与服务端共用 Instant 和 Duration 表示，独立驱动可按基准时刻设置覆盖值。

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

/// 〔观测〕Linux `0x519690` 与 `0x519840` 的六个字段，x86-64 下 72 字节。
/// `0x519716` 的弱计数为 3，分别对应隐含弱引用、自句柄和事件回调。
#[repr(C)]
#[derive(Debug, Clone)]
pub struct GraphwarTickHandler {
    pub base: Instant,                                // +0x00
    pub elapsed: Duration,                            // +0x10
    pub frozen_now: Option<Instant>,                  // +0x20
    weak_self: Weak<RefCell<Self>>,                   // +0x30
    queue: Rc<RefCell<GraphwarEventQueue>>,           // +0x38
    pub current_tick: u32,                            // +0x40
}

const TICK: Duration = Duration::from_nanos(NANOS_PER_TICK as u64);

/// 单独驱动时保留一条私有队列。客户端及服务端通过 `new` 接到各自的总线。
impl Default for GraphwarTickHandler {
    fn default() -> Self {
        Self::with_queue(Weak::new(), Rc::default())
    }
}

#[cfg(test)]
use crate::_scaffold::replay::player_truth::read_clock;

#[cfg(not(test))]
fn read_clock() -> Instant {
    Instant::now()
}

impl GraphwarTickHandler {
    fn with_queue(weak_self: Weak<RefCell<Self>>, queue: Rc<RefCell<GraphwarEventQueue>>) -> Self {
        Self {
            base: read_clock(),
            elapsed: Duration::ZERO,
            frozen_now: None,
            weak_self,
            queue,
            current_tick: 0,
        }
    }

    /// Linux `0x519690`。仅订阅 connected_to_server_event。
    pub fn new(
        handler: &mut GraphwarEventHandler,
        queue: Rc<RefCell<GraphwarEventQueue>>,
    ) -> Rc<RefCell<Self>> {
        let tick = Rc::new_cyclic(|weak| RefCell::new(Self::with_queue(weak.clone(), queue)));
        // 0x519820 → 0x3d13b0 转交事件，0x519630 只发送 TickRequest。
        let connected = tick.borrow().weak_self.clone();
        assert!(handler.subscribe_to_payload(SUBSCRIPTION, move |event| {
            WeakCaller::call(connected.clone(), |tick, _| tick.handle_connected_to_server_event(), event);
        }));
        tick
    }

    pub fn accum(&self) -> (u64, u32) {
        (self.elapsed.as_secs(), self.elapsed.subsec_nanos())
    }

    pub fn now(&self) -> Instant {
        self.frozen_now.unwrap_or_else(read_clock)
    }

    /// 以基准时刻为零点，供虚拟时钟、逐帧检查和独立绘制器使用。
    pub fn set_elapsed_time(&mut self, duration: Duration) {
        self.frozen_now = Some(self.base + duration);
    }

    pub fn clear_now(&mut self) {
        self.frozen_now = None;
    }

    pub fn is_paused(&self) -> bool {
        self.frozen_now.is_some()
    }

    pub fn pause(&mut self) {
        self.frozen_now.get_or_insert_with(read_clock);
    }

    pub fn toggle_pause(&mut self) {
        self.toggle_pause_at(read_clock());
    }

    pub(crate) fn toggle_pause_at(&mut self, now: Instant) {
        match self.frozen_now.take() {
            None => self.frozen_now = Some(now),
            Some(frozen) => self.base += now.saturating_duration_since(frozen),
        }
    }

    pub fn sync_to_now(&mut self) {
        self.sync_with(read_clock);
    }

    fn sync_with(&mut self, mut now: impl FnMut() -> Instant) {
        self.base = now()
            .checked_sub(self.elapsed)
            .expect("overflow when subtracting duration from instant");
        if self.is_paused() {
            self.frozen_now = Some(now());
        }
    }

    /// Linux `0x519840`。先加 Duration，再加可回绕的计数，最后分两次借用队列。
    pub fn tick(&mut self) -> u32 {
        self.elapsed = self.elapsed.checked_add(TICK).expect("overflow when adding durations");
        self.current_tick = self.current_tick.wrapping_add(1);
        self.queue
            .borrow_mut()
            .add_event(GraphwarEvent::Tick(ge::TickEvent {
                current_tick: self.current_tick,
            }));
        if self.current_tick % TICKS_PER_REQUEST == 0 {
            self.queue.borrow_mut().add_event(GraphwarEvent::TickRequest(ge::TickRequestEvent {}));
        }
        self.current_tick
    }

    /// Linux `0x519530`。Instant 差可以钳零，随后 Duration 下溢必须 panic。
    pub fn get_fractional_tick(&self) -> f64 {
        let remainder = self.now().saturating_duration_since(self.base)
            .checked_sub(self.elapsed)
            .expect("overflow when subtracting durations");
        self.current_tick as f64 + remainder.as_secs_f64() / tick_seconds()
    }

    /// Linux `0x519450`。恰好抵达边界仍返回 Some(0)，下一纳秒才返回 None。
    pub fn get_time_to_tick(&self) -> (u64, u32) {
        let elapsed = self.now().saturating_duration_since(self.base);
        let target = self.elapsed.checked_add(TICK).expect("overflow when adding durations");
        match target.checked_sub(elapsed) {
            Some(remaining) => (remaining.as_secs(), remaining.subsec_nanos()),
            None => (0, NANOS_PER_SECOND),
        }
    }

    pub fn should_tick(&self) -> bool {
        self.get_time_to_tick().1 == NANOS_PER_SECOND
    }

    pub fn set_tick(&mut self, tick: u32) {
        self.current_tick = tick;
    }

    pub const fn current_tick(&self) -> u32 {
        self.current_tick
    }

    /// Linux `0x519630`。
    pub fn handle_connected_to_server_event(&mut self) {
        self.queue.borrow_mut().add_event(GraphwarEvent::TickRequest(ge::TickRequestEvent {}));
    }

    pub fn elapsed_tick_units(&self) -> f64 {
        self.elapsed.as_secs_f64() * TICKS_PER_SECOND as f64
    }

    /// 只用于独立时钟，避免取走同一事件总线上其他管理器的载荷。
    pub fn take_outbox(&mut self) -> Vec<Event> {
        assert_eq!(self.weak_self.strong_count(), 0, "shared tick queue");
        self.queue.borrow_mut().drain_tags()
    }

    pub fn outbox_len(&self) -> usize {
        self.queue.borrow().len()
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

        assert_eq!(h.current_tick, 0);
    }

    /// 一次最小交互：`tick()` 三次 ⇒ 计数 3、发件箱 3 条 `TickEvent`，没有 `TickRequest`。
    #[test]
    fn three_ticks_make_three_tick_events() {
        let mut h = GraphwarTickHandler::default();
        assert_eq!(h.tick(), 1);
        assert_eq!(h.tick(), 2);
        assert_eq!(h.tick(), 3);
        assert_eq!(h.current_tick, 3);
        assert_eq!(h.take_outbox(), vec![Event::TickEvent; 3]);
        assert_eq!(h.elapsed, 3 * TICK);
        // 3 tick 的累计时间 ≈ 0.05 秒
        assert!((h.elapsed_tick_units() - 3.0).abs() < 1e-3);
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
        assert_eq!(h.tick(), 60);
        assert_eq!(h.take_outbox(), vec![Event::TickEvent, Event::TickRequest]);
    }

    /// `handle_connected_to_server_event` 只发一条 `TickRequest`，不动计数。
    #[test]
    fn connected_to_server_requests_a_tick() {
        let mut h = GraphwarTickHandler::default();
        h.handle_connected_to_server_event();
        assert_eq!(h.current_tick, 0);
        assert_eq!(h.take_outbox(), vec![Event::TickRequest]);
    }

    /// 接线：`tick_at_now` 就是那条抓包拟合公式（500 ms ⇒ 30 tick）。
    #[test]
    fn tick_at_now_delegates_to_the_captured_formula() {
        assert_eq!(tick_at(5, 0, 500), 35);
        assert_eq!(tick_at(5, 0, 0), 5);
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
        assert_eq!(h.get_time_to_tick(), (0, NANOS_PER_TICK));
        h.set_elapsed_time(Duration::new(0, accum + NANOS_PER_TICK / 2));
        let (s, ns) = h.get_time_to_tick();
        assert_eq!(s, 0);
        assert!((ns as i64 - (NANOS_PER_TICK / 2) as i64).abs() <= 1, "剩 {ns} ns");
    }

    /// 覆盖值的进出：`set_now` / `clear_now`（原版 `M+0x28` 的哨兵 1e9）。
    #[test]
    fn now_override_is_the_1e9_sentinel() {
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
    #[should_panic(expected = "overflow when subtracting durations")]
    fn fractional_tick_panics_when_elapsed_is_below_accum() {
        let mut h = GraphwarTickHandler::default();
        for _ in 0..5 {
            h.tick();
        }
        h.set_elapsed_time(Duration::new(0, 0)); // Instant 差为零，但 Duration 累加器已非零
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
            let mut h = GraphwarTickHandler::default();
            let start = h.base;
            h.base += Duration::new(base.0, base.1);
            h.elapsed = Duration::from_nanos(accum);
            h.current_tick = 17;
            h.frozen_now = Some(start + Duration::new(boundary.0, boundary.1 - 1));
            assert_eq!(h.get_time_to_tick(), (0, 1));
            assert!(!h.should_tick());
            h.frozen_now = Some(start + Duration::new(boundary.0, boundary.1));
            assert_eq!(h.get_time_to_tick(), (0, 0));
            assert!(!h.should_tick());
            assert_eq!(h.get_fractional_tick(), 18.0);
            h.frozen_now = Some(start + Duration::new(boundary.0, boundary.1 + 1));
            assert_eq!(h.get_time_to_tick(), (0, NANOS_PER_SECOND));
            assert!(h.should_tick());
        }
    }

    /// Instant - Instant 钳零，随后 Duration - accum 仍独立执行下溢检查。
    #[test]
    fn a_time_before_base_clamps_only_the_instant_difference() {
        let mut h = GraphwarTickHandler::default();
        h.frozen_now = Some(h.base);
        h.base += Duration::from_nanos(1);
        assert_eq!(h.get_time_to_tick(), (0, NANOS_PER_TICK));
        assert_eq!(h.get_fractional_tick(), 0.0);
        assert!(!h.should_tick());
        h.tick();
        assert_eq!(h.get_time_to_tick(), (0, 2 * NANOS_PER_TICK));
        assert!(std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| h.get_fractional_tick())).is_err());
    }

    /// 下一边界仍是 Duration 加法，不把 u64 总纳秒范围的上沿饱和成旧值。
    #[test]
    fn the_next_deadline_can_exceed_the_total_nanos_storage_range() {
        let mut h = GraphwarTickHandler::default();
        h.elapsed = Duration::from_nanos(u64::MAX);
        h.set_elapsed_time(Duration::ZERO);
        assert_eq!(h.get_time_to_tick(), (18_446_744_073, 726_218_281));
        assert!(!h.should_tick());
    }

    /// Windows `0x180134570`：累加器先 checked add，溢出不能吞掉也不能先发事件。
    #[test]
    fn tick_accumulator_overflow_panics_before_other_mutations() {
        let mut h = GraphwarTickHandler::default();
        h.elapsed = Duration::MAX - TICK;
        assert_eq!(h.tick(), 1);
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
        assert_eq!(h.tick(), 0);
        assert_eq!(h.elapsed, 4 * TICK);
        assert_eq!(h.take_outbox(), vec![Event::TickEvent, Event::TickRequest]);
        h.current_tick = 1_000_000;
        assert_eq!(h.tick(), 1_000_001);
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
        h.toggle_pause_at(pause);
        let remaining = h.get_time_to_tick();
        let fractional = h.get_fractional_tick();
        h.pause();
        assert_eq!(h.frozen_now, Some(pause));
        let resume = start + Duration::from_millis(13_010);
        h.toggle_pause_at(resume);
        assert!(!h.is_paused());
        assert_eq!(h.base, start + Duration::from_secs(13));
        h.toggle_pause_at(resume);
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
        h.toggle_pause_at(base + Duration::from_secs(1));
        assert_eq!(h.base, base);
        assert!(!h.is_paused());
    }

    #[test]
    fn pausing_does_not_discard_a_preexisting_tick_backlog() {
        let mut h = GraphwarTickHandler::default();
        h.toggle_pause_at(h.base + 2 * TICK + Duration::from_nanos(1));
        assert!(h.should_tick());
        h.tick();
        assert!(h.should_tick());
        h.tick();
        assert!(!h.should_tick());
        assert!(h.is_paused());
        assert_eq!(h.get_time_to_tick(), (0, NANOS_PER_TICK - 1));
    }

    #[test]
    fn sync_uses_raw_time_and_refreshes_an_existing_freeze() {
        let mut h = GraphwarTickHandler::default();
        let start = h.base;
        h.tick();
        h.current_tick = 12345;
        h.sync_with(|| start + Duration::new(5, 5));
        assert_eq!(h.base, start + Duration::new(4, 983_333_339));
        assert!(!h.is_paused());
        h.frozen_now = Some(start + Duration::new(3, 7));
        let mut samples = [2, 3].into_iter();
        h.sync_with(|| start + Duration::new(6, samples.next().unwrap()));
        assert_eq!(h.base, start + Duration::new(5, 983_333_336));
        assert_eq!(h.frozen_now, Some(start + Duration::new(6, 3)));
        assert!(h.is_paused());
        assert_eq!(h.get_fractional_tick(), 12345.0 + 1e-9 / tick_seconds());
        assert_eq!(h.get_time_to_tick(), (0, NANOS_PER_TICK - 1));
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
        let mut handler = GraphwarEventHandler::with_queue(q.clone());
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
}

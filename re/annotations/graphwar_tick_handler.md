# Reverse-Engineering Annotations: `src/graphwar_tick_handler.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_tick_handler.rs`)
- **Current location**: `src/graphwar_tick_handler.rs`
- **Migrated comment lines**: 168 full-line comments (79 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L10`

```rust
//! tick 时钟：`current_tick` 与真实时间的关系。
//!
//! 依据：真实对局抓包（`fixtures/ticks.tsv`，113 个 `TickReply` 样本，
//! 每个样本都有抓包时间戳与 `current_tick` 值）。
//!
//! 〔观测〕按名义 60 Hz 和毫秒时间戳取整，113 个样本中 110 个吻合，
//! 2 个差 1 tick，1 个差 7 tick。〔未知〕抓包时间与服务器实际读钟的差值。
//!
//! 〔观测〕`0x519630` 在连接时发 TickRequest，`0x519840` 在自增后每逢 60 的倍数再发一次。
//! 原版 60 次增量合计 999,999,960 ns。抓包公式用于近似估时。
```

## Item & Inline Reverse-Engineering Comments

### `L23` — const TICKS_PER_SECOND: i64 = 60

```rust
/// 一秒多少个 tick（实测）。
```

### `L26` — fn tick_at(base_tick: i64, base_ms: i64, now_ms: i64) -> i64

```rust
/// 由基准点推算 `now_ms` 时刻的 tick 值。
```

### `L37` — fn samples() -> Vec<(i64, i64)>
- Scope: `mod tests`

```rust
/// 真实抓包样本：`(距基准的毫秒数, current_tick)`。
```

### `L64` — `mod tests > fn sixty_hertz_holds_for_captured_samples()`

```rust
// 抓包时间戳有抖动，所以允许个别偏差；但绝大多数必须精确命中
```

### `L78–L86` — fn turn_duration_ticks(time_mode: &str) -> Option<i64>

```rust
/// 时间模式对应的回合时长（tick 数）。
///
/// **已验证**（真实抓包，见 `docs/42`）：`Timer1m` / `Timer2m` / `Timer3m` / `Timer5m`
/// 分别是 `60 / 120 / 180 / 300` 秒 × 60 tick。验法：把 harness 的回合时间按钮按不同次数，
/// 抓 `EndOfTurnInfo` 与同时刻的 `current_tick`，其差值应为 `时长 - 采样偏移`。
///
/// `Timer30s` 也已实测（1800）。`TimerInf` 表示无限时，返回 `None`；
/// **注意**：线上它把 `end_of_turn_tick` 发成 `0`（实测 `end - current_tick = -66`，
/// 而当时 `current_tick = 66`），所以写报文时要用 `end_of_turn_tick_wire`。
```

### `L92` — inline: `"Timer3m" => 180 * TICKS_PER_SECOND,`

```rust
// 已验证
```

### `L94` — inline: `_ => return None,`

```rust
// TimerInf / 未知模式：没有截止时刻
```

### `L98` — fn end_of_turn_tick(turn_start_tick: i64, time_mode: &str) -> Option<i64>

```rust
/// 回合截止 tick = 回合开始时的 tick + 时长。
```

### `L103` — fn end_of_turn_tick_wire(turn_start_tick: i64, time_mode: &str) -> i64

```rust
/// 线上表示：有限时给截止 tick，无限时（`TimerInf`）发 `0`。
```

### `L112–L115` — const SAMPLES: [(i64, i64, &str); 12] = [
- Scope: `mod end_of_turn_tests`

```rust
/// 真实抓包里的 `(当时 current_tick, end_of_turn_tick, time_mode)`。
///
/// `Timer1m/2m/5m` 三档是通过改变 harness 的回合时间按钮抓到的（见 docs/42），
/// `Timer3m` 是默认档位。
```

### `L128` — inline: `(66, 0, "TimerInf"),`

```rust
// 无限时：线上发 0
```

### `L135` — `mod end_of_turn_tests > fn end_of_turn_is_start_plus_duration()`

```rust
// 无限时：线上就是 0，不存在"开始 + 时长"
```

### `L142` — `mod end_of_turn_tests > fn end_of_turn_is_start_plus_duration()`

```rust
// 抓包时刻与"回合开始"不完全同步，允许一秒（60 tick）的偏差
```

### `L162–L251` — const SUBSCRIPTION: &'static str = "connected_to_server_event"

```rust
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
// | `+0x30` | 指向自身的 Weak | `0x5196fc` 存分配块地址，`0x519716` 的弱计数包含自身句柄 |
// | `+0x38` | `Rc<RefCell<GraphwarEventQueue>>` | `0x519700` |
// | `+0x40` | `u32 tick`（`tick()` 里 `inc`，`TickEvent` 的载荷） | `0x51987d` 写；`0x5195e2` 读 |
//
// 〔观测〕Windows 0x1801340b9 与 Linux 0x51848e 对比纳秒位置的 1e9。
// 四版 macOS 的两种架构在 Option<Instant> 与 Option<Duration> 都用 u32::MAX。
// None 的秒寄存器无约束，不能还原成固定的一对整数。见 tools/tick_platforms.py。
//
/// 本模块唯一订阅的事件名（`new` 末尾那条 `subscribe` 的字面量，长度 `0x19`）。
```

### `L254–L257` — const NANOS_PER_TICK: u32 = 16_666_666

```rust
/// 一 tick 的纳秒数：`0xfe502a` = **16 666 666**（`tick` 里那条 `add eax, 0xfe502a`）。
///
/// 注意它**不是** `1e9/60` 的四舍五入（16 666 667），原版就是截断的 16 666 666；
/// 每 60 tick 少 40 ns，与原版的进位分支（`cmp eax, 0x3a9c79d6`）配套。
```

### `L260` — const NANOS_PER_SECOND: u32 = 1_000_000_000

```rust
/// 一秒的纳秒数：`0x3b9aca00`（`new` 里写到 `M+0x28` 的那个常量）。
```

### `L263` — const TICKS_PER_REQUEST: u32 = 60

```rust
/// 每多少个 tick 再发一条 `TickRequest`（`tick` 里那个"判 60 整除"的分支）。
```

### `L266–L270` — const TICK_SECONDS_BITS: u64 = 0x3f91_1111_059d_0921

```rust
/// `get_fractional_tick` 里那个除数的**位型**：`.rodata 0x19f7f8` = `0x3f911111059d0921`
/// = f64 **0.016666666**（`0x5195da` 的 `divsd xmm2,[0x19f7f8]`）。
///
/// 它**不是** `1/60`（`0x3f91111111111111`），而是 `f64(16_666_666) / 1e9`
/// ——与 [`NANOS_PER_TICK`] 同源。逐位证：`tick_seconds().to_bits() == TICK_SECONDS_BITS`。
```

### `L273–L274` — fn tick_seconds() -> f64

```rust
/// 一 tick 的秒数（f64）。**算式不是 `1.0/60.0`**：原版是 `16_666_666 as f64 / 1e9 as f64`，
/// 两条路径的最后一位不同（见 [`TICK_SECONDS_BITS`]）。
```

### `L279–L280` — struct GraphwarTickHandler

```rust
/// 〔观测〕Linux `0x519690` 与 `0x519840` 的六个字段，x86-64 下 72 字节。
/// `0x519716` 的弱计数为 3，分别对应隐含弱引用、自句柄和事件回调。
```

### `L284` — inline: `pub base: Instant,`

```rust
// +0x00
```

### `L285` — inline: `pub elapsed: Duration,`

```rust
// +0x10
```

### `L286` — inline: `pub frozen_now: Option<Instant>,`

```rust
// +0x20
```

### `L287` — inline: `weak_self: Weak<RefCell<Self>>,`

```rust
// +0x30
```

### `L288` — inline: `queue: Rc<RefCell<GraphwarEventQueue>>,`

```rust
// +0x38
```

### `L289` — inline: `pub current_tick: u32,`

```rust
// +0x40
```

### `L294` — impl Default for GraphwarTickHandler

```rust
/// 单独驱动时保留一条私有队列。客户端及服务端通过 `new` 接到各自的总线。
```

### `L321` — fn new(
- Scope: `impl GraphwarTickHandler`

```rust
/// Linux `0x519690`。仅订阅 connected_to_server_event。
```

### `L327` — `impl GraphwarTickHandler > fn new(`

```rust
// 0x519820 → 0x3d13b0 转交事件，0x519630 只发送 TickRequest。
```

### `L343` — fn set_elapsed_time(&mut self, duration: Duration)
- Scope: `impl GraphwarTickHandler`

```rust
/// 以基准时刻为零点，供虚拟时钟、逐帧检查和独立绘制器使用。
```

### `L384` — fn tick(&mut self) -> u32
- Scope: `impl GraphwarTickHandler`

```rust
/// Linux `0x519840`。先加 Duration，再加可回绕的计数，最后分两次借用队列。
```

### `L399` — fn get_fractional_tick(&self) -> f64
- Scope: `impl GraphwarTickHandler`

```rust
/// Linux `0x519530`。Instant 差可以钳零，随后 Duration 下溢必须 panic。
```

### `L405` — fn get_time_to_tick(&self) -> Option<Duration>
- Scope: `impl GraphwarTickHandler`

```rust
/// Linux `0x519450`。恰好抵达边界仍返回 Some(0)，下一纳秒才返回 None。
```

### `L411` — fn should_tick(&self) -> bool
- Scope: `impl GraphwarTickHandler`

```rust
/// 〔观测〕Windows RVA 0x1340b0 只检查 get_time_to_tick 的空值标记。
```

### `L424` — fn handle_connected_to_server_event(&mut self)
- Scope: `impl GraphwarTickHandler`

```rust
/// Linux `0x519630`。
```

### `L429` — fn take_outbox(&mut self) -> Vec<Event>
- Scope: `impl GraphwarTickHandler`

```rust
/// 只用于独立时钟，避免取走同一事件总线上其他管理器的载荷。
```

### `L444` — fn constants_are_the_ones_in_the_two_functions()
- Scope: `mod handler_tests`

```rust
/// 常量与订阅名：16 666 666 = `0xfe502a`、1e9 = `0x3b9aca00`、60 = 那个整除判据。
```

### `L456` — fn three_ticks_make_three_tick_events()
- Scope: `mod handler_tests`

```rust
/// 一次最小交互：`tick()` 三次 ⇒ 计数 3、发件箱 3 条 `TickEvent`，没有 `TickRequest`。
```

### `L469` — fn every_sixtieth_tick_also_requests()
- Scope: `mod handler_tests`

```rust
/// 第 60 个 tick 多一条 `TickRequest`（`tick` 里那个判 60 整除的分支）。
```

### `L482` — fn connected_to_server_requests_a_tick()
- Scope: `mod handler_tests`

```rust
/// `handle_connected_to_server_event` 只发一条 `TickRequest`，不动计数。
```

### `L491` — fn tick_at_now_delegates_to_the_captured_formula()
- Scope: `mod handler_tests`

```rust
/// 接线：`tick_at_now` 就是那条抓包拟合公式（500 ms ⇒ 30 tick）。
```

### `L499–L501` — `mod handler_tests`

```rust
// -----------------------------------------------------------------
// `get_fractional_tick`（0x519530）/ `get_time_to_tick`（0x519450）
// -----------------------------------------------------------------
```

### `L503` — fn divisor_is_the_bit_exact_rodata_constant()
- Scope: `mod handler_tests`

```rust
/// **逐位**：除数就是 `.rodata 0x19f7f8` 那 8 个字节，不是 `1.0/60.0`。
```

### `L508` — `mod handler_tests > fn divisor_is_the_bit_exact_rodata_constant()`

```rust
// 与 1/60 差在最后几位 —— 光看十进制 0.016666666 是看不出来的
```

### `L511` — `mod handler_tests > fn divisor_is_the_bit_exact_rodata_constant()`

```rust
// 也等于「一 tick 的纳秒数 / 一秒的纳秒数」
```

### `L515` — fn fractional_tick_is_integral_on_the_boundary()
- Scope: `mod handler_tests`

```rust
/// 恰好踩在 tick 边界 ⇒ 小数部分为 0（`(now-base) - accum == 0`）。
```

### `L522` — `mod handler_tests > fn fractional_tick_is_integral_on_the_boundary()`

```rust
// now == base + accum（base 是 0，accum = 7 × 16666666 ns）
```

### `L527` — fn fractional_tick_reports_the_sub_tick_part()
- Scope: `mod handler_tests`

```rust
/// 半个 tick 之后 ⇒ `.5`；`tick_seconds()` 与 `NANOS_PER_TICK` 同源，所以这里能精确到 1e-9。
```

### `L532` — inline: `let accum = h.elapsed.subsec_nanos();`

```rust
// 16_666_666
```

### `L536` — inline: `(16_666_666, 2.0),`

```rust
// 一整个 tick 之后（注意：这里**没有**真的调 tick()）
```

### `L547` — fn time_to_tick_counts_down_to_the_next_boundary()
- Scope: `mod handler_tests`

```rust
/// `get_time_to_tick` = `(accum + 1 tick) - (now - base)`：边界上正好一 tick，半 tick 后剩一半。
```

### `L559` — fn now_override_is_optional()
- Scope: `mod handler_tests`

```rust
/// 固定时间优先于读钟，清除后恢复读钟。
```

### `L573` — fn fractional_tick_panics_when_elapsed_is_below_accum()
- Scope: `mod handler_tests`

```rust
/// Windows `0x180134294..0x180134353`：elapsed - accum 下溢必须 panic。
```

### `L581` — inline: `h.set_elapsed_time(Duration::new(0, 0));`

```rust
// Instant 差为零，但 Duration 累加器已非零
```

### `L586` — fn due_is_strict_at_nanosecond_boundaries_and_second_carries()
- Scope: `mod handler_tests`

```rust
/// Windows should_tick `0x1801340b4/b9/bf`：Some(ZERO) 与 None 的 nanos 哨兵不同。
```

### `L609` — fn a_time_before_base_clamps_only_the_instant_difference()
- Scope: `mod handler_tests`

```rust
/// Instant - Instant 钳零，随后 Duration - accum 仍独立执行下溢检查。
```

### `L623` — fn the_next_deadline_can_exceed_the_total_nanos_storage_range()
- Scope: `mod handler_tests`

```rust
/// 下一边界仍是 Duration 加法，不把 u64 总纳秒范围的上沿饱和成旧值。
```

### `L632` — fn tick_accumulator_overflow_panics_before_other_mutations()
- Scope: `mod handler_tests`

```rust
/// Windows `0x180134570`：累加器先 checked add，溢出不能吞掉也不能先发事件。
```

### `L647` — fn tick_counter_wraps_independently_of_the_accumulator()
- Scope: `mod handler_tests`

```rust
/// Windows `0x1801345a9 inc ebp`：计数 wrapping，累加器不随计数跳转或回绕重算。
```

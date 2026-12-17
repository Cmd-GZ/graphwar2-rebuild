# Reverse-Engineering Annotations: `src/graphwar_replay_player.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_replay_player.rs`)
- **Current location**: `src/graphwar_replay_player.rs`
- **Migrated comment lines**: 178 full-line comments (126 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L6`

```rust
//! 回放播放器。读取器交出 Vec<EventInfo>，播放器持有该向量和两张检查点表。
//! 回放事件与网络入站共用远端派发。正常帧先派发到期事件，然后客户端检查时钟。
//! 跳转使用严格上界，每条派发后立即处理队列。复跑见 tools/replay_player_oracle.py。
//!
//! 〔推断〕第一个字段为 `Option<usize>`。Linux `0x3d7086` 写 0、保留 +8 的既有字节，
//! `0x3d62c5` 与 `0x3d62d4` 写 1 和下标。外层 Option 在 `0x515de3` 用 2 表示空槽。
```

## Item & Inline Reverse-Engineering Comments

### `L8`

```rust
// 旧分析入口的导出路径保持稳定。实现、C ABI 和测试接线见 _scaffold/replay.rs。
```

### `L11–L85`

```rust
// ## 函数清单（x86 vaddr = ELF 口径；arm64 = 同一份源码的另一份构建，有 `.symtab` 真名）
//
// | 函数 | x86 vaddr / FDE | arm64 vaddr / size | 证据档 |
// |---|---|---|---|
// | `new` | `0x3d6d70` | `0x3d9878` | 观测 |
// | `process` | `0x3d7380` | — | 观测 |
// | `pause` / `is_paused` / `toggle_pause` | `0x3d7270` / `0x3d7630` / `0x3d6080` | — | 观测 |
// | `inject_events` | `0x3d61a0` / `0x70b` | `0x3d8d9c` / `0x500` | 观测 |
// | `go_to_first_checkpoint` | **`0x3d6a40`** / `0x162` | `0x3d94a0` / `0x1b8` | 观测 |
// | `go_to_next_checkpoint` | **`0x3d68b0`** / `0x186` | `0x3d929c` / `0x204` | 观测 |
// | `go_to_previous_checkpoint` | **`0x3d6bb0`** / `0x1bc` | `0x3d9658` / `0x220` | 观测 |
//
// 检查点与注入的名字来源为 `fixtures/name_to_addr_v2.tsv` 的平台锚。
// 本表未列 arm64 地址的入口见 Windows 符号、Linux 调用点和 ELF 运行记录。
//
// ## `GraphwarReplayPlayer` 的字段偏移（观测，从四个函数的读写下夹逼）
//
// ```text
// +0x00  0 / 1       游标的判别字。0x3d7086 初始化为 0，0x3d62c5 写 1。
//                    `go_to_next_checkpoint` 读它（`0x3d6922 cmp byte [rdi],0`）决定起点下标
// +0x08  usize       若游标非空则为最近注入的下标（0x3d62d4）。构造时保留原字节。
// +0x10  usize       `events: Vec<EventInfo>` 的 cap（`0x3d6243` 起按 cap/ptr/len 读）
// +0x18  ptr         同上：数据指针（`0x3d6256 mov rax,[rax+0x18]`）
// +0x20  usize       同上：条数（`0x3d6237 mov rax,[rax+0x20]`）
// +0x28  usize       `checkpoints: Vec<u32>` 的 cap
// +0x30  ptr         同上：数据指针（`0x3d68bc mov rax,[rdi+0x30]`）
// +0x38  usize       同上：条数（`0x3d68c0 mov rcx,[rdi+0x38]`；`0x3d6a93` 用它判空）
// +0x40/+0x48/+0x50  clip_checkpoints: Vec<u32>（0x3d7067/0x3d7070，arm64 0x3d9b24/0x3d9b28）
// +0x58  u32         当前 tick（`0x3d6284 mov [rax+0x58],ecx` 写；`0x3d68cf` 读作二分查找的 key）
// ```
//
// 事件元素 **`0x50` = 80 字节**、tick 在元素 **`+0x48`**（x86 `0x3d629d lea rsi,[r13*4]` +
// `0x3d62a5 add rsi,r13` + `0x3d62a8 shl rsi,4` = `i*0x50`，`0x3d62ac mov ecx,[rax+rsi+0x48]`；
// arm64 `0x3d8e78 mov w9,#0x50` + `0x3d8e80 madd x1,x23,x9,x8` + `0x3d8e84 ldr w28,[x1,#0x48]`
// 逐条对上）。
//
// ## `inject_events` 的一圈到底做了什么（逐指令）
//
// ```text
// 0x3d61c6 / arm64 0x3d8dbc  client+0x40 = Rc<RefCell<GraphwarModuleContainer>>
// 0x3d61e9 call 0x46aa50     ; get_module::<GraphwarTickHandler>()   ← docs/02 §22.3 表
// 0x3d621b call 0x46be70     ; get_module::<GraphwarGameStateManager>()（同一张表）
// 0x3d6243 cmp  r13,[self+0x20]            ; from >= events.len() ⇒ 整个循环跳过
// 0x3d62ac mov  ecx,[events_base + i*0x50 + 0x48]   ; 事件 tick
// 0x3d62b4 cmp  ecx,[rsp]                  ; tick >= until_tick ⇒ 退出（**严格小于**才注入）
// 0x3d62c5 mov  qword [self],1             ; 游标存在
// 0x3d62d4 mov  [self+8],r13               ; 记录下标
// 0x3d62e0 call 0x3e8a60                   ; GraphwarEvent::clone（arm64 名：<GraphwarEvent as Clone>::clone）
// 0x3d634d call 0x3e2830                   ; GraphwarRemoteEventHandler::handle_server_remote_event
// 0x3d6376 call 0x3d3630                   ; GraphwarEventHandler::process_events
// 0x3d6395 cmp  byte [gamestate+0x138],2   ; 状态字节 < 2 才同步 tick
// 0x3d63ad mov  [tick_handler+0x58],tick   ; = TickHandler 的 u32 tick（+0x58 = payload+0x40）
// 0x3d6284 mov  [self+0x58],tick           ; 播放器自己的当前 tick
// ```
//
// Windows `gw2/graphwarrust.dll` 的补全证据（观测，nm 真名 + objdump 指令）：
// `inject_events` = `0x18018de90`；`0x18018df9d/dfa1` 的 `cmp/jae` 保持严格上界。
// `0x18018e063` 先泵事件，`0x18018e077` 再读状态；状态 >=2 时按
// `0x18018e0b9/e151/e0a3` 强制 TickHandler 单步并泵事件，直到计数 >= 事件 tick。
// 事件循环结束仍走 `0x18018e31d/e329/e331`：GameClient 单步 + 事件泵直到 until；
// `0x18018e33d` 写 self.tick=until，`0x18018e351..e37f` 同步时钟（已暂停时刷新冻结时刻）。
// 空文件、from 越界、遇到上界及 EOF 都经过这条尾段，不钳制到最后事件。
//
// 参数和时钟补充（观测）：
//   1. `handle_server_remote_event` 接收事件副本、队列 Rc 的地址和模块弱引用的地址。
//      这里 rsi 恰指向 client 首字段。Windows 0x131011 也传队列地址。
//      arm64 0x3d8eb8 增加弱计数，0x3d8ef4 起归还。见 docs/06-verification.md §106、§110。
//   2. 时钟分支按 GameStateManager 的状态字节（RcInner +0x138）判断。
//      Connecting、Setup 直接设 tick，其余状态逐步补 tick，具体调用见下文。
//
// ## 检查点按钮的三条路径（`GraphwarRootNode::process_button_pressed` = `0x3b0830` 调它们）
//
// 三条的共同尾巴：**注入完就冻结 `GraphwarTickHandler` 的时间基**（时间基哨兵
// `nanos == 1e9` ⇔ 未冻结，见 `src/graphwar_tick_handler.rs` 的 `NANOS_PER_SECOND`；
// 冻结 = 写 `Instant::now()` 到 `+0x38/+0x40`）。等价源码：`if !paused { pause() }`。
```

### `L89` — struct GraphwarReplayPlayer

```rust
/// 原版 `GraphwarReplayPlayer`（回放注入器）。字段偏移见模块开头表。
```

### `L93` — `struct GraphwarReplayPlayer`

```rust
/// 最近注入的事件下标。None 表示从第 0 条开始。
```

### `L95` — `struct GraphwarReplayPlayer`

```rust
/// `+0x10/+0x18/+0x20` 的向量直接接管读取器产出的 80 字节元素。
```

### `L97` — `struct GraphwarReplayPlayer`

```rust
/// `+0x28/+0x30/+0x38`：`Vec<u32>`，普通检查点 tick 表（升序、去重）。
```

### `L99` — `struct GraphwarReplayPlayer`

```rust
/// `+0x40/+0x48/+0x50`：剪辑检查点（WaitingForFunctions + 文件末条 tick；升序、去重）。
```

### `L101` — `struct GraphwarReplayPlayer`

```rust
/// `+0x58`：当前 tick（正常 process 写采样 tick；注入尾段写 until；导航查找 key）。
```

### `L117` — const REPLAY_EVENT_STRIDE: usize = 0x50

```rust
/// 事件元素大小（逐位：`i*0x50`，x86 `0x3d62a8 shl rsi,4` / arm64 `0x3d8e78 mov w9,#0x50`）。
```

### `L119` — const REPLAY_EVENT_TICK_OFFSET: usize = 0x48

```rust
/// tick 在事件元素内的偏移（x86 `0x3d62ac` / arm64 `0x3d8e84`：`+0x48`）。
```

### `L121` — const GAME_STATE_GATE_OFFSET: usize = 0x138

```rust
/// `GameStateManager` 里那个"状态字节"的偏移（`0x3d6395 cmp byte [rax+0x138],2`）。
```

### `L123` — const GAME_STATE_GATE_LIMIT: u8 = 2

```rust
/// 同一处比较的阈值：`< 2` 才把 tick 同步进 `GraphwarTickHandler`（`0x3d639c jae`）。
```

### `L125` — const TICK_HANDLER_TICK_OFFSET: usize = 0x58

```rust
/// `GraphwarTickHandler` 的 `u32 tick` 字段偏移（= payload `+0x40`，见 `src/graphwar_tick_handler.rs`）。
```

### `L133–L139` — fn new(events: Vec<EventInfo>) -> Self
- Scope: `impl GraphwarReplayPlayer`

```rust
/// 观测。Linux `0x3d6d70`、Windows `0x18018eae0`、Android `0x3d9878`。
/// macOS 2.0.60 的同名入口为 x86_64 `0x50180`、arm64 `0xf2d3c`。
/// 四版 Mac 的两张表见 `tools/macos_replay_oracle.py`，范围仅限投影字段。
///
/// 普通表包含 ExecutingResults 的事件 tick、ExplosionEffect 的 start_tick + 9；
/// 剪辑表包含 WaitingForFunctions 的事件 tick。两表都追加文件末条 tick，再排序去重。
/// 只排序检查点，事件保留文件顺序。
```

### `L159` — `impl GraphwarReplayPlayer > fn new(events: Vec<EventInfo>) -> Self`

```rust
// Windows 0x18018ec3a/ec5a/ec80：末条文件事件，不是 tick 最大值。
```

### `L176` — fn get_next_clip_checkpoint(&self, current: u32) -> Option<u32>
- Scope: `impl GraphwarReplayPlayer`

```rust
/// Windows RVA `0x18e8a0`。只读 +0x48/+0x50，越过所有等于 current 的剪辑点。
```

### `L182` — fn dispatch<T: ReplayInjectTarget>(&mut self, index: usize, target: &mut T)
- Scope: `impl GraphwarReplayPlayer`

```rust
// Both loops publish the cursor before cloning and delivering the event.
```

### `L190–L192` — fn process<T: ReplayInjectTarget>(&mut self, target: &mut T)
- Scope: `impl GraphwarReplayPlayer`

```rust
/// 正常播放（Linux `0x3d7380`，Windows `0x18018f0f0`）。一次采样 TickHandler 计数器，
/// 从未消费事件起按文件顺序分发所有连续的 `event.tick <= captured_tick`。
/// 此处不泵事件、不推进时钟、不因 EOF 暂停或重启；空表也写 self.tick。
```

### `L194` — inline: `let captured_tick = target.tick_handler_tick();`

```rust
// 0x18018f158：只读一次。
```

### `L198` — `impl GraphwarReplayPlayer > fn process<T: ReplayInjectTarget>(&mut self, target: &mut T)`

```rust
// 0x18018f1b0/1b4：ja。
```

### `L201` — `impl GraphwarReplayPlayer > fn process<T: ReplayInjectTarget>(&mut self, target: &mut T)`

```rust
// 0x18018f1ba/1c1：先写标志与下标，再 clone / dispatch。
```

### `L205` — inline: `self.tick = captured_tick;`

```rust
// 0x18018f2f8：包括 EOF 和空表。
```

### `L208–L213` — fn inject_events<T: ReplayInjectTarget>(
- Scope: `impl GraphwarReplayPlayer`

```rust
/// `inject_events`（Windows `0x18018de90`；ELF `0x3d61a0`；arm64 `0x3d8d9c`）。
///
/// 从 `from` 起按文件顺序分发严格早于 until 的连续事件，每条先 dispatch 再泵；
/// 泵后状态 <2 时直接写计数器，否则强制 TickHandler 单步 + 事件泵追到事件 tick。
/// 每条完成后写 self.tick。最后即使没有事件，也用客户端单步 + 泵追到 until，
/// 写 self.tick=until 并同步时钟。不钳制 EOF，不重建或清空目标状态。
```

### `L223` — `impl GraphwarReplayPlayer > fn inject_events<T: ReplayInjectTarget>(`

```rust
// Windows 0x18018df9d/dfa1：cmp / jae，严格小于才注入。
```

### `L228` — inline: `target.process_replay_events();`

```rust
// 0x18018e063：先泵，再读状态。
```

### `L230` — inline: `target.set_tick_handler_tick(tick);`

```rust
// 0x18018e08f：只写计数器。
```

### `L233` — inline: `target.tick_handler_step();`

```rust
// 0x18018e151：强制 tick，可越过暂停。
```

### `L234` — inline: `target.process_replay_events();`

```rust
// 0x18018e0a3。
```

### `L237` — inline: `self.tick = tick;`

```rust
// 0x18018df74：每条完成后写事件 tick。
```

### `L240` — `impl GraphwarReplayPlayer > fn inject_events<T: ReplayInjectTarget>(`

```rust
// 0x18018e31d/e329/e331：即使文件为空、from 越界或已 EOF 也走这条尾段。
```

### `L245` — inline: `self.tick = until_tick;`

```rust
// 0x18018e33d。
```

### `L246` — inline: `target.sync_tick_clock();`

```rust
// 0x18018e351..e37f，包括已暂停的冻结时刻刷新。
```

### `L249–L253` — fn go_to_first_checkpoint<T: ReplayInjectTarget>(&mut self, target: &mut T)
- Scope: `impl GraphwarReplayPlayer`

```rust
/// `go_to_first_checkpoint`（x86 **`0x3d6a40`** / `0x162`；arm64 `0x3d94a0`）。
///
/// 目标 tick = `checkpoints.first().unwrap_or(0)`（`0x3d6a93` 判空 ⇒ `0x3d6b20 xor edx,edx`；
/// 否则 `0x3d6aa2 mov edx,[rax]` 取首项），把 TickHandler 的 tick 设成它
/// （`0x3d6aab mov [rbx+0x58],edx`），再从 **0 号事件**注入到该 tick（`0x3d6ab1 xor esi,esi`）。
```

### `L261–L269` — fn go_to_next_checkpoint<T: ReplayInjectTarget>(&mut self, target: &mut T)
- Scope: `impl GraphwarReplayPlayer`

```rust
/// `go_to_next_checkpoint`（x86 **`0x3d68b0`** / `0x186`；arm64 `0x3d929c`）。
///
/// 1. 在 `checkpoints` 上二分找**第一个严格大于当前 tick** 的检查点
///    （`0x3d68cf`..`0x3d6930`：二分 + `0x3d6902 je` 命中"相等就往后挪一格"的修正；
///    等价于 `upper_bound(tick)`）；找不到（`0x3d6914 jae`）就**不注入**。
/// 2. 已有游标时从下一条开始，否则从 0 开始。
///    （`0x3d6919 inc rax` + `0x3d6922 cmp byte [rdi],0` + `0x3d6925 cmovne`）。
/// 3. 注入到该检查点的 tick（`0x3d692c call inject_events`）。
/// 4. 冻结 TickHandler 的时钟（`0x3d697a`..`0x3d69a8`）。
```

### `L271` — `impl GraphwarReplayPlayer > fn go_to_next_checkpoint<T: ReplayInjectTarget>(&mut self, target: &mut T)`

```rust
// upper_bound：第一个 `> self.tick` 的检查点。
```

### `L274` — `impl GraphwarReplayPlayer > fn go_to_next_checkpoint<T: ReplayInjectTarget>(&mut self, target: &mut T)`

```rust
// 0x3d6919/0x3d6922/0x3d6925：起点 = 已注入过则 cursor+1，否则 0。
```

### `L281–L290` — fn go_to_previous_checkpoint<T: ReplayInjectTarget>(&mut self, target: &mut T)
- Scope: `impl GraphwarReplayPlayer`

```rust
/// `go_to_previous_checkpoint`（x86 **`0x3d6bb0`** / `0x1bc`；arm64 `0x3d9658`）。
///
/// 1. `lower_bound(self.tick).saturating_sub(1)`：通常取严格更早的一项，
///    当前 tick 小于或等于首项时仍选首项；只有空表没有目标。
///    Windows `0x18018e9ad/e9b7/e9bb/e9bf`：查找下标、饱和减一，再判越界。
/// 2. 把 TickHandler 的 tick 写成 **`checkpoints[0]`**（`0x3d6c78 mov eax,[rax]` +
///    `0x3d6c7a mov [rbx+0x58],eax`）—— 注意**不是**目标检查点；
///    为什么是首项：**未知**（只观测到"写首项"这一条指令，不编语义）。
/// 3. 从 **0 号事件**注入到该检查点的 tick（`0x3d6c88 xor esi,esi`）。
/// 4. 冻结 TickHandler 时钟。
```

### `L297` — `impl GraphwarReplayPlayer > fn go_to_previous_checkpoint<T: ReplayInjectTarget>(&mut self, target: &mut T)`

```rust
// Windows 0x18018e9db/e9dd：写的是首项，不是目标检查点。
```

### `L304–L305` — fn go_to_next_tick<T: ReplayInjectTarget>(&mut self, target: &mut T)
- Scope: `impl GraphwarReplayPlayer`

```rust
/// 单 tick 前进（Windows `0x18018e580`）：u32 wrapping +1，严格注入到该 tick。
/// 沿用未消费事件下标，不附带暂停；即使计数器已超过目标也照常同步时钟。
```

### `L311` — fn pause<T: ReplayInjectTarget>(&self, target: &mut T)
- Scope: `impl GraphwarReplayPlayer`

```rust
/// 幂等暂停（Windows `0x18018efe0`）：仅在未冻结时冻结 TickHandler。
```

### `L316` — fn is_paused<T: ReplayInjectTarget>(&self, target: &T) -> bool
- Scope: `impl GraphwarReplayPlayer`

```rust
/// 暂停状态（Windows `0x18018f3a0`）：frozen_now.nanos != 1e9。
```

### `L321` — fn toggle_pause<T: ReplayInjectTarget>(&self, target: &mut T)
- Scope: `impl GraphwarReplayPlayer`

```rust
/// 切换暂停（Windows `0x18018dd70`），由目标保留 TickHandler 的恢复相位。
```

### `L326–L330` — fn freeze_tick_clock_if_running<T: ReplayInjectTarget>(&self, target: &mut T)
- Scope: `impl GraphwarReplayPlayer`

```rust
/// 三条 checkpoint 路径的共同尾巴：时间基**未冻结**（哨兵 `nanos == 1e9`）时才冻结。
///
/// 逐指令：x86 `0x3d697a cmp dword [rbx+0x40],0x3b9aca00` / `0x3d69a8`；
/// arm64 `0x3d939c ldr w9,[x19,#0x40]` + `0x3d93a0/0x3d93a8 mov w10,#0x3b9aca00`
/// + `0x3d93b0 cmp` + `0x3d93c8 bl <Instant>::now` + `0x3d93d0/0x3d93d4` 写 `+0x38/+0x40`。
```

### `L356–L357` — struct Recorder
- Scope: `mod replay_player_orig_tests`

```rust
/// 记录独立的计数器、事件泵、强制 tick、客户端 tick 与最终时钟同步。
/// 这里只验证调用顺序；时间相位的真值在 TickHandler 的 Windows 证据里。
```

### `L468` — fn inject_events_stops_before_until_tick()
- Scope: `mod replay_player_orig_tests`

```rust
/// `inject_events` 的上界是**开区间**：`0x3d62b4 cmp ecx,[rsp]` + `jae` ⇒ `tick == until` 不注入。
```

### `L475` — `mod replay_player_orig_tests > fn inject_events_stops_before_until_tick()`

```rust
// Windows 0x18018e33d：尾段写 until=30，不停在最后注入事件的 20。
```

### `L482` — fn tick_handler_sync_is_gated_by_state_byte()
- Scope: `mod replay_player_orig_tests`

```rust
/// Windows 0x18018e077/e08f：状态 <2 只写计数器，>=2 则强制 tick + 泵追赶。
```

### `L511` — inline: `t.base_nanos = 42;`

```rust
// 已暂停也必须强制追赶。
```

### `L541` — fn inject_events_from_past_end_runs_final_tail()
- Scope: `mod replay_player_orig_tests`

```rust
/// Windows 0x18018e31d/e329/e331/e33d/e351：from 越界只跳事件循环，仍走尾段。
```

### `L564` — fn first_checkpoint_uses_head_or_zero()
- Scope: `mod replay_player_orig_tests`

```rust
/// 首检查点：空表 ⇒ tick 0（`0x3d6b20 xor edx,edx`）；非空 ⇒ `checkpoints[0]`（`0x3d6aa2`）。
```

### `L582` — fn next_checkpoint_is_upper_bound_and_resumes_after_cursor()
- Scope: `mod replay_player_orig_tests`

```rust
/// 「下一个检查点」= 第一个**严格大于**当前 tick 的检查点；起点 = 已注入过则 cursor+1。
```

### `L586` — inline: `p.tick = 200;`

```rust
// 正好在一个检查点上 ⇒ 目标应是 300（严格大于）
```

### `L588` — inline: `p.cursor = Some(1);`

```rust
// 已注入到下标 1（tick 50）
```

### `L599` — fn next_checkpoint_absent_still_freezes_clock()
- Scope: `mod replay_player_orig_tests`

```rust
/// 没有更大的检查点：不注入、不写 tick（`0x3d6914 jae`），但仍然冻结时钟。
```

### `L611` — fn previous_checkpoint_writes_head_tick_not_target()
- Scope: `mod replay_player_orig_tests`

```rust
/// 「上一个检查点」= 最后一个**严格小于**当前 tick 的检查点；TickHandler 的 tick 写成**首项**。
```

### `L618` — `mod replay_player_orig_tests > fn previous_checkpoint_writes_head_tick_not_target()`

```rust
// 目标 = 200（严格小于 250 的最后一个）；TickHandler tick 写首项 100（0x3d6c78）
```

### `L628` — fn previous_checkpoint_clamps_to_first_before_or_at_head()
- Scope: `mod replay_player_orig_tests`

```rust
/// Windows 0x18018e9b7/e9bb：查找下标饱和减一，早于或等于首项仍回到首项。
```

### `L647` — fn previous_checkpoint_empty_still_freezes_clock()
- Scope: `mod replay_player_orig_tests`

```rust
/// Windows 0x18018e9bf/e9c2：只有空表才没有 previous 目标，仍执行冻结尾巴。
```

### `L661` — fn already_frozen_clock_is_not_frozen_again()
- Scope: `mod replay_player_orig_tests`

```rust
/// 已冻结（`nanos != 1e9`）时**不再**冻结（`0x3d6981 jne` 跳过整段）。
```

### `L666` — inline: `t.base_nanos = 42;`

```rust
// 非哨兵 = 已冻结
```

### `L671` — fn new_builds_distinct_sorted_checkpoint_tables_in_file_order()
- Scope: `mod replay_player_orig_tests`

```rust
/// Windows new 0x18018eb60/ebd6/ebdb/ec3a/ec5a/ec80：两表分流、末条、wrapping +9。
```

### `L725` — fn process_is_inclusive_in_file_order_and_captures_counter_once()
- Scope: `mod replay_player_orig_tests`

```rust
/// Windows process 0x18018f158/1b0/1b4/2f8：采样一次、含上界、文件顺序、只分发。
```

### `L755` — fn process_commits_cursor_before_dispatch()
- Scope: `mod replay_player_orig_tests`

```rust
/// Windows 0x18018f1ba/1c1 在 clone/dispatch 前写游标。
```

### `L770` — fn process_does_not_pause_or_restart_at_eof_and_updates_empty_player()
- Scope: `mod replay_player_orig_tests`

```rust
/// Windows 0x18018f174/2f8：EOF / 空表都更新 self.tick，没有自动暂停或重播分支。
```

### `L797` — fn inject_events_uses_state_after_event_pump()
- Scope: `mod replay_player_orig_tests`

```rust
/// Windows 0x18018e063 在 e077 前：读到的是 pump 后的状态。
```

### `L836` — fn empty_injection_keeps_unconditional_tail_without_rewinding_clock()
- Scope: `mod replay_player_orig_tests`

```rust
/// Windows 0x18018e31d..e37f：空文件也推进到 until，计数器已在目标之后则只同步。
```

### `L864` — fn injection_keeps_file_order_for_regressing_ticks_and_does_not_clamp_eof()
- Scope: `mod replay_player_orig_tests`

```rust
/// Windows 0x18018e0b9：高状态事件 tick 回退时不倒退计数器；尾段仍按 until 推进。
```

### `L895` — fn previous_checkpoint_at_interior_checkpoint_selects_preceding_entry()
- Scope: `mod replay_player_orig_tests`

```rust
/// Windows previous 0x18018e9ad：相等检查点的目标是前一项。
```

### `L907` — fn next_tick_resumes_without_pausing_and_wraps_u32()
- Scope: `mod replay_player_orig_tests`

```rust
/// Windows 0x18018e580：+1 包裹，cursor 续播，只有 inject 尾段，没有 pause。
```

### `L933` — fn pause_wrappers_delegate_and_pause_is_idempotent()
- Scope: `mod replay_player_orig_tests`

```rust
/// Windows pause/is_paused/toggle_pause：共享 TickHandler 的暂停状态，不造第二份状态机。
```

### `L951` — fn event_stride_and_tick_offset_match_the_binary()
- Scope: `mod replay_player_orig_tests`

```rust
/// 元素步长与 tick 偏移是反汇编里的立即数（`0x50` / `0x48`）。
```

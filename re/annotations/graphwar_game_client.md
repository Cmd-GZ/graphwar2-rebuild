# Reverse-Engineering Annotations: `src/graphwar_game_client.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_game_client.rs`)
- **Current location**: `src/graphwar_game_client.rs`
- **Migrated comment lines**: 644 full-line comments (343 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L152`

```rust
//! `graphwar_game_client` —— 原版 `src/graphwar_game_client.rs` 的还原（**纯逻辑层**）
//!
//! 本文件按 `AGENTS.md` §0 的标准建立：目标是**还原源码**，不是"写得像"。
//! 每一个条目都能指到**反汇编地址**；指不到的写 `未知` 并说明缺什么证据。
//!
//! ## 0. 这个模块是什么（一句话 + 证据档）
//!
//! 客户端侧「**把用户/界面的动作变成 `Event` 投进发送队列**」的那一层，外加
//! 「**将 22 个管理器接入同一队列**」的装配函数。
//! 它不是服务端状态机，也不是界面控制器（那是 `graphwar_root_node.rs` /
//! `graphwar_setup_control.rs` / `graphwar_play_screen_control.rs`）。
//! 〔观测：见 §2 的命令键与 §3 的事件判别值；全局语义仍是**推断**〕
//!
//! ## 1. 36 个可归属函数（`docs/coverage-matrix.tsv` 的口径，可复现）
//!
//! 归属方法沿用 `tools/coverage_matrix.py`：`core::panic::Location` 的
//! `(file, line, col)` 从 `.rela.dyn` 还原 → capstone 扫引用 → 落到 Ghidra 函数边界。
//! 本文件把该脚本的判定**原样复算**过：本模块 36 条可归属 / 19 条 contested /
//! 68 条「体内引用到本模块 Location」。复现：`python3 tools/coverage_matrix.py`
//! 给出 36，`--check` 校验不变式。
//!
//! ⚠️ `fixtures/module_funcs.tsv` 里本模块有 **68** 行，那是「panic 串启发式」的
//! 粗表，**不是** 36 的来源，也**不能**用来判函数身份（`AGENTS.md` §0 第 5 条）。
//!
//! ## 2. `0x514a10`：命令入口（**观测**，逐条立即数）
//!
//! 签名 `fn(&self, name: &str)`。函数体第一件事是按**长度**分派，然后按
//! 8/4 字节立即数比较：
//!
//! ```text
//! 0x514a17  cmp $0xa,%rdx ; je 0x514a33        ; name.len() == 10
//! 0x514a33  movabs $0x61675f7472617473,%rax    ; "start_ga"
//! 0x514a3d  xor (%rsi),%rax
//! 0x514a40  movzwl 0x8(%rsi),%ecx
//! 0x514a44  xor $0x656d,%rcx                   ; "me"
//! 0x514a4e  jne  → 返回                        ; ⇒ "start_game"
//! 0x514a1d  cmp $0x4,%rdx ; jne 返回
//! 0x514a23  cmpl $0x65726966,(%rsi)            ; "fire"
//! 0x514a29  je 0x514a96
//! ```
//!
//! 两个命中分支各做什么：
//!
//! | 键 | 动作（指令） | 档位 |
//! |---|---|---|
//! | `start_game` | `[self+0x1e0]` 非空时，把 `{tag=0x800000000000001f}` push 进该对象的 `Vec`（`+0x18`）：`0x514a73` 组 tag、`0x514a84` 调 `0x3d3530`（`Vec::push`） | 观测 |
//! | `fire` | 先 `clone` `[self+0xe0]`（`0x514aa6` → `0x91e260`），再调 **`0x516510`**（`0x514acd`，`rdi=&[self+0x1e0]`），最后 drop | 观测（`0x516510` 是 GraphwarGameClient::fire_function，见 §12.6） |
//! | 其它 | 立即返回（`0x514a2b` 的公共出口） | 观测 |
//!
//! **`0x800000000000001f` = `Event` 判别值 31 = `GameStartRequest`**
//! （`docs/07` §7.2 第 31 行「`game_start_request_event`」，`src/events.rs`
//! `Event::GameStartRequest = 31`）—— 两条独立来源相交，见测试
//! `start_game_tag_equals_event_discriminant`。
//!
//! **`0x514a10` 是谁调的**（观测，槽 `0x9ba890` 的 5 个引用点）：
//! `0x3b2266`（`graphwar_root_node` 命令总线 `0x3b0830` 的**兜底分支**：
//! 所有键都没命中时把 `(name,len)` 原样转发，见 `0x3b2242`-`0x3b2266`）、
//! `0x3a55f7`、`0x3a5637`、`0x3b6e1e`、`0x3b703e`（四个蹦床，同样把 `name/len` 转下去）。
//!
//! ## 3. 准备页请求，8 个闭包、16 个入口
//!
//! 〔观测〕Linux `0x4c4c20` 逐行注册换队、移除、增加士兵、减少士兵，
//! `0x4cf670` 注册四种模式等按钮。每个闭包只有一张表，+24 是消费捕获值的
//! FnOnce 适配入口，+32 是普通点击入口，具体槽和捕获大小见 `fixtures/button_callbacks.tsv`。
//! 两个入口均有客户端内联的 panic 行号 190、194、198、202、206、210、214、218（列 26）。
//! 〔逐位〕`tools/setup_request_oracle.py` 跑两个入口，逐个比较进队列的标签和原版序列化字节。
//! 前四种带 u32 player_id，后四种没有载荷。两组都只有 backend.client 存在时才入队。
//! 〔观测〕Windows COFF 保留这八个方法及其后端入口。换队的后端是 `request_team_change`，
//! 客户端是 `request_change_team`。见 tools/backend_requests.py。源码可见性未知。
//!
//! ## 4. `add_bot_0..add_bot_5`：根节点命令总线转给本模块的 6 条键（**观测**）
//!
//! `graphwar_root_node.rs` 的命令总线 `0x3b0830` 里有 6 条键共用一个模板：
//! `movabs $0x5f746f625f646461`（`"add_bot_"`）+ 第 9 字节与 `'0'..'5'` 异或比较
//! （`0x3b1935`-`0x3b19d2`），命中后 `je` 到各自的处理块，处理块**同一个形状**：
//!
//! ```text
//! mov 0x1668(%rbx),%r15        ; root 的 game_client 单元
//! cmpq $0x0,0x1f8(%r15); je …  ; 内层为空则跳过
//! lea 0x1f8(%r15),%rdi
//! mov $N,%esi                  ; ← 六个不同的立即数
//! call *0x9baaa0               ; = 0x516970(self=&单元+0x1f8, N: u32)
//! ```
//!
//! | 键 | N | `mov $N,%esi` | `call` | 键的判据 |
//! |---|---|---|---|---|
//! | `add_bot_0` | **3** | `0x3b31b6` | `0x3b31bb` | `0x3b194c`（`xor $0x30`）→ `0x3b1953` |
//! | `add_bot_1` | **10** | `0x3b3674` | `0x3b3679` | `0x3b1966`（`xor $0x31`）→ `0x3b196d` |
//! | `add_bot_2` | **25** | `0x3b3975` | `0x3b397a` | `0x3b1980`（`xor $0x32`）→ `0x3b1987` |
//! | `add_bot_3` | **100** | `0x3b3eb4` | `0x3b3eb9` | `0x3b199a`（`xor $0x33`）→ `0x3b19a1` |
//! | `add_bot_4` | **250** | `0x3b40d4` | `0x3b40d9` | `0x3b19b4`（`xor $0x34`）→ `0x3b19bb` |
//! | `add_bot_5` | **1000** | `0x3b41ec` | `0x3b41f1` | `0x3b19cb`（`xor $0x35`）→ `0x3b19d2` |
//!
//! 〔观测〕这六个立即数进入 tag 9 的 level。`0x46b180` 按类型取得连接处理器，
//! 只在已连接时再取 connection_id。两个字段的顺序和位型见 `tools/add_bot_oracle.py`。
//!
//! ## 5. 事件装配 `0x517690`（**观测**）与本机玩家的 3 个内联订阅
//!
//! 0xbb0 字节，`graphwar_game_client.rs` 里最大的一个。它对 **3 个**事件名各做一次
//! 「分配闭包环境 → 订阅」：
//!
//! ```text
//! 0x5179ec  call *0x9ba628 ; __rust_alloc     ; 环境
//! 0x5179fc  call *0x9ba630 ; alloc(8,8)
//! 0x5179b8  mov %rbp,(%rax)                   ; 捕获态
//! 0x5179bb  lea 0x1c64c2,%rsi  ; "connected_to_server_event"（len 0x19 @0x5179cc）
//! 0x5179c2  lea 0x962ba8,%r8   ; 回调
//! 0x5179d4  call *0x9bac88     ; = 0x3d38f0（graphwar_event_handler.rs）
//! ```
//!
//! 另两条同理：`player_info_event`（0x1c6558，`mov $0x11,%edx` @0x517a1f）、
//! `entity_removed_event`（0x1c646d，`mov $0x14,%edx` @0x517a6f）。
//!
//! ⇒ **`0x3d38f0` 是 `EventHandler::subscribe(handler, name, env, callback)`**：
//! 它先按 `len-10` 查 25 项跳表（`0x3d3909`-`0x3d3928`，跳表 `0x1be9c8`）把名字变成
//! 判别值，再在 `HashMap<u64, _>`（entry 步长 0x38，公共尾 `0x3d4c5c`）里插入 ——
//! 这是 `docs/07` §7.3.2 已经逐位钉过的那套「名字 → 判别值」表，本节只是发现
//! **它的第一类调用者（订阅）在本模块里**。〔观测〕
//!
//! 原版实际有 22 次 `add_module` 与 69 次订阅。上面三条来自内联的
//! `GraphwarLocalPlayerManager`。单数外调构造器会漏掉内联创建的管理器。
//! `tools/game_client_oracle.py` 用每个回调的 Weak 所指 Rc 盒与 add 参数配对。
//! 逐项地址、尺寸、订阅与未接线部分见 `fixtures/game_client_truth.jsonl` 和 `docs/161-manager-gaps.md`。
//!
//! ## 6. 其余 19 个函数：只能分类，不能说语义（**观测 + 未知**）
//!
//! ⚠️ **本节是 T38/T52 时的状态，T62 已过时**：那 19 条现在都有函数体，逐条语义见 §12，
//! 本节保留原文以便对照历史（`AGENTS.md` §0 第 6 条）。
//!
//! 见 [`ORIG_FUNCS`] 的 `class` / `role` 与 [`ENTRY_POINTS`] 的调用者。分档口径：
//!
//! * 有**具体证据**（键字面量 / 事件判别值 / 唯一调用者模块）支撑的，写一行结论；
//! * 只知道"被谁调、调了谁"的，写 `Role::Undetermined` + 调用图，**不**编语义。
//!
//! ## 7. 本文件**没有**做的事（诚实清单）
//!
//! ### 7.1 T62（2026-11-27）：当时按独立入口处理的 19 条 F3
//!
//! `fixtures/function_coverage.tsv` 里本模块曾有 **19 条** `F3 / register-only`；T62 按
//! `tools/addr_probe.py fde/dis` 逐指令读完后全部落码（本模块 F3 缺口 **19 → 0**），
//! 早期台账见 `fixtures/game_client_anchors.tsv`。其中七个请求入口现已归回准备页闭包，见 §3。
//! **下表保留原文以便对照历史**，已解的行用删除线标出。
//!
//! | 缺口 | 缺什么证据 |
//! |---|---|
//! | ~~`0x516510` / `0x516ad0` / `0x516fd0` 的语义~~ **已解，见 §12.6/§12.7** | 判别值不是没定位，而是走 `add r12,0x21` / `add r13,0x23`（不是 `movabs`）：`0x516510` = `fire_function`（tag 32）、`0x516ad0` = `update_function`（tag 34）、`0x516fd0` = `wait_for_players`（`process` + 1 ms `sleep` 的阻塞轮询） |
//! | `0x515590` / `0x5159a0` / `0x5175b0` 的语义 | 见 §12.8/§12.3。两条启动路径都在 `0x517690` 后创建录制器（`0x3d5260`），装入容器（`0x469c70`），再连接（`0x518320`）并重订阅（`0x514d80`）。local 版额外发 `GameNameRequest`。 |
//! | ~~`0x516450` / `0x5164b0` / `0x5172d0` / `0x517490`~~ **已解，见 §12.2/§12.5/§12.4** | 内层是 `get_module::<T>` 的两个单态化（`0x46aa50`=TickHandler、`0x46aea0`=GameRecorder、`0x46b180`=ClientConnectionHandler、`0x46be70`=GameStateManager，`docs/02` §22.3 表）⇒ 这两条**不是**「状态查询」，`ORIG_FUNCS.class` 里那个 `StateQuery` 已过时（`tests/` 写死不改） |
//! | `0x518240` / `0x518400` | 前者执行 `GraphwarGameClient::tick`，后者运行每帧循环。两者都先取时钟，保留 `StateQuery` 分类以追踪最初的取柄证据。 |
//! | `0x3d7380` / `0x3dcbb0` | 前者是 `GraphwarReplayPlayer::process`（后端 `0x515df0` 调用），后者是 `GraphwarPlayScreenControl::process`。共享 Location 和函数归属分列。 |
//! | `0x3d6080` / `0x3d7630` | `GraphwarReplayPlayer::{toggle_pause,is_paused}`。时钟查询与本文件共用 152 行 Location，两条入口的行为与原版调用点在 `graphwar_replay_player.rs`。 |
//! | 屏名表 / 命令总线的 12 条键 | **不在本模块**：那些在 `graphwar_root_node.rs`（`docs/16` §15.6/§15.10）。本模块只拿到总线**兜底转发**的两条键（§2）与 `add_bot_N` 六条（§4） |
```

## Item & Inline Reverse-Engineering Comments

### `L162–L164`

```rust
// ---------------------------------------------------------------------------
// 1. 函数清单（36 条可归属函数）
// ---------------------------------------------------------------------------
```

### `L166–L169` — enum Class

```rust
/// 本模块 36 个可归属函数的分类。
///
/// 类别名是分析侧命名（**推断**），但**类别里放哪些函数由观测决定**
/// （调用者模块 / 事件判别值 / 键字面量）。
```

### `L172` — `enum Class`

```rust
/// 构造一条 `*_change_request_event` / `*_request_event`（§3）。
```

### `L174` — `enum Class`

```rust
/// 命令总线兜底入口 `0x514a10`（§2）。
```

### `L176` — `enum Class`

```rust
/// 更新、提交以及等待玩家入表。
```

### `L178` — `enum Class`

```rust
/// 连接与后端（投递、创建、加入）。
```

### `L180` — `enum Class`

```rust
/// 事件订阅与 manager 装配（§5）。
```

### `L182` — `enum Class`

```rust
/// 历史分类，涵盖两个取柄实例和使用时钟的 tick / process。
```

### `L184` — `enum Class`

```rust
/// 准备页请求，包括添加机器人、聊天、切换房间锁。
```

### `L186` — `enum Class`

```rust
/// 与 `graphwar_replay_player.rs` 共用 Location 的三个（归属有歧义）。
```

### `L190` — enum Role

```rust
/// 一个函数在它那一类里的具体角色。`None` = 本文件没有把它解到角色一级。
```

### `L194` — `enum Role`

```rust
/// `change_team_request_event`
```

### `L196` — `enum Role`

```rust
/// `remove_player_request_event`
```

### `L198` — `enum Role`

```rust
/// `add_soldier_request_event`
```

### `L200` — `enum Role`

```rust
/// `remove_soldier_request_event`
```

### `L202` — `enum Role`

```rust
/// `axis_mode_change_request_event`
```

### `L204` — `enum Role`

```rust
/// `function_mode_change_request_event`
```

### `L206` — `enum Role`

```rust
/// `turn_mode_change_request_event`
```

### `L208` — `enum Role`

```rust
/// `time_mode_change_request_event`
```

### `L210` — `enum Role`

```rust
/// `fire` 键的落地（`0x516510`，fire_function）
```

### `L218` — `enum Role`

```rust
/// 构造 `game_name_request_event`（判别值 22）
```

### `L220` — `enum Role`

```rust
/// 直接调用 `graphwar_client_connection_handler.rs`
```

### `L222` — `enum Role`

```rust
/// 直接调用 `graphwar_backend.rs`
```

### `L225–L227` — `enum Role`

```rust
/// `GraphwarGameClient::tick`（`0x518240`）：推进一个 tick（发 `TickEvent`，
/// 每 60 个再来一条 `TickRequest`）。证据：`docs/16-client.md` §48.2 的表 +
/// `0x518400` 里 `call r13`（`r13 = [GOT 0x9baf38]`）落在 `0x518496`。
```

### `L229–L230` — `enum Role`

```rust
/// `GraphwarGameClient::process`（`0x518400`）：**60 Hz 定步追赶循环**
/// （先 tick 后泵）。逐指令读法见 `docs/16-client.md` §48.3，落地见本文 §8。
```

### `L232–L233` — `enum Role`

```rust
/// Shared Location at 152:22 and 152:49. The backend and root call
/// these player methods with a client to resolve the clock.
```

### `L237` — `enum Role`

```rust
/// 看得到调用图但说不出一句语义
```

### `L241` — struct OrigFn

```rust
/// 原版一个函数入口的**可复核**记录。
```

### `L244` — `struct OrigFn`

```rust
/// ELF 虚地址（Ghidra/REA 地址 = 本值 + `0x100000`，**只加一次**）。
```

### `L246` — `struct OrigFn`

```rust
/// 到下一个函数入口的距离（字节）。
```

### `L248` — `struct OrigFn`

```rust
/// 本文件给的分类（推断）。
```

### `L250` — `struct OrigFn`

```rust
/// 分类里的角色。
```

### `L252–L254` — `struct OrigFn`

```rust
/// 该函数体内 `panic::Location` 的 `(line, col)`，全部属 `src/graphwar_game_client.rs`。
///
/// 同一 `(line,col)` 可以来自内联。重复入口的归属还需核对表引用，见 §3。
```

### `L256` — `struct OrigFn`

```rust
/// 同一个函数体里**另**引用到的模块 Location（`contested`，归属有歧义）。
```

### `L260–L262` — const ORIG_FUNCS: &[OrigFn] = &[

```rust
/// 36 个可归属函数（`tools/coverage_matrix.py` 口径；`docs/coverage-matrix.tsv` 的 36）。
///
/// **不是** `fixtures/module_funcs.tsv` 的 68 行。
```

### `L264`

```rust
// --- 3 个与 replay_player 共用 Location 的（归属有歧义）---
```

### `L268`

```rust
// --- 16 个请求事件构造器 = 8 × 2（§3）---
```

### `L285`

```rust
// --- 命令入口（§2）---
```

### `L287`

```rust
// --- 连接与后端 ---
```

### `L293`

```rust
// --- 对局内动作 ---
```

### `L297`

```rust
// --- 事件订阅 ---
```

### `L299–L304`

```rust
// --- 状态查询 ---
//
// ⚠️ 最后两条（`0x518240` / `0x518400`）的 `class` **仍是 `StateQuery`**：`tests/graphwar_game_client.rs`
// 把「StateQuery = 4 条」写死了，本任务不许改 `tests/` ⇒ 只改 `role`（真实语义），
// 并在模块文档 §7 就地标出这条分类已经过时。两者都不是"取句柄查一次"：
// `0x518240` 是 `tick`、`0x518400` 是 `process` 的定步循环（本文 §8）。
```

### `L309`

```rust
// --- setup 界面回调 ---
```

### `L315` — fn orig_fn(vaddr: u32) -> Option<&'static OrigFn>

```rust
/// 按地址查清单条目。
```

### `L320` — fn class_count(class: Class) -> usize

```rust
/// 某一类里有多少个函数（`docs/16` §17 的分类表就是这张表算出来的）。
```

### `L325–L327`

```rust
// ---------------------------------------------------------------------------
// 2. 命令入口 0x514a10（§2）
// ---------------------------------------------------------------------------
```

### `L329` — const CMD_START_GAME: &str = "start_game"

```rust
/// `0x514a10` 认的第一条键，逐字节写在代码里。
```

### `L331` — const CMD_FIRE: &str = "fire"

```rust
/// `0x514a10` 认的第二条键（`cmpl $0x65726966,(%rsi)`）。
```

### `L334` — const START_GAME_WINDOW0: u64 = 0x6167_5f74_7261_7473

```rust
/// `"start_game"` 的第一条立即数窗口：`"start_ga"`（`0x514a33` 的 `movabs`）。
```

### `L336` — const START_GAME_WINDOW1: u16 = 0x656d

```rust
/// `"start_game"` 的第二条窗口：`"me"`（`0x514a44` 的 `xor $0x656d`，2 字节）。
```

### `L338` — const FIRE_IMM32: u32 = 0x6572_6966

```rust
/// `fire` 的四字节立即数（`0x514a23` 的 `cmpl $0x65726966`）。
```

### `L341` — enum CommandAction

```rust
/// 命令命中后要做的动作。
```

### `L344` — `enum CommandAction`

```rust
/// 往发送队列里 push 这条事件（`0x514a73` 组 tag → `0x514a84` push）。
```

### `L346` — `enum CommandAction`

```rust
/// 转给 `GraphwarGameClient::fire_function`（0x516510）。
```

### `L348` — `enum CommandAction`

```rust
/// 立即返回（`0x514a2b` 的公共出口）。
```

### `L353` — fn on_command(name: &str) -> CommandAction

```rust
/// 命令入口的兼容封装。
```

### `L358–L360`

```rust
// ---------------------------------------------------------------------------
// 3. 8 种请求事件的构造器（§3）
// ---------------------------------------------------------------------------
```

### `L362` — enum RequestKind

```rust
/// 8 种「setup / lobby 请求事件」。判别值与 `docs/07` §7.2 的表一一对应。
```

### `L376` — fn event(self) -> Event
- Scope: `impl RequestKind`

```rust
/// 该请求对应的事件（判别值来自二进制立即数，见 [`REQUEST_CONSTRUCTORS`]）。
```

### `L390` — fn constructors(self) -> (u32, u32)
- Scope: `impl RequestKind`

```rust
/// 该按钮的重复调用入口与消费入口（按此顺序）。
```

### `L400` — struct RequestConstructor

```rust
/// 一份请求构造器的记录（**观测**）。
```

### `L404` — `struct RequestConstructor`

```rust
/// FnMut 槽 +32，普通点击。
```

### `L406` — `struct RequestConstructor`

```rust
/// FnOnce 槽 +24，消费捕获的 Rc。
```

### `L408` — `struct RequestConstructor`

```rust
/// 两个方法槽按内存顺序排列，即 [once_slot, body_slot]。
```

### `L410` — `struct RequestConstructor`

```rust
/// 源文件里的 panic 锚行（两份**相同**，列 26）。
```

### `L415` — fn kind_role(self) -> Role
- Scope: `impl RequestConstructor`

```rust
/// 对应 [`ORIG_FUNCS`] 的角色，两个入口共用。
```

### `L430` — const REQUEST_CONSTRUCTORS: &[RequestConstructor] = &[

```rust
/// 8 种请求的闭包入口、消费入口和两个方法槽（全部观测，判据见模块文档 §3）。
```

### `L442–L443` — const EVENT_RECORD_SIZE: usize = 0x48

```rust
/// `Event` 记录在二进制里的形状（**观测**）：`Vec::push` 的元素是 **0x48** 字节，
/// `+0x00` 是 tag word `0x8000000000000000 | 判别值`，行按钮另在 `+0x08` 存 player_id。
```

### `L445` — const EVENT_TAG_BASE: u64 = 0x8000_0000_0000_0000

```rust
/// `Event` tag word 的高位（`0x8000000000000000 | discriminant`，`docs/07` §7.3.1）。
```

### `L448` — impl GraphwarGameClient

```rust
// 行 190..218 的四组玩家行请求和四组无载荷模式请求。调用边界见模块 §3。
```

### `L450` — fn request_start_game(&mut self)
- Scope: `impl GraphwarGameClient`

```rust
/// Windows RVA `0x131f10`。Linux 在后端 `0x514a73` 内联，入队编号 31。
```

### `L457` — fn request_change_team(&mut self, player_id: u32)
- Scope: `impl GraphwarGameClient`

```rust
/// 原版客户端 190:26（Linux 内联）。Windows COFF RVA `0x131fe0`。
```

### `L464` — fn request_remove_player(&mut self, player_id: u32)
- Scope: `impl GraphwarGameClient`

```rust
/// 原版客户端 194:26（Linux 内联）。Windows COFF RVA `0x1322b0`。
```

### `L471` — fn request_add_soldier(&mut self, player_id: u32)
- Scope: `impl GraphwarGameClient`

```rust
/// 原版客户端 198:26（Linux 内联）。Windows COFF RVA `0x131f80`。
```

### `L478` — fn request_remove_soldier(&mut self, player_id: u32)
- Scope: `impl GraphwarGameClient`

```rust
/// 原版客户端 202:26（Linux 内联）。Windows COFF RVA `0x132310`。
```

### `L485` — fn request_axis_mode_change(&mut self)
- Scope: `impl GraphwarGameClient`

```rust
/// 原版客户端 206:26（Linux 内联）。Windows COFF RVA `0x132370`。
```

### `L492` — fn request_function_mode_change(&mut self)
- Scope: `impl GraphwarGameClient`

```rust
/// 原版客户端 210:26（Linux 内联）。Windows COFF RVA `0x132570`。
```

### `L499` — fn request_turn_mode_change(&mut self)
- Scope: `impl GraphwarGameClient`

```rust
/// 原版客户端 214:26（Linux 内联）。Windows COFF RVA `0x132510`。
```

### `L506` — fn request_time_mode_change(&mut self)
- Scope: `impl GraphwarGameClient`

```rust
/// 原版客户端 218:26（Linux 内联）。Windows COFF RVA `0x1324b0`。
```

### `L514–L516`

```rust
// ---------------------------------------------------------------------------
// 4. `add_bot_N` 的值（§4）
// ---------------------------------------------------------------------------
```

### `L518` — const ADD_BOT_KEYS: &[(&str, u32)] = &[

```rust
/// 根节点命令总线转给 `0x516970` 的六条键与它们携带的立即数（**观测**）。
```

### `L528` — fn add_bot_value(key: &str) -> Option<u32>

```rust
/// `add_bot_N` → `0x516970` 收到的 `u32`。非这六条键返回 `None`。
```

### `L533` — const ADD_BOT_PREFIX: u64 = 0x5f74_6f62_5f64_6461

```rust
/// 六条键共用的前缀（`0x3b1935` 的 `movabs $0x5f746f625f646461`，"add_bot_"）。
```

### `L536–L538`

```rust
// ---------------------------------------------------------------------------
// 5. 事件订阅 0x517690（§5）
// ---------------------------------------------------------------------------
```

### `L540–L549` — const SUBSCRIBED_EVENTS: &[(&str, Event, u32, u32)] = &[

```rust
/// `0x517690` 订阅的 3 个事件名（**观测**：`.rodata` 地址 + 紧跟的长度立即数）。
///
/// | 名字 | `.rodata` | len | `lea` | `mov $len,%edx` | 判别值 |
/// |---|---|---|---|---|---|
/// | `connected_to_server_event` | `0x1c64c2` | 25 | `0x5179bb` | `0x5179cc` | 7 |
/// | `player_info_event` | `0x1c6558` | 17 | `0x517a0e` | `0x517a1f` | 13 |
/// | `entity_removed_event` | `0x1c646d` | 20 | `0x517a5e` | `0x517a6f` | 14 |
///
/// 判别值由 `0x3d38f0`（`EventHandler::subscribe` 内部的名字→判别值表）给出，
/// 与本表 `Event` 变体一致（`docs/07` §7.2）。
```

### `L556–L557` — const WIRED_MANAGERS: &[(&str, u32)] = &[

```rust
/// 〔观测〕`0x517690` 注册的 22 个模块及其构造入口。
/// 本地玩家的构造内联在 `0x5178e4` 起的块中。实际 add_module 及回调见 game_client_truth。
```

### `L583–L584` — const FN_EVENT_SUBSCRIBE: u32 = 0x3d38f0

```rust
/// `EventHandler::subscribe` 的入口（`graphwar_event_handler.rs`；它的名字表
/// 在 `docs/07` §7.3 已逐位解过）。
```

### `L587–L589`

```rust
// ---------------------------------------------------------------------------
// 6. 委派入口表（谁调本模块）
// ---------------------------------------------------------------------------
```

### `L591` — struct EntryPoint

```rust
/// 本模块的一个「被外部调用的入口」。
```

### `L594` — `struct EntryPoint`

```rust
/// 本模块里的目标函数。
```

### `L596` — `struct EntryPoint`

```rust
/// 直接 `call rel32` 的调用者（虚地址）；空 = 只从函数指针槽被调用。
```

### `L598` — `struct EntryPoint`

```rust
/// 调用者是谁 / 干什么（一句话；括号里注明了档位）。
```

### `L602` — const ENTRY_POINTS: &[EntryPoint] = &[

```rust
/// 外部怎么进本模块（**观测**：`call rel32` + `.rela.dyn` 指针槽的引用点）。
```

### `L625` — fn entry_point(target: u32) -> Option<&'static EntryPoint>

```rust
/// 按目标函数查入口记录。
```

### `L630–L632`

```rust
// ---------------------------------------------------------------------------
// 7. 跨模块调用点（观测）
// ---------------------------------------------------------------------------
```

### `L634–L640` — const DIRECT_CALLS_TO_OTHER_MODULES: &[(u32, u32, &str)] = &[

```rust
/// 本模块**直接** `call rel32` 到别的原版模块的调用点。
///
/// 目标函数的模块归属由 `tools/coverage_matrix.py` 的同一套 `panic::Location`
/// 方法给出。（**不能**只看 `call rel32` 判"有没有调用"：gdext 的引擎调用走 GOT 槽，
/// 见 `AGENTS.md`「间接调用与函数归属」第 1 条。）
///
/// 三列：调用点、目标、目标模块。
```

### `L648–L650` — const INDIRECT_CALLS_TO_OTHER_MODULES: &[(u32, u32, u32, &str)] = &[

```rust
/// 本模块**经 GOT 槽**（`call *0x9bXXXX(%rip)`）到别的原版模块的调用点。
///
/// 四列：调用点、GOT 槽、槽里 `R_X86_64_RELATIVE` 的 addend（= 目标函数）、目标模块。
```

### `L658–L686`

```rust
// ---------------------------------------------------------------------------
// 8. `GraphwarGameClient::process`（x86 `0x518400`）：60 Hz 定步追赶循环
// ---------------------------------------------------------------------------
//
// 本节照 `docs/16-client.md` §48.3 的逐指令读法落地（x86 全文，`self` 在 `rdi`）：
//
// ```text
// 51840b  mov  r15,[rdi+0x40]       ; r15 = Rc<RefCell<模块容器>>
// 518430  lea  rdi,[r15+0x18]
// 518434  call 0x46aa50             ; get_module::<GraphwarTickHandler>()
// 518458  mov  r13,[GOT 0x9baf38]   ; ⇒ 0x518240 GraphwarGameClient::tick
// 51845f  mov  rbp,[GOT 0x9baef8]   ; ⇒ 0x3d3630 GraphwarEventHandler::process_events
// 518470  <循环头>                   ; RefCell::borrow_mut
// 518484  call 0x519450             ;   GraphwarTickHandler::get_time_to_tick()
// 51848e  cmp  edx,0x3b9aca00       ;   Duration.nanos == 1e9 ?（哨兵 = 欠一个 tick）
// 518494  jne  5184a3               ;   不欠 ⇒ 出循环
// 518496  call r13                  ;   ① GraphwarGameClient::tick()
// 51849c  call rbp                  ;   ② GraphwarEventHandler::process_events()
// 5184a1  jmp  518470               ;   回循环头（一帧欠 N 个 tick 就转 N 圈）
// ```
//
// 三条要点全部出自上面的指令，不是猜的：
//
// 1. **时基是墙钟**：`delta` 两架构都不读（x86 全文不碰 `xmm0`，arm64 不碰 `d0`），
//    定步靠 `GraphwarTickHandler` 里 `Instant::now` 驱动的累加器 ——
//    客户端在循环头读取 get_time_to_tick，演示用的 ProcessLoop 在 _scaffold。
// 2. **先 tick 后泵**：`0x518496` 在前、`0x51849c` 在后（arm64 `0x40ac8c` → `0x40ac94` 同序）。
//    顺序反了，本 tick 产生的事件会晚一个 tick 才被订阅者看到。
// 3. **追赶**：`0x5184a1 jmp 0x518470`，不是"每帧最多补一次"。
```

### `L688` — struct FrameTicks

```rust
/// 一次 `process()` 转了几圈（**我方观测值**；原版 `process` 没有返回值）。
```

### `L691–L694` — `struct FrameTicks`

```rust
/// `get_time_to_tick()` 被调了几次 = **1 + 本帧 tick 数**。
///
/// 实测口径（`docs/16-client.md` §48.4）：客户端 `get_time_to_tick` 次数
/// = 帧数 + due tick 数（`112 = 52 帧 + 60 个 tick`）。
```

### `L696` — `struct FrameTicks`

```rust
/// `GraphwarGameClient::tick`（`0x518240`）被调了几次。
```

### `L698` — `struct FrameTicks`

```rust
/// 事件泵（`0x3d3630`）被调了几次（== `ticks`：每个 tick 后一次）。
```

### `L702–L716`

```rust
// ---------------------------------------------------------------------------
// 10. 连接门面 `connect` / `disconnect`：两条 F3 落成**有函数体**
// ---------------------------------------------------------------------------
//
// 这两条在 `fixtures/function_coverage.tsv` 里原来是 **F3**（"地址有登记、没有 fn"）。
// 它们就是 T52 落码的两个被调者（`graphwar_client_connection_handler::connect 0x45a340` /
// `disconnect 0x4592d0`）的**唯一门面**：本模块取连接模块 → `borrow_mut()` → 调一跳 → 掉引用。
//
// 边界/体量取自 `.eh_frame` FDE（`tools/addr_probe.py fde`）；真名取自
// `fixtures/windows_name_to_addr.tsv`（Windows 2.0.60 同版本同指令集，经 `panic::Location`
// 一对一锚）：`connect` = `93:57`、`disconnect` = `118:57`，两者都还引用**同一条**
// `152:22`（那是本模块所有"取模块 + `unwrap`"共用的那一行 —— `request_lock_change` 的
// 唯一锚也是 `152:22`，见 `fixtures/name_to_addr_v2.tsv`）。
//
// 逐条台账在 `fixtures/setup_control_anchors.tsv`（下半张表）。
```

### `L722` — const FN_GAMECLIENT_CONNECT: u64 = 0x51_8320

```rust
/// `GraphwarGameClient::connect` —— **x86 `0x518320`**（FDE `0x518320..0x5183fb`，`0xdb` = **219 B**）。
```

### `L725` — const FN_GAMECLIENT_DISCONNECT: u64 = 0x51_6370

```rust
/// `GraphwarGameClient::disconnect` —— **x86 `0x516370`**（FDE `0x516370..0x51644b`，`0xdb` = **219 B**）。
```

### `L728–L730` — const FN_GET_CONNECTION_HANDLER: u64 = 0x46_b180

```rust
/// `ModuleContainer::get::<GraphwarClientConnectionHandler>()` —— **x86 `0x46b180`**。
///
/// 档位：**逐位**（`docs/02-module-map.md` §22.3 的 25 模块表：x86 `get` 一列；三路证据交集）。
```

### `L733–L736` — const CONN_FACADE_ANCHORS: &[(u64, u64, u64, u32, &str)] = &[

```rust
/// 两条门面的 `(vaddr, fde_lo, fde_hi, size, 真名)`。
///
/// 档位：**逐位**（`.eh_frame`；`tools/addr_probe.py fde` 可复跑）。两条**同为 `0xdb` 字节**
/// ——它们本来就是同一个模板的两份实例化（只差内层被调者）。
```

### `L742` — const CONN_FACADE_TARGETS: &[(u64, u64, &str)] = &[

```rust
/// 两条门面调的内层函数（`call rel32`，**逐位**）。
```

### `L748–L750` — const CONN_FACADE_VIRTUAL_SLOTS: &[(u64, u64, &[u64])] = &[

```rust
/// 两条门面被**虚拟调用**的槽（`call rel32` 为 0 —— 它们是虚表项）。
///
/// 档位：**逐位**（`addr_probe.py callers` 的 `.rela.dyn` addend 引用点）。
```

### `L756` — const MSG_OPTION_UNWRAP: &str = "called `Option::unwrap()` on a `None` value"

```rust
/// 原版 `unwrap()` 在 `None` 上的 panic 文案（std 侧常量）。
```

### `L759–L763` — const MSG_ALREADY_MUTABLY_BORROWED: &str = "already mutably borrowed"

```rust
/// `RefCell::borrow_mut` 冲突臂的文案。
///
/// ⚠️ **推断**：该臂在原版是 std 的 `RefCell` 借用冲突 panic（`0x5183b6` 引 Location 槽
/// `0x9625d8`，即本函数 `93:57`）；**具体文案串未在 `.rodata` 定位**（std 侧常量）。
/// "会 panic" 是观测的，"文案" 是推断。
```

### `L766–L767` — struct GraphwarGameClient

```rust
/// 〔观测〕Linux `0x517eef..0x517f1d`，返回 72 字节。
/// 客户端与嵌入的处理器各持一个事件队列强引用。管理器只持模块容器弱引用。
```

### `L776–L777` — fn new(
- Scope: `impl GraphwarGameClient`

```rust
/// `0x517690`。SocketAddr 和可选配置来自调用方。回放保留未连接的槽 2，
/// 禁用电脑工作线程。正式客户端在本机玩家回调内读取关卡。
```

### `L785` — fn with_transport<S: Transport + Send + 'static>(
- Scope: `impl GraphwarGameClient`

```rust
/// 同一构造路径。传输泛型用于重放原版套接字读写。
```

### `L796` — inline: `.add_module(GraphwarTickHandler::new(&mut handler, queue.clone()));`

```rust
// 0x517897
```

### `L801` — inline: `modules.borrow_mut().add_module(connection);`

```rust
// 0x5178d6
```

### `L809` — inline: `modules.borrow_mut().add_module(local);`

```rust
// 0x517a87
```

### `L818–L819` — fn start_game_recorder(&mut self)
- Scope: `impl GraphwarGameClient`

```rust
/// Windows RVA `0x132150`。Linux 在 0x51564c 和 0x515a03 调构造器。
/// 联网时增加第 23 个模块。再次调用会替换旧录制器，旧订阅保留弱引用。
```

### `L829–L830` — fn tick(&self)
- Scope: `impl GraphwarGameClient`

```rust
/// Linux `0x518240..0x518318`，先释放对容器的借用再独占借用时钟。
/// 调用者在 `0x518297` 的单步返回后决定何时派发事件。
```

### `L836–L837` — fn inject_event(&self, event: GraphwarEvent)
- Scope: `impl GraphwarGameClient`

```rust
/// Windows RVA `0x130fc0`。0x131011 传 72 字节事件、队列地址与临时模块弱引用。
/// 只分派这一条，回放播放器决定何时处理队列。
```

### `L846` — fn process_events(&mut self)
- Scope: `impl GraphwarGameClient`

```rust
/// Windows RVA `0x1314c0` → `0x134690`，处理器内联在 +8。
```

### `L851` — fn subscribe_to_event(
- Scope: `impl GraphwarGameClient`

```rust
/// Windows RVA `0x131f70` → `0x134960`。Linux 0x3d469a 未识别名称时触发 panic。
```

### `L860–L861` — fn process(&mut self) -> FrameTicks
- Scope: `impl GraphwarGameClient`

```rust
/// Linux `0x518400`。探测时复用句柄，每次 tick 仍按 TypeId 重新取。
/// 只有确实推进了时间才泵本轮事件。返回计数仅供观测。
```

### `L866` — fn process_with(&mut self, mut pump: impl FnMut(&mut Self)) -> FrameTicks
- Scope: `impl GraphwarGameClient`

```rust
/// 诊断与实机场景共用原版追赶循环。每刻在同一处泵送队列，实机另记录到达的事件。
```

### `L883–L884` — fn register_game_modules(

```rust
/// `0x517abc..0x517ee6`。离线远端事件宿主也使用同一组管理器，省去客户端独有的
/// 连接、本机玩家和历史记录器。每次先借用容器，构造后立即注册，再归还借用。
```

### `L924` — inline: `));`

```rust
// 0x517ac7
```

### `L925` — inline: `add!(SoldierTable::new(handler, queue.clone(), weak.clone()));`

```rust
// 0x517b03
```

### `L926` — inline: `add!(GraphwarPlanePosManager::new(handler, queue.clone()));`

```rust
// 0x517b32
```

### `L932` — inline: `));`

```rust
// 0x517b71
```

### `L933` — inline: `add!(GraphwarFunctionManager::new(queue.clone(), weak.clone()));`

```rust
// 0x517baa
```

### `L934` — inline: `add!(GraphwarTargetManager::new(handler, queue.clone(), weak.clone()));`

```rust
// 0x517be6
```

### `L935` — inline: `add!(GraphwarTeamManager::new(handler, queue.clone(), weak.clone()));`

```rust
// 0x517c22
```

### `L936` — inline: `add!(GraphwarLifeManager::new(handler, queue.clone()));`

```rust
// 0x517c51
```

### `L937` — inline: `add!(GraphwarObstacleManager::new(handler, queue.clone(), weak.clone()))`

```rust
// 0x517c8d
```

### `L938` — inline: `add!(GraphwarTurnManager::new(handler, queue.clone(), weak.clone()));`

```rust
// 0x517cc9
```

### `L939` — inline: `add!(GraphwarEffectManager::new(handler, queue.clone(), weak.clone()));`

```rust
// 0x517d05
```

### `L940` — inline: `add!(GraphwarModeManager::new(handler, queue.clone(), weak.clone()));`

```rust
// 0x517d42
```

### `L941` — inline: `add!(GraphwarGraphicsManager::new(handler, queue.clone(), weak.clone()))`

```rust
// 0x517d7e
```

### `L942` — inline: `add!(GraphwarEntityEffectManager::new(handler, queue.clone(), weak.clone`

```rust
// 0x517dba
```

### `L947` — inline: `});`

```rust
// 0x517df6
```

### `L949` — inline: `add!(FunctionHistoryRecorder::new(handler, queue.clone(), weak.clone()))`

```rust
// 0x517e32
```

### `L951` — inline: `add!(GraphwarNameManager::new(handler, queue.clone(), weak.clone()));`

```rust
// 0x517e6e
```

### `L952` — inline: `add!(GraphwarColorManager::new(handler, queue.clone(), weak.clone()));`

```rust
// 0x517eaa
```

### `L953` — inline: `add!(GraphwarRankManager::new(handler, queue.clone(), weak.clone()));`

```rust
// 0x517ee6
```

### `L957` — fn get_connection_state(&self) -> crate::graphwar_client_connection_handler::ConnectionSta...
- Scope: `impl GraphwarGameClient`

```rust
/// Windows RVA `0x1321d0`。释放模块容器借用，随后只读借用连接处理器。
```

### `L964–L982` — fn connect(&self)
- Scope: `impl GraphwarGameClient`

```rust
/// `GraphwarGameClient::connect` —— **x86 `0x518320`**（`0xdb` = 219 B）。
///
/// ```text
/// 518329 mov r15,[rdi+0x40]        ; self+0x40 = Rc<RefCell<ModuleContainer>>
/// 51832d mov rax,[r15+0x10]        ; RefCell 借用计数
/// 518331 movabs rcx,0x7fff…ff / 51833b cmp / 51838e jae 0x51839a
///                                  ; 借用计数溢出 ⇒ panic（槽 0x9ba878 → 0x925320）
/// 518390 inc rax / 518393 mov [r15+0x10],rax   ; borrow()
/// 518397 lea rdi,[r15+0x18] / 51839b call 0x46b180  ; get::<GraphwarClientConnectionHandler>()
/// 5183a3 test rax,rax / 5183a6 je 0x5183a7         ; None ⇒ panic（槽 0x9ba870 → 0x925410）
/// 5183a8 dec qword [r15+0x10]                       ; 结束那次 borrow（临时值）
/// 5183b1 cmp qword [rbx+0x10],0 / 5183b6 jne 0x518406 ; 已被可变借用 ⇒ panic（槽 0x9ba6d0）
/// 5183b8 mov qword [rbx+0x10],-1                    ; borrow_mut
/// 5183c3 add rdi,0x18 / 5183c7 call 0x45a340        ; **内层 connect**
/// 5183cc inc qword [rbx+0x10]                       ; 解除 borrow_mut
/// 5183d0 dec qword [rbx] / 5183d3 jne / 5183da call *0x9bae78 = 0x524520  ; 掉句柄引用
/// ```
///
/// 档位：**观测**（三条 panic 臂 + 借用标志偏移 `+0x10` + 句柄数据 `+0x18` + 被调者）。
```

### `L991–L996` — fn disconnect(&self)
- Scope: `impl GraphwarGameClient`

```rust
/// `GraphwarGameClient::disconnect` —— **x86 `0x516370`**（`0xdb` = 219 B）。
///
/// 与 [`connect`] **逐项同形**（同 `0xdb` 字节、同 `0x46b180`、同三条 panic 臂、同借用/掉引用
/// 序列），唯一差别是内层被调者：`0x5183c7` 的 `0x45a340` ↔ 这里的 `0x5163c7` 的 `0x4592d0`。
///
/// 档位：**观测**。
```

### `L1006–L1008` — mod conn_facade_tests

```rust
// ---------------------------------------------------------------------------
// 11. 单测（期望值来自反汇编：一跳 / 三条 panic 臂 / FDE 体量）
// ---------------------------------------------------------------------------
```

### `L1025` — fn each_facade_calls_exactly_one_inner_method()
- Scope: `mod conn_facade_tests`

```rust
/// 两条门面各自**只**调一跳（`0x5183c7` / `0x5163c7`；别处没有内层调用）。
```

### `L1047` — fn virtual_slot_usage_counts_match_the_binary()
- Scope: `mod conn_facade_tests`

```rust
/// 虚表槽：`connect` 2 个引用点、`disconnect` 4 个引用点（`addr_probe.py callers`）。
```

### `L1056` — fn missing_module_panics_like_the_original_unwrap()
- Scope: `mod conn_facade_tests`

```rust
/// `0x5183a7` / `0x5163a7`：容器里没有这个模块 ⇒ `unwrap()` panic。
```

### `L1065` — fn already_borrowed_panics_like_the_original_refcell()
- Scope: `mod conn_facade_tests`

```rust
/// `0x5183b6` / `0x5163b6`：句柄已被可变借用 ⇒ `RefCell` 冲突 panic。
```

### `L1079` — fn connection_handler_getter_address_matches_the_module_table()
- Scope: `mod conn_facade_tests`

```rust
/// 取模块的地址 = `docs/02` §22.3 表里 `GraphwarClientConnectionHandler` 的 x86 `get`。
```

### `L1087–L1107`

```rust
// ---------------------------------------------------------------------------
// 12. F3 落码（T62，2026-11-27）：19 条「只有地址登记、没有函数体」的原版函数
// ---------------------------------------------------------------------------
//
// 起点是 T38/T55 的函数级审计（`fixtures/function_coverage.tsv`）：本模块 36 行里 **19 条**
// 判 `F3 / register-only`（"地址有登记（注释里写了）但没有贴到任何函数体"）。
// 本节按 `tools/addr_probe.py fde/dis` 的**逐指令**读法把它们落成**独立的 `fn`**，
// 每条的真名、FDE 范围、证据档写在它自己的 doc 里。
//
// 判据只有两类：
//
// * **观测** —— 指令能逐条读出来（`movabs` 立即数 tag / 调用目标 / 结构偏移 / 分支）；
// * **推断** —— 只能读到形状，语义靠命名与上下文，**缺什么写在条目里**。
//
// 事件载荷（tag + 字段形状）有**两条独立来源**相交，这是本节最硬的一层证据：
// ① 本节反汇编里 `movabs $0x80000000000000NN` 的立即数；
// ② `src/_scaffold/protocol.rs` 的 `WIRE_SPEC`（线上真字节的字段表，`docs/07-protocol.md` §3.3;
//    其中 6 类还在 T53 的官服抓包里拿到过真帧）。
//
// GraphwarGameClient 共有两条独立的 get_module 单态化，其他方法把取柄过程内联。
// 0x516450 和 0x5164b0 以及内联点都指到原版 152:22、152:49。
```

### `L1113–L1119`

```rust
// ---------------------------------------------------------------------------
// 12.2 两条 `get_module` 单态化（`0x516450` / `0x5164b0`）
// ---------------------------------------------------------------------------
//
// 外部调用分别用于视频片段终点和保存录像。容器位于客户端 +0x40。
// 两者均取共享借用，克隆命中的 Rc，归还容器借用。没有命中时调用解包失败路径。
// 四版 Mac 保留完整泛型名，见 tools/macos_module_check.py。
```

### `L1121–L1123` — const FN_GET_TICK_HANDLER: u32 = 0x46_aa50

```rust
/// 取模块的 `get` 目标之一（`0x516473` 的 `call 0x46aa50`）。
///
/// `docs/02-module-map.md` §22.3 的 25 模块表：`0x46aa50` = `get_module::<GraphwarTickHandler>`。
```

### `L1126–L1128` — const FN_GET_GAME_RECORDER: u32 = 0x46_ae_a0

```rust
/// 取模块的 `get` 目标之二（`0x5164d3` 的 `call 0x46aea0`）。
///
/// 同上表：`0x46aea0` = `get_module::<GraphwarGameRecorder>`。
```

### `L1131–L1138`

```rust
// ---------------------------------------------------------------------------
// 12.6 `update_function`（`0x516ad0`）/ `fire_function`（`0x516510`）
// ---------------------------------------------------------------------------
//
// 两次各自取当前玩家列表，扫描到第一个属于本地且不在电脑表中的玩家即结束。
// 是否有活动士兵、生命值、当前 GameState 和服务端是否允许执行，均不是这里的判据。
// 0x516bc2 / 0x5165f6 读取玩家，0x516c42 / 0x516669 附近扫描本地 ID，
// 0x516cf0 / 0x51671d 命中电脑表时跳过。实跑见 tools/input_delivery_oracle.py。
```

### `L1140–L1176`

```rust
// ---------------------------------------------------------------------------
// 12.7 等待循环见下方 GraphwarGameClient::wait_for_players。
// 12.8 客户端装配（含 local 的额外命名请求）见 graphwar_backend.rs。
// ---------------------------------------------------------------------------
// 12.9 原版回放时钟的两个入口（`0x3d6080` / `0x3d7630`），实现见 graphwar_replay_player.rs
// ---------------------------------------------------------------------------
//
// 这两条在 `fixtures/boundary_audit.tsv` 里记的是 `ours_file = src/graphwar_game_client.rs`
// （panic 主锚 `152:22`/`152:49` **在本文件**），另各引用一次
// `src/graphwar_replay_player.rs` 的 Location ⇒ 归属 contested（模块文档 §7 已记）。
// 真名来自 v2 符号锚：`GraphwarReplayPlayer::{toggle_pause,is_paused}`。
//
// 两条都**只**操作 `GraphwarTickHandler` 的 `+0x20`/`+0x28` 那一对字段
// （我方 [`GraphwarTickHandler::frozen_now`]；`+0x28 == 1e9` = "没设"哨兵）：
//
// ```text
// 3d60ad / 3d7659  call 0x46aa50                 ; get_module::<GraphwarTickHandler>()
// 3d60d9           mov  ebp,dword [rbx+0x40]      ; T+0x28 = frozen nanos
// 3d60dc           cmp  ebp,0x3b9aca00 ; jne …    ; == 1e9 ⇒ **没冻**（正在走）
// 3d60e4           call *0x9ba8f8 = clock ; 3d611b mov [rbx+0x38],rax / 3d611f mov [rbx+0x40],edx
//                                                 ⇒ 把 (secs,nanos) 写成 **now** = 冻结
// 3d60ec  （已冻分支）r14 = [rbx+0x38]；clock；(0x90cdd0) now−frozen = Duration；
//                     (0x90c180) 把这段 Duration **加到 base**（`lea rdi,[rbx+0x18]`）；
//                     3d6116 mov edx,0x3b9aca00 ⇒ 写回哨兵 = **解冻**
// 3d7674           mov  ebp,dword [rbx+0x40]
// 3d7685           cmp  ebp,0x3b9aca00 ; setne al  ⇒ **返回 (nanos != 1e9)**
// ```
//
// ⇒ 这是一对**暂停/恢复**：`is_paused()` = 覆盖值已设；`toggle_pause()` 在
// "没冻 ⇒ 冻成 now" 与 "已冻 ⇒ base += (now − frozen) 后解冻" 之间切。
// **顺带回答了一个旧 `未知`**：`src/graphwar_tick_handler.rs` 的模块文档写着
// "没有观测到原版哪个函数把 `+0x20`/`+0x28` 设成真时间" —— 那个写入者就是 `0x3d6080`
// 的 `0x3d611b`/`0x3d611f` 这两条 `mov`。
//
// ⚠️ `self` **不在** `rdi`：两条都从 **`rsi+0x40`** 取模块容器（`0x3d6087` / `0x3d7641`），
// `rdi` 全程未读。⇒ 真实签名至少是"第一个参数 + `&…`"，第一个参数在函数体里**没用到**。
// 缺的证据：调用点 `0x3b157c` / `0x3b15f7` 的实参形态（那两个也在 root_node 命令总线里）。
```

### `L1178–L1181` — fn nanos_between(later: (u64, u32), earlier: (u64, u32)) -> u64

```rust
/// 两个 `(secs, nanos)` 时刻之差（纳秒）；`later < earlier` 时夹成 0。
///
/// 原版这段在 `0x3d6100 call *0x9baf28`（`0x90cdd0`）里，**含下溢 panic 路径**
/// （`Duration::checked_sub` 失败时那条 `0x94b340` 收尾前的分支）；这里夹成 0 是**我方选择**。
```

### `L1188` — fn add_nanos(base: (u64, u32), d: u64) -> (u64, u32)

```rust
/// `(secs, nanos)` 加一个纳秒数（原版 `0x3d6110 call *0x9baf30` = `0x90c180(&T+0x0, dur)`）。
```

### `L1198–L1199` — fn get_module<M: 'static>(&self) -> Rc<RefCell<M>>
- Scope: `impl GraphwarGameClient`

```rust
/// 0x516450 取时钟，0x5164b0 取录像器。原版两次 unwrap 位于同一源码行。
/// 返回共享句柄。调用处可以继续独立借用容器和模块。
```

### `L1204–L1205` — fn request_add_bot(&mut self, level: u32) -> bool
- Scope: `impl GraphwarGameClient`

```rust
/// Linux 0x516970，Android 0x408e7c。0x5169aa 取连接处理器，0x5169c4
/// 要求独占借用。连接标记和编号位于值 +0/+4。仅低字节表示连接状态。
```

### `L1219–L1235` — fn request_game_name_change(&mut self, game_name: &str)
- Scope: `impl GraphwarGameClient`

```rust
/// `0x5175b0` —— `GraphwarGameClient::request_game_name_change`（真名来自 v2 符号锚）
/// （FDE `0x5175b0..0x517684`，0xd4 = 212 B）。
///
/// ```text
/// 5175be  mov  rbp,(%rdi)                ; self.0 = 客户端状态（Rc）
/// 5175c1  cmp  [rbp+0x10],0 ; jne 51766b ; RefCell::borrow_mut 冲突臂（槽 0x9ba6d0）
/// 5175cf  mov  [rbp+0x10],-1             ; borrow_mut
/// 5175db  test rdx,rdx ; jns 5175f1      ; name.len() < 0 ⇒ alloc 错误臂（0x91dd8c）
/// 5175f6  call *0x9ba628 = __rust_alloc   ; 51760a call *0x9ba630 = alloc(1, len)
/// 517621  call *0x9ba638 = memcpy        ; 把 (rsi, rdx) 复制成 String
/// 51763e  movabs $0x8000000000000016      ; ⇒ tag 22 = GameNameRequest
/// 517652  call *0x9bac80                  ; = Vec::push（队列在 [rbp+0x18]）
/// 517658  inc  [rbp+0x10]                 ; 解除 borrow_mut
/// ```
///
/// 档位：**观测**（tag、alloc/memcpy、push、借用序列全部逐条可指）。
/// 线格式 `{"GameNameRequest":{"game_name":"…"}}` 与 `WIRE_SPEC` 一致（`docs/07` §3.3，tag 22）。
```

### `L1244–L1263` — fn request_lock_change(&mut self)
- Scope: `impl GraphwarGameClient`

```rust
/// `0x517490` —— `GraphwarGameClient::request_lock_change`（FDE `0x517490..0x5175ac`，0x11c）。
///
/// ```text
/// 5174a5  mov  r12,[rdi+0x40]              ; 模块容器
/// 5174c7  call 0x46be70                    ; get_module::<GraphwarGameStateManager>()
/// 5174d4  dec  [r12+0x10]                  ; 结束容器 borrow
/// 5174de  cmp  [rbx+0x10],0 ; jne panic    ; 句柄自己的 RefCell（槽 0x9ba6d0）
/// 5174e5  mov  r12,(%r14)                  ; self.0 = 客户端状态
/// 5174f0  movzx eax,byte [rbx+0x136]       ; ← 读那个 bool
/// 5174f7  mov  [r12+0x10],-1               ; borrow_mut
/// 517505  xor  al,1                        ; ⇒ **取反**
/// 51750b  add  r15,0x45                    ; r15 = 0x7fff…ffff ⇒ tag 0x8000000000000044 = **68**
/// 517519  call *0x9bac80                   ; = Vec::push（记录 {tag, bool}）
/// 51751f  inc  [r12+0x10]                  ; 解除 borrow_mut
/// ```
///
/// 档位：**观测**（tag 68 / 取反 / 字段偏移）。线格式 `{"LockRequest":{"lock":bool}}`
/// （`WIRE_SPEC`，`docs/07` §3.3；T53 官服抓包拿到 2 帧真 `LockRequest`）。
///
/// 调用者：**只从虚表槽 `0x9bc160`** 被调用（`graphwar_setup_control` 的两处）。
```

### `L1267` — `impl GraphwarGameClient > fn request_lock_change(&mut self)`

```rust
// 0x5174de checks exclusive access; 0x5174f0 reads +0x11e in the value.
```

### `L1274–L1291` — fn send_chat_message(&mut self, message: String) -> bool
- Scope: `impl GraphwarGameClient`

```rust
/// `0x5172d0` —— `GraphwarGameClient::send_chat_message`（FDE `0x5172d0..0x51748d`，0x1bd）。
///
/// ```text
/// 5172de  mov  rbx,rsi                     ; rsi = &ChatMessage（24 B，复制走）
/// 51730a  call 0x46b180                    ; get_module::<GraphwarClientConnectionHandler>()
/// 51732f  mov  [r14+0x10],-1               ; 句柄 borrow_mut
/// 517337  cmp  byte [r14+0x18],0 ; je 51739d   ; **没连接 ⇒ 什么都不发，直接收尾**
/// 51734c  mov  eax,dword [r14+0x1c]        ; entity_id
/// 517350  mov  [r13+0x10],-1               ; 客户端状态 borrow_mut
/// 51735c/517365  movups [rbx] → [rsp+0x18] ; String（24 B）落位
/// 51736d  mov  [rsp+0x30],eax              ; entity_id 落 +0x20
/// 517371  add  r12,0x47                    ; r12 = 0x7fff…ffff ⇒ tag 0x8000000000000046 = **70**
/// 51737f  call *0x9bac80                   ; = Vec::push
/// ```
///
/// ⇒ **没连接时一条事件都不发**（`0x51733c je 0x51739d`）。档位：**观测**。
/// 线格式 `{"ChatMessageRequest":{"entity_id":i64,"message":"…"}}`（`WIRE_SPEC`，tag 70；
/// T53 官服抓包 1 帧真样本）。
```

### `L1305–L1306` — fn update_function(&mut self, function: &str) -> bool
- Scope: `impl GraphwarGameClient`

```rust
/// Linux 0x516ad0。0x516e09 入队后直接清理当前玩家向量，不回到循环头。
/// 返回值只供宿主判断是否入队。标签和文本字节见 fixtures/input_delivery.jsonl。
```

### `L1331–L1332` — fn fire_function(&mut self, function: &str) -> bool
- Scope: `impl GraphwarGameClient`

```rust
/// Linux 0x516510。0x51652e 先调用 update_function，再独立取得三个模块和玩家向量。
/// 0x5167b8 只排入第一个符合条件的 FunctionFireRequest，返回值供宿主计数。
```

### `L1355–L1371` — fn wait_for_players<S: Transport + Send + 'static>(
- Scope: `impl GraphwarGameClient`

```rust
/// `0x516fd0` —— `GraphwarGameClient::wait_for_players`（FDE `0x516fd0..0x5172c5`，0x2f5）。
///
/// ```text
/// 517020  <循环头>  取模块容器 → get conn_handler
/// 51706c  cmp byte [rbx+0x18],0 ; je 0x517180     ; 没连接 ⇒ 这一圈只 process+sleep
/// 51708a  r12d = [conn_handler+0x1c]              ; 服务端分配的连接号
/// 517099  get_module::<GraphwarPlayerManager>()   ; 0x46a490
/// 517118  call 0x3bf230                           ; 用 id 查 player 表
/// 517155  test r15,r15 ; jne 0x5171ac              ; 查到了 ⇒ **返回**
/// 517189  call rbp = 0x518400                      ; GraphwarGameClient::process
/// 51718d  mov $0xf4240,%esi ; 517192 call r15      ; sleep 1 ms
/// 5171a7  jmp 0x517020                              ; 回到循环头
/// ```
///
/// 〔观测〕0x516fd0、Android 0x4094ec、Mac 双架构见 tools/client_wait_oracle.py。
/// 轮询持有连接 Rc 至睡眠返回。两次独占借用均在 process 之前释放。
/// 帧处理和休眠可替换以复核同一组输入。false 是嵌入宿主的中止信号。
```

### `L1402–L1404` — mod f3_landing_tests

```rust
// ---------------------------------------------------------------------------
// 13. 单测（期望值全部来自 §12 各条反汇编里的立即数/分支，不来自实现本身）
// ---------------------------------------------------------------------------
```

### `L1446` — fn client_get_returns_the_registered_module_and_releases_its_borrow()
- Scope: `mod f3_landing_tests`

```rust
// -- 12.2 两条 get_module 单态化 -----------------------------------------
```

### `L1532` — `mod f3_landing_tests`

```rust
// -- 12.3 request_game_name_change --------------------------------------
```

### `L1534` — fn game_name_request_carries_the_name_and_tag_22()
- Scope: `mod f3_landing_tests`

```rust
/// tag 22 + 载荷是那个串本身（`0x51763e` 的立即数 / `0x517621` 的 memcpy）。
```

### `L1586` — fn input_with_no_turn_does_not_queue_even_if_player_list_is_nonempty()
- Scope: `mod f3_landing_tests`

```rust
// -- 12.6 update_function / fire_function -------------------------------
```

### `L1598` — fn wait_for_players_releases_borrows_and_honours_host_abort()
- Scope: `mod f3_landing_tests`

```rust
// -- 12.7 wait_for_players ---------------------------------------------
```

### `L1660` — `mod f3_landing_tests`

```rust
// -- 12.9 回放时钟 ------------------------------------------------------
```

### `L1662–L1663` — fn is_paused_is_exactly_frozen_now_is_some()
- Scope: `mod f3_landing_tests`

```rust
/// 哨兵/取反：新建的 handler `frozen_now == None` ⇒ `is_paused` 假
/// （`0x3d7685 cmp …0x3b9aca00` 的 `setne`）。
```

### `L1674–L1675` — fn toggle_pause_freezes_then_shifts_the_base_by_the_pause_duration()
- Scope: `mod f3_landing_tests`

```rust
/// 第一次 `toggle_pause` = **冻结**到 now，base 不动；
/// 第二次 = **解冻**，base 前进"暂停了多久"（`0x3d6100` → `0x3d6110`）。
```

### `L1692` — fn nanosecond_helpers_carry_properly()
- Scope: `mod f3_landing_tests`

```rust
/// 纳秒进位的边界（`0x90cdd0` / `0x90c180` 这两跳的算术）。
```

### `L1702–L1709` — mod live_runtime

```rust
// ===========================================================================
// 13. 活体 60 Hz 客户端运行时：`LiveGameClient`
// ===========================================================================
//
// 驱动 Campaign / LAN Host / LAN&Online Join / Replay 四种模式的统一活体客户端：
// 持有 22 管理器容器、`ModuleContainerRemoteHost`、`GraphwarLocalPlayerManager`、
// 非阻塞 `GraphwarClientConnectionHandler<TcpStream>`、拥有播放器的后端句柄
// 以及异步 C-03 Bot 进化工作线程。
```

### `L1794–L1795` — `mod live_runtime > struct LivePlayerRecord`

```rust
// 0x4d3ad6、0x4c1f37 和 0x4c33e7 分别检查各自表的命中情况。
// PlayerInfo 已到不代表队伍、名字或外观就在同一帧抵达。
```

### `L1806–L1807` — struct ReceiveSummary
- Scope: `mod live_runtime`

```rust
/// 客户端界面与调试计数。接收回调只保留事件名及最近一次函数摘要，
/// 不持有原始帧或需要二次分发的游戏事件。
```

### `L1847–L1848` — `mod live_runtime > struct LiveGameClient`

```rust
// Standalone clients and the UI share the same owner. The backend
// stores only its client slot metadata and cannot retain LiveGameClient.
```

### `L1870` — `mod live_runtime > struct LiveGameClient`

```rust
/// 独立网络探针观察副本。实机 GraphwarSetupControl 由 Backend 直接订阅。
```

### `L1887` — fn standalone_backend(
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
// 0x514f2c..0x514f6f 传 [::1]:0 和后端 +0x1d0 的配置。不会主动连接。
```

### `L2065` — fn save_game(&self)
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// Root-node disconnect and ExitPlay save before stopping the client.
```

### `L2079` — `mod live_runtime > impl LiveGameClient > fn is_replay(&self) -> bool`

```rust
// 播放器在后端被借用时，TickRequest 仍属于回放。
```

### `L2126` — fn tick_override_nanos(&self) -> u32
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// 返回给 `GraphwarReplayPlayer` 的 `frozen_now` 纳秒值（`NANOS_PER_SECOND` 表示未冻结运行中）。
```

### `L2136` — fn ui_pause_override_nanos(&self) -> u32
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// 返回给 `GodotPlayScreenHost` 的界面暂停标记（`NANOS_PER_SECOND` 表示已暂停，`0` 表示运行中）。
```

### `L2159` — fn wait_for_players(&mut self) -> bool
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// 0x406b80 和 0x5147d6 是后端的调用点。独立客户端也复用同一等待循环。
```

### `L2167` — fn wait_failed(&self, core: &GraphwarGameClient) -> bool
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// 〔复原端保护〕断线或未请求玩家时结束阻塞。原版 0x516fd0 未见此退出分支。
```

### `L2178` — `mod live_runtime > impl LiveGameClient > fn process_wait_frame(&mut self, core: &mut GraphwarGameClient) -> bool`

```rust
// One pump may deliver the player and a disconnect together.
```

### `L2239–L2240` — fn game_result(&self) -> Option<GraphwarGameResult>
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// 0x3da29e..0x3da2e9。胜负提示取结算时存下的同一个字节。后续回到 Setup
/// 时实体表可已变动，战役存档 0x3afd95 仍从管理器读先前的胜方。
```

### `L2245` — fn winner_byte(&self) -> u8
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// Linux 表示，用于诊断和回放对照。
```

### `L2350–L2351` — fn function_input_turn_info(&self) -> (Option<u32>, bool, String)
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// 对应 `GraphwarFunctionInput::process` 的在场射手判定（独立于 `GameState`）：
/// 返回 `(active_soldier, is_local_human, function_text)`。
```

### `L2362` — fn active_local_human_turn(&self) -> Option<(u32, u32)>
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// 返回当前处于本回合的本地人类 `(player_id, soldier_id)`（若无返回 `None`）。
```

### `L2461` — fn send_lock(&mut self, lock: bool) -> bool
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// 独立联机探针可以指定锁值。房间按钮由后端按现有状态取反。
```

### `L2479` — fn disconnect(&mut self)
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// 0x459360 在连接处理器内直接发送一次 ConnectionRemoved。
```

### `L2553` — fn dispatch_inbound_event(&mut self, ev: GraphwarEvent)
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// 独立探针的入口。播放器已经借用了后端，直接将同一个客户端传入。
```

### `L2588` — `mod live_runtime > impl LiveGameClient > fn process_pending(&mut self, core: &mut GraphwarGameClient)`

```rust
// 旁观探针可关闭 8 号建人请求。战役和普通房间都由同一事件泵派发。
```

### `L2594` — `mod live_runtime > impl LiveGameClient > fn process_pending(&mut self, core: &mut GraphwarGameClient)`

```rust
// 只记录生命管理器真正提交的变更，排队仍在时入站 LifeInfo 可能被过滤。
```

### `L2607` — `mod live_runtime > impl LiveGameClient > fn process_pending(&mut self, core: &mut GraphwarGameClient)`

```rust
// Linux 客户端收到 Setup 后仍保留函数表。这里只处理界面与宿主工作线程。
```

### `L2678` — `mod live_runtime > impl LiveGameClient > fn process_pending(&mut self, core: &mut GraphwarGameClient)`

```rust
// 实际发送由连接处理器的弱回调完成，宿主只累计观测计数。
```

### `L2690` — fn reset_managers_for_replay_rewind(&mut self)
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
// ---- 回放控制入口 ----
```

### `L2764` — `mod live_runtime > impl LiveGameClient > fn replay_prev_checkpoint(&mut self)`

```rust
// 0x3b0b05..0x3b0bbb。只有根节点清画面，保留播放器和管理器。
```

### `L2774–L2775` — fn replay_seek_tick(&mut self, target_tick: u32)
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// Analysis-only absolute seek also includes events at the requested
/// tick. The original buttons above retain their strict upper bounds.
```

### `L2802` — fn replay_advance_ticks(&mut self, ticks: u32) -> u32
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// Deterministic stepping for selftest and frame capture.
```

### `L2833` — fn entities_snapshot(&self) -> Vec<LiveEntityRecord>
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
// ---- 渲染与 UI 视图快照查询 ----
```

### `L3020` — fn take_plane_events(&self) -> Vec<GraphwarEvent>
- Scope: `mod live_runtime > impl LiveGameClient`

```rust
/// 仅无场景探针保留副本。Godot 的三个订阅直接更改棋盘刷新范围。
```

### `L3036` — struct LiveTarget<'a>
- Scope: `mod live_runtime`

```rust
// 临时借用后端同一槽，避免在播放器已经独占借用后端时再次借用。
```

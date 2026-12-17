# Reverse-Engineering Annotations: `src/graphwar_computer_player_manager.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_computer_player_manager.rs`)
- **Current location**: `src/graphwar_computer_player_manager.rs`
- **Migrated comment lines**: 123 full-line comments (52 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L15`

```rust
//! 电脑玩家管理器。Linux 2.0.60 的构造器 `0x47a720` 依次订阅 Tick、
//! TurnInfo、EntityRemoved。`0x47a6e0` / `0x47a6c0` / `0x47a700` 升级弱引用。
//!
//! **观测**（`tools/computer_player_oracle.py`）。BotAdded 在远端处理器中调用
//! `add_computer_player`（`0x478fc0`）。表键是玩家 ID。移除玩家会丢弃其接收端，
//! 移除同一玩家的某个士兵不会删除 Bot。没有断线托管订阅。
//!
//! `0x479520` 仅在玩家没有任务时响应 TurnInfo。取走该士兵的旧种群，把障碍
//! 副本、五份数据引用、模式、四个难度参数以及穿障碍标志交给线程。普通模式
//! 调用 `0x51b440`，微分方程模式调用 `0x51d080`。`0x4785f0` 逐个非阻塞收取，
//! 只有收到种群后才能再次调度同一玩家。见 `docs/13-ai.md`。
//!
//! **逐位**只限夹具中记录的请求、模式、可见字段和种群。夹具在标准库建线程处
//! 注入延迟返回值。另用 `tools/evolution_search_oracle.py` 核对固定随机流下
//! 从捕获块到真实接收端的执行。真实时间预算和 OS 调度不在逐位比较内。
```

## Item & Inline Reverse-Engineering Comments

### `L42–L44` — const SUBSCRIBED_EVENTS: [(&str, usize); 3] = [

```rust
/// `graphwar_computer_player_manager` 订阅的三条事件（名字, 名字字节数）。
///
/// 长度就是 `strlen`；反编译里是 `0xa` / `0xf` / `0x14`。
```

### `L51` — const EVENT_TURN_INFO: u8 = 43

```rust
/// `turn_info_event` 的判别值。
```

### `L53` — const EVENT_ENTITY_REMOVED: u8 = 14

```rust
/// `entity_removed_event` 的判别值。
```

### `L55` — const EVENT_BOT_ADDED: u8 = 10

```rust
/// `bot_added_event` 的判别值——**唯一**的建档入口。
```

### `L58` — const TAG_TURN_INFO: u64 = 0x8000_0000_0000_002b

```rust
/// `turn_info_event` 的 tag 字面量（`handle_turn_info_event` 断言它）。
```

### `L60` — const TAG_ENTITY_REMOVED: u64 = 0x8000_0000_0000_000e

```rust
/// `entity_removed_event` 的 tag 字面量。
```

### `L63–L66` — const BOT_STATE_READY: i32 = 3

```rust
/// Linux / Android 空任务的判别值。仅供调试显示，Mac 使用全 1，见验证 §90。
///
/// 写入点：`0x478fe3`（建档时 `mov qword [rsp+0x10],3` → 搬进 `BotData+0x00`）、
/// `0x47864f`（`handle_tick` 收尾 `mov qword [r15],3`）、`0x478ef9`（panic 路径复位）。
```

### `L69–L74` — const BOT_STATE_RUNNING: i32 = 1

```rust
/// "已经 spawn、线程还没收"的状态（**观测**，任务 79）。
///
/// `handle_turn_info_event` 过了门、`thread::spawn`（`0x479da4 call 0x438d20`）之后
/// 立刻写 `BotData+0x00 = 1`：`0x479dfa mov qword [r14-0x70],rbx`，其中
/// `rbx = [rsp+0xa8] = 1`（`0x4796f9`）。运行时抓到的完整轨迹是
/// **3 → 1 →（25 s 后）3**：`handle_tick` 的 `0x47864f` 把它写回 3。
```

### `L77–L80` — const PER_SLOT_INDIVIDUALS: u32 = 5

```rust
/// 每槽个体数（`add_computer_player` 的第 4 个实参是常数 5）。
///
/// `docs/13-ai.md` §4：字面量 5 = 每槽个体数（1 克隆 + 4 工厂子代），
/// 精英率是 `1/5`。
```

### `L83` — const BOT_NAMES: [&str; 10] = [

```rust
/// 名字池（`.data.rel.ro 0x959cd8` 的 **10 项**，逐项读出来的原文，顺序即池序）。
```

### `L97` — const BOT_FACE: &str = "no_face"

```rust
/// Bot 脸的固定字面量。
```

### `L99` — const BOT_HAT: &str = "no_hat"

```rust
/// Bot 帽子的固定字面量。
```

### `L102–L104` — const LEVEL_BOUNDS: [u32; 5] = [3, 10, 25, 100, 250]

```rust
/// 六档难度的分界（`level` 的**闭区间上界**）。
///
/// 最后一档没有上界；这五个数等于 `docs/13-ai.md` §1 的"代数"列 + 1。
```

### `L107` — const ELITE_PER_TIER: [u32; 6] = [10, 20, 30, 40, 50, 50]

```rust
/// 六档的精英数（`= 种群/5`，`docs/13-ai.md` §1 的"种群"列除以 5）。
```

### `L110–L114` — const LIMIT_PER_TIER: [u32; 6] = [5, 5, 10, 15, 25, 200]

```rust
/// 六档的 `limit`（复杂度上限）——**调用点直接读到的**。
///
/// `0x3e45c7` 一带：`level < 101 ⇒ r9d = 15`；`101..250 ⇒ 25`；`>= 251 ⇒ 200`；
/// 相邻块里 `level < 4 ⇒ 5`、`11..25 ⇒ 10`。与 `docs/13-ai.md` §1 的 `limit` 列
/// （`5 / 5 / 10 / 15 / 25 / 200`）**逐值一致**。
```

### `L117` — const SKIN_PER_TIER: [&str; 6] = ["bot_0", "bot_1", "bot_2", "bot_3", "bot_4", "bot_5"]

```rust
/// 六档的皮肤名（与 `res://skins/bot_N.svg` 对得上）。
```

### `L120` — fn tier_for_level(level: u32) -> u8

```rust
/// `level` → 档号 `0..=5`（照抄 `0x478fc0` 的链式比较，**顺序不能换**）。
```

### `L137` — fn skin_for_level(level: u32) -> &'static str

```rust
/// `level` → 皮肤名。
```

### `L142–L145` — fn elite_for_level(level: u32) -> u32

```rust
/// `level` → 精英数（调用点 `0x3e28xx` 的 `case 10` 里那张链）。
///
/// 与 [`ELITE_PER_TIER`] 逐值相同；单独写一遍是为了让"调用点算一次、
/// 建档时用一次"这个**两处各算一次**的形状留在代码里。
```

### `L160` — fn limit_for_level(level: u32) -> u32

```rust
/// `level` → `limit`（复杂度上限）。
```

### `L165–L167` — fn bot_name(index: u64) -> &'static str

```rust
/// 名字池取名字。`index` 就是那个随机数（二进制里是 `% 10 * 16` 的索引）。
///
/// 超出范围时回绕，而不是 panic——调用方本来就该先取模。
```

### `L172` — struct BotProfile

```rust
/// 一个 Bot 的身份档案（建档时一次性决定，之后不变）。
```

### `L175` — `struct BotProfile`

```rust
/// 随机名（[`BOT_NAMES`] 之一）。
```

### `L177` — `struct BotProfile`

```rust
/// 按难度档取的皮肤（[`SKIN_PER_TIER`]）。
```

### `L179` — `struct BotProfile`

```rust
/// 恒为 [`BOT_FACE`]。
```

### `L181` — `struct BotProfile`

```rust
/// 恒为 [`BOT_HAT`]。
```

### `L186–L189` — fn new(level: u32, name_index: u64) -> Self
- Scope: `impl BotProfile`

```rust
/// 照抄 `add_computer_player`：名字来自**随机数**，皮肤来自 `level`，
/// 脸/帽是常量。
///
/// `name_index` 就是那次取模之前的随机数，传进来便于复现与测试。
```

### `L200` — struct NewBot

```rust
/// `add_computer_player` 的五个实参。供固定姓名的对拍和数据构造使用。
```

### `L203` — `struct NewBot`

```rust
/// Bot 表的键，来自 BotAdded.player_id。
```

### `L205` — `struct NewBot`

```rust
/// 原始难度参数（= "最多跑几代"）。
```

### `L207` — `struct NewBot`

```rust
/// 精英数（`= 种群/5`）。
```

### `L209` — `struct NewBot`

```rust
/// 每槽个体数，恒为 5。
```

### `L211` — `struct NewBot`

```rust
/// 复杂度上限（`limit`）。
```

### `L216` — fn from_level(player_id: u32, level: u32) -> Self
- Scope: `impl NewBot`

```rust
/// 复刻调用点：`level` 进，其余两个表算出来（首参为该 Bot 的 `player_id`）。
```

### `L227` — fn with_params(
- Scope: `impl NewBot`

```rust
/// 使用显式五参数（对应原版 `add_computer_player(player_id, level, elite_count, 5, limit)`）构造。
```

### `L244` — fn tier(&self) -> u8
- Scope: `impl NewBot`

```rust
/// 档号。
```

### `L250` — enum BotEvent

```rust
/// 一条要广播出去的身份事件。
```

### `L253` — `enum BotEvent`

```rust
/// `name_request_event`（59）：`{ name, player_id }`。
```

### `L255` — `enum BotEvent`

```rust
/// `skin_graphics_request_event`（50）。
```

### `L260` — `enum BotEvent`

```rust
/// `face_graphics_request_event`（52）。
```

### `L265` — `enum BotEvent`

```rust
/// `hat_graphics_request_event`（54）。
```

### `L270` — `enum BotEvent`

```rust
/// `rank_request_event`（66）。
```

### `L275` — fn tag(&self) -> u64
- Scope: `impl BotEvent`

```rust
/// 线上 tag 字面量（判别值 | 最高位）。
```

### `L287` — fn discriminant(&self) -> u8
- Scope: `impl BotEvent`

```rust
/// 判别值（低 8 位）。
```

### `L293` — fn add_computer_player_events(player_id: u32, profile: &BotProfile) -> Vec<BotEvent>

```rust
/// 建档时要发的 5 条事件（顺序就是反编译里的发送顺序）。
```

### `L354` — struct SoldierBotData

```rust
/// hashbrown 桶的头 8 B 是士兵键及对齐。`+0x50` 对应此结构的 `+0x48`。
```

### `L364` — fn first(winner: Individual) -> Self
- Scope: `impl SoldierBotData`

```rust
/// 0x4787ed..0x478951。首次只保存首个体的克隆。
```

### `L373–L374` — fn update(&mut self, population: Vec<Individual>)
- Scope: `impl SoldierBotData`

```rust
/// 0x4789b3..0x478b26。按格式化文本比较。不同且有净命中、
/// 零障碍计数才清除，其他不同结果沿用旧标志。
```

### `L377–L378` — `impl SoldierBotData > fn update(&mut self, population: Vec<Individual>)`

```rust
// 0x4789b3 与 0x4789dc 各从下标 0 开始。此处重新打印新胜者，
// 0x478727 生成的那份仍归待发送的 FunctionUpdateRequest。
```

### `L391–L392` — struct ThreadData

```rust
/// Linux 的 3 是空槽判别值，1 是已创建的无界通道。使用 Option 表达，
/// 让线程所有权与能否继续思考保持一致。
```

### `L403` — fn worker_is_running(&self) -> bool
- Scope: `impl ThreadData`

```rust
/// 宿主卸载探针需要区分仍在运行的工作线程与尚未被 tick 取走的结果。
```

### `L409–L410` — impl Drop for ThreadData

```rust
// The embedding host must outlive work abandoned on disconnect, turn
// cancellation or entity removal. This adds no fields to the native layout.
```

### `L435–L436` — `impl BotParams > fn search(&self, mode: VarMode) -> Params`

```rust
// 0x438796..0x438810 → 0x47a3d3 / 0x47a41e。旧算法只收到 r9d，
// 0x51e2b3 用它直接比较候选序号。只有普通模式传入每槽个体数。
```

### `L509` — struct ComputerFunctionThread

```rust
/// `0x479d88` 移入线程的参数块，`0x438780` 解包后交给 `0x47a300`。
```

### `L526` — type Worker = Box<dyn FnMut(ComputerFunctionThread) -> Option<JoinHandle<()>>>

```rust
/// 允许对拍器在标准库 spawn 的边界留住发送端，稍后送回原版输入。
```

### `L569` — fn with_worker(
- Scope: `impl GraphwarComputerPlayerManager`

```rust
/// 回放只消费已录制的结果，仍须接收实体删除。
```

### `L625` — fn add_computer_player(
- Scope: `impl GraphwarComputerPlayerManager`

```rust
/// `0x478fc0`。`0x4790fe` 对 thread_rng 的一个 u64 取模。
```

### `L656` — fn handle_entity_removed_event(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarComputerPlayerManager`

```rust
/// 0x47a52e 检查 tag 14。0x47a5f8 对每个占用桶比较键，删除后继续扫描。
```

### `L672` — fn cancel_pending(&mut self)
- Scope: `impl GraphwarComputerPlayerManager`

```rust
/// 供客户端重连或返回准备界面时撤销对旧结果的接收。
```

### `L684` — fn handle_turn_info_event(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarComputerPlayerManager`

```rust
/// `0x479520`。其他玩家可以同时运算，同一玩家只有一个接收端。
```

### `L725` — `impl GraphwarComputerPlayerManager > fn turn_with_worker(`

```rust
// 0x51eb90 进入工作线程后才克隆表。事件线程只传递共享句柄。
```

### `L756` — fn start_turn(
- Scope: `impl GraphwarComputerPlayerManager`

```rust
/// `0x479bba..0x479da4`。只移走旧种群，比较文本需要保留 winner。
```

### `L785–L787` — fn computer_function_thread(
- Scope: `impl GraphwarComputerPlayerManager`

```rust
/// Linux 0x47a300、Android 0x4afef0。0x438780 解开 136 B 捕获块，
/// 0x438810 交给这个关联函数。next 和 now 提供随机流与单调钟。
/// 0x47a43b..0x47a4b0 发送失败时只析构返回的种群，不重试也不发事件。
```

### `L810` — `impl GraphwarComputerPlayerManager > fn computer_function_thread(`

```rust
// 0x47a388 / 0x47a393 构造与分支使用同一个模式字节。
```

### `L816` — inline: `let _ = sender.send(result);`

```rust
// 0x47a436，正常交付由下一次 handle_tick 取走
```

### `L819` — fn handle_tick(&mut self, _event: &GraphwarEvent)
- Scope: `impl GraphwarComputerPlayerManager`

```rust
/// `0x4785f0`。try_recv 返回 Err 时保留任务。成功时第一个体直接决定发送文本。
```

### `L829` — `impl GraphwarComputerPlayerManager > fn handle_tick(&mut self, _event: &GraphwarEvent)`

```rust
// 0x4786fb → 0x478e84。原版第 221 行在这里对首个体调用 unwrap。
```

### `L879–L880` — fn level_bounds_map_to_six_tiers()
- Scope: `mod tests`

```rust
/// `level` → 六档的**边界**逐个钉住：`0/3` 一档、`4/10` 一档、`11/25` 一档、
/// `26/100` 一档、`101/250` 一档、`251` 起一档。
```

### `L895` — `mod tests > fn level_bounds_map_to_six_tiers()`

```rust
// 阈值 = docs/13-ai.md §1 的"代数"列 + 1
```

### `L905` — fn elite_is_population_over_five()
- Scope: `mod tests`

```rust
/// 精英数 = `docs/13-ai.md` §1 的"种群"列 / 5，且第五条与第六条相同。
```

### `L925` — fn limit_matches_the_documented_column()
- Scope: `mod tests`

```rust
/// `limit` 六档 = `docs/13-ai.md` §1 的 `limit` 列（调用点直接读到的立即数）。
```

### `L937` — fn name_is_independent_of_level()
- Scope: `mod tests`

```rust
/// 名字池 6 项、与 `level` **无数据流**：同一个 level 换下标就换名字。
```

### `L953` — fn profile_events_cover_five_requests()
- Scope: `mod tests`

```rust
/// 建档会按顺序发 5 条 request；tag 的低 8 位就是判别值。
```

### `L1064` — fn subscription_names_and_lengths()
- Scope: `mod tests`

```rust
/// 订阅的三条事件，名字与长度对得上（长度就是 strlen）。
```

# Reverse-Engineering Annotations: `src/graphwar_game_server.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_game_server.rs`)
- **Current location**: `src/graphwar_game_server.rs`
- **Migrated comment lines**: 436 full-line comments (193 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L12`

```rust
//! 本机游戏服务端与测试用的单连接对局驱动。
//!
//! 〔观测〕客户端通过 [`GraphwarGameServer`] 启动 [`game_server_thread`]，
//! 取得实际绑定端口，再让本机玩家连接。工作线程装配 [`GameServerData`]，
//! 按帧推进连接、事件和控制命令。房间信息由 [`RoomInfoUpdate`] 在订阅回调内发布。
//! Linux `0x44f1f0`、`0x451f5b`、`0x452379` 与 Windows `0x170ae0` 等入口见
//! `docs/06-verification.md` §51、§130。
//!
//! [`run`]、[`serve_stream`] 和 [`serve_stream_logged`] 供测试和命令行调用。
//! 这一支用 [`Config`] 指定出场顺序，允许服务端为电脑玩家选函数并快速推进结算。
//! 这些便于复现实验的策略只适用于该驱动。原版房间的同步、轮转和电脑玩家行为
//! 分别追踪连接处理器、回合管理器和客户端的函数进化路径。
```

## Item & Inline Reverse-Engineering Comments

### `L40` — struct Config

```rust
/// 服务端可调项。
```

### `L46` — `struct Config`

```rust
/// 每队士兵数
```

### `L48–L49` — `struct Config`

```rust
/// 玩家出场顺序。**必须由调用方给**（`docs/47`：真游戏是 HashMap 迭代序，
/// 不可确定性复现）。留空 ⇒ 用玩家表的**构造顺序**（重建版自有规则，`docs/117` §5）。
```

### `L51–L52` — `struct Config`

```rust
/// 哪些玩家是**电脑玩家**（只有它们的回合跑 AI 进化）。默认空 = 没有电脑玩家：
/// 本 harness 的对面是一个人类测试客户端。
```

### `L54–L55` — `struct Config`

```rust
/// 电脑玩家难度档 1..=6（`docs/67` 的六档参数）。**默认 1 是重建版取值**：
/// `RoomState` 没有难度字段（`docs/117` §6）。
```

### `L57` — `struct Config`

```rust
/// AI 变量模式（`docs/94`）。**不**从 `room.function_mode` 推导（没有证据）。
```

### `L59–L60` — `struct Config`

```rust
/// 每回合进化的墙钟预算：`Some(25 s)` = 真游戏（`0x51b7cf`，`docs/93`）；
/// `None` = 不限时（测试用来保证可复现）。
```

### `L62` — `struct Config`

```rust
/// 进化种群的归属（`docs/98` §6-A **未定**，见 [`PopScope`]）。
```

### `L64–L65` — `struct Config`

```rust
/// 回合模式：`"SequentialTurns"`（默认，一回合一人一发）或
/// `"SimultaneousTurns"`（一回合每个存活玩家各一发、一次结算一次广播，`docs/141`）。
```

### `L67–L72` — `struct Config`

```rust
/// 同时回合制的**收集截止**（tick）。`None` = 不超时，只等"所有公告玩家都交了"。
///
/// ⚠️ **真值未知**：`EndOfTurnInfo.end_of_turn_tick` 在真回放里恒为 0
/// （`1793884702` 每回合都是 `{"end_of_turn_tick":0}`），而 60Hz tick 在回合开始时就
/// 已上万 —— 那个字段**不能**当截止用。真游戏靠什么超时（墙钟？tick？根本不超时）
/// 没有证据，这里只提供旋钮，不猜数值。
```

### `L88` — `impl Default for Config > fn default() -> Self`

```rust
// 25 s 上限**默认就接上**（此前 `evolve()` 传 `None`，上限实际没生效）。
```

### `L97–L106` — const FIRST_PLAYER_ID: i64 = 229

```rust
/// 本 harness 里**第一条连接**（= 那个真实客户端）拿到的 `player_id`。
///
/// 两处共用它，所以不可能出现"`PlayerInfo` 说 229、开局那批 `SoldierInfo` 说别的"：
/// * 开局造玩家槽时：`FIRST_PLAYER_ID + t`（`t` = 队伍下标，`docs/117`）；
/// * 收到 `NewPlayerRequest` 回 `PlayerInfo` 时（`docs/139` §4）。
///
/// 这是**重建版自有规则**（真游戏由服务端的玩家表分配，顺序不可复现，`docs/47`）；
/// 本 harness 只有一条连接，所以它就是第一个玩家槽。没有玩家槽的极端配置
/// （`per_team = 0`）下这条 `PlayerInfo` 指向一个不存在的玩家 —— 客户端会看到空战场，
/// 不会崩（`docs/139` §5 记为已知边界）。
```

### `L109–L112` — struct PlayerState

```rust
/// 一名士兵的**局面**（坐标 / 当前函数）。
///
/// 注意它**不持有**队伍：朝向由 `TurnManager::flip_for`（= 队伍，`docs/105`）给，
/// 队伍登记在 `Match::register_player` 那一侧，这里再存一份就是第二个真相源。
```

### `L121–L123`

```rust
// ---------------------------------------------------------------------------
// 回合观测日志（**不进协议**）
// ---------------------------------------------------------------------------
```

### `L125–L131` — struct TurnRecord

```rust
/// 一条"轮到谁"的记录。
///
/// 为什么需要它：AI 的产物在 2026-11 之前**一条都上不了线**（`token → 文本` 没实现），
/// 那时这条记录是"AI 真的为这个士兵跑过"的唯一可观测痕迹。现在 AI 的函数已经进了
/// 报文（`docs/127`），日志的价值变成**把"该发什么"和"发了什么"对上**：
/// `function_text` / `corrected` 与同一回合报文里的两条 `FunctionInfo` 逐字符相同
/// （端到端测试就是这么比的）。它**不进协议**。
```

### `L134` — `struct TurnRecord`

```rust
/// 本回合轮到哪个玩家。
```

### `L136–L137` — `struct TurnRecord`

```rust
/// 广播出去的 `soldier_id`。`None` = 本回合**没发** `TurnInfo`（被跳过）；
/// `Some(0)` = 发了 `TurnInfo{p, 0}`（全灭）。
```

### `L139` — `struct TurnRecord`

```rust
/// 没发的理由（只有 `soldier_id == None` 时有意义）。
```

### `L141` — `struct TurnRecord`

```rust
/// 本回合的开火方向（`docs/105`：由队伍决定）。
```

### `L143` — `struct TurnRecord`

```rust
/// AI 是否**真的**为这个士兵跑了一次进化。
```

### `L145` — `struct TurnRecord`

```rust
/// 进化后写进该士兵槽的 token 数（没进化 = 0）。
```

### `L147–L149` — `struct TurnRecord`

```rust
/// AI 这一回合说出的**函数文本**（`math_function::to_text`，`0x4ec160`）。没进化 = `None`。
///
/// 它必须与 `begin_next_turn` 那条 `FunctionInfo.function` 逐字符相同。
```

### `L151–L152` — `struct TurnRecord`

```rust
/// 同一回合的**修正后**文本（`f(x) ± c`，三位小数）。它必须与开火那一刻
/// `Match::fire` 发的那条 `FunctionInfo.corrected_function` 逐字符相同。
```

### `L159` — `impl TurnRecord > fn from_start(m: &Match, player_id: i64, st: &TurnStart) -> Self`

```rust
// AI 说话的唯一来源：本回合进化的 token（= 写进槽的那份）。
```

### `L161` — `impl TurnRecord > fn from_start(m: &Match, player_id: i64, st: &TurnStart) -> Self`

```rust
// 修正后的文本用**射手自己的位置与朝向**算，与 `Match::fire` 同一口径。
```

### `L183` — struct TurnLog

```rust
/// 一局的回合日志。
```

### `L190` — fn announced(&self) -> impl Iterator<Item = (i64, i64)> + '_
- Scope: `impl TurnLog`

```rust
/// 真的广播出去的 `(player_id, soldier_id)` 序列（`soldier_id` 可能是 0）。
```

### `L195` — fn evolved_soldiers(&self) -> Vec<i64>
- Scope: `impl TurnLog`

```rust
/// 只为这些士兵跑过进化（顺序即发生顺序，可能有重复——同一士兵第二次轮到会重算）。
```

### `L201–L214` — fn run(mut cfg: Config) -> std::io::Result<String>

```rust
/// 跑一局：接受一个客户端并服务到结束。
///
/// 返回实际监听的地址（`addr` 用 `:0` 时由系统分配）。
///
/// ## 关卡种子的**测试旋钮**（`docs/139` §6.4）
///
/// 离线 serve_match 的 Config::default 从系统取得种子。实机房间另见 ServerThreadConfig。
/// 对"用真服务端跑端到端"的自检来说这是骰子：偶发的一局里障碍会压住射手
/// （开局位置固定 `x = ±10`，生成器不看这两个点），那一发在任何采样下都在第一点被
/// 掩膜判停，用例就只能靠"换一局"重试。
///
/// 设 `GW2_MATCH_SEED=<u64>` 就把种子钉死，于是同一份布局可以反复复跑。
/// **不设时行为与以前完全一致**（仍然 `seed_from_os()`）；子进程继承父进程的环境，
/// 所以自检用 `OS.set_environment()` + `OS.create_process()` 就能用上它。
```

### `L219–L220` — `fn run(mut cfg: Config) -> std::io::Result<String>`

```rust
// 32 字节种子：前 8 字节是原值，接下来 8 字节是一个黄金比例混合，
// 只为让"相邻的 v"给出差别更大的流（挑种子好挑一点）。
```

### `L250` — inline: `return Ok(None);`

```rust
// 对端关闭
```

### `L260` — fn serve_stream(sock: &mut TcpStream, cfg: &Config) -> std::io::Result<()>

```rust
/// 在一个已建立的连接上跑完整流程（测试与 `run` 共用）。
```

### `L265` — fn serve_stream_logged(sock: &mut TcpStream, cfg: &Config) -> std::io::Result<TurnLog>

```rust
/// 同 [`serve_stream`]，但把回合日志交回来（端到端测试用它断言轮转与 AI）。
```

### `L270–L283` — fn advance(

```rust
/// 推进到"本回合的射手"。
///
/// `*at` 指向**刚刚打完**的那个玩家；本函数先自增再看，所以
/// `*at = order.len() - 1` 的初值会让第一回合落到 `order[0]`。
///
/// 三态怎么落地：
///
/// * `Some((p, s))`，`s != 0` → 停在这里，报文交回给调用方；
/// * `Some((p, 0))` → **仍然**把 `TurnInfo{p,0}` 的报文放进去（`0x463fd0` 观测），
///   但这回合不会有 `FunctionFire`，所以继续找下一位。真游戏靠哪一层推进
///   **未知**（`docs/98` §6-D），这里的"立刻推进"是**重建版自有规则**；
/// * `None`（`Skip`）→ 一条报文都不发，直接下一位。
///
/// 有界：最多试 `order.len()` 次，全都不行就返回 `current: None`（等于没人能开火）。
```

### `L299–L300` — `fn advance(`

```rust
// `timed_out = false`：**超时检测没有证据**，本服务端不实现它
// （`docs/117` §6；用户口述"超时 = 跳过该玩家"仍未独立验证）。
```

### `L309` — `fn advance(`

```rust
// 全灭：`TurnInfo{p,0}` 已经放进 messages，本回合没有开火，继续找。
```

### `L311` — `fn advance(`

```rust
// Skip：什么都没发，继续找。
```

### `L323–L325` — fn ai_text_of(m: Option<&Match>, player_id: i64, soldier_id: i64) -> Option<String>

```rust
/// 电脑玩家这一回合的 **AI 文本**（`docs/127`）；不是电脑玩家 / 还没登记 ⇒ `None`。
///
/// 人类玩家永远走 `None`：他们的函数来自 `FunctionUpdateRequest`，不替他们编。
```

### `L334–L336`

```rust
// ---------------------------------------------------------------------------
// 同时回合制（`docs/141`）：收集阶段
// ---------------------------------------------------------------------------
```

### `L338` — struct SimShot

```rust
/// 已经受理、**还没结算**的一发。收集阶段的唯一产物。
```

### `L348` — struct SimRound

```rust
/// 同时回合制的一局收集状态。
```

### `L350` — `struct SimRound`

```rust
/// 本回合每个能开火的玩家各一发（`graphwar_turn_manager::RoundCollection`，超时/攒齐由它判）。
```

### `L352–L356` — `struct SimRound`

```rust
/// `player_id -> 本回合公告给他的射手`（`TurnInfo.soldier_id`）。
///
/// 为什么不能从 `players` 里按 `player_id` 找：`players` 是**按士兵**建的表
/// （一名玩家 `per_team` 条），`find(pid)` 只会命中他的**第一个**士兵，
/// 而本回合的射手往往是第二个/第三个（`docs/139` §4.1 踩过同一个坑）。
```

### `L361` — fn should_resolve(&self, now_tick: i64) -> bool
- Scope: `impl SimRound`

```rust
/// 收集是否结束（攒齐 or 超时）。
```

### `L366` — fn submit(&mut self, player_id: i64, shot: SimShot) -> crate::graphwar_turn_manager::Submi...
- Scope: `impl SimRound`

```rust
/// 收一发，返回一声明给人看的处理结果（日志用）。
```

### `L372–L374` — fn start_sim_round(

```rust
/// 开一个同时回合：**全体玩家一次公告**，返回报文 + 收集器。
///
/// 公告顺序就是结算批的射击者顺序（`docs/141` §4，130/130 批），所以这里不做任何重排。
```

### `L409–L411` — fn fast_drive_execution(m: &mut Match, now_ms: i64) -> Vec<String>

```rust
/// Legacy single-connection harness fast-forward helper: step every integer tick
/// from execution tick through the scheduled deadline so exact death/hole buckets
/// commit before `end_turn()`, then advance `tick_base` to `deadline`.
```

### `L426–L430` — fn resolve_sim_round(

```rust
/// 结算一个同时回合：`fire_batch` → 逐 tick 交付精确执行桶 → `end_turn`，然后开下一回合。
///
/// 三段的分界就是 `docs/141` §1 的"结算 / 广播"：
/// `fire_batch` 一口气产出**整个结算批**（分组的前缀 + 按到达时刻排的死亡块 +
/// 每发一对 `FunctionActive`/`Explosion`），**不是**"一发一个完整窗口"。
```

### `L455` — `fn resolve_sim_round(`

```rust
// 结束：下一回合的收集器留空（调用方据 `EndingGame` 收工）。
```

### `L484` — inline: `let mut current: Option<(i64, i64)> = None;`

```rust
// (player_id, soldier_id)
```

### `L485–L487` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 同时回合制的收集状态（`docs/141`）。`Some` = 本回合正在攒提交，还没结算。
// 与 `current` 互斥：`SequentialTurns` 用 `current`（一次一个射手），
// `SimultaneousTurns` 用 `sim`（一次等全体）。
```

### `L489` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 玩家出场顺序 + 游标（`docs/47`：顺序由调用方给，不由本文件推导）。
```

### `L494–L495` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 这条连接自报的 `connection_id`（`NewPlayerRequest` 带来）。只用来回 `PlayerInfo`，
// 不参与任何对局状态 —— 缺省 228 是本 harness 在 `NewConnection` 里固定给的那个值。
```

### `L506–L515` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// ---- 「我是谁」（本项**只加**，`docs/33` §4 明确列的缺口）----
//
// 真客户端加入时发 `NewPlayerRequest{connection_id}`，服务端回
// `PlayerInfo{player_id, connection_id}`（抓包原文，`docs/24` §3）。
// 本 harness 只有**一条**连接、开局时也只造两队的第一个玩家槽，
// 所以这条连接拿到的就是 `FIRST_PLAYER_ID`（开局那批 `SoldierInfo`/`TeamInfo`
// 用的是同一个 id —— 两处共用一个常量，不可能是两个值）。
//
// 这样 `GwNetSession.my_player_id` 才有值；在那之前客户端只能退化成
// "按 `TurnInfo` 里的玩家假定"（`docs/134` §7.1，`docs/139` §4）。
```

### `L550–L552` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 士兵：两队对称站位（真实关卡是随机的，这里固定以便复现）。
// 每个玩家的士兵表按创建顺序累积 —— 这个顺序**原样**交给
// `Match::register_player`，不排序（`docs/98` §6-C 的未知不在这里替它决定）。
```

### `L611–L612` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 玩家出场顺序：配置给（`docs/47`）。留空 ⇒ 构造顺序，并在文档里声明
// 这是重建版自有规则；配置里出现没登记过的 id 时忽略它（不让它变成 Skip）。
```

### `L620` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 同名玩家只留第一次出现（`dedup()` 只去相邻重复，不够）。
```

### `L625` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 只建过 1/2 队（`docs/105` §4 没观测到 3 队）。
```

### `L636` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 第一回合：从 `order[len-1]` 出发 ⇒ advance 落到 `order[0]`。
```

### `L640` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 全体玩家一次公告 + 开一个收集器（`docs/141` §1）。
```

### `L660` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 一个能开火的玩家都没有 ⇒ 没人可等（同时回合制下看 `sim`，不看 `current`）。
```

### `L667–L673` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// ⚠️ 修 bug（`docs/139` §4.1）：`players` 是**按士兵**建的（一名玩家
// `per_team` 条），而 `find()` 只命中该玩家的**第一条**。开火那一步是按
// `soldier_id` 找 `PlayerState` 的（本回合的射手往往是第二、第三名士兵），
// 于是它读到的是**构造时的默认值** `"0.00"` —— 客户端提交的函数根本不生效。
// 默认值恰好也是 `"0.00"`，所以以前的端到端（只提交 `"0.00"`）看不出来。
// 现在把**该玩家的每一条**都写一遍：函数是"按玩家"提交的，按士兵各存一份
// 只是这一层的实现细节（`docs/139` §4.1 记了这条判断）。
```

### `L680` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 不在玩家表里（例如还没开局就提交）：行为与以前一致 —— 什么都不写。
```

### `L683–L686` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// `FunctionInfo.owner_id` 是 **soldier_id**（`AGENTS.md` 硬事实）。
// 抓包帧 135：`FunctionUpdateRequest{player_id:229}` 之后那条
// `FunctionInfo` 的 `owner_id` 是 **230**（该玩家本回合的射手）。
// ⇒ 本行此前发的是 `player_id`，是个 bug（`docs/127` §2.1 第 2 条）。
```

### `L689–L690` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 不在自己回合里提交：没有"当前的士兵"可指，退回 player_id 并把
// 这一条留成**未知**（抓包里没观测到这种时序）。
```

### `L693–L694` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 电脑玩家的函数由**服务端 AI** 决定（`docs/127` §5）：客户端交上来的
// `"0.00"` 不生效，回执照 AI 的文本发。
```

### `L702–L707` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// ---- 同时回合制：**收集阶段**（`docs/141` §1）----
//
// 与逐玩家路径的区别只有一条：不要求"轮到你"，只要求"你在本回合的公告名单里"。
// 收下之后**什么都不广播** —— 真回放里从提交到 `CalculatingResults`
// 之间没有任何服务端报文（`1793884702`：FunctionFire 在 9282 段之后，
// 结算批在 9282 tick 的 `CalculatingResults` 才出现）。
```

### `L710` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 射手是**公告给他的那一个**（不是他在 `players` 里的第一条）。
```

### `L720` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 位置以 `Match` 为准（它才是这场对局的真相源）。
```

### `L727` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 电脑玩家：AI 决定的函数（`docs/127` §5）。
```

### `L745` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 还没攒齐、也没超时：继续等，不回任何报文。
```

### `L755` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 不再受理任何提交；`sim` 保持 `None` 之外的旧值也无所谓 —— 循环退出。
```

### `L778–L779` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 朝向由**轮转层**给（Team1 → +x、Team2 → -x，`docs/105`）：
// "谁开火"和"朝哪边"因此只有一个来源，不再在本地按 `team` 重算。
```

### `L784–L787` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// **AI 真的打自己算出来的那个函数**（`docs/127` §5）：电脑玩家不看客户端交的
// 文本，用槽里的（= 本回合进化出来的）token 转成的文本开火。于是这条链闭环：
// 进化 → `to_text` → 提交时的 `FunctionInfo` → 用同一份文本开火 → 修正版
// `FunctionInfo`（`docs/117` §4 那条"文本仍来自客户端"的缺口在这里闭上）。
```

### `L802` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 下一位：走轮转（`docs/117` §2）。
```

### `L807` — `fn serve(sock: &mut TcpStream, cfg: &Config, addr: String) -> std::io::Result<(String, ...`

```rust
// 一个能开火的玩家都没有 ⇒ 无人可继续。
```

### `L818–L823`

```rust
// ---------------------------------------------------------------------------
// 7. 端口交接与线程生命周期。Linux 0x44f1f0..0x4500c0，详见 docs/06 §51。
//
// 原版用一条端口结果通道 + 一份 Option<u16> 缓存，取走接收端时写入 3。
// 这个函数体内没有 `panic::Location`，所以 527 分母一直看不见它。
// ---------------------------------------------------------------------------
```

### `L825–L828` — const PORT_FLAG_OFFSET: usize = 0x74

```rust
/// 端口缓存标志的偏移：`+0x74`（`u16`）。非 0 = 已经拿到端口。
///
/// 档位：**观测**（`0x482a70 ldrh w8,[x0,#0x74]` + `0x482a78 cbz w8`；
/// 命中后 `0x482b74 mov w9,#1 / 0x482b80 strh w9,[x19,#0x74]`）。
```

### `L831–L833` — const PORT_VALUE_OFFSET: usize = 0x76

```rust
/// 端口本体的偏移：`+0x76`（`u16`）。
///
/// 档位：**观测**（`0x482a80 ldrh w1,[x19,#0x76]`、`0x482b84 strh w8,[x19,#0x76]`）。
```

### `L836–L840` — const PORT_CHANNEL_OFFSET: usize = 0x20

```rust
/// 通道字段的偏移：`+0x20`（两个机器字）。
///
/// 档位：**观测**（`0x482a98 ldp x8,x9,[x19,#0x20]` 取出后交给
/// `0x482ad4 bl std::sync::mpmc::Receiver::recv`；`0x482aa0 mov w10,#3 / str x10,[x19,#0x20]`
/// 把第一个字改写成哨兵 **3**，下一轮 `0x482aa4 cmp x8,#3` 就认出"已经取过了"）。
```

### `L843–L845` — const PORT_CHANNEL_SENTINEL: usize = 3

```rust
/// 已经取过端口后写进通道第一个字的哨兵值：**3**。
///
/// 档位：**观测**（`0x482aa0 mov w10,#0x3` + `0x482aa4 cmp x8,#3`）。
```

### `L848–L852` — const SERVER_THREAD_DIED: &str = "Server thread died before reporting port."

```rust
/// 通道断开（服务器线程先死了）时打印的原话：**41 字节**。
///
/// 档位：**观测**（`0x482af4..0x482b08`：`alloc(0x29=41)` + `adrp 0x1a000 + #0xf9` =
/// `.rodata 0x1a00f9`，那条串正是 `"Server thread died before reporting port."`，
/// 长度 41 与 `mov w0,#0x29` 逐字相符）。
```

### `L855–L858` — const SERVER_BIND_FAILED_PREFIX: &str = "Server failed to bind: "

```rust
/// 绑定失败时 `format!` 的前缀（`arg` 部分由调用方的 `Display` 填）。
///
/// 档位：**观测**（`0x482bb4 adrp 0x17a000 + #0xe86` = `.rodata 0x17ae86`，
/// 经 `0x482bc8 bl alloc::fmt::format::format_inner` 展开；原文 `"Server failed to bind: "`）。
```

### `L861–L870` — const LOG_FMT_FILE_LINE: &str = "src/graphwar_game_server.rs:175"

```rust
/// 两条日志的共同格式串 —— 里面**写着源码文件名与行号**：
/// `src/graphwar_game_server.rs:175`。
///
/// 档位：**观测**（`0x482bf0 adrp 0x186000 + #0xa40` = `.rodata 0x186a40`，
/// 原文 `"[{level}] src/graphwar_game_server.rs:175 - {msg}\n"`；两段 padding 字节 0xc0/0x01
/// 是 Rust 格式化运行时的"参数序号"编码）。
///
/// ⚠️ 这是本模块**第一条非 `panic::Location` 的源码行号证据** —— 它证明原版这一行
/// 就在 `graphwar_game_server.rs:175` 附近，但因为不是 Location 结构体，
/// 不进 527 分母（`AGENTS.md` §0.2 的盲区）。
```

### `L873–L875` — const AUTO_THREAD_NAME: &str = "room-auto"

```rust
/// 未请求端口（自动分配端口）时，服务端线程的名字。
///
/// 档位：**观测**（arm64 `.rodata 0x1a013f` = `"room-auto"`，长度 9）。
```

### `L878–L880` — const THREAD_NAME_PREFIX: &str = "room-"

```rust
/// 已请求端口时，服务端线程名的前缀。
///
/// 档位：**观测**（arm64 `.rodata 0x18f34e` = `"room-"`；完整名 = 前缀 + 十进制端口）。
```

### `L883–L885` — const SPAWN_FAILED_MSG: &str = "Failed to spawn game server thread"

```rust
/// `Builder::spawn` 失败时 `.expect(...)` 的 panic 文案（34 字节）。
///
/// 档位：**观测**（arm64 `.rodata 0x1a0148` / x86 `0x1c0ebf`，长度立即数 34）。
```

### `L888–L892` — struct RxTxData(pub String)

```rust
/// 〔观测〕Android 0x433870 的 Channel<RxTxData> 与 Channel<String>
/// 共用析构。0x483534、0x483564 分别清理两条通道，0x482a20 和 0x482f04
/// 发送的命令占 24 B（容量、指针、字节长），后接 8 B 队列状态。
/// 〔推断〕两个方向暂用同一透明包装。符号合并使各方向的具体泛型实参、
/// 原始字段名仍不可辨。未观测到反向帧，不假设有独立的二进制变体。
```

### `L903–L906` — struct GraphwarGameServer

```rust
/// 〔观测〕Linux 0x44f560..0x44f6d1 / Android 0x482cc4。Backend +0x60 的
/// 128 B 本体。线程、端口结果和房间信息只在这里持有，三个 Option 通道
/// 在构造时均为空。Windows 0x170b3d..0x170b61 更新 +0x30 的房名，
/// Linux 0x521754..0x521766 按字节释放。字段名和反向通道元素类型仍属推断。
```

### `L912` — `struct GraphwarGameServer`

```rust
/// 最近一次 set_name 的输入。房间线程处理命令后才可能更新 room_info。
```

### `L925` — `impl GraphwarGameServer > fn new(requested_port: Option<u16>, check_single_connection: bool) -> Self`

```rust
// 0x44f5e2..0x44f62e。由 0x5060d0 / 0x46b210 将原版初值序列化核实。
```

### `L954` — fn start(&mut self, config: ServerThreadConfig)
- Scope: `impl GraphwarGameServer`

```rust
/// 0x44f990 / 0x483090。名称取请求端口，允许 None 与 Some(0) 走不同路径。
```

### `L961` — fn start_on(&mut self, run: impl FnOnce(ServerThreadChannels) + Send + 'static)
- Scope: `impl GraphwarGameServer`

```rust
/// 允许对拍时仅替换线程体。三对通道、两个 Arc 和线程名均走同一条路径。
```

### `L987` — fn set_name(&mut self, name: &str)
- Scope: `impl GraphwarGameServer`

```rust
/// Windows 0x170ae0。先保留整个字符串，即使发送端为空或接收端已经关闭。
```

### `L995` — fn reset_modes(&self)
- Scope: `impl GraphwarGameServer`

```rust
/// Windows 0x16f690。模式和默认名称由工作线程收到命令后重置。
```

### `L1002` — fn is_game_info_updated(&self) -> bool
- Scope: `impl GraphwarGameServer`

```rust
/// Windows 0x16fd90。只读更新标志。
```

### `L1007–L1008` — fn get_game_info(&self, keep_updated: bool) -> GameInfo
- Scope: `impl GraphwarGameServer`

```rust
/// Windows 0x16f7f0。0x16f846 第三个 ABI 实参为零时消费更新。
/// 读取期间持有两把锁，复制后依次释放标志和房间信息。
```

### `L1016` — inline: `drop(updated);`

```rust
// 0x16f8f6
```

### `L1017` — inline: `drop(info);`

```rust
// 0x16f918
```

### `L1021–L1022` — fn setup_level(&self, name: &str) -> bool
- Scope: `impl GraphwarGameServer`

```rust
/// 0x44f1f0 / 0x48297c / PE 0x16f730。原样传递关卡键，保留空串和前缀。
/// 返回值只给复原宿主报告发送状态，未见原版使用发送结果。
```

### `L1027–L1028` — fn get_server_port(&mut self) -> Option<u16>
- Scope: `impl GraphwarGameServer`

```rust
/// 0x44f2b0 / 0x482a5c。先检查缓存，再取走接收端。包含错误和断线在内
/// 只阻塞接收一次。成功缓存 Some(0) 也必须命中，不能用端口零代替 None。
```

### `L1041–L1042` — fn stop(&mut self)
- Scope: `impl GraphwarGameServer`

```rust
/// 0x44f750 / 0x482e74。先 take 句柄。无 sender 时直接释放句柄，
/// 有 sender 时即使发送失败也 join。工作线程异常只记录日志。
```

### `L1054–L1068`

```rust
// ---------------------------------------------------------------------------
// 8. 房间信息整播（F3：闭包 0x44e8f0 / arm64 0x4820a8）
// ---------------------------------------------------------------------------
//
// 原版 `GameServerData::subscribe_to_room_info_updates` 的父函数**没有独立边界**：
//
// * x86：`0x44e8f0` 只被一个 vtable shim `0x45df60` 直接调用；`0x45df60` 是
//   `FnOnce::call_once` 的 shim，父函数体被内联进 `game_server_thread` 大构造函数。
// * arm64：`.symtab` 只有 `...subscribe_to_room_info_updates::_{{closure}}`
//   （`0x4820a8`，`0x8d4` 字节），没有父函数符号；父同样是内联体。
//
// 父在 arm64 `0x484624..0x484a3c` 有 **9 条** `GraphwarEventHandler::subscribe_to_event`
// （`0x486bc8`）调用，事件名与长度逐条可读（见 [`ROOM_INFO_UPDATE_EVENTS`]）；
// x86 的同一段在 `0x451560..0x451913`，9 条事件名在 `.rodata 0x1c0d84..0x1c0e35`。
// ⇒ **父函数源码级存在（`观测`）**，只是两个 build 都把它内联掉了。
```

### `L1070–L1072` — const ROOM_INFO_UPDATE_CLOSURE_X86: u64 = 0x44e8f0

```rust
/// 闭包在 x86（Steam 2026-08-28 构建）的入口：`0x44e8f0`，`0x8f9` 字节。
///
/// 档位：**观测**（`addr_probe.py dis 0x44e8f0`；FDE `0x44e8f0..0x44f1e9`）。
```

### `L1075–L1079` — const ROOM_INFO_UPDATE_CLOSURE_ARM64: u64 = 0x4820a8

```rust
/// 闭包在 Android ARM64 2.0.60 的入口：`0x4820a8`，`0x8d4` = 2,260 字节。
///
/// 档位：**观测**（arm64 `.symtab` 的
/// `graphwarrust::graphwar_game_server::GameServerData::subscribe_to_room_info_updates::{{closure}}`；
/// `llvm-objdump --start-address=0x4820a8 --stop-address=0x48297c`）。
```

### `L1082–L1084` — const ROOM_INFO_UPDATE_CLOSURE_X86_SIZE: usize = 0x8f9

```rust
/// 闭包在 x86 的字节数（FDE 区间长度）。
///
/// 档位：**观测**（`0x44e8f0..0x44f1e9`，`fixtures/f3_heavy3_list.tsv` 同值）。
```

### `L1087–L1089` — const ROOM_INFO_UPDATE_CLOSURE_ARM64_SIZE: usize = 0x8d4

```rust
/// 闭包在 arm64 的字节数（`st_size`）。
///
/// 档位：**观测**（`fixtures/denom_outside.tsv` 的 `0x4820a8` 行：`2260 = 0x8d4`）。
```

### `L1092–L1096` — const ROOM_INFO_LOCAL_ADDR: &str = "::1"

```rust
/// 闭包拼 `address` 时解析的字面量：**`::1`**（3 字节）。
///
/// 档位：**逐位**（x86 `0x44ec0d lea rsi,[rip-0x28dddf]` → `.rodata 0x1c0e35`；
/// arm64 `0x482370 adrp 0x1a0000 + add #0xb5` → `.rodata 0x1a00b5`；两侧同一段字面量池、
/// 同一相对位置）。`IpAddr::from_str` 之后与端口拼成 `[::1]:<port>`。
```

### `L1099–L1108` — const ROOM_INFO_UPDATE_EVENTS: [&str; 9] = [

```rust
/// 父函数注册的 **9 条**事件名（顺序 = 注册顺序，`观测`）。
///
/// 档位：**观测**（arm64 `0x484624..0x484a3c` 的 `adrp 0x1a0000 + add #imm` 与
/// `mov w2,#len`；x86 `0x451560..0x451913` 的 `lea rsi`/`mov edx`。两侧 9 条同序）。
///
/// 闭包体读的 5 个管理器正好覆盖这 9 条事件的信息来源：
/// `game_name`/`game_state`/`lock` → `GraphwarGameStateManager`；
/// `player` → `GraphwarPlayerManager`；`axis`/`function`/`time` → `GraphwarModeManager`；
/// `turn` → `GraphwarTurnManager`；第 5 个 `get_module` 取
/// `GraphwarServerConnectionHandler`（对象 `+0x94` 的本地端口，会写进 `GameInfo.address`）。
```

### `L1121–L1122` — struct GameServerData

```rust
/// 〔观测〕Linux 0x451981..0x451a1a 的 120 B 局部对象。三个房间信息捕获物
/// 在本体内依次为容器、共享 GameInfo 和更新标志。0x4514bb 组装闭包时交换后两项。
```

### `L1139–L1142` — fn new(
- Scope: `impl GameServerData`

```rust
/// 用三个句柄建一个 `GameServerData`。
///
/// **构造函数本身没有独立符号**（原版 `new` 内联在 `game_server_thread` 里）；
/// 这里只构造队列与局部字段。随后 [`Self::assemble`] 填充容器并登记回调。
```

### `L1168` — fn assemble<L: ServerListener>(
- Scope: `impl GameServerData`

```rust
/// Linux 0x4500c0..0x451a72。按构造顺序逐项注册，最后登记九个房间信息回调。
```

### `L1272` — fn subscribe_to_room_info_updates(&mut self) -> RoomInfoUpdate
- Scope: `impl GameServerData`

```rust
/// 0x45157b..0x451913。每项各持三个句柄，按实际派发时刻重读所有字段。
```

### `L1290` — fn room_info_subscriber_count(&self, name: &str) -> usize
- Scope: `impl GameServerData`

```rust
/// 某个房间信息事件上挂了几个订阅者（验收用；原版没有这个 getter）。
```

### `L1296–L1314` — struct RoomInfoUpdate

```rust
/// 闭包 `GameServerData::subscribe_to_room_info_updates::{{closure}}` 的替身。
///
/// 闭包 `+0x00` / `+0x08` / `+0x10` 分别来自 [`GameServerData`] 的 `+0x58` / `+0x68` / `+0x60`。
/// [`Self::call`] 是闭包体，逐字段对齐 `0x44e8f0` / `0x4820a8`。
///
/// # 闭包体读到的 5 个管理器（`观测`）
///
/// | # | `get_module` x86 | arm64 | 管理器 | 读的字段 |
/// |---|---|---|---|---|
/// | 1 | `0x46be70` | `0x4a0094` | `GraphwarGameStateManager` | 房名 `+0x20/+0x28`、锁位 `+0x136`、`game_state` `+0x138` |
/// | 2 | `0x46a490` | `0x4a0244` | `GraphwarPlayerManager` | 玩家数 `u32 +0x48` |
/// | 3 | `0x46b2f0` | `0x4a1ef4` | `GraphwarServerConnectionHandler` | 本地端口 `u16 +0x94` |
/// | 4 | `0x46abc0` | `0x4a0754` | `GraphwarModeManager` | `time_mode +0x30`、`axis_mode +0x31`、`function_mode +0x32` |
/// | 5 | `0x46b740` | `0x49fd34` | `GraphwarTurnManager` | `get_turn_mode()`（x86 `0x462c10`） |
///
/// 第 3 个的类型名是**推断**：`get_module` 的泛型实例名只带 hash；判据是
/// ① 它只被 `GameServerData` 的闭包/父构造函数调用（`callers` 4 处）；
/// ② 读 `+0x94` 的 `u16`；③ 对应 `Rc::drop_slow` 在 `+0x90` 上 `close(fd)`
/// 并遍历 40 字节表项逐条 `close`（arm64 `0x41a2dc`）⇒ 服务端连接管理器。
```

### `L1323` — fn event_names(&self) -> &'static [&'static str]
- Scope: `impl RoomInfoUpdate`

```rust
/// 这份闭包替身被注册到哪 9 个事件上（顺序 = 原版注册顺序）。
```

### `L1328–L1345` — fn call(&self)
- Scope: `impl RoomInfoUpdate`

```rust
/// 闭包体：从 5 个管理器快照整播一次 `GameInfo`。
///
/// 字段对应（x86 写点 → [`GameInfo`] 字段）：
///
/// ```text
/// 0x44ebeb..0x44ec01  room_name            ← GameStateManager（克隆 String）
/// 0x44ec09            current_player_count ← PlayerManager.len()（u32）
/// 0x44ec76..0x44ec95  address              ← IpAddr::from_str("::1") + ServerConnectionHandler 端口
/// 0x44ecab            time_mode            ← ModeManager +0x30
/// 0x44ecb0            axis_mode            ← ModeManager +0x31
/// 0x44ecb4            function_mode        ← ModeManager +0x32
/// 0x44ecbd            turn_mode            ← TurnManager::get_turn_mode()
/// 0x44ecc6            locked               ← GameStateManager +0x136
/// 0x44ecb8/0x44ecc1   game_state           ← GameStateManager +0x138
/// ```
///
/// 直接读取数据区 `+0x120` 的 `GameState` 判别值。
///
```

### `L1386–L1387` — `impl RoomInfoUpdate > fn call_for<L: ServerListener>(&self)`

```rust
// Linux 0x44eb52..0x44ed0d。与 get_game_info 以相同顺序加锁。
// 写完房间快照再释放标志，防止读者消费更新却拿到旧房间。
```

### `L1391` — `impl RoomInfoUpdate > fn call_for<L: ServerListener>(&self)`

```rust
// `IpAddr::from_str("::1")` + 端口 ⇒ `[::1]:<port>`。
```

### `L1405` — inline: `drop(info);`

```rust
// 0x44ece9
```

### `L1406` — inline: `drop(updated);`

```rust
// 0x44ed0d
```

### `L1410–L1412`

```rust
// ---------------------------------------------------------------------------
// 9. 内嵌服务端主线程（`game_server_thread` 20-manager 60 Hz 事件循环）
// ---------------------------------------------------------------------------
```

### `L1414` — const SERVER_STOP_CMD: &str = "stop"

```rust
/// 控制通道停止命令字面量（长度 4，三平台一致，证据档：**逐位**）。
```

### `L1416` — const SERVER_RESET_MODES_CMD: &str = "reset_modes"

```rust
/// 控制通道模式复位命令字面量（长度 11，三平台一致，证据档：**逐位**）。
```

### `L1418` — const SERVER_LEVEL_PREFIX: &str = "level_"

```rust
/// 控制通道战役关卡命令前缀（长度 6，匹配 `level_0`..`level_20`，证据档：**逐位**）。
```

### `L1420` — const SERVER_NAME_PREFIX: &str = "name_"

```rust
/// 控制通道房名修改命令前缀（长度 5，证据档：**逐位**）。
```

### `L1422` — const SERVER_DEFAULT_BIND_ADDR: &str = "[::]:0"

```rust
/// 服务端默认监听地址（IPv6 任意地址 + 系统自动分配端口，证据档：**观测**）。
```

### `L1424` — const SERVER_STOP_LOG_MSG: &str =

```rust
/// 正常退出日志原文（65 字节，Android/Linux/Windows `.rodata` 一致，证据档：**逐位**）。
```

### `L1427` — const SERVER_JOIN_FAILED_MSG: &str = "Failed to join server thread."

```rust
/// `GraphwarGameServer::stop` 线程 join 失败日志原文（29 字节，证据档：**逐位**）。
```

### `L1429` — const SERVER_NONBLOCKING_ERR_MSG: &str = "Cannot set server tcp stream non-blocking"

```rust
/// 服务端设置非阻塞监听失败时的文案（对比客户端的 `tpc` 拼写错，服务端拼写正确，证据档：**观测**）。
```

### `L1431` — const SERVER_PERIODIC_TICK_MODULO: u32 = 300

```rust
/// 主循环周期性维护的 tick 模数（300 tick = 60 Hz 下 5 秒，三平台魔数除法一致，证据档：**逐位**）。
```

### `L1433` — const SERVER_MANAGER_COUNT: usize = 20

```rust
/// `game_server_thread` 装配进 `GraphwarModuleContainer` 的管理器总数（证据档：**观测**）。
```

### `L1436` — const SERVER_MANAGER_NAMES: [&str; SERVER_MANAGER_COUNT] = [

```rust
/// 原版 `game_server_thread` 逐一构造并装入 `GraphwarModuleContainer` 的 20 个管理器顺序（证据档：**观测**）。
```

### `L1460` — struct ServerThreadConfig

```rust
/// `game_server_thread` 的启动配置。
```

### `L1463` — `struct ServerThreadConfig`

```rust
/// 监听地址（原版默认 `"[::]:0"`；支持指定端口或 `"127.0.0.1:0"`）。
```

### `L1465` — `struct ServerThreadConfig`

```rust
/// 第 7 槽的初始房间名。`reset_modes` 恢复最近的 `name_` 值，未设置时为空。
```

### `L1467` — `struct ServerThreadConfig`

```rust
/// None 使用服务线程的 ThreadRng。Some 为测试指定固定流，允许全零种子。
```

### `L1469–L1470` — `struct ServerThreadConfig`

```rust
/// 若为 `true`，测试时钟交替给出到期与空闲两次读数，跳过实际休眠。
/// 若为 `false`，按原版 60 Hz 实时单调时钟驱动。
```

### `L1472` — `struct ServerThreadConfig`

```rust
/// 可选 tick 上限：达到该 tick 计数后自动结束循环（`None` 表示一直运行直至收到 `"stop"`）。
```

### `L1474` — `struct ServerThreadConfig`

```rust
/// 仅用于限制探针的休眠时间。原版按第二次读钟的余量完整休眠，默认 0 表示不限制。
```

### `L1491–L1492` — struct ServerThreadChannels

```rust
/// 〔观测〕0x44f990 中传给 0x438830 的 72 B 捕获区。三个指针对分别
/// 对应服务端对象 +0x20、+0x00、+0x10 的另一端。反向通道的实际载荷未知。
```

### `L1504` — struct ServerThreadSummary

```rust
/// `game_server_thread` 退出时返回的运行摘要（便于主线程与外部真值测试校验）。
```

### `L1507` — `struct ServerThreadSummary`

```rust
/// 实际绑定的监听端口（绑定失败时为 `None`）。
```

### `L1509` — `struct ServerThreadSummary`

```rust
/// 实际绑定的套接字地址。
```

### `L1511` — `struct ServerThreadSummary`

```rust
/// 装配到 `GraphwarModuleContainer` 中的管理器数量（正常路径恒为 20）。
```

### `L1513` — `struct ServerThreadSummary`

```rust
/// `GameServerData::subscribe_to_room_info_updates` 注册的事件数（恒为 9）。
```

### `L1515` — `struct ServerThreadSummary`

```rust
/// 执行的总 tick 数。
```

### `L1517` — `struct ServerThreadSummary`

```rust
/// 命中 `current_tick % 300 == 0` 周期检查的次数。
```

### `L1519` — `struct ServerThreadSummary`

```rust
/// 已处理的控制命令（按执行顺序）。
```

### `L1521` — `struct ServerThreadSummary`

```rust
/// 最后一次成功加载的关卡名（若有）。
```

### `L1523` — `struct ServerThreadSummary`

```rust
/// 退出前执行的 `remove_all_players` 移除玩家计数。
```

### `L1525` — `struct ServerThreadSummary`

```rust
/// 已接受的 TCP 连接数。
```

### `L1527` — `struct ServerThreadSummary`

```rust
/// 正常停机日志文案（匹配 `SERVER_STOP_LOG_MSG`）。
```

### `L1529` — `struct ServerThreadSummary`

```rust
/// 退出时的 `GameInfo` 快照。
```

### `L1533–L1537` — fn game_server_thread(

```rust
/// 原版 `graphwar_game_server::game_server_thread`（独立自由函数，三平台反汇编恢复）。
///
/// 〔观测〕Linux 0x4500c0。端口上报后启动时钟循环，订阅者在 Tick 出队时读写网络。
/// 未到期才读取控制命令并再次查时钟。停机时先写日志，再清理玩家和剩余事件。
/// 逐次时钟读数、两条事件泵路径和参考运行见 docs/06 §38。
```

### `L1545` — fn game_server_thread_with<L: ServerListener>(

```rust
/// 对拍只替换 bind 边界。保留监听地址选择、端口回报、主循环和收尾。
```

### `L1556` — `fn game_server_thread_with<L: ServerListener>(`

```rust
// 0x450599..0x4506f6。错误原样走端口通道，日志前缀属于接收端。
```

### `L1594–L1595` — fn game_server_thread_on<L: ServerListener>(

```rust
/// 端口与时钟可由测试替换。这里和 `handle_server_control_command` 在原版都属于
/// 0x4500c0 的同一函数体。已绑定 TCP 监听器和脚本流共用下面的循环。
```

### `L1620` — `fn game_server_thread_on<L: ServerListener>(`

```rust
// 初始名字在第 7 槽。GameServerData +0 在收到 name_ 之前仍是空串。
```

### `L1624` — `fn game_server_thread_on<L: ServerListener>(`

```rust
// 0x451a99。Setup 已排队，此时尚未派发。
```

### `L1634` — `fn game_server_thread_on<L: ServerListener>(`

```rust
// 0x451ba3..0x451bd3。两次独占借用之间释放时钟，错过多拍时回到循环顶部。
```

### `L1640` — `fn game_server_thread_on<L: ServerListener>(`

```rust
// 0x451be5..0x451c4c 在事件派发后重新读时钟。0x45250c 先读玩家数。
```

### `L1647` — `fn game_server_thread_on<L: ServerListener>(`

```rust
// 0x45258a、0x4525c6 只取得并检查借用，未触发房间信息回调。
```

### `L1655` — `fn game_server_thread_on<L: ServerListener>(`

```rust
// 0x451c95..0x45246a。stop 仅清 running，仍读到通道暂空。
```

### `L1661–L1662` — `fn game_server_thread_on<L: ServerListener>(`

```rust
// 宿主回收保护。替换对象时句柄被释放，避免留下无人可停的监听器。
// 0x3faf60 将断开和暂空合并，原版此时的后续清理时机未知。
```

### `L1670` — `fn game_server_thread_on<L: ServerListener>(`

```rust
// 0x4524da..0x4524f0。此处不处理队列。恰好到点仍调用 sleep(0)。
```

### `L1686` — `fn game_server_thread_on<L: ServerListener>(`

```rust
// 0x45271a 先记录停止消息，0x45278e 移除玩家，0x45279b 最后泵一次。
```

### `L1730` — `fn handle_server_control_command<L: ServerListener>(`

```rust
// 0x452379..0x452419。首个占用桶的连接，0x499afe 还要求该连接已有玩家。
```

### `L1759` — `fn handle_server_control_command<L: ServerListener>(`

```rust
// 0x451f5b 只清 RcInner +0x58 的四字节计数，保留已累计的 Duration。
```

### `L1772` — fn thread_name_matches_the_rodata_literals()
- Scope: `mod f3_start_tests`

```rust
/// 线程名与 `.rodata` 字面量：`Some(id)` ⇒ `room-{id}`；`None` ⇒ `room-auto`。
```

### `L1778` — `mod f3_start_tests > fn thread_name_matches_the_rodata_literals()`

```rust
// 长度自校验：9 / 34（见两个常量的文档）。
```

### `L1806` — struct Fixture
- Scope: `mod f3_room_info_update_tests`

```rust
/// 使用完整服务器容器，在连接管理器里设置本地端口，并直接调用更新闭包。
```

### `L1876–L1877` — fn closure_syncs_all_nine_game_info_fields_from_manager_snapshots()
- Scope: `mod f3_room_info_update_tests`

```rust
/// 闭包体把 `GameInfo` 的 **9 个字段**逐项写成管理器快照：
/// `::1` 地址、房名、锁位、玩家数、`game_state`、四项模式。
```

### `L1895` — `mod f3_room_info_update_tests > fn closure_syncs_all_nine_game_info_fields_from_manager_snapshots()`

```rust
// 捕获 `+0x08` 的"有更新"字节：每次整播都置 1。
```

### `L1899` — fn second_trigger_overwrites_the_whole_game_info()
- Scope: `mod f3_room_info_update_tests`

```rust
/// 管理器状态改了之后再触发一次，`GameInfo` **整份覆盖**（不是只改变化的字段）。
```

### `L1906` — `mod f3_room_info_update_tests > fn second_trigger_overwrites_the_whole_game_info()`

```rust
// ① 改 4 个管理器。
```

### `L1926` — `mod f3_room_info_update_tests > fn second_trigger_overwrites_the_whole_game_info()`

```rust
// ② 连接管理器提供新端口，共享更新位从 false 起步。
```

### `L1932` — `mod f3_room_info_update_tests > fn second_trigger_overwrites_the_whole_game_info()`

```rust
// ③ 第二次触发。
```

### `L1950` — fn subscription_registers_the_nine_observed_events_in_order()
- Scope: `mod f3_room_info_update_tests`

```rust
/// 9 条事件名逐条登记（与 arm64 `0x484624..0x484a3c` / x86 `0x451560..0x451913` 同序）。
```

### `L1963` — `mod f3_room_info_update_tests > fn subscription_registers_the_nine_observed_events_in_order()`

```rust
// 事件名长度 = 反汇编里 `mov w2,#imm` / `mov edx,imm` 的立即数。
```

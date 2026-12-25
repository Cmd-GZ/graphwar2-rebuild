# 12 · 随机源与两类非确定性

本文说明游戏内部随机数的来源、可观测性，以及为什么某些行为在原理上不可跨进程复现。关卡障碍的具体生成公式见 [11-levelgen.md](11-levelgen.md)。

## 1. 两类非确定性总览

原版游戏存在两条相互独立的随机熵流，分工清晰（观测）：

| 类别 | 熵源与机制 | 影响的玩法/协议输出 | 可复现性 |
|---|---|---|---|
| **A 类（顺序熵，可钉死）** | Rust 标准库 `HashMap` 的 `RandomState`（SipHash-1-3），每线程经 `getrandom(16)` 播种，每新建一个 map 将 `k0` 加一 | 洗牌前的玩家列表、每位玩家的士兵列表、同时回合的广播次序、开局全量同步批（13 类消息，占全局部报约 45%）与外观回复的遍历顺序 | 已知哈希键、建表序号与增删历史后可复核指定表的遍历次序 |
| **B 类（内容熵，ChaCha 流）** | `rand_chacha`（线程局部 `thread_rng()`），初始化时取 32 字节，按 64 KiB 换种 | 开局玩家洗牌和旋转、关卡障碍数量/坐标/半径、玩家配色起点、Bot 名字、士兵初始坐标、AI 进化函数 | 须固定随机流位置、换种输入与取数顺序，跨线程还要区分各自的流 |

此外，墙钟类字段（`current_tick`、`end_of_turn_tick`、`active_tick`、`start_tick`）与 AI 25 s 墙钟截断本质受宿主机时钟影响，即使同时固定两类熵源也仍存在 1–26 tick 差异。

## 2. ChaCha 线程流的初始化与换种

〔观测〕Linux 2.0.60 的 `0x750180` 取得当前线程的随机源，首次走 `0x74fc20`。后者在 `0x74fc6d` 调 `0x7527f0`。探针记录 Linux 系统调用 318，先以长度 0 检查可用性，再取 32 字节，返回点分别为 `0x75306a` 和 `0x75301b`。首次取随机字前，这 32 字节就已经按原顺序放在流的 `+0x110`。〔逐位〕每次至多给 7 字节时，请求长度依次为 32、25、18、11、4，拼出的密钥和完整读取相同。两种情况下输出的抽样字和全程指纹均一致。

〔观测〕`0x47f700` 的首参指向缓冲区起点，前 256 字节能容纳 64 个 `u32`。索引在 `+0x100`，初值 64 表示耗尽。计数器和剩余换种字节数在 `+0x130`、`+0x148`。每次 `0x751610` 填充四块，计数器加 4，字节预算减 256。索引 63 时取 `u64`，低 32 位来自旧缓冲最后一字，高 32 位来自新缓冲第一字。用尽 64 KiB 后再填充，`0x750270` 重新请求 32 字节，计数器从 0 重新开始。即使正好跨换种边界，拼接顺序也相同。

〔观测〕另一条路径是 `0x9ba798 → 0x907bc0`。它在 `0x907bd3` 单独指定 16 字节并把结果分两半返回，见 `0x3c53e4` 的线程哈希键初始化。`0x907c66` 是这一路取熵调用的返回点。旧版记录的三次 16 字节读取和首次取数前的全零缓冲都不能说明 ChaCha 密钥需要派生。复核命令与边界见[线程随机流和重开](06-verification.md#98-线程随机流和重开)。

## 3. HashMap 迭代序与出场顺序实证

早期抓包（`re/tools/capture_hashmap_order.js`）将约 45% 的协议消息归为受表遍历顺序影响的批次〔观测〕。开局还会消耗独立的随机字流，下面分开记录。

1. **受影响的 13 类全量重发批**：`TeamInfo`、`ColorInfo`、`SkinGraphicsInfo`、`FaceGraphicsInfo`、`HatGraphicsInfo`、`NameInfo`、`RankInfo`、`PlayerInfo`、`SoldierInfo`、`PosInfo`、`LifeInfo`、`FunctionInfo`、`EntityEffectInfo`，以及加入时的外观回复。同一批内两次 `PosInfo` 遍历顺序不同，印证每个 `HashMap` 实例各有独立的 `RandomState` 键。
2. **不受影响的顺序**：实体首次创建批（`PlayerInfo` → `SoldierInfo`）严格按加入顺序发出；跨 12 次运行完全一致。
3. **双熵钉死实验（观测）**：
   - 仅钉住 `getrandom(16)` 哈希种子（种子 A 与种子 B 各多轮运行）：`SoldierInfo` 顺序在同一组种子内 100% 相同（A 组恒为 `230,234,231,233`，B 组恒为 `230,233,231,234`），换种子即换顺序；此时内容字段（障碍、颜色、坐标、AI 函数）仍随 ChaCha 变化。
   - 同时钉住哈希种子与 32 字节 ChaCha 种子（`syscall(318)`）：两次独立进程全量报文按到达序比对达 **345 / 370 帧逐字节相同**（另一组种子为 **351 / 372 帧**），43 / 48 类消息的内容与顺序全同，剩余 5 类差异全部集中在墙钟 tick 字段（`EndOfTurnInfo`、`TickReply`、`FunctionActive`、`LifeQueuedDeath`、`EffectInfo.start_tick`）。

早期 10 局出场顺序与 6 局随机流缺少可入库的原始记录。以上数字只作历史观测，未用作下面的开局判断。

### 3.1 给定桶序时的开局随机数消耗

〔观测〕Linux `0x46f690` 取玩家表的键。`0x46fa7e` 调 `0x483290` 完成倒序洗牌，再按两队交替抽取玩家。`0x46fda3` 调 `0x47f700` 取得一个 `u64`，用高 53 位产生旋转量。两步消耗同一线程随机源，单位名单的收集不再洗牌。

| 阶段 | 计算 | 消耗 |
|---|---|---|
| 还有 `n` 人待洗，`n > 1` | 令 `p = u64(word) × n`，若低 32 位大于 `(n << leading_zeros(n)) - 1` 就重取，否则用高 32 位与下标 `n - 1` 交换 | 每次尝试一个 `u32` |
| 旋转长度为 `N` 的交替表 | `r = lo + hi × 2^32`，向左旋转 `floor((r >> 11) × 2^-53 × N)` 格 | 一个 `u64`，占两个 `u32`，零人或一人仍消耗 |

〔观测〕[开局夹具](../fixtures/turn_start_truth.jsonl) 最后两行将两张表、输入顺序 `[7,4]`、洗牌结果 `[4,7]` 和两名士兵全部固定。仅将第三个随机字从 `0` 改成 `0x80000000`，旋转量即从 0 变为 1。新局玩家游标先递增，首条 `TurnInfo` 因此从 `(7,570)` 变成 `(4,540)`。这说明仅固定哈希键不足以复现首位玩家。

〔观测〕[14 组固定输入](../fixtures/turn_shuffle_truth.jsonl)中，每次开局到回合初始化时均取两次线程随机句柄。第一次在锁外洗牌，可能重抽。七人样本的六次交换用了 13 个字。第二次持锁取得旋转量。四人同序样本的随机数从略小于 0.5 增至 0.5，旋转量由 1 变 2。两个句柄引用同一条流，单人局洗牌不耗字。见[开局如何使用线程随机数生成器](06-verification.md#219-开局如何使用线程随机数生成器)。

〔观测〕两组三人局在洗牌和旋转阶段消耗相同的四个随机字，首轮仍可能是不同玩家。差异已经出现在取键时，同队玩家 92 和 98 的先后顺序因此不同。见[断线与开局对照](06-verification.md#220-名单变化与开局请求的先后)。

### 3.2 重复订阅如何影响开局

〔观测〕事件处理器每次订阅时会新建一张默认回调表，已有同名订阅时也会构造再丢掉。这一步会改变后续表的创建序号。实测本机房间里，前 44 条订阅各不相同。玩家管理器追加两条重复订阅，再创建士兵管理器。漏掉这两次构造，士兵表的序号就发生了偏移。订阅编号仍全部相同。

〔观测〕Linux 固定两路开局输入，按房间和士兵 ID 比较。旧版实测的 16 间房中，有 15 间的同 ID 士兵坐标与原版不同，见[重复订阅与开局顺序](06-verification.md#200-重复订阅与开局顺序)。改回每次都构造后，这 16 间房中的士兵、位置、回合通知与原版相符。后续全量建表次序审计见下文 3.3 节与[验证 §225](06-verification.md#225-业务-hashmap-构造次序与生命周期对照)。

### 3.3 业务容器构造次序台账与差异归因

〔观测〕静态扫描 Linux 2.0.60 `RandomState::new::KEYS` 唯一 TLS GOT 槽 `0x9ba778` 及 7 个 `__getit` 辅助入口，共检出 **54 个 FDE、75 处 `k0` 写回点**（34 个 `graphwarrust` crate FDE / 52 处写回点 + 20 个第三方/依赖 FDE）。以 [hashmap_order_scene.py](../tools/hashmap_order_scene.py) 在首个 `getrandom(16)` 处挂钩并对原版、复原 debug 与复原 release `player-build` 执行严格 `k0` 守恒追踪（要求每线程实录 `seed_k0` 且从序号 `0` 起全程 `k0_before[i] == k0_after[i-1]`、零缺口），覆盖服务端装配至开局、增减玩家/机器人/士兵/换队、同步/顺序/微分方程（含 tier-3 `4,100`）回合、AI 搜索工作线程、同房续局/`-skip`/退房重建/战役切关、双进程远端加入及客户端界面，全部 34/34 个 `graphwarrust` FDE（52/52 处写回点）均已命中并双向校验入库于 [hashmap_order_ledger.tsv](../fixtures/hashmap_order_ledger.tsv)（177 行，含服务端装配、主线程启动、客户端开房与运行时动态容器及 9 组多表结构体字段偏移）。

经单变量对照与五平台 2.0.60（Linux x86-64 / Windows x64 / Android arm64 / macOS x86-64 / macOS arm64）交叉核验，发现并归因四类差异〔观测〕：

1. **生产实现差异（2 处，均已做最小源码修正）**：
   - 服务端线程装配（`src/graphwar_game_server.rs` `GameServerData::new`）：旧版要求调用方先建 `GraphwarModuleContainer::new`（序号 0）再建 `GraphwarEventHandler::new`（序号 1）；五平台原版均先建 `EventHandler`（Linux `0x450233`）再建 `ModuleContainer`（`0x450273`）。统一改为 `GameServerData::new` 内部先建 `EventHandler` 后建 `ModuleContainer`（同时覆盖生产 `run_server` 与离线全服测试），所有已测服务端线程序号 `0..N` 逐项一致。
   - 普通模式 AI 超长候选重置（`src/graphwar_function_evolutionator.rs` `generation_with_lengths`）：旧版在 `tokens.len() > p.limit` 时直接构造 `vec![Token::constant(0.0)]`（0 张表）；五平台原版在父代与子代两处超限分支均调用 `MathFunction::new("0")`（Linux `0x51ba93` / `0x51beff → 0x4ed670`），每次重置触发 3 张 `regex_automata` 内部表（`1×GroupInfo` + `2×DfaCache`）。修正后 AI 搜索线程在 tier 0（`282/333/297/327`）与 tier 3（`31,862` / `31,316`）下均与原版逐序号一致；微分方程模式 `calculate_functions_old` 在 tier 3（`4,100`）下本就零超限解析且逐项一致。
2. **测试/诊断设施（仅开发版，`player-build` 为 0）**：默认开发版主线程包含 17 张开发节点 `gdext` 注册表与 36–69 张 `#[cfg(not(feature = "player-build"))]` 诊断表（如 `ROOT_DIAGNOSTICS`、`diag_init_replay_session`、`ENTITY_DIAG` 触发的 `GraphwarTextureLoader::paths`×12 等）；服务端与 AI 搜索线程为 0，`player-build` 主线程亦为 0。
3. **上游依赖与编译器差异**：计入 `dlopen` `.init_array` 阶段的 `ClassIdCache::new`（2 张表，原版 FDE `0x8bbf90`）后，原版 `gdext`（`477501f`）在主线程启动期构造 32 张内部表，复原端 `gdext 0.5.5` 在 release `player-build` 为 27 张（恒定 `−5` 偏移，不影响服务端/搜索线程；debug 构建开启 `safeguards strict` 另增 1 张 `godot_core::obj::base_weak_initialization` 校验集，故 debug 开发版共 `27 + 1 + 17 = 45` 张）；release 编译器将多表结构体内的连续 `k0` 递增合并为单条 `lea + N`（`delta = 2/3/5`），总增量及字段写回次序完全一致。
4. **线程调度与墙钟时序**：主线程 `getrandom(16)` 未钉死且存在 `gdext` 启动偏移，使 `GraphwarBackend::resubscribe_to_events`（Linux `0x514d80`）遍历 19 项订阅表呈逐次排列变化（多重集相同；其余 `GameClient`/`GameRecorder`/启动期 `sub:*` 严格有序）；tier-3 搜索等待期间主线程按墙钟帧率轮询 `GraphwarFunctionInput`（每 tick 增加 1 组 `[GroupInfo, DfaCache, DfaCache]` 三元组；release `player-build` 仅差 0–5 tick，非 regex 业务容器 `321/321` 与 `176/176` 零差异），且提前退房场景中后台未等待的搜索线程按各自运行速度停在不同迭代点。

## 4. 对复原实现与对拍口径的影响

- 复原客户端的战役和新建房间默认使用当前线程的 `rand::thread_rng()`。服务线程上的配色、地形和先手洗牌共享流，投票重开继续消费。AI 搜索在线程内取流。原版开局的消耗次序见 §3.1。一个句柄可读多个字，正态采样的耗字数和布点的借用顺序见[验证 §222](06-verification.md#222-地形采样与布点期间的管理器借用)。〔未知〕不同线程的调度和分支会改变消费位置，不能用单个房间种子推导所有线程的结果。
- [服务线程测试](../scaffold/server_clock.rs)可以显式传 `ServerThreadConfig.seed = Some([0; 32])` 等固定值，使用不自动换种的独立流。默认值是 `None`。开发版显式指定 `--selftest`、`--dump-tree` 或 `--shots=…` 时，战役关卡保留确定性输入，单独的离线 `serve_match` 也保留显式种子入口。它们不能作为日常游戏随机性的样本。
- **对拍退化口径**：由于复现 `HashMap` 顺序不仅需要每线程 16 字节熵，还依赖每个 map 的动态创建序号与跨局漂移的实体 ID，离线回放对拍按回放文件既定顺序消费，或按消息内容多重集比对，不要求无种子推导批内顺序。

## 5. 仍未确定的细节

1. 历史记录中仅固定哈希键的 6 次实验有 1 次先手翻转。受控旋转足以改变先手，但缺少当时的随机字和哈希状态，无法追溯这一次翻转的直接原因〔未知〕。
2. 〔观测〕同一进程重建房间后，临时连接、订阅和上一房退出时的移除特效都能改变下一房首个士兵 ID。[连局取号实验](id-lifetime.md)在两人各两兵的条件下复现了 446、450 和 451。〔未知〕原始历史样本缺逐次取号与回调记录，无法逐一归因。
3. 〔观测〕Linux 2.0.60 全部 34/34 个 `graphwarrust` FDE（52/52 写回点）的业务 `HashMap`/`HashSet` 构造次序与 9 组多表结构体字段偏移已建立 177 行台账（[hashmap_order_ledger.tsv](../fixtures/hashmap_order_ledger.tsv)），并在复原端 debug 与 release `player-build` 上均完成从 `getrandom(16)` `seed_k0` 起的零缺口守恒实测。〔未知〕13 个未在隔离实验命中的第三方依赖 FDE（`0x543f20..0x8d3b20`，含 `reqwest`/`http`/`rustls`/`tokio`/`gdext` 路径）、异常展开路径及真实公网联机并发时序下的建表顺序尚未实测。

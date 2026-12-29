# 14 · 回合：tick 时钟、状态机、同时回合制与界面控制

本篇记录对局在时间轴上的推进机制：60 Hz tick 时钟与回合倒计时、6 状态回合状态机、`graphwar_game_state_manager` 的 45 个函数对照、同时回合制（`SimultaneousTurns`）的结算与广播分组、`DestroyObstacle` 的产生与延迟机制，以及 `graphwar_play_screen_control` 的控制器结构。

- 事件枚举与完整字段见 [`07-protocol.md`](07-protocol.md)
- 致死、靶子与胜负判定见 [`15-target-life.md`](15-target-life.md)
- 跨版本/实现时序差异闭环记录见 [`CONFLICTS.md`](CONFLICTS.md)（C-01 执行时序与 `SampleInterleaved`、C-02 动态挖洞延迟、C-11 严格并列规则均已三平台逐位关闭）
- 地址统一为 **ELF vaddr**（Ghidra 地址 = ELF vaddr + `0x100000`）。

---

## 1. tick 时钟与回合截止时刻

〔观测〕按名义 60 Hz 折算抓包时刻，113 条 `TickReply` 中有 110 条与整数 tick 相同，2 条相差 1，1 条相差 7。〔未知〕抓包时刻和服务端读钟时刻的实际差值。

〔观测〕实际答复读取房间时钟中已有的计数。连续读钟、分段写入和中止条件见[验证 §634–635](06-verification.md#634-服务端接收七种空载荷请求)。离线的 `tick_at` 按毫秒四舍五入，9 ms 就会估算成下一拍。回放中两条事件只差一拍时，客户端推进后可能要再处理一帧才派发下一条。实测一对相邻的 `FunctionInfo` 和 `FunctionFire` 见[答复与回放时钟](06-verification.md#547-从取整估计到实际派发的时点)。

〔逐位〕每步累加 16,666,666 ns，60 步合计 999,999,960 ns。只有经过时间严格大于下一步边界时，客户端和服务端才推进。恰好相等时，等待结果为零，此时绘制用的小数刻可以已经到达下一整数。见[时钟查询的跨平台对照](06-verification.md#115-时钟查询和空值表示)。

- **`end_of_turn_tick`**：含义为本回合截止的绝对 tick（`turn_start_tick + duration_ticks`），与 `current_tick` 同为 60 Hz〔观测〕。
- **6 档时间模式**（按钮循环序 `Timer1m → Timer2m → Timer3m → Timer5m → TimerInf → Timer30s`；档位定义见 `src/graphwar_mode_manager.rs`，换人计时见 `src/graphwar_turn_manager.rs`）：

| 模式 | 时长（ticks） | 线上传输的 `end_of_turn_tick` | 说明 |
|---|---:|---|---|
| `Timer30s` | 1,800 | `start + 1800` | 30 秒 |
| `Timer1m` | 3,600 | `start + 3600` | 1 分钟（T53 真帧 9 条均在此档） |
| `Timer2m` | 7,200 | `start + 7200` | 2 分钟 |
| `Timer3m` | 10,800 | `start + 10800` | 3 分钟 |
| `Timer5m` | 18,000 | `start + 18000` | 5 分钟 |
| `TimerInf` | 无上限 | `0` | 战役 21 关全部使用此档 |

〔观测〕读界面时先看计时开关。普通报文中无限时的截止值是 0，但单独拿到数字 0 并不足以判断模式。给客户端注入截止为 0 的有限时事件，标签显示 `00:00`。注入截止非零的无限时事件，标签改看剩余回合数。此处只说明客户端收到受控输入后的分支，见[验证 §467](06-verification.md#467-计时标签的三条路径)。

注：除 `Timer1m` 与 `TimerInf` 外，其余 4 档的按钮循环实测日志未入库，当前归为〔观测（历史实测，待补抓包复核）〕。

---

## 2. 回合状态机与 `TurnCountInfo`

`GraphwarGameState` 共有 8 个变体（`0x46f020` 8 项跳表），一局完整对局循环经历其中 6 个主状态〔观测〕：

```text
Setup
 → WaitingForFunctions      ← 公告 TurnInfo / EndOfTurnInfo
 → CalculatingResults       ← 收到开火请求或回合超时
 → SynchronizingResults     ← 弹道与命中计算完毕，广播 FunctionInfo / FunctionPoints
 → ExecutingResults         ← 到达激活 tick，播放弹道、死亡与挖洞效果
 → WaitingForFunctions      ← 回合结束（TurnCountInfo +1），进入下一回合
 …
 → EndingGame               ← 满足胜负条件
 → Setup                    ← 重开
```

（其余 2 个变体为连接阶段状态 `Connecting` 与 `Disconnected`。）

**`TurnCountInfo`**：在回合末尾发射（`0, 1, 2, ...` 每回合加 1），随后触发 `queue_end_turn_trigger` 判定是否转入 `EndingGame` 或下一回合〔观测〕。

### 2.1 开局与连续开局

〔观测〕Linux `GraphwarGameStateManager::start_game`（`0x46f690`）先发一次临时连接和移除（5、6），将士兵和靶子置活（27），清空士兵函数（35），重置回合数（58），重发房名（29）。`0x470266` 进入 `next_turn`，发布 43 和 49 后写入等待输入状态并发布 30。新连接回调产生的整表重播追加到队尾。实际订阅者的顺序受哈希键影响。

1. 按玩家表桶序取键并洗牌。按 Team1、Team2 顺序各找首名尚未取出的队员，反复执行直到取完。人少的一方取完后，余下成员仍依次加入。最后抽取起点，逐次将表首移到表尾，见 [12-rng.md](12-rng.md) §3.1。
2. `GraphwarTurnManager::initialize_players_turns` 在 `0x46faf0` 清空出场表长度，保留当前玩家游标。`initialize_soldiers_turns` 在 `0x46ff8f` 再按玩家表桶序取键，对每个键调用 `0x47009b → 0x3bf230` 按所有权表桶序收集士兵。每人收集完再锁定回合数据，将该人的士兵游标清零并写表，见[开局两次取键](06-verification.md#81-开局两次取键)。
3. 新建管理器的玩家游标为 0，第一次顺序换人从下一格开始找人。复用管理器连续开局的样本则保留上局的玩家游标。玩家退出走 14 号事件，删除玩家表记录，出场表的槽仍在。

〔观测〕房主主动移除玩家或士兵时，紧跟在同一次读取中的开局请求会因待移除项而被挡住。断线先将通知放进队列，同轮开局可能仍计入该玩家。若此人恰好先行动，移除回调可能使对局不等输入就进入结算。隔一个 Tick 再开始时，玩家和所属士兵已移除，能否开局取决于场上是否仍有两队。见[两人和三人对照](06-verification.md#220-名单变化与开局请求的先后)。

〔观测〕另测 12 间投票房，也未在开局检查或洗牌时遇到无队伍玩家。人工只撤去玩家的队伍，仍可能满足开局门槛。两端都会在持锁时反复查找这名玩家，探针到第 11 次查询即停止。有队伍但无士兵的情况另计。〔未知〕正常对局能否走到这一分支，见[缺队伍对照](06-verification.md#365-开局时玩家缺少队伍)。

〔观测〕[三人对照](06-verification.md#366-出场轮转与同时行动的顺序)中，顺序模式先推进玩家游标再选人，同时行动则按回合表的遍历顺序发布。两者都先推进获选玩家的士兵游标。

### 2.2 轮转、删除与计时

〔观测〕`GraphwarTurnManager` 占 32 B，末字段为 `Arc<Mutex<GraphwarTurnData>>`。数据起点为 ArcInner 加 `0x18`。96 B 数据体内，`+0x00` 出场表、`+0x18` 玩家游标、`+0x20/+0x24` 截止标志和 tick、`+0x28` 玩家表、`+0x58` 回合模式。Android `0x3c171c` 的 `TurnHolder` 清理循环按 40 B 步长遍历，每项内含 32 B 的士兵列表和游标。

〔观测〕两份 Windows 的 `GraphwarTurnData::new` 和内联构造仅在已赋值字段上对拍。复原端已从管理器提取该方法。关闭计时时的第二个字不能当作有效截止时间，见[构造记录](06-verification.md#679-回合数据的构造和截止字)。另见[三平台的构造试验](06-verification.md#745-跨平台验证回合数据的声明顺序)和[待发名单的写入与读取](06-verification.md#744-android-待发名单何时能被读取)，同样的字段值在两组 Android 编译中可能以不同次序写入。

| `0x463da0` 的选择路径 | 玩家顺序 | 无可用士兵时 | 发布 |
|---|---|---|---|
| 顺序 `0x464169..0x4642ab` | 玩家和士兵均先递增再取，最多各一圈 | 跳过该玩家，保留其记录 | 首个命中发 43。整圈未命中只发 49 |
| 同时 `0x463f12..0x46403c` | 遍历玩家表，每个士兵游标同样先递增 | 先发 `(player,0)`，遍历完再集中删除该项 | 每人一条 43，最后一条 49 |

〔观测〕[固定桶序的 120 次轮转](06-verification.md#242-轮转时的生命查询和回合借用)区分了两种生命表访问方式。顺序模式每轮到一名玩家借用一次生命管理器，同时模式每检查一名士兵借用一次。公告选中的士兵时仍保留该借用，公告 0 和计时器时已经归还。

〔观测〕查询当前玩家和查询当前士兵时，返回人数可能不同。顺序模式按出场表读取玩家，即使此人已不在轮转表也能返回其编号。若查不到此人的记录或士兵列表为空，士兵查询返回空表。同时模式分别遍历轮转表，玩家查询保留所有键，士兵查询跳过空名单。这里不判活，换人时才调用生命查询。见[当前玩家与空士兵名单](06-verification.md#218-当前玩家与空士兵名单)。

〔观测〕移除某个士兵时，所有权表同步删行，轮转表中的士兵列表不随之缩短。生命查询 `0x454950` 此后返回 2，最低位为 0，因此下次轮转跳过它。移除玩家时，`0x444fd0` 对每个所属士兵发出一条 14，并删除对应行，详见 [10-campaign.md](10-campaign.md) §7.1。

〔观测〕`next_turn` 先查生命，再读时钟和模式。有限时按 `u32` 回绕加法写入截止 tick。无限时只清标志，旧 tick 留在内存，49 的载荷仍为 0。此处广播实际模式。接收入站同步时，`set_end_of_turn_tick`（`0x463170`）总会写入收到的截止值，包括无限时。Linux 再发布时先按入参最低位选择 `Timer1m` 或 `TimerInf`，取得队列独占借用后重读标志低字节，非零才重读截止值。正常接收的标志只取 0 和 1。这是两个不同入口，不能由后者反推房间档位。无限时输入 4500 的对照见[验证 §167](06-verification.md#167-客户端下行取用顺序与入队前后)。服务端 `0x4709d7` 检查整个标志字等于 1，客户端 `0x3dcd35` 仅看最低位。两处共用 [同一计时入口](06-verification.md#563-面板和房间读哪一次计时)。[§564](06-verification.md#564-收到计时事件后再发布什么) 区分原件的正常输入与离线替换字段。[§565](06-verification.md#565-初次构造时的截止字与类型推断) 说明第一次换人前未启用的截止字为何不可用。

〔推断〕玩家源码用 [`Option<u32>`](06-verification.md#742-截止时间的类型与构造) 表示可选的截止时间，未启用时不读第二个字。〔观测〕[读入口](06-verification.md#639-回合时限的共享读取入口)的机器码仍带出标志和截止两字。在 [Android 面板](06-verification.md#640-android-计时面板的两个分支) 上，最低位为零时改查剩余回合数，没有上限则留空。两种轮转下的队列和到期条件见[验证 §641](06-verification.md#641-玩家计时队列与回合切换)。

---

## 3. 同时回合制（`SimultaneousTurns`）

〔观测〕`is_on_turn` 先查当前士兵编号，未中才查玩家编号。每张表找到第一个相符的编号就返回。顺序和同时两种模式的输入及读取对照见[验证 §549](06-verification.md#549-回合判定读到哪一个编号)。

### 3.1 几何并行、事件按飞行时间串行

在 `SimultaneousTurns` 模式下〔观测〕：
1. **几何并行**：每发弹道以回合开始时的存活表各自独立计算（同一回合所有发的 `FunctionActive.active_tick` 相同，13/13 回合验证）。
2. **到达序唯一死亡**：弹丸沿弹道飞行，命中任意士兵时记录其到达时刻；**每个士兵每回合最多死一次，归属最早到达的那一发**（152/152 死亡并集一致，38/38 可判别例按最早到达获胜）。
3. **同批掩膜更新**：先爆炸的弹道在临时掩膜上挖出的洞，对同批中后到达该区域的弹道可见；三平台原版 `calculate_shot_results`（Linux `0x3c2bc0` / Win `0x11d640` / Android `0x3b5770`）均为外层采样索引 `I`、内层 `get_current_turn_soldiers` 顺序的 `SampleInterleaved` 交错推进（见 [`05-shot-pipeline.md`](05-shot-pipeline.md)）〔逐位〕。
4. **同下标的命中**。两条轨迹在相同采样下标命中同一士兵时，只保留路径遍历中先出现的记录。按 `get_current_turn_soldiers` 顺序收集路径，比较时不再按实体编号打破并列。若下标不同但除以 30 后落在同一 tick，仍由小下标排在前面。〔观测〕[命中扫描](05-shot-pipeline.md#7-结算结果与目标扫描)。〔逐位〕[排序与保留样本](06-verification.md#80-命中排序和去重)。

### 3.2 三段流程与广播分组（130/130 多发批验证）

〔观测〕回放可见的 130 批中，激活与爆炸按射手交替。有死亡特效的 106 批中，特效按起始刻非降序连续出现。回放缺少的预告另用 Linux 原版房间检查，详见[验证 §648](06-verification.md#648-同时回合先预告什么哪一刻执行)。下图分开表示发出预告和到期执行。

```text
[收集阶段]
  FunctionInfo(owner, "", null) × 全部士兵
  TurnCountInfo{turn_count}
  TurnInfo{player_id, soldier_id} × P         ← 本回合公告顺序
  EndOfTurnInfo{end_of_turn_tick, time_mode}  ← 仅 1 条
  GameStateInfo(WaitingForFunctions)

[结算阶段]
  GameStateInfo(CalculatingResults)
  FunctionInfo(owner, 原文, 修正后) × N       ← 按类型连排
  FunctionPoints(owner, 起点, end_x) × N      ← 按类型连排
  GameStateInfo(SynchronizingResults)

[广播阶段]
  QueueDestroyObstacle × B                    ← 先按碰撞点下标排程
  (LifeQueuedDeath
   + EffectInfo(DeathEffect / AshEffect)) × D ← 每名死者一对
  (FunctionActive(owner, active_tick)
   + EffectInfo(ExplosionEffect)) × N         ← 每发一对（130/130）
  GameStateInfo(ExecutingResults)

[到期时按各自队列执行，两行之间无固定先后]
  LifeInfo{entity_id, alive: false} × D
  DestroyObstacle × B
```

- **到期次序**。〔观测〕两人同时命中、两处挖洞也在同一刻到期时，生命与障碍两组回调谁先运行，哪组消息就先到。四条预告的排列不能用来预测该刻两组消息的先后。
- **批内射手顺序**：130/130 严格等于本回合 **`TurnInfo` 的公告顺序 ∩ 实际提交者**（不是 id 序、提交到达序或爆炸时刻序）。`TurnInfo` 本身的玩家排列来自 HashMap 随机迭代序〔观测〕。
- **死亡特效**。〔观测〕结算读取实体效果表。`0x474a10` 在建兵时检查继承的皮肤，`0x4741a0` 在收到外观消息时检查皮肤。以 `bot_` 开头会将所属士兵设为 `Ash`。后者收到其他前缀时直接返回，实测依次收到 `bot_0`、`red` 后仍登记 `Ash`。若变更恰好与最后的计算确认同刻被处理，即使先广播新外观，这次命中也可能仍取旧特效，见[验证 §647](06-verification.md#647-皮肤到达和命中特效)。
- **实现落点**。联机房间在 `src/graphwar_game_state_manager.rs` 的 `fire_functions` 与 `execute_results` 中计算和排程。`re/scaffold/offline_match.rs::Match::fire_batch` 用于离线模拟。

---

## 4. 挖洞点与 `DestroyObstacle` 的机制

### 4.1 挖洞点 = 截断点数组末点 = 爆炸点

- 401 份回放的 **503/503** 条 `DestroyObstacle` 坐标与同批 `ExplosionEffect` **逐位相同**〔观测〕。
- 真游戏带障碍动态实测（`fixtures/obstacle_destroy_pairs.jsonl`，8/8 撞障碍样本）证实：弹道点数组在撞到障碍点时被截断（`len == index + 1`），`calculate_shot_results`（`0x3c37e8` / `0x3c38ee`）将末点原样写入挖洞指令；`ExplosionEffect` 亦取同一点数组末点〔观测〕。
- `execute_results`（`0x472470`）消费 0x20 字节结果记录（跳表基址 `.rodata 0x1c1800`）：
  - `idx 0`（`0x472814`）：`Path` 块 → 调度 `FunctionActive`（`T + 60`，`0x4728c9 → 0x456b80`）与非空末点 `ExplosionEffect`（`T + 60 + ⌊L/30⌋`，`0x472902..0x47291e`）〔逐位〕；
  - `idx 1`（`0x472c61`）：`Obstacle`（挖洞）块 → 计算 `H = wrapping_u32(T + 60 + ⌊Istop/30⌋)`（`0x472ce6..0x472cf7`），调用 `ObstacleManager::queue_destroy_obstacle`（`0x3f20f0`，写 `tag 42` 载荷 `(pos_x, pos_y, radius=0.5, tick=H)`）〔逐位〕；
  - `idx 2`（`0x472a53`）：`Hit`（死亡）块 → 计算 `D = wrapping_u32(T + 60 + ⌊I/30⌋)`（`0x472aad..0x472ac0`），调用 `set_queued_death`（`0x472ad8 → 0x453de0`）+ `EntityEffect` 门控死亡特效〔逐位〕。

〔观测〕上面三式的 `T` 取自该条结果的时钟读取。结束期限在循环前单独计算一次，详见[逐条计时](06-verification.md) §166。同一向量也能存放 `Miss`（未命中的最近距离）和 `Count`（首个命中之前的障碍点数）。后两种不安排死亡或挖洞。双人房间的路径、命中与未命中记录见 [验证索引](06-verification.md) §23.2。

### 4.2 重复两条 `DestroyObstacle` 的成因

回放中 162 处同一坐标连续出现两条逐位相同的 `DestroyObstacle`（95% 紧邻），其成因**不是**单发产生两条指令，而是**服务端与客户端两个 `ObstacleManager` 实例各自入队一次**：服务端由 `execute_results`（`0x472d19 → 0x3f20f0`）入队，客户端由 `RemoteEventHandler`（`0x3e36bf`）消费 `QueueDestroyObstacle`(42) 时入队；到期后两者的 `handle_tick_event`（`0x3f1d30`）分别调用 `destroy_obstacle`（`0x3f1b30`，tag 41）〔观测〕。

### 4.3 延迟 tick 公式与跨版本说明

- `execute_results` 中死亡块（`0x472aad`）与挖洞块（`0x472ce6`）使用同一条整数除法魔术数 `0x88888889 / shr 0x24`（即 `/ 30`）：
  $$\text{tick} = T + 60 + \lfloor I_{\text{stop}} / 30 \rfloor$$
  （记录 `+0x18` 的 `u64` 为 `(u32 soldier_id, u32 point_index)`；Windows 2.0.60 DLL 同步验证 `A = T + 60`，`D = T + 60 + floor(I/30)`，`H = T + 60 + floor(I_stop/30)`，`E = T + 60 + floor(L/30)`）〔逐位 + 观测〕。
- 早期 3 对 Linux 抓包测得的 `≈ 165 tick`（约 2.75 s）并非固定常量，而是动态公式在 `Istop ≈ 3,150..3,179` 时的具体值：**C-02 与 C-01 均已关闭（`逐位` + `观测`）**——Linux（`0x472ce6..0x472cf7`）、Android arm64（`0x4a8874..0x4a8898`）与 Windows（`0x1800581ea..0x1800581fb`）指令完全一致，401 份冻结回放 342 发匹配挖洞样本中 `H - T` 跨 `65..723`（215 值）、`342/342` 满足 `E - H ∈ {0, 1}`，精确 `H - T = 165` 的回放 `1782760707`/`1793906306` 实测 `Istop = 3153`/`3157`；我方容器侧 `execute_results` 与 `re/scaffold/offline_match.rs` 均已按精确动态公式延迟提交，生产路径中的遗留常量 `DESTROY_DELAY_TICKS = 165` 已退役。

---

## 5. `graphwar_game_state_manager`（45 个可归属函数）

〔观测〕§5.2 依照原有模块清单编号，共 45 项，含 3 项 serde、9 项表中记作内联的函数。表中编号与台账按源码组或 Linux 起点的计数口径不同。

### 5.1 核心机制补充

1. **回合超时自动开火（`handle_tick`，`0x470840`）**：
   - 〔观测〕第 1 段（`0x470880`）按当前 tick 精确取走这一项的触发器。`0x4708b6..0x47091f` 遍历 16 B 的闭包句柄，经虚表 +32 调用，已见 `0x4759f0` 执行回合结束逻辑。
   - 〔观测〕第 2 段（`0x470989`）在 `WaitingForFunctions` 读取 `0x462ec0` 的两个返回字。标志等于 1、`now_tick >= end_of_turn_tick` 且服务端角色 `[self+0x11c] != 0` 时调用 `fire_functions`（`0x470eb0`）。
   - 〔观测〕第 3 段先在 `0x4709fb` 检查 `[self+0xc0] == 1`，再在 `0x470a04` 检查 `now_tick > [self+0xc4]`，均成立才在 `0x470a0c` 检查服务端身份。结束回合时 `0x475c21` 从时钟模块读取 tick 并加 300 写下截止值。等于该值时仍为 `EndingGame`，超过才清空计时并转 `Setup`。
2. **胜方字节表（`set_state`，`0x4780c0`）**：
   - 写入 `[self+0x120] = state` 并发 `GameStateInfo`(30)；进入 `EndingGame` 时调用 `get_alive_teams`（`0x473520`）并按 `[self+0xc8]`（是否设过回合上限）写胜方字节 `[self+0x11f]`：`0 = Team1`、`1 = Team2`、`2 = 无人胜/平局`（双方均存活且设过回合上限 → 写 `1` 即 `Team2` 胜）〔逐位〕。
   - 〔观测〕发布时结果和待提交列表尚未改变。仅阶段 2、4 从回合管理器重新取得整份列表。阶段 6 计算胜负，`Some(0)` 同样算已设上限。未决时结果为 `None`，界面不写胜负文字。见[跨构建对照](06-verification.md#118-对局状态与胜负类型)。
3. **回合计数与上限 setter**：
   - `set_turn_limit`（x86 `0x472400`，arm64 入口 `0x4a84dc`，写点 `0x4a84f0`）：写 `(has_limit, limit)` 到 `[+0xc8..+0xcc]`，发 `TurnLimitInfo`(57)〔逐位〕；
   - `set_turn_count`（x86 内联，arm64 `0x4a8460`）：写 `turn_count` 到 `[+0x118]`，发 `TurnCountInfo`(58)〔逐位〕。
4. **事件订阅**。〔观测〕`new`（`0x477bc0`）按 0、5、14、6、37、51、71 的顺序登记时钟、新连接、实体移除、断线、函数点、皮肤、聊天七项。两端均通过弱引用接收事件。`0x4758f0..0x47593d` 和 Android `0x4abb24..0x4abbc8` 均会移除同一射手的所有重复项，保留其余项的相对次序。

### 5.2 函数清单与我方对应

以下列出源码落点。省略类型名前缀的方法位于 `src/graphwar_game_state_manager.rs` 的 `impl GraphwarGameStateManager`。同名方法及显式参数接线只表明实现位置，外部物证等级见各方法的地址注解与 [验证索引](06-verification.md)。

| # | 原版函数 | x86 vaddr | 大小 (x86/arm64) | 职责摘要 | 我方落点 |
|---:|---|---:|---|---|---|
| 1 | `serialize` | `0x46f020` | 160 / 244 | `GraphwarGameState` 8 变体序列化（跳表 `0x1c17c0`） | `GraphwarGameState` 派生 `Serialize` |
| 2 | `deserialize` | `0x46f0c0` | 592 / 796 | JSON 反序列化（跳表 `0x1c17e0`） | `GraphwarGameState` 派生 `Deserialize` |
| 3 | `visit_str` | `0x47a930` | 432 / 652 | 按长度跳表（`0x1c1814`）匹配变体名 | `Deserialize` 派生的枚举访问器 |
| 4 | `add_target` | `0x46f310` | 896 / 1076 | 依次发布靶子、队伍、`"target"` 皮肤和火花特效 | `GraphwarGameStateManager::add_target`，见 [取号及事件](06-verification.md) §22。离线快照用 `load_live_target` |
| 5 | `start_game` | `0x46f690` | 4528 / 3996 | 初始化对局、函数槽与首回合 | `start_game` 和回合管理器的两次初始化，见 §2.1 与 [开局借用](06-verification.md) §128 |
| 6 | `handle_tick` | `0x470840` | 816 / 784 | tick 转发 + 超时自动开火 + 回 `Setup` 计时 | `handle_tick` |
| 7 | `set_all_alive` | `0x470b70` | 832 / 892 | 先士兵、后靶子，按各表桶序逐个登记存活 | `set_all_alive` |
| 8 | `fire_functions` | `0x470eb0` | 5456 / 4864 | 计算弹道。空结果直接执行，非空则写点并等待同步 | `fire_functions` |
| 9 | `set_turn_count` | 内联 | — / 124 | 写 `[+0x118]` 发 `TurnCountInfo`(58) | `set_turn_count` |
| 10 | `set_turn_limit` | `0x472400` | 112 / 124 | 写 `[+0xc8/+0xcc]` 发 `TurnLimitInfo`(57) | `set_turn_limit` |
| 11 | `execute_results` | `0x472470` | 4272 / 3712 | 取走结果向量并按序安排激活、死亡和挖洞 | `execute_results` |
| 12 | `get_alive_teams` | `0x473520` | 640 / 680 | 枚举生命表返回 `(t1_alive, t2_alive)` | `get_alive_teams` |
| 13 | `remove_all_players` | `0x4737a0` | 544 / 532 | 清空房间玩家 | `remove_all_players` |
| 14 | `request_new_player` | `0x4739c0` | 832 / 1356 | Setup 未满 10 人才取号，依次发 13、24、61，返回可选玩家 ID | `request_new_player` |
| 15 | `handle_chat_message` | `0x473d00` | 336 / 380 | 解析 `-skip` 并更新开局投票 | `handle_chat_message` |
| 16 | `request_change_team` | `0x473e50` | 848 / 936 | Setup 查队成功才发玩家 24、61，再给该玩家的每名士兵发 24 | `request_change_team` |
| 17 | `handle_graphics_info` | `0x4741a0` | 752 / 784 | 识别 `bot_` 外观并为所属士兵写入 Ash 效果 | `handle_graphics_info` |
| 18 | `setup_and_start_game` | `0x474490` | 1408 / 1184 | 确认双队齐备且没有待移除记录后调用默认地图生成和开局 | `setup_and_start_game`，见 [跨平台入口](06-verification.md) §128 |
| 19 | `add_soldier_to_player` | `0x474a10` | 2736 / 2856 | 每人至多五名，继承已有的队伍和外观，按皮肤登记死亡特效 | `add_soldier_to_player` |
| 20 | `report_fired_function` | 内联 | — / 236 | 向事件队列压入已开火事件（arm64 `0x4ab5dc`） | `report_fired_function` |
| 21 | `request_fire_function` | `0x4754c0` | 208 / 224 | 校验提交后调 `fire_functions` | `request_fire_function` |
| 22 | `request_remove_player` | `0x475590` | 800 / 812 | Setup 对非房主连接先发 72，所有请求均登记待移除并发 14 | `request_remove_player` |
| 23 | `handle_function_points` | `0x4758b0` | 320 / 300 | 在计算或同步阶段剔除该射手的所有待开火项，空表发 38 | `handle_function_points` |
| 24 | `queue_end_turn_trigger` | `0x4759f0` | 1376 / 1420 | 判胜负 / 靶子复位 / 推进下一回合 | `queue_end_turn_trigger` 登记无捕获闭包，触发时判定或换人 |
| 25 | `request_update_function` | `0x475f50` | 976 / 916 | 更新当前回合士兵的函数文本 | `request_update_function` |
| 26 | `set_player_num_soldiers` | `0x476320` | 400 / 460 | Setup 按人数差调用增减。单次批量减员可能重复排入同一人，见 [实测](06-verification.md) §127 | `set_player_num_soldiers` |
| 27–29 | `request_{axis,time,turn}_mode_change` | `0x4764b0`..`0x476730` | 320/320/256 | 切换轴/时间/回合模式并发 info | 三个同名方法，分别调用模式或回合管理器 |
| 30 | `remove_soldier_from_player` | `0x476830` | 496 / 528 | 把该玩家士兵的桶序末项排入待移除表并发 14 | `remove_soldier_from_player` |
| 31 | `handle_entity_removed_event` | `0x476a20` | 1824 / 1648 | 处理实体移除（必要时触发 `fire_functions`） | `handle_entity_removed_event` |
| 32 | `handle_new_connection_event` | `0x477140` | 720 / 740 | 向新连接补发房间状态 | `handle_new_connection_event` |
| 33 | `request_function_mode_change` | `0x477410` | 304 / 368 | 切换函数模式并发 info | `request_function_mode_change` |
| 34 | `handle_connection_removed_event` | `0x477540` | 1440 / 1300 | 处理连接断开（可调 `execute_results`） | `handle_connection_removed_event` |
| 35–41 | `subscribe_to_events_*` ×7 | 内联 | — / 7×48 | 7 个事件订阅闭包 | `new` 登记七项弱订阅，`receive` 派发 |
| 42 | `new` | `0x477bc0` | 992 / 1004 | 初始化表并完成 7 项订阅 | 本模块 `GraphwarGameStateManager::new` |
| 43–44 | `set_lock` / `set_name` | `0x477fa0` / `0x478010` | 112 / 176 | 设置房间锁/房名并发 info | `set_lock` / `set_name` |
| 45 | `set_state` | `0x4780c0` | 560（FDE 557） / 652 | 写阶段、发 `GameStateInfo`(30)，按阶段更新待交列表或胜负 | `set_state` |

〔观测〕`0x475514` 调用的 `0x3caa20` 是 `Vec::retain` 实例。它从待提交表中摘除该玩家的士兵，并在遍历中逐个广播 `FunctionFire`。该实例不计入 45 项。见[更新函数与提前提交](06-verification.md#37-更新函数与提前提交)。

---

## 6. 对局界面控制器（`graphwar_play_screen_control`）

`graphwar_play_screen_control` 有 10 个已定位函数，位于 `0x3d9000`..`0x3dcbb0` 与 `0x522070`（见 `src/graphwar_play_screen_control.rs`）〔观测〕：

| # | x86 vaddr | 大小 | 职责 | 证据等级 |
|---:|---|---:|---|---|
| 1 | `0x3d9000` | `0x3c0` | 写 `VictoryPlayerContainer1` / `SkinIcon` 贴图与 `f(x) = ` 标签 | 观测 |
| 2 | `0x3d9b50` | `0x2f0` | **回放视图**：5 控件置 `(0, 0, 0, 1, 1)` | 观测 |
| 3 | `0x3d9e40` | `0x2f0` | **对局视图**：5 控件置 `(1, 1, 1, 0, 0)` | 观测 |
| 4 | `0x3da130` | `0x12b0` | **胜负横幅**：引用 `Team 1/2 Victory!`、`YOU WON`、`YOU DID NOT WIN`、`YOU lOST`（小写 L）、`Tie!` | 观测 |
| 5 | `0x3db3e0` | `0x1090` | 往胜利横幅展示位填入 `SkinIcon` / `FaceIcon` / `HatIcon` 贴图（被 `0x3da130` 调 3 次） | 观测 |
| 6–7 | `0x3dc470` / `0x3dc630` | `0x1c0`×2 | 小整数键哈希表查找节点句柄 | 推断 |
| 8 | `0x3dc7f0` | `0x3c0` | 通过 `*0x9bb030`（`0x514b40`）订阅 `function_info_event` 与 `function_fire_event` | 观测 |
| 9 | `0x3dcbb0` | `0x2250` | **界面聚合刷新**：更新 `f(x) = ` / `dy/dx = ` 文本、5 控件组与颜色调制 | 观测 |
| 10 | `0x522070` | `0x480` | 捕获 `TimerLabel` / `ViewFunctionButton` / `ShowNames` / `PlayPauseButton` / `YButton` 的闭包 | 观测 |

**关键边界事实**：
- **视图切换 5 控件**：`LeftButtonGrid`、`RightButtonGrid`、`FireContainer`（对局视图开启）与 `LeftReplaysButtonsGrid`、`RightReplaysButtonsGrid`（回放视图开启），通过 `*0x9ba978`（addend `0x8ab200`，强推断 `CanvasItem::set_visible`）设置布尔值〔观测〕。
- **不负责弹道清除**：本模块 10 个函数均不引用 `function_active_event` 或 `function_points_event`。事件到达时的部分 UI 反应被内联进了 `graphwar_remote_event_handler`（`0x3dee00` 含 11 条本模块行号锚点），结算弹窗由 `graphwar_root_node` 的 `0x3a5760` 触发。`0x3afcf0` 则在战役退出或返回 `Setup` 时检查上一帧是否处于结算状态，详见[验证 §103](06-verification.md#103-战役胜利后的存档时机)〔观测〕。

〔观测〕[结算弹窗](06-verification.md#188-结算时的客户端与头像槽)在胜方确定时显示 `Team 1 Victory!` 或 `Team 2 Victory!`。本地真人仅代表一队时，副标题按输赢写 `YOU lOST`（小写 l）或 `YOU WON`。两队都有或都没有本地真人时，副标题为空。平局写 `Tie!` 和 `YOU DID NOT WIN`。结果字节为 3 时保留旧显示。

〔观测〕[面板刷新](06-verification.md#650-对局面板怎样取得客户端和时钟)以 `GraphwarBackend` 为第二实参。`+0x1e0` 是内嵌客户端首字，检查事件队列引用是否为空。`+0x220` 是这个客户端的模块容器引用。这里只能确定字段位置与用途。

---

## 7. 仍未确定项

**时限的源码类型**〔未知〕。服务端身份和回房时间的写入已有[构造和回合结束记录](06-verification.md#282-状态机的初始事件与查询时点)。计时器两个字的原始声明仍见 [C-38](CONFLICTS.md)。

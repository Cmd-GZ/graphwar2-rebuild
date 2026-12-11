# 14 · 回合：tick 时钟、状态机、同时回合制与界面控制

本篇记录对局在时间轴上的推进机制：60 Hz tick 时钟与回合倒计时、6 状态回合状态机、`graphwar_game_state_manager` 的 45 个函数对照、同时回合制（`SimultaneousTurns`）的结算与广播分组、`DestroyObstacle` 的产生与延迟机制，以及 `graphwar_play_screen_control` 的控制器结构。

- 事件枚举与完整字段见 [`07-protocol.md`](07-protocol.md)
- 致死、靶子与胜负判定见 [`15-target-life.md`](15-target-life.md)
- 跨版本/实现时序差异闭环记录见 [`CONFLICTS.md`](CONFLICTS.md)（C-01 执行时序与 `SampleInterleaved`、C-02 动态挖洞延迟、C-11 严格并列规则均已三平台逐位关闭）
- 地址统一为 **ELF vaddr**（Ghidra 地址 = ELF vaddr + `0x100000`）。

---

## 1. tick 时钟与回合截止时刻

- **基准频率**：**60 ticks/秒**（113 份带时间戳的 `TickReply` 回归样本，`fixtures/ticks.tsv`）〔观测〕。
- **`end_of_turn_tick`**：含义为本回合截止的绝对 tick（`turn_start_tick + duration_ticks`），与 `current_tick` 同为 60 Hz〔观测〕。
- **6 档时间模式**（按钮循环序 `Timer1m → Timer2m → Timer3m → Timer5m → TimerInf → Timer30s`；实现见 `src/graphwar_tick_handler.rs`）：

| 模式 | 时长（ticks） | 线上传输的 `end_of_turn_tick` | 说明 |
|---|---:|---|---|
| `Timer30s` | 1,800 | `start + 1800` | 30 秒 |
| `Timer1m` | 3,600 | `start + 3600` | 1 分钟（T53 真帧 9 条均在此档） |
| `Timer2m` | 7,200 | `start + 7200` | 2 分钟 |
| `Timer3m` | 10,800 | `start + 10800` | 3 分钟 |
| `Timer5m` | 18,000 | `start + 18000` | 5 分钟 |
| `TimerInf` | 无上限 | `0`（哨兵） | 战役 21 关全部使用此档 |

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

---

## 3. 同时回合制（`SimultaneousTurns`）

### 3.1 几何并行、事件按飞行时间串行

在 `SimultaneousTurns` 模式下〔观测〕：
1. **几何并行**：每发弹道以回合开始时的存活表各自独立计算（同一回合所有发的 `FunctionActive.active_tick` 相同，13/13 回合验证）。
2. **到达序唯一死亡**：弹丸沿弹道飞行，命中任意士兵时记录其到达时刻；**每个士兵每回合最多死一次，归属最早到达的那一发**（152/152 死亡并集一致，38/38 可判别例按最早到达获胜）。
3. **同批掩膜更新**：先爆炸的弹道在临时掩膜上挖出的洞，对同批中后到达该区域的弹道可见；三平台原版 `calculate_shot_results`（Linux `0x3c2bc0` / Win `0x11d640` / Android `0x3b5770`）均为外层采样索引 `I`、内层 `get_current_turn_soldiers` 顺序的 `SampleInterleaved` 交错推进（见 [`05-shot-pipeline.md`](05-shot-pipeline.md)）〔逐位〕。
4. **真并列规则**：三平台稳定排序器（Linux `0x3c53da→0x41b660` / `0x480a70`、Android `0x396880`、Win `0x1801b0430`）严格仅比较无符号 `u32` `step_index`、**无次级比较键**，随后按 `entity_id` 保留首次出现，因此两发同采样索引 `I` 命中同一士兵时保留外层 `get_current_turn_soldiers` 顺序，靠前的一发确定性获胜（[`CONFLICTS.md`](CONFLICTS.md) C-11 已关闭）〔逐位〕。

### 3.2 三段流程与广播分组（130/130 多发批验证）

同时回合制的一批结算是一个整体事务，分组规则为**「前缀按类型分组，死亡块按飞行时间升序，后缀按发交替」**〔观测〕：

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
  [EffectInfo(DeathEffect / AshEffect)] × D   ← 混排为连续块，按 start_tick 升序（106/106）
  [QueueDestroyObstacle] × B                  ← 回放不记录；真帧成对出现
  (FunctionActive(owner, active_tick)
   + EffectInfo(ExplosionEffect)) × N         ← 每发一对（130/130）
  GameStateInfo(ExecutingResults)

[延迟段]
  LifeInfo{entity_id, alive: false} × D
  DestroyObstacle × B
```

- **批内射手顺序**：130/130 严格等于本回合 **`TurnInfo` 的公告顺序 ∩ 实际提交者**（不是 id 序、提交到达序或爆炸时刻序）。`TurnInfo` 本身的玩家排列来自 HashMap 随机迭代序〔观测〕。
- **`DeathEffect` 与 `AshEffect` 混排**：两者在死亡块内交错且整体按 `start_tick` 升序；二者切换条件仍属〔未知〕（我方当前只发 `DeathEffect`）。
- **实现落点**：`src/graphwar_turn_manager.rs::RoundCollection`、`src/game.rs::Match::fire_batch`（`fire()` 为 `N = 1` 特例）、`src/graphwar_game_server.rs`。

---

## 4. 挖洞点与 `DestroyObstacle` 的机制

### 4.1 挖洞点 = 截断点数组末点 = 爆炸点

- 401 份回放的 **503/503** 条 `DestroyObstacle` 坐标与同批 `ExplosionEffect` **逐位相同**〔观测〕。
- 真游戏带障碍动态实测（`fixtures/obstacle_destroy_pairs.jsonl`，8/8 撞障碍样本）证实：弹道点数组在撞到障碍点时被截断（`len == index + 1`），`calculate_shot_results`（`0x3c37e8` / `0x3c38ee`）将末点原样写入挖洞指令；`ExplosionEffect` 亦取同一点数组末点〔观测〕。
- `execute_results`（`0x472470`）消费 0x20 字节结果记录（跳表基址 `.rodata 0x1c1800`）：
  - `idx 0`（`0x472814`）：`FunctionResult` 块 → 调度 `FunctionActive`（`T + 60`，`0x4728ae`）与非空末点 `ExplosionEffect`（`T + 60 + ⌊L/30⌋`，`0x472902..0x47291e`）〔逐位〕；
  - `idx 1`（`0x472c61`）：`ObstacleDestroyed`（挖洞）块 → 计算 `H = wrapping_u32(T + 60 + ⌊Istop/30⌋)`（`0x472ce6..0x472cf7`），调用 `ObstacleManager::queue_destroy_obstacle`（`0x3f20f0`，写 `tag 42` 载荷 `(pos_x, pos_y, radius=0.5, tick=H)`）〔逐位〕；
  - `idx 2`（`0x472a53`）：`EntityHit`（死亡）块 → 计算 `D = wrapping_u32(T + 60 + ⌊I/30⌋)`（`0x472aad..0x472ac0`），调用 `set_queued_death`（`0x456b80`）+ `EntityEffect` 门控死亡特效〔逐位〕。

### 4.2 重复两条 `DestroyObstacle` 的成因

回放中 162 处同一坐标连续出现两条逐位相同的 `DestroyObstacle`（95% 紧邻），其成因**不是**单发产生两条指令，而是**服务端与客户端两个 `ObstacleManager` 实例各自入队一次**：服务端由 `execute_results`（`0x472d1e`）入队，客户端由 `RemoteEventHandler`（`0x3e36bf`）消费 `QueueDestroyObstacle`(42) 时入队；到期后两者的 `handle_tick_event`（`0x3f1d30`）分别调用 `destroy_obstacle`（`0x3f1b30`，tag 41）〔观测〕。

### 4.3 延迟 tick 公式与跨版本说明

- `execute_results` 中死亡块（`0x472aad`）与挖洞块（`0x472ce6`）使用同一条整数除法魔术数 `0x88888889 / shr 0x24`（即 `/ 30`）：
  $$\text{tick} = T + 60 + \lfloor I_{\text{stop}} / 30 \rfloor$$
  （记录 `+0x18` 的 `u64` 为 `(u32 soldier_id, u32 point_index)`；Windows 2.0.60 DLL 同步验证 `A = T + 60`，`D = T + 60 + floor(I/30)`，`H = T + 60 + floor(I_stop/30)`，`E = T + 60 + floor(L/30)`）〔逐位 + 观测〕。
- 早期 3 对 Linux 抓包测得的 `≈ 165 tick`（约 2.75 s）并非固定常量，而是动态公式在 `Istop ≈ 3,150..3,179` 时的具体值：**C-02 与 C-01 均已关闭（`逐位` + `观测`）**——Linux（`0x472ce6..0x472cf7`）、Android arm64（`0x4a8874..0x4a8898`）与 Windows（`0x1800581ea..0x1800581fb`）指令完全一致，401 份冻结回放 342 发匹配挖洞样本中 `H - T` 跨 `65..723`（215 值）、`342/342` 满足 `E - H ∈ {0, 1}`，精确 `H - T = 165` 的回放 `1782760707`/`1793906306` 实测 `Istop = 3153`/`3157`；我方容器侧 `execute_results_on_container` 与 `src/game.rs` 均已按精确动态公式延迟提交，生产路径中的遗留常量 `DESTROY_DELAY_TICKS = 165` 已退役。

---

## 5. `graphwar_game_state_manager`（45 个可归属函数）

经 x86（stripped）与 arm64 2.0.60（未 strip）符号尺寸比校验（0.61–1.19 区间），本模块共 45 个函数（34 个有独立 x86 地址 + 3 个 serde 函数 + 4 组内联函数）〔观测〕：

### 5.1 核心机制补充

1. **回合超时自动开火（`handle_tick`，`0x470840`）**：
   - 第 1 段（`0x470880`）：转发 tick 事件；
   - 第 2 段（`0x470989`）：当 `state == 2 (WaitingForFunctions)`、`TurnManager::get_end_of_turn_tick`（`0x462ec0`）有效、`now_tick >= end_of_turn_tick` 且标志 `[self+0x11c] != 0` 时，自动调用 `fire_functions`（`0x470eb0`），按已提交内容结算〔逐位〕；
   - 第 3 段（`0x470a04`）：检查 `[self+0xc0] == 1` 且 `now_tick > [self+0xc4]` 时回到 `Setup`（语义待确认，写点未定位）〔推断〕。
2. **胜方字节表（`set_state`，`0x4780c0`）**：
   - 写入 `[self+0x120] = state` 并发 `GameStateInfo`(30)；进入 `EndingGame` 时调用 `get_alive_teams`（`0x473520`）并按 `[self+0xc8]`（是否设过回合上限）写胜方字节 `[self+0x11f]`：`0 = Team1`、`1 = Team2`、`2 = 无人胜/平局`（双方均存活且设过回合上限 → 写 `1` 即 `Team2` 胜）〔逐位〕。
3. **回合计数与上限 setter**：
   - `set_turn_limit`（x86 `0x472400`，arm64 `0x4a84f0`）：写 `(has_limit, limit)` 到 `[+0xc8..+0xcc]`，发 `TurnLimitInfo`(57)〔逐位〕；
   - `set_turn_count`（x86 内联，arm64 `0x4a8460`）：写 `turn_count` 到 `[+0x118]`，发 `TurnCountInfo`(58)〔逐位〕。
4. **事件订阅（`new`，`0x477bc0`）**：订阅 7 条事件——`new_connection_event`、`entity_removed_event`、`tick_event`、`connection_removed_event`、`function_points_event`、`skin_graphics_info_event`、`chat_message_event`〔逐位〕。

### 5.2 函数清单与我方对应

| # | 原版函数 | x86 vaddr | 大小 (x86/arm64) | 职责摘要 | 我方落点 |
|---:|---|---:|---|---|---|
| 1 | `serialize` | `0x46f020` | 160 / 244 | `GraphwarGameState` 8 变体序列化（跳表 `0x1c17c0`） | `turnstate::GameState::as_str` |
| 2 | `deserialize` | `0x46f0c0` | 592 / 796 | JSON 反序列化（跳表 `0x1c17e0`） | `turnstate::GameState::from_str` |
| 3 | `visit_str` | `0x47a930` | 432 / 652 | 按长度跳表（`0x1c1814`）匹配变体名 | `turnstate::GameState::from_str` |
| 4 | `add_target` | `0x46f310` | 896 / 1076 | 注册靶子：队伍 + `"target"` 外观 + 模块存取 | `Match::add_target` |
| 5 | `start_game` | `0x46f690` | 4528 / 3996 | 初始化对局、函数槽与首回合 | `Match::new` + `begin_turn`（部分） |
| 6 | `handle_tick` | `0x470840` | 816 / 784 | tick 转发 + 超时自动开火 + 回 `Setup` 计时 | `Match::handle_tick` / `should_auto_fire` |
| 7 | `set_all_alive` | `0x470b70` | 832 / 892 | 两类实体各刷一趟 `LifeManager::set_alive` | `Match::set_all_alive` |
| 8 | `fire_functions` | `0x470eb0` | 5456 / 4864 | 计算当前回合弹道 → 调 `execute_results` | `Match::fire_functions` |
| 9 | `set_turn_count` | 内联 | — / 124 | 写 `[+0x118]` 发 `TurnCountInfo`(58) | `Match::set_turn_count` |
| 10 | `set_turn_limit` | `0x472400` | 112 / 124 | 写 `[+0xc8/+0xcc]` 发 `TurnLimitInfo`(57) | `Match::set_turn_limit` |
| 11 | `execute_results` | `0x472470` | 4272 / 3712 | 排空事件队列：激活 tick / 计划死亡 / 排队挖洞 | `Match::execute_results` |
| 12 | `get_alive_teams` | `0x473520` | 640 / 680 | 枚举生命表返回 `(t1_alive, t2_alive)` | `Match::get_alive_teams` |
| 13 | `remove_all_players` | `0x4737a0` | 544 / 532 | 清空房间玩家 | 未实现 |
| 14 | `request_new_player` | `0x4739c0` | 832 / 1356 | 满 10 人拒绝；建玩家、分队、配色 | `Match::register_player`（部分） |
| 15 | `handle_chat_message` | `0x473d00` | 336 / 380 | 聊天事件转发 | 未实现 |
| 16 | `request_change_team` | `0x473e50` | 848 / 936 | 切换队伍并按新队池重配色 | 未实现 |
| 17 | `handle_graphics_info` | `0x4741a0` | 752 / 784 | 写外观三件套 | 见 `graphwar_graphics_manager` |
| 18 | `setup_and_start_game` | `0x474490` | 1408 / 1184 | 生成自定义关卡 → `start_game` | 未接线 |
| 19 | `add_soldier_to_player` | `0x474a10` | 2736 / 2856 | 为玩家添加士兵与外观 | `Match::register_player`（部分） |
| 20 | `report_fired_function` | 内联 | — / 236 | 向事件队列压入已开火事件（arm64 `0x4ab5dc`） | 未独立实现 |
| 21 | `request_fire_function` | `0x4754c0` | 208 / 224 | 校验提交后调 `fire_functions` | `Match::fire`（部分） |
| 22 | `request_remove_player` | `0x475590` | 800 / 812 | 移除指定玩家 | 未实现 |
| 23 | `handle_function_points` | `0x4758b0` | 320 / 300 | 转发弹道点事件 | 未独立实现 |
| 24 | `queue_end_turn_trigger` | `0x4759f0` | 1376 / 1420 | 判胜负 / 靶子复位 / 推进下一回合 | `Match::end_turn` + `ending` |
| 25 | `request_update_function` | `0x475f50` | 976 / 916 | 更新当前回合士兵的函数文本 | 见 `graphwar_game_server` |
| 26 | `set_player_num_soldiers` | `0x476320` | 400 / 460 | 增删玩家士兵至目标数 | 未实现 |
| 27–29 | `request_{axis,time,turn}_mode_change` | `0x4764b0`..`0x476730` | 320/320/256 | 切换轴/时间/回合模式并发 info | 未实现 |
| 30 | `remove_soldier_from_player` | `0x476830` | 496 / 528 | 移除士兵 | 未实现 |
| 31 | `handle_entity_removed_event` | `0x476a20` | 1824 / 1648 | 处理实体移除（必要时触发 `fire_functions`） | 部分 |
| 32 | `handle_new_connection_event` | `0x477140` | 720 / 740 | 向新连接补发房间状态 | 未实现 |
| 33 | `request_function_mode_change` | `0x477410` | 304 / 368 | 切换函数模式并发 info | 未实现 |
| 34 | `handle_connection_removed_event` | `0x477540` | 1440 / 1300 | 处理连接断开（可调 `execute_results`） | 未实现 |
| 35–41 | `subscribe_to_events_*` ×7 | 内联 | — / 7×48 | 7 个事件订阅闭包 | 未实现 |
| 42 | `new` | `0x477bc0` | 992 / 1004 | 初始化表并完成 7 项订阅 | `Match::new` |
| 43–44 | `set_lock` / `set_name` | `0x477fa0` / `0x478010` | 112 / 176 | 设置房间锁/房名并发 info | 未实现 |
| 45 | `set_state` | `0x4780c0` | 560 / 652 | 写状态字节、发 `GameStateInfo`(30)、算胜方字节 | `turnstate::winner_byte` |

注：`0x3caa20` 是 HashMap 泛型探测实例而非本模块方法，不计入 45 项。

---

## 6. 对局界面控制器（`graphwar_play_screen_control`）

`graphwar_play_screen_control` 有 10 个已定位函数，位于 `0x3d9000`..`0x3dcbb0` 与 `0x522070`（实现骨架见 `src/graphwar_play_screen_control.rs`）〔观测〕：

| # | x86 vaddr | 大小 | 职责 | 证据等级 |
|---:|---|---:|---|---|
| 1 | `0x3d9000` | `0x3c0` | 写 `VictoryPlayerContainer1` / `SkinIcon` 贴图与 `f(x) = ` 标签 | 观测 |
| 2 | `0x3d9b50` | `0x2f0` | **回放视图**：5 控件置 `(0, 0, 0, 1, 1)` | 观测 |
| 3 | `0x3d9e40` | `0x2f0` | **对局视图**：5 控件置 `(1, 1, 1, 0, 0)` | 观测 |
| 4 | `0x3da130` | `0x12b0` | **胜负横幅**：引用 `Team 1/2 Victory!`、`YOU WON`、`YOU DID NOT WIN`、`YOU lOST`（小写 L）、`Tie!` | 观测 |
| 5 | `0x3db3e0` | `0x1090` | 往胜利横幅展示位填入 `SkinIcon` / `FaceIcon` / `HatIcon` 贴图（被 `0x3da130` 调 3 次） | 观测 |
| 6–7 | `0x3dc470` / `0x3dc630` | `0x1c0`×2 | 小整数键哈希表查找节点句柄 | 推断 |
| 8 | `0x3dc7f0` | `0x3c0` | 通过 `*0x9bb030`（`0x514b40`）订阅 `function_info_event` 与 `function_fire_event` | 观测 |
| 9 | `0x3dcbb0` | `0x2250` | **界面聚合刷新**：更新 `f(x) = ` / `dy/dx = ` 文本、5 控件组与颜色调制（无状态机分支） | 观测 |
| 10 | `0x522070` | `0x480` | 捕获 `TimerLabel` / `ViewFunctionButton` / `ShowNames` / `PlayPauseButton` / `YButton` 的闭包 | 观测 |

**关键边界事实**：
- **视图切换 5 控件**：`LeftButtonGrid`、`RightButtonGrid`、`FireContainer`（对局视图开启）与 `LeftReplaysButtonsGrid`、`RightReplaysButtonsGrid`（回放视图开启），通过 `*0x9ba978`（addend `0x8ab200`，强推断 `CanvasItem::set_visible`）设置布尔值〔观测〕。
- **不负责弹道清除**：本模块 10 个函数均不引用 `function_active_event` 或 `function_points_event`。事件到达时的部分 UI 反应被内联进了 `graphwar_remote_event_handler`（`0x3dee00` 含 11 条本模块行号锚点），对 `state == 6` 的界面触发则在 `graphwar_root_node`（`0x3a5760` / `0x3afcf0`）内完成〔观测〕。

---

## 7. 仍未确定项

1. **`DeathEffect` 与 `AshEffect`** 的选择条件〔未知〕。
2. **同时回合制收集阶段的超时规则**〔未知〕（注：真并列到达规则已按三平台排序器指令闭环，见 §3.1 与 [`CONFLICTS.md`](CONFLICTS.md) C-11）。
3. **`handle_tick` 第 3 段（`[+0xc0]/[+0xc4]` → 回 `Setup`）**与 **`[+0x11c]` 标志**的写入点〔未知〕。
4. **`0x3da130` 胜负横幅选择逻辑**（6 条文案分别对应何种输入分支）以及 **`0x3dcbb0` 入参 `[T_b+0x1e0]/[+0x220]`** 的具体类型〔未知〕。
5. **`QueueDestroyObstacle` 在同时回合批内的精确排序位置**〔未知〕。

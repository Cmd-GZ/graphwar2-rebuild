# 15 · 目标、生命、致死与胜负判定

本篇记录士兵与靶子的致死规则、射手不自伤机制、死亡在协议上的生命周期、单发全清关卡的靶子复位规则，以及全游戏唯一的胜负判定模型。

- 战役 21 关参数见 [`10-campaign.md`](10-campaign.md)
- 回合状态机与同时回合制见 [`14-turn.md`](14-turn.md)
- 地址统一为 **ELF vaddr**（Ghidra 地址 = ELF vaddr + `0x100000`）。

---

## 1. 致死与生命规则

| 规则 | 结论 | 证据等级 |
|---|---|---|
| 血量模型 | **无血量 / 无伤害数值**，二值存活（碰到即死） | 观测（协议无伤害字段 + 实测） |
| 友军伤害 | **存在友军误伤**（同队与敌队同等判定） | 观测 + 逐位（命中遍历不按队伍过滤） |
| 穿透行为 | **弹道不被士兵或靶子阻挡**，穿过即死并继续飞行直至撞障碍或出界 | 观测（弹道越过死者继续飞至边界） |
| 致死半径 | 来自实体位置记录自带的 `radius` 字段（条目 `+0x18`，`0x3c4030` 读取），5,300 条回放 `PosInfo` 恒为 `0.5` | 观测 |
| 单发多杀顺序 | 按弹道弧长先后命中；同时回合制下同一实体每回合最多死一次，归属最早到达的一发 | 观测（152/152 死亡并集一致） |

### 死亡在协议上的三段记录

一次实体死亡在协议上产生三条 tick 对齐的消息〔观测〕：

1. `LifeQueuedDeath { entity_id, tick }`：计划死亡时刻（不立即生效）；
2. `EffectInfo { effect_id, pos_x, pos_y, effect_type: "DeathEffect", start_tick }`：**坐标等于死者站立位置**（而非弹道停点），`start_tick == tick`；
3. `LifeInfo { entity_id, alive: false }`：到达计划时刻后的最终状态确认（回放中常见同一死亡被服务端与客户端侧各播报一次，去重后与物理预测逐发一致）。

### 三张表与实体移除

〔观测〕Linux `0x454790` 的 72 B 管理器通过 `+0x10` 持有 `Arc<Mutex<GraphwarLifeData>>`，另在 `+0x18` 保存等待队列。Windows 2.0.60 的 `0x11b2e0`、`0x11b575`、`0x11c098` 也能区分这三份数据。

| 存储 | 键和值 | 谁写入 |
|---|---|---|
| 共享数据 `+0` | 实体 ID → 存活状态 | `0x454b40` 每次都写。`0x454950` 查到时给出 0 或 1，缺项返回 2 |
| 共享数据 `+0x30` | 实体 ID → 实际死亡 tick | `0x454b40` 收到 `Some(tick)` 时写入，收到 `None` 时移除。`0x453a60` 读这一张 |
| 管理器 `+0x18` | 预计 tick → 有序 ID 列表 | `0x453de0` 追加并广播 28。`0x454020` 取出键恰好相等的一桶，按顺序调用 `set_alive(id, false, Some(tick))` |

〔逐位〕原版事件泵对同一个 ID 的重复排队会重复发 27，漏过的 tick 仍留在表内。`0x454420` 在实体移除时先删两张共享表的对应项，解锁后清理**所有**桶内该 ID 的全部副本，保留其他 ID 的相对顺序及清空后的空桶。复用该 ID 的实体不会继承旧定时死亡。普通 `set_alive` 不取消等待项。重连 `0x454120` 只重发第一张表。

〔观测〕客户端遇到 `LifeInfo`，先查全部等待列表，含已错过的桶。命中就忽略本条，未命中才提交状态。渲染时间以管理器真正发布的 `LifeInfo` 为准。回合轮转以 `state & 1` 判活，绘制入口检查非零，两者对缺项的处理不同。原版轨迹与复算范围见 [06-verification.md](06-verification.md) §18。

---

## 2. 射手不自伤（按实体 ID 排除）

在服务端开火结算函数 `graphwar_shot_calculator`（`0x3c2bc0`，10,598 B）中，顺序执行三步〔观测〕：
1. **算弹道**（`0x3c2db5`）：调用采样器 `0x3c2530` 生成点序列；
2. **找停止点**（`0x3c3770`）：跨所有开火按点序号锁步测试 1000×600 障碍掩膜，撞障即停并在停止点挖洞（`fill=0xFF, r=0.5`）；
3. **判命中**（`0x3c3cea`）：遍历实体表，计算点到弹道的最短距离 `< radius` 即记录命中。

**不自伤的唯一机制是按 `entity_id` 跳过射手本人**：
- 在 `0x3c4452`（非空弹道分支）与 `0x3c3e81`（空弹道分支）直接用 `cmp` 将当前遍历实体 ID 与开火记录 `+0x18` 的 `owner_id` 比较，相等则 `continue`〔观测〕。
- **不是**“跳过开头若干点”（起点由二分查找定位），也**不是**“在射手脚下挖洞豁免”（全函数仅一处 `rasterize`，作用于停点）。
- **同时回合制下的边界**：豁免仅针对**自己那一发**，不提供整回合免疫。样本 `1782642754`（tick 48967）中两名同时开火的射手 `153655` 与 `153430` 互相击毙对方，验证了“按发豁免、按批前存活态并行判定”〔观测〕。

---

## 3. 靶子实体与 `graphwar_target_manager`

### 3.1 靶子本质上是 `Team2` 的普通实体

开场构造靶子的函数 `add_target`（`0x46f310`）依次为目标实体登记四条信息〔逐位 + 观测〕：
- `TargetInfo { target_id }`（tag 23）
- `TeamInfo { entity_id, team: Team2 }`（全 21 处调用点均传入 `esi = 1` = `Team2`）
- `SkinGraphicsInfo { entity_id, graphics_str: "target" }`
- `EntityEffectInfo { entity_id, effect_type: "SparkEffect" }`

靶子不移动、不重生、不销毁实体（111 份含靶子的回放中 0 次出现靶子的 `EntityRemoved` 或 `RemoveTeam`），且 `0x46f310` 经 GOT 槽 `0x9bbed8` 的 **21 处调用点全部落在关卡构造/开场函数内**，对局运行期不存在任何重建靶子的调用〔逐位 + 观测〕。

### 3.2 `graphwar_target_manager` 的完整职责

`graphwar_target_manager.rs` 仅含 4 条 `panic::Location`（行号 `35 / 65 / 74 / 84`），维护单张 `HashSet<u32>`，包含 3 个职责〔逐位〕：
1. **构造与订阅**（`0x465910`）：经 `0x3d38f0`（GOT `0x9bac88`）订阅 `new_connection_event` 与 `entity_removed_event`；
2. **新连接补发**（`0x465780`）：使用 hashbrown `RawIter` 遍历 `HashSet<u32>`，逐个压入 `TargetInfo`(23)（早期文档误读的“SIMD 像素扫描”已推翻）；
3. **实体移除**（`0x465870`）：断言事件 tag == 14，从 `HashSet<u32>` 删除对应 ID。

---

## 4. 胜负判定与单发靶子复位（原版统一规则）

原版没有“打靶关 vs 对战关”两套分离代码，而是由 `get_alive_teams`（`0x473520`）与 `queue_end_turn_trigger`（`0x4759f0`）共同实现的一套统一规则〔逐位〕：

### 4.1 胜负判定（唯一规则）

每次回合结束执行 `queue_end_turn_trigger`（`0x4759f0`）并先推进/广播 `TurnCountInfo`：

1. **检查队伍存活**：调用 `get_alive_teams`（`0x473520`），枚举生命表中所有存活实体的所属队伍（士兵与靶子均在生命表内，靶子属于 `Team2`），得到 `(t1_alive, t2_alive)`。
   - 若 `t1_alive == false` 或 `t2_alive == false` → 转入 `EndingGame`；
   - 胜方由 `set_state`（`0x4780c0`）计算：仅 `Team1` 存 → `Team1` 胜（打靶关清完靶子即 `Team2` 全灭 → `Team1` 胜）；仅 `Team2` 存 → `Team2` 胜；双双全灭 → 平局（胜方字节 `2`）〔逐位〕。
2. **检查回合上限**：若两队均有存活，且已设回合上限（`[self+0xc8] == 1`）且 `turn_count >= turn_limit` → 转入 `EndingGame`，胜方字节硬编码写 `1`（**`Team2` 胜**，即玩家失败）〔逐位〕。
3. **未结束**：推进下一回合（`TurnManager::next_turn`）。

### 4.2 单发全清关卡的靶子复位

在 `queue_end_turn_trigger`（`0x4759f0`）中，若对局未结束，函数紧接着检查标志位 **`[rbx + 0x11d]`**（`0x475a91`）〔逐位〕：

- 当 **`[rbx + 0x11d] == 1`** 且 **`Team2`（靶子）仍有存活**时，对所有靶子调用 `LifeManager::set_alive(id, alive=true, mode=0)`（`0x454b40`），即把已击毁的靶子全部翻回存活态并广播 `LifeInfo { alive: true }`。
- **不恢复障碍挖洞**：`ClearObstacles` 在 401 份回放中仅在开局出现，复原过程不触碰障碍掩膜〔观测〕。
- **不重置 `turn_count`**：回合计数在复位判定前已递增，复位不会退回计数〔逐位〕。
- **哪些关卡启用该标志（C-04 已关闭，三平台 21/21 指令闭环〔逐位〕）**：
  - `setup_level_*` 持有 `Rc<RefCell<GraphwarGameStateManager>>`（`RcInner` 头占 `0x18`），因此 `gsm + 0x11d == RcInner + 0x135`。构造清零位于 Linux `0x522d44`（`mov word [rbx+0x135], 0`）/ Win RVA `0x1400a2`。
  - 全 21 关中**恰好 5 关**（描述含 *"in a single shot"*）显式写入 `1`，其余 16 关（含 `Level 3`）零写入，Linux x86-64 / Android arm64 / Windows 2.0.60（`fixtures/windows_campaign_target_reset.json`）完全一致：`Level 6`（Linux `0x4a16c4` / arm64 `0x3f8b70` / Win `0x71f48`）、`Level 8`（`0x4a37cf` / `0x3fac94` / `0x73f3f`）、`Level 10`（内联 `0x49a1b4` / `0x3f10ec` / `0x6afee`）、`Level 13`（内联 `0x49c2e0` / `0x3f2ff8` / `0x6ce62`）、`Level 17`（`0x4a9875` / `0x400d60` / `0x79988`）；详见 [`CONFLICTS.md`](CONFLICTS.md) C-04。
  - 401 份冻结回放语料中 0 次出现“部分命中靶子”样本，因此复位时刻是否伴随额外视觉特效（如 `SparkEffect`）尚属〔未知〕。

---

## 5. 物理链路与击杀数验证口径

- 早期 `step = 0.5` 下的验证已被实况步长 **`step = 0.01`** 取代：在 0.01 步长下，63 发完整曲线停点中位差 `0.000000`（62/63 误差 `< 0.06`），82 发同时回合样本死亡并集 **152/152**（0 漏报、0 多报），顺回合对照局 11/11 回合、31/31 死亡完全一致〔观测〕。
- 401 份回放全量基线的死亡与销毁命中率见 [`06-verification.md`](06-verification.md) §2。

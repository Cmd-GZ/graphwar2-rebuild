# 10 · 战役、关卡数据与玩家元信息

本篇记录 21 个战役关卡的静态参数与生成链、本地存档格式、队伍与颜色分配规则，以及玩家元信息相关的管理模块（`team` / `soldier` / `rank` / `player` / `name` / `color` / `local_player` / `lobby`）。

- 关卡生成算法见 [`11-levelgen.md`](11-levelgen.md)，随机源见 [`12-rng.md`](12-rng.md)
- AI 进化参数见 [`13-ai.md`](13-ai.md)
- 胜负判定与靶子复位规则见 [`15-target-life.md`](15-target-life.md)
- 地址统一为 **ELF vaddr**（Ghidra 地址 = ELF vaddr + `0x100000`）。

---

## 1. 关卡数据的存储位置

21 个战役关卡（`level_0` … `level_20`）的元数据与开场配置均硬编码在 `libgraphwarrust.so` 的 `.text` 与 `.data.rel.ro` 中，不来自外部数据文件或服务器下发〔观测 + 逐位〕：

- **元数据表**　〔观测〕`GraphwarLevelManager::new`（Linux `0x4ad380..0x4af54a`）连续调用 `0x442aa0` 插入 21 项。键为 `level_<n>`，值包含标题、描述、可选回合上限和模式字。`get_level_data`（`0x4a51c0`）在预览时按键查表。双端返回指针和字段比对见[安卓源码组归属与关卡预览表](06-verification.md#56-安卓源码组归属与关卡预览表)。
- **开场配置与命令分派**：`0x499740` 接收按钮的 `level_<n>` 命令键（7 字节键 `level_0..9` 在 `0x49976d`..`0x49983e`，8 字节键 `level_10..20` 在 `0x499865`..`0x49992d`），内联了 8 关（0/10/1/11/2/12/3/13），其余 13 关为独立开场函数〔逐位〕。〔观测〕服务端调用后未见读取布尔结果。满房第 5 关可先派发事件却不开局。判定时核对实际的 `start_game` 调用，见[关卡分派结果](06-verification.md#789-用实际开局判断关卡分派结果)。〔推断〕玩家版各关和外层均返回 `()`。研究版的布尔值只用于标记是否开局。建人失败前的事件与取号仍会保留，见[分派末端](06-verification.md#797-关卡分派末端和建人结果)。
- **生成驱动**：每关开场调用 `0x466d20` 并传入两个闭包（fat pointer：data + `.data.rel.ro` vtable），分别对应障碍生成预设（闭包 A）与布局接受谓词（闭包 B）〔观测〕。
- **源码位置**　〔观测〕`src/graphwar_level_manager.rs` 的 `GraphwarLevelManager::new` 逐项建立预览表，`setup_level_0` 至 `setup_level_20` 分别配置实际对局。进度存取和按钮可见性在 `src/graphwar_campaign_control.rs`。`re/scaffold/campaign_level_diagnostics.rs` 的 `LEVEL_INFO` 合并预览和开局参数，供研究与自检使用。见[预览表的构造和查询](06-verification.md#850-战役预览表的构造和查询)。

---

## 2. 本地存档与配置文件

### 2.1 `user://campaign.save`

| 属性 | 规格 | 证据等级 |
|---|---|---|
| 路径常量 | `.rodata 0x1bfe28`（长度 20）`"user://campaign.save"` | 逐位 |
| 编码格式 | 纯文本单行 `level_<n>`（0 基，**末尾严禁换行或空白**） | 逐位 |
| 读路径 | `0x418170`：`FileAccess::open(..., READ=1)` → 整文件读入 `String` → `0x417ef0` 按 `"_"` 分隔并收集到 `Vec<&str>`，末段解析为 `u32` | 观测（类型）/ 逐位（解析结果） |
| 写路径 | `0x4183b0`：返回 `()`（非 `bool`）；先读旧值，仅当「旧值解析失败」或「新旧均有效且 `new > old`」时以 `WRITE=2` 调用 `FileAccess::store_string`（`0x3ea720`，无尾换行）落盘；Linux `0x3afdde` 从 `GraphwarRootNode::check_save_level` 调用 | 逐位（文件内容）/ 观测（调用关系） |
| 刷新解锁 | 无论 `open(WRITE)` 是否成功，均重解析 `level_name` 并以 `n.wrapping_add(1)` 调用 `0x418820(self, n + 1)`；91 场景机器码对拍见 `re/tools/campaign_control_oracle.py --check` | 逐位 |

**关键细节**：
- 存档只记录**已通关的最高关卡下标**（打完第 1 关写入 `level_0`，7 字节无尾换行），不存星级或分数〔观测〕。
- `str::parse::<u32>()` 不跳过空白字符，若手动在文件末尾加入 `\n`，解析失败会导致进度归零〔逐位 + 观测〕。
- `0x4183b0` 的单调写入分支（`0x418570`..`0x4185b7`）：旧值无效时允许写入；旧值有效但新串无效时不写入（避免损坏已有存档）；两者均有效时仅当 `new > old` 才写入〔逐位〕。

**什么时候写入**〔观测〕　Linux 2.0.60 的首关胜利弹窗出现时，下一关仍锁定。点退出或等它自动回到选关页后，下一关解锁，进度文件才出现。重玩低于已有进度的关卡不会回退。写盘失败时按钮照样可能解锁，重启后能否保留要看文件。两个调用点、胜方条件和分支实验见[战役胜利后的存档时机](06-verification.md#103-战役胜利后的存档时机)。

〔观测〕普通读取先解析再关文件。覆盖存档则先释放文件引用，再转换旧文本。主动退出时保留选关键到解除隐藏静音后，自动返回时保留原键。两条路径的借用与保存时机见[战役控制器与退出时的关卡键](06-verification.md#251-战役控制器与退出时的关卡键)。

### 2.2 `user://player.config`

| 属性 | 规格 | 证据等级 |
|---|---|---|
| 路径常量 | `.rodata 0x1bfe12`（长度 20）`"user://player.config"` | 逐位 |
| 读 / 写函数 | 读 `0x4166b0`（按 `:` 切分，分隔符长度 1）；写 `0x417560`（逐行写 `key: value\n`，字段名由立即数拼写进缓冲） | 观测 |
| 字段集 | 固定次序 `name`、`skin`、`face`、`hat`、`muted`，末尾有换行；外观取保存用三项（无 `[section]` 头，非 Godot `ConfigFile`） | 逐位（`fixtures/player_config_truth.jsonl`） |

〔观测〕Android 与桌面版的读盘初值不同。Android 成功读入外观后，当前外观来自文件，保存用外观仍为初始三项。此处只描述初始化，不能据此判断后续平台回调。见[跨平台档案对照](06-verification.md#102-根节点与玩家档案初始化)。

状态切换、读盘/OS 名字回退（`USERNAME -> USER -> "player"`）、保存条件及 110 场景原版机器码复跑命令见 [玩家档案状态与读写协议](16-client.md#264-玩家档案状态与读写协议)。

### 2.3 `user://local_ip.config`

〔观测〕`GraphwarSetupControl::process`（`0x4d3180`）在本机有服务端时读取此文件（路径 `0x1c2dce`，22 字节）。文本恰为 `0` 才跳过探测。其他情况尝试写 `0`，调用 `local_ip()`，返回后尝试写 `1`。成功则将连接地址中的 IP 换成本机 IP，保留原端口。失败则保留原地址。留下 `0` 还可能是第二次写打开失败。端口和标志的实测见[准备页地址](06-verification.md#196-准备页的连接地址与本机探测)。

---

## 3. 解锁规则

1. **关卡总数 = 21**：三处独立证据一致——`CampaingLevelsButtons.gdc` 的 `for i in 21:` 循环、`GraphwarLevelManager::new` 的 21 个表项、`0x418820` 内的 `0..=20` 循环上界 `cmp ebp, 0x14`（`RangeInclusive` 迭代边界，不对入参 `max_visible` 钳位；缺节点在 Linux `Location 0x955598` 触发 `Option::unwrap` panic）〔逐位〕。
2. **解锁谓词与 UI 属性（C-16 / C-17 已闭环）**：`0x418820(self, limit)` 遍历 `0..=20` 号按钮，计算无符号比较 `setbe sil`（即 `i <= limit`，`0x418a10`..`0x418a14`），并仅经 `*0x9ba978 -> 0x8ab200`（绑定 `CanvasItem` / `set_visible` / hash `0x9a2976c2`，与 arm64 `0x393700` 及 Win `0x18015dcf5` 一致）调用 **`CanvasItem::set_visible(i <= limit)`**，绝不调用 `BaseButton::set_disabled`〔逐位〕。
3. **语义与开机载入**：开机时 `load_current_level`（Win `0x18015d670`，Linux 内联于 `RootNode::ready` `0x3a3ec5..0x3a3edf`）取 `get_current_level().map(|n| n.wrapping_add(1)).unwrap_or(0)` 并刷新可见性；通关第 `n` 关（存档为无尾换行 `level_<n>`）后，写路径以 `n.wrapping_add(1)` 调用 `0x418820`，使 `0..=(n + 1)` 号按钮可见，即已通关关卡与下一关均可进入（详见 [CONFLICTS.md](CONFLICTS.md) C-16/C-17 与 `fixtures/campaign_control_truth.jsonl`）〔逐位〕。

---

## 4. 21 关权威参数表

### 4.1 关卡参数总表

证据来源：`S` = 开场臂立即数与调用次数，`C` = `.data.rel.ro` 闭包记录与预设 thunk，`R` = 401 份冻结回放语料运行时核对（21/21 全匹配）〔逐位 + 观测〕。

| 第几关 | 按钮键（0 基） | 标题 | 障碍模式 | `min_count` | 士兵 | 目标 | Bot 难度值 / 皮肤 | 回合上限 | 模式 `func / turn / axis` |
|---:|---|---|---|---:|---:|---:|---|---:|---|
| 1 | `level_0` | `Level 0` | 无障碍 | — | 1 | 1 | — | 无上限 | `0 / 0 / 3` |
| 2 | `level_1` | `Level 1` | 无障碍 | — | 1 | 1 | — | 5 | `0 / 0 / 3` |
| 3 | `level_2` | `Level 2` | 中心单障碍 | — | 1 | 1 | — | 5 | `0 / 0 / 3` |
| 4 | `level_3` | `Level 3` | 中心单障碍 | — | 2 | 3 | — | 10 | `0 / 0 / 3` |
| 5 | `level_4` | `Level 4` | 散布式 | 15 | 1 | 1 | — | 10 | `0 / 0 / 3` |
| 6 | `level_5` | `Level 5` | 散布式 | 5 | 2 | 0 | `3` / `bot_0` | 无上限 | `0 / 0 / 3` |
| 7 | `level_6` | `Level 6` | 散布式 | 10 | 1 | 2 | — | 6 | `0 / 0 / 3` |
| 8 | `level_7` | `Level 7` | 散布式 | 6 | 1 | 1 | — | 1 | `0 / 0 / 3` |
| 9 | `level_8` | `Level 8` | 散布式 | 10 | 1 | 3 | — | 6 | `0 / 0 / 3` |
| 10 | `level_9` | `Level 9` | 散布式 | 5 | 3 | 0 | `25` / `bot_2` | 无上限 | `0 / 0 / 3` |
| 11 | `level_10` | `Level 10` | 散布式 | 10 | 1 | 2 | — | 6 | `0 / 0 / 2` |
| 12 | `level_11` | `Level 11` | 散布式 | 5 | 3 | 0 | `50` / `bot_3` | 无上限 | `0 / 1 / 2` |
| 13 | `level_12` | `Level 12` | 中心单障碍 | — | 1 | 1 | — | 5 | `0 / 0 / 1` |
| 14 | `level_13` | `Level 13` | 散布式 | 10 | 1 | 2 | — | 5 | `0 / 0 / 1` |
| 15 | `level_14` | `Level 14` | 散布式 | 5 | 4 | 0 | `100` / `bot_3` | 无上限 | `0 / 1 / 1` |
| 16 | `level_15` | `Level 15` | 散布式 | 10 | 5 | 0 | `250` / `bot_4` | 无上限 | `0 / 0 / 0` |
| 17 | `level_16` | `Level 16` | 无障碍 | — | 1 | 1 | — | 无上限 | `1 / 0 / 3` |
| 18 | `level_17` | `Level 17` | 散布式 | 10 | 1 | 2 | — | 6 | `1 / 0 / 3` |
| 19 | `level_18` | `Level 18` | 散布式 | 10 | 3 | 0 | `100` / `bot_3` | 无上限 | `1 / 0 / 3` |
| 20 | `level_19` | `Level 19` | 散布式 | 10 | 4 | 0 | `100` / `bot_3` | 无上限 | `1 / 0 / 1` |
| 21 | `level_20` | `Level 20` | 散布式 | 15 | 5 | 0 | `250` / `bot_4` | 无上限 | `1 / 0 / 0` |

**字段编码说明**：
- **模式四字节**（`+0x38..+0x3b`，立即数 `0x05_aa_tt_ff`）：
  - `func`：`0 = NormalFunction`（`y = f(x)`），`1 = DiffEqFunction`（`y' = f(x, y)`）〔逐位〕；
  - `turn`：`0 = SequentialTurns`，`1 = SimultaneousTurns`（仅 `Level 11`、`Level 14`）〔逐位〕；
  - `axis`：`3 = EveryUnit`、`2 = EveryFive`、`1 = OnlyMain`、`0 = NoAxis`（21/21 与运行时 `AxisModeInfo` 一一对应）〔逐位 + 观测〕；
  - `byte3`：21 关恒为 `0x05`，运行时 `TimeModeInfo` 21/21 为 `TimerInf`〔观测〕。
- **Bot 难度值**：即 `bot_added_event` 载荷中的代数上限 `level`（`3/25/50/100/250`）。其分档与皮肤映射见 [`13-ai.md`](13-ai.md) §1（第 12 关 `level_11` 的 `50` 落入 `26..=100` 区间，对应 `bot_3`、普通模式种群 200、`limit = 15`，最多跑 50 代）〔观测〕。
- **弹窗回合上限（`LevelData +0x30..+0x38`，`Option<u32>`）与 `level_10` 原版差异**：`JoinLevelPopUp` 预览框的 `TimeModeButton` 读取 `LevelData +0x30..+0x38`：为 `Some(n)` 时清空按钮图标并设置文本为 `n`（`TurnLimitText.gd`），为 `None` 时显示 `texture_loader.time[mode]` 并清空文本。**原版二进制特异点**：`level_10` 在构造预览表时（Linux `0x4ae240` / Win `0x18007de29`）中 `LevelData.turn_limit = Some(4)`，而实际开局回合上限为 `Some(6)`〔逐位〕。玩家版直接写入该项的预览上限，客户端查表读取 `LevelData.turn_limit`。研究侧用 `CampaignLevel::popup_turn_limit()` 单独核对这个例外。
- **单发全清关卡（C-04 已关闭）**：三平台 21/21 指令确认仅 `Level 6/8/10/13/17` 经 `RcInner + 0x135`（即 `gsm + 0x11d`）写入 `1`（Linux `0x4a16c4`/`0x4a37cf`/`0x49a1b4`/`0x49c2e0`/`0x4a9875`，构造清零 `0x522d44`），详见 [`15-target-life.md`](15-target-life.md) §4 与 [`CONFLICTS.md`](CONFLICTS.md) C-04〔逐位〕。
- **障碍公式**：散布式先取 `n = max(trunc(normal() * 7.0 + 15.0), min_count)`，再按 `r = max(normal() * 1.6 + 2.6, 0.8)` 生成；中心单障碍在 `(0, 0)` 生成 1 颗半径 `u * 5.0 + 3.0` 的圆〔逐位〕。详情见 [`11-levelgen.md`](11-levelgen.md)。

### 4.2 21 关描述原文（`.rodata` 逐字节）

| 关（0 基） | `.rodata` 地址 | 长度 | 原文（保留原版拼写） |
|---:|---|---:|---|
| 0 | `0x1c21b1` | 40 | Write a function of x to hit the target. |
| 1 | `0x1c21d9` | 153 | A constant is always added to your function. You can see it on the bottom right corner of the screen. It makes sure the function is shot by your soldier. |
| 2 | `0x1c2272` | 129 | There are obstacles in the cartesian plane that don't let your function go through. Try to make a function that goes around them. |
| 3 | `0x1c22f3` | 94 | You now have multiple soldiers in your team. At each turn you will shoot from a different one. |
| 4 | `0x1c2351` | 45 | Try going around a plane with more obstacles. |
| 5 | `0x1c237e` | 42 | Play against an opponent that shoots back. |
| 6 | `0x1c23a8` | 60 | You must hit these targets in a single shot to destroy them. |
| 7 | `0x1c23e4` | 38 | Destroy your target in your first try. |
| 8 | `0x1c240a` | 49 | Hit all targets in a single shot to destroy them. |
| 9 | `0x1bcaa0` | 32 | Play against a smarter opponent. |
| 10 | `0x1c243b` | 80 | Hit all targets in a single shot to destroy them. The finer grid lines are gone. |
| 11 | `0x1c248b` | 111 | Play against an opponent on a plane with fewer grid lines. You and the opponent are also firing simultaneously. |
| 12 | `0x1c24fa` | 47 | Most grid lines are gone. Try hitting a target. |
| 13 | `0x1c2529` | 37 | Destroy two targets in a single shot. |
| 14 | `0x1c254e` | 46 | Play against an opponent with almost no grids. |
| 15 | `0x1c257c` | 58 | The main axes are gone. The opponent is smarter than ever. |
| 16 | `0x1c25b6` | 251 | You are now writting a differential equation instead of a function. Write a differential equation in terms of x and y. Your shot will be the solution to the differential equation using the position of the soldier that shot it as the initial condition. |
| 17 | `0x1c26b1` | 88 | You must hit both targets in a single shot with a differential equation to destroy them. |
| 18 | `0x1c2709` | 46 | Fight an opponent with differential equations. |
| 19 | `0x1c2737` | 67 | Fight an opponent with differential equations with less grid lines. |
| 20 | `0x1c277a` | 64 | Fight an opponent with differential equations and no grid lines. |

注：`Level 16` 原文中的 `writting` 为原版自带拼写，代码中按原样保留〔逐位〕。

---

## 5. 关卡开场分支与闭包表

`0x499740` 与 13 个独立开场臂的入口及 21 对 `.data.rel.ro` 闭包记录（每条 0x28 字节，`+0x20` 为调用槽）如下〔观测〕：

| 关（0 基） | 分支入口 | `call 0x466d20` | 闭包 A 记录 / 障碍预设本体 | 闭包 B 记录 / 布局谓词本体 |
|---:|---|---|---|---|
| 0 | `0x499957` | `0x499db5` | `0x95a350` / `0x49e570`（无障碍） | `0x95a378` / `0x49e650` |
| 1 | `0x49a3f2` | `0x49a8bb` | `0x95a688` / `0x49eab0`（无障碍） | `0x95a6b0` / `0x49e880` |
| 2 | `0x49af3c` | `0x49b409` | `0x95a9d8` / `0x49f1c0`（中心单） | `0x95aa00` / `0x49eb90` |
| 3 | `0x49bb63` | `0x49beee` | `0x95ad40` / `0x49f370`（中心单） | `0x95ad68` / `0x49f360`（恒真桩） |
| 4 | `0x49f510` | `0x49f9f3` | `0x95afe8` / `0x49fe80`（散布 15） | `0x95b010` / `0x49fea0` |
| 5 | `0x4a04d0` | `0x4a09eb` | `0x95b308` / `0x4a12f0`（散布 5） | `0x95b330` / `0x4a0db0` |
| 6 | `0x4a1310` | `0x4a1835` | `0x95b580` / `0x4a2410`（散布 10） | `0x95b5a8` / `0x4a1cd0` |
| 7 | `0x4a2430` | `0x4a2913` | `0x95b8a0` / `0x4a2da0`（散布 6） | `0x95b8c8` / `0x4a2dc0` |
| 8 | `0x4a33f0` | `0x4a3940` | `0x95bbf0` / `0x4a2410`（散布 10） | `0x95bc18` / `0x4a3df0` |
| 9 | `0x4a43a0` | `0x4a48bb` | `0x95bee0` / `0x4a12f0`（散布 5） | `0x95bf08` / `0x4a4c80` |
| 10 | `0x499e1e` | `0x49a389` | `0x95c158` / `0x4a2410`（散布 10） | `0x95c180` / `0x4a5390` |
| 11 | `0x49a924` | `0x49aed2` | `0x95c460` / `0x4a12f0`（散布 5） | `0x95c488` / `0x4a5940` |
| 12 | `0x49b472` | `0x49b9a6` | `0x95c720` / `0x4a5e80`（中心单） | `0x95c748` / `0x4a6020` |
| 13 | `0x49bf41` | `0x49c4b5` | `0x95cae8` / `0x4a2410`（散布 10） | `0x95cb10` / `0x4a63d0` |
| 14 | `0x4a6980` | `0x4a6f59` | `0x95cdf0` / `0x4a12f0`（散布 5） | `0x95ce18` / `0x4a73b0` |
| 15 | `0x4a78f0` | `0x4a7ec6` | `0x95d098` / `0x4a2410`（散布 10） | `0x95d0c0` / `0x4a8320` |
| 16 | `0x4a8860` | `0x4a8d30` | `0x95d358` / `0x4a93e0`（无障碍） | `0x95d380` / `0x4a91b0` |
| 17 | `0x4a94c0` | `0x4a9a3f` | `0x95d6a8` / `0x4a2410`（散布 10） | `0x95d6d0` / `0x4a9f00` |
| 18 | `0x4aa640` | `0x4aabcc` | `0x95d9b0` / `0x4a2410`（散布 10） | `0x95d9d8` / `0x4aafc0` |
| 19 | `0x4ab500` | `0x4abaea` | `0x95dc10` / `0x4a2410`（散布 10） | `0x95dc38` / `0x4abf00` |
| 20 | `0x4ac440` | `0x4aca2a` | `0x95de88` / `0x49fe80`（散布 15） | `0x95deb0` / `0x4ace40` |

### 5.1 房间准备和派发次序

〔观测〕0、1、16 只清空障碍。2、3、12 清空后抽取一次半径，再添加中心障碍。两次写入分别借用障碍管理器，抽取半径期间已释放前一次借用。六个回调各有独立的源码位置，见[各关地形回调](06-verification.md#709-每关开场和地形回调的源码位置)。

〔观测〕按原版交给生成器的两组实参区分地形和布局。21 关有 21 个不同的布局回调。散布地形的 15 处调用共用 4 个入口，各自的弱引用操作和下限立即数都在回调内。比如 `level_20` 和 `level_4` 共用 `0x49fe80`，下限均为 15。`level_16` 与 `level_0` 的斜率条件相同，验收入口分别是 `0x4a91b0`、`0x49e650`。捕获数据与跨平台对应见[关卡开场和普通对局的生成回调](06-verification.md#63-关卡开场和普通对局的生成回调)。

〔观测〕Android `0x406b80` 先等待玩家，`0x406b9c` 再交给服务端。Linux `0x516fd0` 循环检查是否已连接，并从全局玩家表按连接号寻找名下玩家，未就绪就调用 `process` 后睡眠 1 ms。服务端 `0x4523f8` 从连接表选首条，`0x499afe..0x499b19` 取该连接的首名玩家。没有玩家、连接号不符或键名不匹配，均未见开局事件。连接移除本身不结束这段等待。四组移除后仍收到归属玩家的样本均进入设置函数。五组无归属玩家的样本只观察到第 100 次休眠，不能把观察上限当作超时。见[移除与提交](06-verification.md#179-断开事件与战役关卡提交)和[建关前的等待](06-verification.md#462-建关前先等谁)。握手前先到的 `PlayerInfo` 也可能满足条件，见[等待时序](06-verification.md#73-等待玩家与归属表查询)。

〔观测〕所有关都先取得 GameState、Player、Team、Mode，再按关卡取得其余管理器，之后才查有无玩家。无人时释放引用返回。各关查询顺序见 [§707](06-verification.md#707-选关时先取哪些管理器)。6、8、10、13、17 在第 4 次派发前就已开启部分命中重置。对战关新建玩家失败也会做第 4 次派发，再退出，见[满房和派发时点](06-verification.md#708-第四次事件派发时能看到什么)。

〔观测〕有玩家时，21 个分支均先改房名、设玩家为 Team1、调整士兵数，每次调用后都经 `0x3d3630` 派发，即使本次没有事件。打靶关整批添加 Team2 靶子后再派发一次。对战关走 `0x4739c0` 新建玩家，连接号与人类一致，然后指定 Team2、发送 `BotAdded`、设置士兵数。例见 `0x4a07f9` 及其后的 `0x4a080c`、`0x4a0851`、`0x4a08a6`、`0x4a08e2` 四次派发。接下来依各关顺序设置模式和回合限制，经 `0x466d20` 布阵后进入 `0x46f690`。返回时首回合事件仍在主队列里。

### 5.2 逐关布局验收

〔观测〕12 个靶关的验收回调先借靶子表，再借士兵表，最后借位置表。三份读借用覆盖最初的位置查询。对战关先借士兵表。第 3 号关的验收不读这些表。逐关入口、借用冲突和全部 96 处布局报错位置的实测见[布局回调的借用顺序](06-verification.md#710-战役布局回调的借用顺序和源码位置)。

〔观测〕下表用 0 基关卡号，按各关预设的实体数量列条件。打靶关的射手取士兵表首项，单靶取靶子表首项。多靶关的“全部”包括作为路径起点的靶子自己。路径表由 `0x467530` 计算，离开起点列后不能横向折返，详见 [格点路径](08-plane.md) §5。

| 关卡 | `0x46716a` 接受布局的条件 | 入口或内部地址 |
|---|---|---|
| 0、1、16 | 中心连线满足 `0.1 < abs(Δy / Δx) < 2`，等号和 NaN 都失败 | `0x49e7a8..0x49e7df`、`0x49e9d8`、`0x4a9308` |
| 2、4、7 | 直线探针至少一次被挡，且射手的路径列表里有目标。4 还要求射手 x < −15 且靶子 x > 15，7 的两道界分别为 −10 和 10 | `0x49ee0f`、`0x4a0102`、`0x4a022e`、`0x4a3022`、`0x4a314e` |
| 3 | 常量 true，仍需通过通用放置检查 | `0x49f360` |
| 6、17 | 射手 x < −10。分别查射手与最左靶的路径列表，存在的每一行必须可达全部靶子。最左同 x 时保留首个 | `0x4a201c..0x4a2024` |
| 8、10、13 | 射手 x < −10。若有射手行须可达全部靶子。另要求靶子表首项有路径行且可达全部靶子 | `0x4a4064..0x4a417c` |
| 12 | 直线探针命中障碍就返回 true，不调用路径函数。等于靶子 x 时继续取样，见[贴边与重试](06-verification.md#881-第十三关没通过筛选的位置去哪了) | `0x4a6253`、`0x4a6266` |
| 5、9、11、14、15、18、19、20 | 共用一次士兵表借用，先求路径再取人类士兵。每名射手都重新取一遍 Bot 士兵。每个有路径行的人类士兵都须能到达全部 Bot 士兵，未检查反向 | `0x4a104f` 等，逐关入口见上表 |

〔观测〕第 6、17 号关查不到最左靶的路径行时跳过该行。查到空行时，第一个靶子就找不到，布局失败。即使该行为空，也在路径表之前释放目标编号列表。缺行时顺序反过来。见[路径表和目标列表的寿命](06-verification.md#712-布局验收怎样用完一张路径表)。

〔观测〕把 6、8、10、13、17 的靶子表人为清空后，回调仍查射手和路径，跳过靶子侧检查。此时射手 x < −10 即接受。正常生成的样本都有靶子。见[单靶查询顺序](06-verification.md#705-战役直线验收如何取得障碍管理器)和[空靶表实验](06-verification.md#706-多靶回调遇到空靶表)。

〔观测〕直线探针按 `0x8870b0` 的方向归一化，零长度时保留原分量。先前进 0.05 再调用 `0x3f15b0`。取完首个超过靶子 x 的点或累计 1,000 点才停止。2、4、7 即使已经命中也会继续探测，整段无命中也会求路径。12 命中即停。路径缺行和空行用单独输入测试，不能据此认定正常生成会缺行。

〔观测〕`0x466e10` 把每张地形的布阵次数限制为 5。重排只清位置表，同一张地形上已暂存的 `PosInfo` 仍保留。换地形时清暂存队列，成功后 `0x4671e1` 发送暂存事件。`level_4` 两个原版样本分别经过 17、61 次完整尝试，`level_7` 样本用了 8 次。可复跑的轨迹、输入和比对范围见 [战役开场与布局验收](06-verification.md#25-战役开场与布局验收)。

---

## 6. 队伍、站位半场与颜色分配

### 6.1 分队规则（`graphwar_team_manager`）

〔观测〕满 10 人时，房主在同一轮移除自己的机器人并请求补位，轮末只剩 9 人。旧玩家离表后须再次申请。9 人时同样操作可能改变新机器人的队伍。详见[满员替补和加减兵](06-verification.md#672-满员时替换机器人和连续减兵)。

〔观测〕普通房间申请玩家时，玩家和士兵各占一个队伍条目，零兵玩家仍计入。加兵立即写入队伍，减兵须等移除事件处理。两个请求在同一轮还是隔轮到达可能改变自动分队，见[十个房间的判别实验](06-verification.md#667-自动分队使用哪一刻的名单)。战役对手另有显式指定 Team2 的步骤。

〔观测〕`0x3c1fc0` 构造 32 B 的 `GraphwarTeamManager`。`+0x18` 的 `Arc<Mutex<GraphwarTeamData>>` 共享一张以实体 ID 为键的表（数据方法与锁范围见 [队伍数据与四类管理器的重发和移除](06-verification.md#87-队伍数据与四类管理器的重发和移除)），每桶 8 B。玩家、士兵和靶子都可在表中。`0x3c2120` 查不到返回 2。`0x3c17d0` 覆盖旧值也发 24，`0x3c1980` 只在实际删到时发 25。重连 `0x3c1cf0` 持锁重发全表。`0x3c1f40` 处理移除消息。

〔逐位〕Linux 字段序列化器 `0x3cbe80` 直接写出 `0 → "Team1"`、`1 → "Team2"`。`0x3c1b40` 遍历整张表，用两个 32 位累加器统计两队条目数。`0x3c1c1c` 的有符号比较只在 Team2 较少时选择 Team2，平手进 Team1。复算见 [生命、队伍与工作线程快照](06-verification.md#18-生命队伍与工作线程快照)和[自动分队的计数和队伍表重发](06-verification.md#939-自动分队的计数和队伍表重发)。

〔观测〕`GraphwarGameStateManager::request_new_player` 在 `0x4739ce` 检查 Setup，`0x473a34` 检查玩家数上限 10，`0x473ae0` 才查队伍表。人数上限和分队使用不同的表。只有从空表开始、连续加入玩家且没有其他条目变化时，才保证依次分到 Team1、Team2。`0x473ee8` 和 `0x474002` 在换队时分别写玩家和名下士兵。原版执行也能看到这个差别。两队各一名玩家，Team1 的玩家先加两名士兵，此时再加入的玩家进入 Team2。换队时先给玩家重配色，然后按士兵表的桶序更新其名下士兵的队伍。复跑见 [申请玩家、换队与移除](06-verification.md#126-申请玩家换队与移除)。

### 6.2 队伍半场与开火方向

| 队伍 | 键 | 站位半场 | 开火方向 | `flip` |
|---|---:|---|---|---|
| `Team1` | `0` | `x ≤ 0`（左侧） | 向右（`+x`） | `false` |
| `Team2` | `1` | `x ≥ 0`（右侧） | 向左（`-x`） | `true` |

`Team1 = 0` / `Team2 = 1` 由 §6.1 的原版字段序列化器直接确认〔逐位〕。

### 6.3 颜色分配（`graphwar_color_manager`）

〔逐位〕Linux `init_team_colors`（`0x465070`）、Android（`0x49c660`）和 Mac 双架构的两张颜色表逐项相同。键型由 Mac 的 `HashMap<GraphwarTeam, Vec<GraphwarColor>, RandomState>` 插入符号确认〔观测〕。

〔观测〕队伍键在桶里占一字节，所测 64 位原件向 `Hasher::write` 传入八字节。[验证 §927](06-verification.md#927-队伍值与配色表键的宽度)区分预置表查找和日常取色，队伍的事件编码不受影响。

| 队伍 | 键 | 6 色队池（内存顺序 0 → 5） | 色系 |
|---|---:|---|---|
| `Team1` | `0` | `(186,42,32)` `(238,114,0)` `(125,104,0)` `(122,160,0)` `(149,5,62)` `(234,0,219)` | 暖色 |
| `Team2` | `1` | `(107,0,234)` `(17,0,108)` `(21,83,221)` `(0,203,163)` `(0,116,26)` `(2,85,63)` | 冷色 |

〔观测〕Linux `add_team_color`（`0x464d10`）按下面的顺序给玩家分配颜色。

1. 选取对应队伍的 6 色池，从线程随机流取一个 `usize` 对池长取余。64 位版本消耗两个 32 位字。
2. 从该位置起沿表循环查找，取第一个未被占用的颜色。重选时该玩家的旧色仍算已占用。找到后先发 `ColorInfo`(61)，再更新 `used[entity_id]`。
3. 六种颜色都被占用时，另取三个 32 位字。每个字的低八位分别对 180 取余，按红、绿、蓝组合后发布并写表。这次不会再检查是否撞色。

〔观测〕[Mac 的具名调用](06-verification.md#699-队伍配色的随机数类型)可区分这两步。起点取 `usize`，三个通道各取 `u8`。一个通道消耗一个完整的 32 位字。

〔逐位〕两队各 64 个占用掩码 × 6 个起点的[选色对拍](06-verification.md#86-外观段位和队伍配色)同时核对颜色和消耗字数。正常建表时两池都有六项。合成缺池输入直接取三次低字节，Linux 合成空池则在取起点后走除零分支。

**触发点**：玩家加入（`request_new_player`）、换队（`request_change_team`，用新队池重挑并释放旧色）、实体移除（`0x465570` 释放颜色）、新连接加入（`0x465460` 重发全表）〔逐位〕。客户端收到服务端 `ColorInfo`(61) 时通过 `set_color` 直接采纳，不查池也不判重〔逐位〕。

---

## 7. 玩家元信息管理模块

以下 6 个模块共同维护「谁在房间、拥有哪些士兵、叫什么、段位多少、大厅怎么切换」，实现位于 `src/graphwar_*_manager.rs` 与 `src/graphwar_lobby_control.rs`：

| 模块 | 核心数据结构 | 关键函数（x86 / arm64 vaddr） | 核心规则 | 证据等级 |
|---|---|---|---|---|
| `graphwar_player_manager` | `HashMap<u32 player_id, u32 conn_id>` | `new` (`0x455410`/`0x49d170`), `add_player` (内联/`0x49ce1c`), `send_all_info_events` (`0x455160`/`0x49ceb0`), `handle_entity_removed_event` (`0x455250`/`0x49cfa0`) | 订阅 5/14；加人发 `PlayerInfo`(13)；删人后若该连接再无玩家，级联发 `ConnectionRemoved`(6) | 逐位 / 观测 |
| `graphwar_soldier_manager` | `HashMap<u32 soldier_id, u32 owner_id>`（桶步长 8） | `add_soldier`（Linux 内联/`0x49d2fc`）、`send_all_info_events`（`0x455570`）、`get_soldiers_from_owner`（`0x455660`）、`handle_entity_removed_event`（`0x4556d0`）、`new`（`0x455760`） | 键或值命中即删行，值命中另为该士兵发 `EntityRemoved`(14) | 观测 |
| `graphwar_name_manager` | `HashMap<u32 player_id, String>` | `new` (内联/`0x40af68`), `set_name` (`0x519350`/`0x40b190`), `send_all_info_events` (`0x518f10`/`0x40ad58`), `handle_entity_removed_event` (`0x519030`/`0x40ae74`) | 仅从 `RemoteEventHandler` 写入；输入为 `NameRequest`(59)，广播输出为 `NameInfo`(60)；与 `graphics_manager` 的外观三表（51/53/55）独立 | 逐位 / 观测 |
| `graphwar_rank_manager` | 单张 `HashMap<u32 player_id, u32 rank>`（`+0x18`，hasher 在 `+0x38`） | `new` (`0x454f30`/`0x498d2c`), `set_rank` (`0x455090`/`0x498eb8`), `send_all_info_events` (`0x454d80`/`0x498b5c`), `handle_entity_removed_event` (`0x454e80`/`0x498c58`) | 仅从远端事件写入（arm64 `0x3e4fe4` / `0x3e7000`），自身无分数→段位换算；实则「段位」即客户端本地战役进度（由 `graphwar_local_player_manager` `0x51a408..0x51a451` 调 `0x418170` 读 `user://campaign.save` 发 `RankRequest`(66) = `Some(level.unwrap_or(0))`，服务端 `0x3dee00` 校验归属后原样广播 `RankInfo`(67)，并非远程服务端段位算法）；`RankInfo`(67) 内存 3 dword 为 `Option<u32>`（flag + rank）与 `player_id`（对应 serde 的 2 字段） | 逐位 / 观测 |
| `graphwar_local_player_manager` | `Vec<u32>` + 可选连接号（推断为 `Option<u32>`，见 [本机连接号、机器人和首次资料请求](06-verification.md#88-本机连接号机器人和首次资料请求)）+ 本地配置引用 | `handle_connected_to_server` (`0x51a570`/`0x411be8`), `handle_player_info` (`0x519f40`/`0x4115d0`), `handle_entity_removed_event` (`0x51a610`/`0x411c9c`) | 收到 `ConnectedToServer`(7) 清表并发 `NewPlayerRequest`(8)；首次收到本连接 `PlayerInfo`(13) 时 5 连发请求：`59/50/52/54/66`，其中 `0x51a408..0x51a451` 显式调用 `0x418170`（`GraphwarCampaignControl::get_current_level()` 读 `user://campaign.save`）并发出 `RankRequest`(66) = `Some(level.unwrap_or(0))`（供 `GameSetup` `RankIcon` 经 `update_rank` `0x4c2140` 显示 `res://ranks/rank_<n>.svg`）；移除时 `Vec::retain` | 逐位 |
| `graphwar_lobby_control` | `ShowLocalButton` / `ShowGlobalButton` / `GraphwarLanVBox` 句柄 | `new` (`0x3ef990`/`0x423de4`), `show_local_button` (内联/`0x4237e0`), `show_global_button` (内联/`0x423ae0`) | 互斥切换本地/全球大厅按钮（`set_pressed`），切换时对 LAN 列表逐项 `queue_free`；回调挂在按钮自身回调表（`+0x48`），不走 Godot 信号 | 逐位 |

### 7.1 所有权表与轮转表的区别

〔观测〕Linux `0x455660` 的 `0x4556b3` 调 `0x3bf230`，Android `0x49d478` 的 `0x49d4c4` 调 `0x3b478c`。两端都按桶序返回符合 owner 的全部士兵编号，可返回空列表。减员 `0x4768cb` 复用收集函数，取其末项。编号大小不决定删谁。

〔观测〕Linux `0x4556d0` 委托 `0x444fd0` 扫表，`0x44509e` 比较 owner，命中时 `0x4450e4` 发布该行的士兵编号。`0x44510c..0x445119` 还检查键，只有键和值都不同才保留记录。`0x445040..0x44504c` 原地更新桶和表长，Android 对应 `0x49d4d4 → 0x468224`。重复移除不会重复发出已删项。见 [双平台夹具](../fixtures/soldier_manager_truth.jsonl) 与 [轮转处理](14-turn.md) §2.2。

〔观测〕删除要等队列处理，士兵和靶子的写入在收到信息时就发生。若在同一批内先排删除再复用编号，旧删除仍会清掉新记录。先处理完删除再复用，连接快照会保留新记录。见[两种顺序的对照](06-verification.md#636-士兵与靶子的删除和重用)。实验直接指定编号，未证明实战中会重新分配相同编号。

---

## 8. 棋盘与关卡界面测量参考

〔逐位〕[四份原版实现](06-verification.md#57-四份坐标轴实现)调用绘图接口时，原点在控件中心，每单位占 `控件宽度 / 50` 像素。以下为[绘图参数](../fixtures/axis_drawer_truth.jsonl)中的 f32 数值，线宽单位为棋盘单位。当前实现见 [AxisDrawer](../../src/axis_drawer.rs)。

| 绘图调用 | RGB 三通道同值 | 线宽 | 每单位 20 像素时的几何宽度 |
|---|---:|---:|---:|
| 棋盘矩形 | 1.0 | 填充 | — |
| 细网格，每 1 单位 | 0.9 | 0.05 | 1 px |
| 粗网格，每 5 单位 | 0.7 | 0.05 | 1 px |
| 主坐标轴 | 0.2 | 0.075 | 1.5 px |

〔观测〕旧版客户端原型的截图读数含 2 像素粗线和 3 像素黑框。像素覆盖取决于变换和渲染器，在上述 `AxisDrawer` 调用中没看到单独绘制黑框的操作。固定 `1000 × 600` 的是[障碍掩膜](08-plane.md)，显示区尺寸可以变化。`level_15` 和 `level_20` 的[四档对照](06-verification.md#265-坐标轴显示与实体障碍)中，改显示模式未改变同一发的轨迹和判定。另见[战役首回合输入检查](06-verification.md#264-战役首回合的输入与采样)。

〔观测〕士兵/靶子 SVG 可见内容占 512×512 画布的 `46.5%`（士兵身体直径 ≈ 1.0 棋盘单位，精灵外框 ≈ 2.15 单位）。其余客户端 UI 差异见 [`16-client.md`](16-client.md)。

---

## 9. 证据边界与复算

1. 〔逐位〕`turn_limit_info`(57) 首个 u32 为有效位。原版 `0x5041b0` 解码 `null` 得 0，解码 `0` 得 `(1, 0)`。战役中的 `(1, N)` 表示 `Some(N)`。`0x475a5e..0x475a7a` 同时要求上限有效和计数达到上限。弹窗与实战数值的差异见 §4.1。
2. 〔观测〕布局闭包和失败重试见 §5.2。〔未知〕编译前共享代码的抽取方式与原始局部变量名。
3. **`user://local_ip.config`** 已解出为 `GraphwarSetupControl::process`（`0x4d3180`）的 `local_ip()` 崩溃金丝雀（见 §2.3）〔逐位 / 观测〕。
4. 〔观测〕真人的 `GraphwarLocalPlayerManager::handle_player_info`（`0x51a408..0x51a451`）发出 `Some(get_current_level().unwrap_or(0))`（常规战役进度 `0..=20`）。机器人请求的等级为空，参见[机器人队列](../fixtures/computer_player_truth.jsonl)的事件 66 及[同场报文](../fixtures/protocol_match.jsonl)的两条 `RankRequest`。`None` 移除等级记录，`Some(0)` 保留零级。`GraphwarSetupControl::update_rank`（`0x4c2140`）查 `GraphwarTextureLoader` 加载 `res://ranks/rank_<n>.svg`、缺项或越界时回退 `"res://hats//no_hat.svg"`〔逐位〕。
5. **已核实**。`add_soldier` 内联于 Linux `0x474a10`，`0x474b65` 写表，`0x474ba5` 发 15。Android `0x49d2fc` 为独立函数。`get_soldiers_from_owner` 的列表返回与删行行为见 §7.1〔观测〕。
6. **已定位**。`start_level` / `cancel_level` / `exit_campaign` 等按钮命令在 `GraphwarRootNode::process_button_pressed`（Linux `0x3b0d46..0x3b35bb` / Win `0x1801d2195..0x1801d4c69`）〔观测〕。场景宿主已接入，见 [16-client.md](16-client.md)。

复算命令：

```bash
$PWD/.reference/venv/bin/python re/tools/campaign_open_oracle.py --check
$PWD/.reference/venv/bin/python re/tools/campaign_params.py
CARGO_HOME=$PWD/.reference/cargo-home CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target \
  cargo test --offline --test campaign_data --test graphwar_level_manager
```

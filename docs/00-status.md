# 00 · 当前状态总览

本页汇总项目当前的复原进度、行为对拍结果、明确未知项与交付边界。所有统计数字均可通过附带命令直接复算；未决的跨文档或跨平台分歧见 [CONFLICTS.md](CONFLICTS.md)。

## 1. 范围与诚实边界

1. **客户端控制器已全面切回原版 Rust，复原进度仍严格按原版函数分母判定**：经过 Wave 2–4（含最终 Slice 3B），`client/scenes/main.tscn` 已与 `recovered-src/main.tscn` 逐字节一致，`client/src/` 中 **0 份仿制 GDScript 控制器或外壳脚本**（仅保留 44 份原版视图 `views/*.gd`），全部 15 屏与四模式 60 Hz 运行时均由原版同名 Rust 控制器驱动（[CONFLICTS.md](CONFLICTS.md) C-15 已关闭）。但客户端整端切完不等于 13,503 个原版函数全部复原，剩余函数边界与管理器窄缺口仍以 `fixtures/function_coverage.tsv` 与 [161-manager-gaps.md](161-manager-gaps.md) 为准。
2. **测试通过数不代表复原进度**：`cargo test` 与 `client/run.sh selftest` 仅作回归保护（`selftest` 有效判据为 `missing=0` 且 `silent=0`）。复原完成度只按原版二进制的函数/模块分母以及外部物证判定。
3. **本页不写死易变计数**：测试条数随提交变化，不作为固定指标录入文档。

## 2. 复原进度

### 2.1 函数级进度

复算命令：

```bash
python3 tools/function_coverage.py --stats
```

| 口径 | 当前读数 | 说明 |
|---|---|---|
| **A**（全量 `Location` 分母 527） | `426 / 527 = 80.8%` | 保守口径，分母包含标准库单态化与宏生成胶水（`na`） |
| **B**（剔除 `na`，分母 426） | `426 / 426 = 100.0%` | 仅看剔除 `na:*` 后的地址指认。多对一、行为差异和无 Location 的函数仍需核对 |
| **B′**（仅剔强 `na`，分母 433） | `426 / 433 = 98.4%` | 区间下界，将 7 条 `na:other` 保留在分母中 |
| **D_A**（分母 527 + 132 = 659） | `426 / 659 = 64.6%` | 计入通过符号表发现的分母外 132 个源码函数（194 条机器码，玩家档案 `new`/`load` 已补齐，`real-missing` 为 `0/132`；其余裸名命中不等于完整复原） |
| **D_B / D_B′** | `426 / 558 = 76.3%` / `426 / 565 = 75.4%` | 含分母外函数的去 `na` 口径 |
| **`M1_strict` / `M1_1to1`** | `424 / 527 = 80.5%` / `316 / 527 = 60.0%` | F1 中类型检查为 ok 或 ok-free / 按我方落点去重的 1:1 上限（30 个目标由多个原版地址共用） |

- **分母 527**。`F1 = 426`，`F2 = 0`，`F3 = 101`，`F4 = 0`。全量台账排除 101 条，含 74 条 gdext 胶水、18 条标准库实例、2 条 Ghidra 拆分、7 条 `na:other`。F3 的匹配子类分为缺边界 7、未匹配 35、na 子类 59，查全量 `na` 列后 101 条均在排除范围。`0x3caa20` 经确认属于 `Vec::retain`，登记后按 N1 排除，见 [验证 §37](06-verification.md#37-更新函数与提前提交)。子类不适合直接当作待手写清单。
- **全局起点**。`fixtures/global_triage.tsv` 中的 470 个 `implemented` 包含 426 条 F1、42 个没有项目行号的入口、2 个行号落在切段里的入口。后两项不并入 527 分子，也不与 Android 的 132 个源码组相加。见[构造入口核算](06-verification.md#53-客户端构造与名字事件的所有权)。

- **F1 地址审计**。`python3 tools/impl_audit.py --check` 复算 `S-A = 72`（F1 且 `pin=addr`），`keep 72`，其余判词均为零。此项检查落点，不代替行为对拍。
- **准备页**。原版 `0x4cf670` 安装的 `0x4d1f10`、`0x4d2600`、`0x4d2f70` 各自落到 `GraphwarSetupControl` 上的独立方法。聊天和状态由后端事件直接驱动，见 [验证 §36](06-verification.md)。
- **粒子组**。`0x4e2d50` 的真实 vtable 与 44 号事件投递确认它是 `EffectDrawer::ready` 中的 ID 入队闭包。独立的处理方法新增一个同类型落点。粒子生成、推进、绘制参数见 [验证 §34–35](06-verification.md)。

- **泛型的计数**。Linux 39 个 `WeakCaller` 函数共用两个泛型方法。11 个 `GraphwarNodes` 按名实例共用一个泛型方法，历史排除仍保留 7 个实例，见 [C-20](CONFLICTS.md)。另外 `0x3f0e40` 已落到函数历史的实际处理器。与切换前相比，增加 44 个 F1 地址、4 个不同的源码落点。相关的原版执行记录、测试替身和复跑命令见 [06-verification.md](06-verification.md) §10。

- **障碍与关卡**。新增 `GraphwarObstacleData::draw_circle` 的源码落点（`0x3f11e0`）。容器弱查找、管理器的订阅、取锁与发布，以及关卡重试均有独立的原版执行记录，见 [06-verification.md](06-verification.md) §11。多出的 8 个同类型落点含已在 F1 的方法。

- **回合与先手**。`GraphwarTurnManager::next_turn` 和 `GraphwarModeManager::set_time_mode` 由服务端与客户端的实际管理器执行。开局洗牌与旋转、换人、倒计时、所有权表删行的原版证据及复跑见 [06-verification.md](06-verification.md) §13。

- **电脑玩家**。`GraphwarComputerPlayerManager` 的 5 个锚点已按同名类型归位。每个玩家独立持有接收端，各士兵分别保存优胜公式、种群和穿障碍评分标志。线程调度与两种模式的真实调用见 [06-verification.md](06-verification.md) §16。

- **生命与队伍**。`0x454790`、`0x3c1fc0` 的 72 B 和 32 B 管理器直接注册五个弱回调。移除实体会清除所有待死亡桶中这一 ID 的每次出现。AI 进入工作线程后逐表复制。生命管理器的 9 条已有指认转为同名类型，F1 和去重后的函数数均不变。复算见 [06-verification.md](06-verification.md) §18。

- **AI 搜索**。`GraphwarFunctionEvolutionator::calculate_functions`（`0x51b440`）已从解释工具中的近似流程归位到原版模块。`calculate_functions_old`（`0x51d080`）和普通搜索复用 `math_function::FunctionRandomizer`。同流对拍、模拟器与 CPU 的一处 NaN 差异见 [06-verification.md](06-verification.md) §17。台账扫描排除参数和返回值内的 `impl Trait`，避免把方法误计入返回类型。

- **AI 评分与弹道结算**。`0x51eb90` 已归位到 96 B 的 `GraphwarFunctionEvolutionator`。`0x51a750` 直接使用 `0x3c2bc0` 的命中、未命中距离和穿障计数，解释器共用该实现。Linux 原版的分层对拍与限制见 [06-verification.md §15](06-verification.md#15-ai-结算与评分)。

- **公式解析**。`MathFunction::new` 在实际输入路径连接 `FunctionToken::new` 和 `PolishNotationConverter::reorder_recursive`，`evaluate_recursive` 消费前缀。双平台整式和游标对照见 [06-verification.md](06-verification.md) §14。

### 2.2 模块级进度

复算命令：

```bash
COVERAGE_MATRIX_UPSTREAM=$PWD/.reference/upstream \
COVERAGE_MATRIX_PYTHON=$PWD/.reference/venv/bin/python \
python3 tools/coverage_matrix.py --check
```

- 原版共有 **82 个模块**（以未 strip 的 Android 2.0.60 `.symtab` 为基准：66 个 `scope=graphwar` + 16 个 `scope=other`），**模块粒度已覆盖 82 / 82**（`graphwar_id_maker` 为 `逐位`，`time_probe` 为 `观测`；两者在原版 `.symtab` 中均 `FUNC = 0`，对 527 函数分母贡献为 0 行）。
- Linux `.so` 的 13,263 个 `.text` 起点里，527 个能用项目 `panic::Location` 硬归属。其余 12,736 个中也有直接执行过的入口，还有重复分段。完整区间可能含项目行号，例如求值器入口 `0x4eb9d0` 的错误分支记在 `0x4ebb68`。

### 2.3 多维进度拆解

| 维度 | 现状 | 分母 | 剩余差距 |
|---|---|---|---|
| 函数身份归属 | 527 个有项目行号归属，另有 44 个独立实现入口 | 13,263 个 `.text` 起点 | 归属含 101 条排除项。独立实现、内部分段与未定身份分列，见 §2.1 |
| 符号命名 | 348 / 527 有原版真名（三份符号表并集） | 527 个可归属函数 | 179 条无真名（138 族级候选 + 41 未知，见 `fixtures/name_to_addr.tsv`） |
| 离线回放行为对拍 | `fire` / `batch` / `batch_conv` 内容命中均为 `647 / 1080` | 401 份冻结回放的 1080 结算批 | 失败 433 批中：A 档（回放自相矛盾）211 批、B 档（机制已定位）210 批、C 档（三条开放线）12 批；离线硬上界 869 / 1080（80.5%） |
| 客户端源码化 | 20 份屏幕与条目场景、入口 `main.tscn` 和 `name_label.tscn`，另有 44 份视图 `.gd`。入口和名字标签与回收文本逐字节一致。15/15 屏、5 绘制器、输入框和四模式 60 Hz 运行时使用 Rust | 原版 Rust 控制器 | `client/src/` 已无仿制 GDScript 控制器（C-15 关闭）。实体绘制的实机路径与结构差异见 [§87](16-client.md) |

## 3. 行为一致：三条驱动轴

以下三条轴对应不同的驱动入口，汇报数据时必须明确标出轴名：

```bash
R=.reference/replays/gw2-replays-snapshot/replays
cargo run --release --offline -q --example replay_attrib -- --dir $R --drive fire  --policy default --json f.jsonl
cargo run --release --offline -q --example replay_attrib -- --dir $R --drive batch --policy default --json b.jsonl
cargo run --release --offline -q --example batch_conv    -- --dir $R --policy strict --drive batch --json c.jsonl
python3 tools/bit_exact_attrib.py --json f.jsonl --axis fire --check-baseline
```

| 指标 | `fire` | `batch` | `batch_conv`（收敛层） |
|---|---|---|---|
| 内容命中（逐字段） | `647 / 1080` | `647 / 1080` | `647 / 1080` |
| 事件种类序列 | `1075 / 1080` | `1075 / 1080` | `1075 / 1080` |
| 死亡集合（延迟段） | `366 / 385` | `366 / 385` | `347 / 385` |
| 挖洞坐标（延迟段） | `207 / 294` | `207 / 294` | `207 / 294` |

- 权威基线与 401 份回放的逐文件 sha256 指纹保存在 `fixtures/guardrails.json`。
- 离线回放中存在 211 批无法命中的固有原因（界面 3 位小数有损保存与 `end_x`/`pos_x` 双读点互斥，见 [CONFLICTS.md](CONFLICTS.md) C-13），真正需要继续修复的机制缺口是剩余的 210 批与 12 批开放线。

## 4. 已完成并有外部验收的模块

| 部件 | 证据等级 | 验收依据 | 对应文档 |
|---|---|---|---|
| 服务端连接与房间更新 | 观测 / 逐位 | Linux 20 槽、88 条订阅，九组脚本核对 103 步事件、连接表与每条流的帧字节。系统调用由探针提供 | [06-verification.md §24](06-verification.md#24-服务端装配与连接生命周期) |
| 战役开局与布阵 | 观测 / 逐位 | 21 关按连接建人和分队，调用原版两组闭包并记录布局重试、路径表、待发事件及后续随机字 | [06-verification.md §25](06-verification.md#25-战役开场与布局验收) |
| 函数文法、求值与 `to_text` | 逐位 / 观测 | Linux 原版 CPU 的 7,106 条矩阵与 16,821 条真实语料词元、167,489 次求值全匹配。仅 Unicorn 有 7 个 NaN 位差 | [03-function-language.md](03-function-language.md) |
| 等弦长采点与 RK4 | 逐位 | 224 条夹具与原生机器码逐位相等 | [04-path-sampling.md](04-path-sampling.md) |
| 本地视角与障碍刷新 | 逐位 / 观测 | 170 组视角、35 组矩形及错误输入、49 帧回调、16 组 LA8 探针。原版引擎上传未对拍 | [06-verification.md](06-verification.md) §12 |
| 障碍掩膜、碰撞与挖洞 | 逐位 | 光栅化逐字节、300 随机点一致；挖洞半径固定 `0.5` | [08-plane.md](08-plane.md) |
| 弹道与命中结算 | 逐位 | 实况 `step = 0.01` 下同时回合致死并集 152/152 | [05-shot-pipeline.md](05-shot-pipeline.md)、[14-turn.md](14-turn.md) |
| 回合状态机与生命规则 | 逐位 | 6 状态 7 事件 13 次迁移一致；统一胜负规则指令闭环 | [14-turn.md](14-turn.md)、[15-target-life.md](15-target-life.md) |
| 协议事件与编解码 | 逐位 / 观测 | 已列出 74 个事件。官服 1,717 帧分别核对发送原文及原版接收后的重编码，24 帧发生舍入 | [07-protocol.md](07-protocol.md) |
| 60 Hz tick 时钟与服务端循环 | 逐位 | 113 条真实 `TickReply` 样本一致；真 TCP 跑通整局 | [09-network.md](09-network.md)、[14-turn.md](14-turn.md) |
| 关卡生成与 21 关战役 | 逐位 | 13/13 障碍坐标逐位预测；21/21 关参数与描述完整 | [10-campaign.md](10-campaign.md)、[11-levelgen.md](11-levelgen.md) |
| AI 搜索 | 逐位 / 观测 | 71 组参数、67 组随机化及 30 组 Linux 完整线程输入，覆盖普通和微分方程两种模式 | [13-ai.md](13-ai.md) |
| GDExtension 15 类注册 | 观测 | Godot 4.7.2 真引擎注册通过，原版 12 类全部节点化 | [18-build.md](18-build.md) |
| 客户端 15 界面 | 逐位 / 观测（纯原版 `main.tscn` + 全活体 Rust 控制器，0 仿制 GDScript） | 9/9 静态与核心屏 Xvfb `0 px` 逐位一致，回放 `0.0384%`，活体 60 Hz 实局 `0.0723%` | [16-client.md](16-client.md) |

## 5. 明确未知与不可复现项

| 项目 | 性质与现状 | 参考文档 |
|---|---|---|
| 回合出场顺序 / 开局广播批内序 | **A 类非确定性**（缺熵）：源于 `HashMap` 随机种子。钉住 `getrandom` 16 字节与 ChaCha 种子后可跨进程一致（345/370 帧逐字节相同）。 | [12-rng.md](12-rng.md) |
| 25 s 墙钟截断 / 多客户端竞态 | **B 类非确定性**：本质受宿主机负载与网络到达时序影响，无法按输入完全复现。 | [06-verification.md](06-verification.md) |
| 1 ulp 残差来源 | 已暂停追查：四条路线（含 LAN+AI 实测）均未复现，现有打印级观测无判别力。 | [06-verification.md](06-verification.md) |
| 12,736 个无 `Location` 函数名 | 静态无符号，结构指纹仅能给出同源候选（留出半预注册 76.4%）；需借助运行时观测按需确认。 | [02-module-map.md](02-module-map.md) |
| 官方远程服务端（撮合 / Broker）逻辑 | 不在客户端二进制内（注：玩家「段位」并非远程服务端算法，已逐位证实由本地 `GraphwarLocalPlayerManager::handle_player_info` `0x51a408..0x51a451` 调 `0x418170` 读 `user://campaign.save` 发出 `RankRequest`(66) = `Some(level.unwrap_or(0))`，服务端 `0x3dee00` 仅校验归属后广播 `RankInfo`(67)，`GraphwarSetupControl::update_rank` `0x4c2140` 渲染 `res://ranks/rank_<n>.svg`）。 | [09-network.md](09-network.md)、[10-campaign.md](10-campaign.md) |
| 美术 `.svg` / `.ttf` 原始工程文件 | `.pck` 内仅含导出产物（167 `.ctex`、7 `.fontdata` 等；Windows 侧可从 `FontFile.data` 提取两份 TTF 字节）。 | [17-resources.md](17-resources.md)、[19-android.md](19-android.md) |
| 跨平台真机完整运行验证 | 数值核心已跨架构验证（175 组中 168 组逐位相等，7 组仅差 NaN 符号位）；Windows/Android 真机完整流程尚未全部验收。 | [19-android.md](19-android.md) |

## 6. 交付侧剩余工作

- **当前主线：客户端控制器源码复原与替换**。Wave 1–2 已完成：玩家外观档案 10 方法、战役控制器 5 方法、服务端下行分发 `handle_server_remote_event`（`0x3e2830` 74/74）、基础控制面（`GraphwarRootNode` 39+2 命令总线等）、对局/音频核心、大厅/回放/房间设置控制器核，以及接入 19 个真实管理器的活体 `ModuleContainerRemoteHost`（`0x4780c0` `GraphwarGameStateManager::set_state` 升至 F1）。**PlayerScreen 是首个整屏切换完成的屏**：仿制 `player_screen.gd` + `player_showcase.gd` 共 400 行已删除，由 `LivePlayerScreenControl` + 活体 `PlayerShowcase` + 共享 `GraphwarPlayerConfig` 接管，Xvfb 对原版三种状态 `tol>32: 0 px`（C-19 已关闭）。**Wave 3 Batch 3A 已切换退役**：10 个仿制 GDScript 文件共 **599 行**（`MainMenu`/`Campaign`/`JoinLevelPopUp`/6 个小弹窗及 `app/campaign.gd`）已删除，由活体 Rust `GraphwarCampaignControl`、`ButtonManager`（`0x3aae60`/`0x3b70b0` 升至 F1）与 `GraphwarRootNode` 39+2 命令总线接管，Xvfb 1920×1160 关键屏与弹窗面板 `tol>32: 0 px` 且 `user://campaign.save` 逐字节一致。**Wave 3 Batch 3B 已切换退役**：删除 `endgame_pop_up.gd`（237 行）、`gw_audio.gd`（385 行）共 **622 行**（连同 `app.gd`/`play_screen.gd` 胶水净减 **784 行** GDScript）及 `_scaffold/{endgame_class,audio_control_class}.rs` **479 行** Rust，由挂载在 `GraphwarRootNode` 上的活体 `GodotPlayScreenHost` + `GodotEndGamePopUpHost` + `GodotAudioControl` 接管，Xvfb `EndGamePopUp` 950×690 面板 `0 px (max|Δ|=0)`、`replay_play`/`replay_end` 保持 `856 px (0.0384%)` 基线。**Wave 3 Batch 3C 已切换退役**：删除 13 个文件共 **1,852 行**（`lan_lobby.gd`/`replay_lobby.gd`/`game_setup.gd`/`chat_pop_up.gd`/`net/{discovery,broker}.gd` 6 份仿制脚本共 1,360 行 + `app/replay_index.gd` 50 行 + `src/_scaffold/lan_v6_class.rs` 437 行），迁入 `recovered-src/{game_room_entry,team1_entry,team2_entry}.tscn` 与 `SoldierIconMarginContainer.gd`，由挂载在 `GraphwarRootNode` 上的活体 `LiveLobbyControl` + `GraphwarLanVBox` + `LiveReplayScreenControl` + `LiveSetupControl`（含 `RankRequest(66)->RankInfo(67)`、`user://local_ip.config` 金丝雀、3 态聊天图标与逆序 `ChatBox`）与 `GraphwarBackend` 活体 LAN UDP / Broker TCP 接管，Xvfb 1920×1160 实测 `lan_lobby_local` / `menu` / `replay_lobby` 均为 **`0 px (0.000%)`**、`game_setup`/`add_bot` 剔除 5 位随机端口数字后 **`0 px (0.000%)`**（原始 `718 px / 0.032%`）、`chat_popup` 浮层与顶栏图标 `0 px`（总 `1,675 px / 0.075%`，`L2=0`）。至此 **Wave 3 全部三批（3A/3B/3C）收官**，全部 14 个非对局屏与弹窗均已由活体 Rust 控制器接管。**Wave 4 Slice 2 已切换退役**：在 `play_screen.tscn` 与 `GraphwarRootNode` 上挂接活体 `GraphwarPlane`（5 绘制器 `AxisDrawer`/`ObstacleDrawer`/`FunctionDrawer`/`EntityDrawer`/`EffectDrawer` + `GwTargetSet`）与 `GraphwarFunctionInput`，删除 5 个文件共 **644 行**（`play/{function_input.gd 264, keyboard_input.gd 80}`、`game/{effect_layer.gd 151, target_set.gd 149}` 与 `.uid`），并将 `play_screen.gd` 精简 −365 行至 3,407 行（共净减 **1,009 行** GDScript，零命令式画布绘制残留）；Xvfb 1920×1160 实测 `replay_play`/`replay_end` 保持 `856 px (0.0384%)` 掩膜（`1,126 px` 原始）、`match_ready` `1,822 px (0.0818%)` 掩膜、`match_play` `2,050 px (0.0920%)`（`L2=0`）。**Wave 4 Slice 3A 已切换退役**：解除 [16-client.md](16-client.md) §58 门禁，在 `GraphwarRootNode` 上正式启用 60 Hz `GraphwarBackend::process`（`LiveGameClient` + 内嵌双栈 `[::]:0` `GraphwarGameServer` + 活体 TCP `GraphwarClientConnectionHandler` + `GraphwarReplayPlayer`），全四模式（战役 / 双栈主机 / 远端加入 / 回放）端到端接入活体 Rust 控制器与绘制器（含 `FunctionDrawer` 彗星头升至 `z+1`、未钳位 C-03 Bot 参数与 25.0 s 墙钟、`GraphwarFunctionInput` 精确 `process` 同步）；退役删除 **8 份仿制 GDScript + 2 `.uid`（−5,359 行：`play_screen.gd` 3,407、`screen.gd` 150、`replay_file.gd` 197、`net/{session,link,net,frame,wire_samples}.gd` 1,603）** 与 **4 份无用 `_scaffold/*_class.rs`（−1,421 行）**，`app.gd` 压薄至 361 行（非视图 GDScript 净减 5,823 行至 2,698 行），`client/src/{screens,play,game,net}/` **全面清零（0 份 `.gd`）**；`GraphwarGameClient::process` 与 `GraphwarTurnManager::get_end_of_turn_tick` 升至 F1（`F1 = 366/527`）；Xvfb 1920×1160 实测 `endgame_popup` / `menu` / `replay_lobby` / `lan_lobby_local` 均 **`0 px (0.000%)`**、`match_play` `1,643 px (0.0738%)`、`replay_play` `856 px (0.0384%)`（`L2=0`）。**Wave 4 Slice 3B（最终外壳切换，关闭 C-15）已完成**：`client/scenes/main.tscn` 已替换为与 `recovered-src/main.tscn` **逐字节一致**的原版入口场景（配套 15 份 `*.tscn.remap` 与 6 份平台 holder 链接），从 `client/project.godot` 移除 `[autoload] App`，删除最后 **14 份仿制 GDScript（2,698 行）+ 12 `.uid`**（`main.gd`、`app/*`、`core/*`、`ui/*`），`client/src/` 现仅余 44 份原版视图 `views/*.gd`（**0 份仿制 GDScript**）；Xvfb 1920×1160 实测 **9/9 静态与核心屏 `0 px (0.0000%)`**（`menu`/`campaign`/`level_popup`/`player_skins`/`player_faces`/`player_hats`/`lan_lobby_local`/`replay_lobby`/`endgame_popup`）、`replay_play` `856 px (0.0384%)`、`match_play` `1,611 px (0.0723%)`、`game_setup`/`add_bot` 仅随机端口数字差异（全部 `L2=0`）。至此 **Wave 1–4 客户端控制器全端切回原版 Rust 全面收官**，并三平台逐位关闭 **C-01 / C-02 / C-03 / C-04 / C-05 / C-07 / C-11 / C-15**。下一阶段聚焦 P2 的 F2 逐项复核和仍由脚手架承接的管理器逻辑，以及 P4 179 条无真名函数与攻略手册剩余 `[推断]`/`[未知]` 条目（详见 [HANDOVER.md](HANDOVER.md)）。
- **管理器槽位接线**。实际客户端按原版次序安装 22 个管理器、69/69 条订阅。`_scaffold/root_wiring.rs` 的 22 槽演示验收另计，回合、历史两槽使用独立探针。第 4、5、7 槽分别恢复玩家、士兵与房间状态，见 [管理器台账](161-manager-gaps.md) 和 [房间轨迹](06-verification.md#23-房间状态出手与结算)。
- **无内置媒体资产**：构建可玩客户端仍需使用者本地提供正版 `Graphwar.pck` 提取资源。

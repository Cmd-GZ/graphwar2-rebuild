# 00 · 当前状态总览

本页汇总项目当前的复原进度、行为对拍结果、明确未知项与交付边界。所有统计数字均可通过附带命令直接复算；未决的跨文档或跨平台分歧见 [CONFLICTS.md](CONFLICTS.md)。

[竣工判据](ACCEPTANCE.md)逐项列出必须复验的源码与行为边界、未决差异和可后置研究。运行 `python3 re/tools/acceptance.py --inventory` 查看当前未决编号。

## 1. 范围与诚实边界

1. **客户端控制器已全面切回原版 Rust，仍需按原版起点与模块逐项核验**：经过 Wave 2–4（含最终 Slice 3B），`client/scenes/main.tscn` 已与 `recovered-src/main.tscn` 逐字节一致，`client/src/` 中 **0 份仿制 GDScript 控制器或外壳脚本**（仅保留 44 份原版视图 `views/*.gd`），全部 15 屏与四模式 60 Hz 运行时均由原版同名 Rust 控制器驱动（[CONFLICTS.md](CONFLICTS.md) C-15 已关闭）。但客户端整端切完不等于 13,503 个原版函数全部复原，剩余函数边界与管理器窄缺口仍以 `fixtures/function_coverage.tsv` 与 [161-manager-gaps.md](161-manager-gaps.md) 为准。
2. **指认与验证分开记**。`cargo test` 与 `client/run.sh selftest` 用于回归保护。表内起点能否找到实现、类型是否对应、源码边界能否独立确认、行为是否与原版一致，需要分别举证。
3. **本页不写死易变计数**：测试条数随提交变化，不作为固定指标录入文档。
4. **独立构建是最终验收条件之一。** 干净源码副本完全排除 `re/`，只按现有约定另备资源和构建依赖，以空目标目录从正式入口完成玩家库编译、资源导入和启动。完整仓库保留研究区及其验收流程。两条路径均需核验，独立构建通过也不能替代原有模块、文件、函数边界、数据结构和行为的外部证据。[独立构建检查](18-build.md#试玩构建与验收)已按 `02149296` 的干净归档跑通 Linux 普通版和视频版、Windows 11 虚拟机普通版。此前还测过 Wine。后续提交仍需由归档复验。

## 2. 复原进度

### 2.1 函数级进度

这里按原版入口统计**指认覆盖范围**。F1 要求名称或地址指认到实现，且证据档位满足台账判据。一个入口通过指认后，仍可能需要拆分函数、纠正调用关系或补做行为对拍。

复算命令：

```bash
python3 re/tools/function_coverage.py --stats
```

| 口径 | 当前读数 | 说明 |
|---|---|---|
| **A**（全量 `Location` 分母 527） | `426 / 527 = 80.8%` | 保守口径，分母包含标准库单态化与宏生成胶水（`na`） |
| **B**（剔除 `na`，分母 426） | `426 / 426 = 100.0%` | 仅看剔除 `na:*` 后的地址指认。多对一、行为差异和无 Location 的函数仍需核对 |
| **B′**（仅剔强 `na`，分母 433） | `426 / 433 = 98.4%` | 区间下界，将 7 条 `na:other` 保留在分母中 |
| **D_A**（分母 527 + 133 = 660） | `426 / 660 = 64.5%` | T105 的扩展口径。分子只含 Linux 归属表内的 F1，分母加上 Android 的 X 个源码组。跨平台没有逐项去重。 |
| **D_B / D_B′** | `426 / 559 = 76.2%` / `426 / 566 = 75.3%` | 在 B 或 B′ 的分母中同样加入 X，分子仍只取 F1。 |
| **`M1_strict` / `M1_1to1`** | `424 / 527 = 80.5%` / `310 / 527 = 58.8%` | 前者为 423 条同类型及 1 条自由函数。后者把全部 F1 按文件和行号去重，忽略括号中的注释位置。 |

**如何读上限**　固定 527 行归属表、101 条排除项和 X = 133 时，F1 最多有 426 条。B 和 D_A 已分别达到这套规则的上限 100.0% 和 64.5%。新增表外入口、拆开共享实现或纠正游戏行为都可能不改变这两个数。两者都不能换算为项目完成率或剩余工时。

〔观测〕[项目行号复核](06-verification.md#247-项目行号与输入框字号入口)排除了 3 个 Godot 构建产物中的行号键。只有 `GraphwarFunctionInput::update_sizes` 一组因此改列无项目行号，X 从 132 变为 133。F1 仍为 426。

**已知误配**　〔观测〕上述 F1、严格类型检查和全局表的 `implemented` 均沿用历史匹配规则，含两条经执行证伪的注册代码 `0x4dec00 / 0x5005b0`。它们被指向同一个房间列表方法，比较的类型也跟着错了。另两条 Join 入口确实共用该方法，去重落点数不受这次纠错影响。两处误配与另两条缺原名的类型记录互不重合。见 [C-23](CONFLICTS.md)和[验证 §71](06-verification.md#71-房间列表的构造与点击入口)。

**如何读落点**　310 个不同落点中，278 个各对应一条 F1，另有 32 个由 148 条 F1 共用。[逐地址核对](06-verification.md#72-绘制事件与共享源码落点)区分泛型实参、父方法、闭包、调用适配入口和两条 C-23 误配。特效入队和[连接线程](06-verification.md#267-连接入口的借用范围与线程捕获)分别归入 `ready` 和 `connect` 的闭包，各减少一处源码落点，机器码入口数保持不变。两条缺原名的严格类型记录已核查[调用链与闭包特化](19-android.md#72-两条-linux-严格类型记录)，仍按原判计数。行为证据只覆盖实际对拍的输入、输出和时序。

#### 三张表中的 `real-missing`

| 台账和单位 | 当前读数 | 这个标签能说明什么 |
|---|---|---|
| Linux `fixtures/function_coverage.tsv` 的 `na` 列，527 个归属起点 | `419` 条 `real-missing`，7 条 `unknown`，101 条 `na:*` | 在排除审查中没有归入免手写类别。是否已指认另看 F1–F4 分档，当前 419 条均为 F1。 |
| Android `fixtures/denom_outside.tsv`，195 个无项目行号的机器码入口归并为 133 个源码组 | T105 含人工裁决，`real-missing` 为 `0/133`。133 组本模块同名，0 组跨模块同名，0 组分层锚点 | 〔观测〕`verdict` 记录检索结果。按模块、类型、方法归组后，同名检索仍能命中不同类型或自由函数。〔推断〕仅凭 Android 缺项目行号，无法逐一确定 Linux 情况。 |
| Linux `fixtures/global_triage.tsv`，13,263 个 `.text` 起点 | 合计 `0` 条 `real-missing`，区域推断 0、邻居传播 0、字符串线索 0、实证实缺 0；全表 `implemented = 559`、`na:std-mono = 2,746`、`na:gdext-glue = 1,522`、`na:other = 8,436`、`unknown = 0` | 〔逐位/观测〕[历史审计](../fixtures/triage_248_audit.tsv)把 `f18416c7` 时的 248 条分为游戏函数 3 条、库与编译器入口 228 条和 FDE 内切段 17 条，现全部 248 条均已独立核证登记：3 个游戏入口（`L6-entry`）、51 个既有库与编译器入口（[§172](06-verification.md#172-握手时查询封禁地址)、[§212](06-verification.md#212-轨迹编号的筛选与顺序)、[§213](06-verification.md#213-已有曲线的编号和删除顺序)、[§214](06-verification.md#214-进程参数与用户参数的两次收集)、[§215](06-verification.md#215-词元替换与变量微调)、[§216](06-verification.md#216-战役靶子编号与管理器借用)、[§218](06-verification.md#218-当前玩家与空士兵名单)、[§221](06-verification.md#221-命令行参数的设置和清理)、[§223](06-verification.md#223-关卡回调的两个入口)）及 194 条 `L6-audit194-g1..g6`（见[§226](06-verification.md#226-194-条启发式候选的六组逐地址实证清底)），历史归档其余 0 + 0 保留启发式标签。随后 Campaign 1 收敛 385 条原 `unknown` 起点：115 条 `L6-unknown-b-*`（原 121 条中 6 条由 `L6-v2-task-b` 升级接管）与 264 条 `L6-unknown-c-*`（见[§227](06-verification.md#227-385-条未知起点的跨台账与边界实证审计task-b--task-c)）。Campaign v2 修复 `global_triage.py` 调用目标归属（cache v3），正式接入 970 条 v2 裁决（现保留 936 条 `L6-v2-*`，另 34 条经 Campaign v3 A3 勘误由 `L6-v3-a3-errata` 修正；另分母外 `.text` FDE 原始 1,557 条 / 去重唯一 1,545 个，含 `F ∩ H` 重叠 12 条，去重有效 223 `resolved` + 1,322 `preclass`，独立归档且与 13,263 零重叠），关闭 C-08（202/202），见[§228](06-verification.md#228-campaign-v2-全库审计调用图修复与-c-08-收口)。Campaign v3 进一步接入 1,666 条 `L6-v3-*`（`1,632` 条新实证裁决 + `34` 条 `L6-v3-a3-errata` 关键勘误；经 `L6-v3-b1` 将 `0x43c3c0` 结案为 `na:other/drop-glue`，`real-missing` 降至 `2`，交付时保留 `121` 条 `unknown`，分母外 F1 90 条与 F2 1,232 条独立建账，当时发现的 5 处 `src/*.rs` 缺口纳入 `v3_source_gaps.tsv`），见[§229](06-verification.md#229-campaign-v3-验收加固源码缺口蓝图与剩余未知全量审计)。随后[独立复核](06-verification.md#234-teamwork-跨类标记与相邻入口复核)接入 104 条 `L6-m6-*`，其中 2 个原未知起点为同一种 ASCII 比较特化。[本轮复核](06-verification.md#237-未定入口与区域推断的复核)接入 389 条 `L6-review-*`，其中 119 个此前未定的起点均归入库或编译器生成的代码。[§430](06-verification.md#430-全表复核与历史裁决)当时核对 176 条。[现行复核表](../fixtures/fde_review.tsv)收录 219 条 `L6-sites-*`，含 67 个入口、148 个指令内部起点和 4 个内部基本块首。其中 12 条更新 v3 旧名，现行投影保留 1,654 条 `L6-v3-*`。六个通道入口见[验证 §539](06-verification.md#539-六个通道发送端的析构入口)，三个回放解析与清理入口见[验证 §546](06-verification.md#546-回放记录与裸事件的清理入口)，两个错误格式化入口见[验证 §561](06-verification.md#561-回放报错时怎样写出期望类型)。冻结的 527 行不变。 |

**Android 类型复核**　〔观测〕`subclass` 把 133 组分为 132 组同类型方法、1 组自由函数、0 组分层锚点、0 组待核查。最后一个分层标记已由[崩溃钩子实装](06-verification.md#83-崩溃日志与编译期版本)取代。`ours_src` 指向本模块唯一匹配的定义，此处的待核查只指落点归属，不能据此断定已有等价实现。普通与微分方程的机器人线程见[验证记录](06-verification.md#62-机器人计算线程与结果交付)。原来跨模块误配的构造函数已由双端执行确认，见 [C-22](CONFLICTS.md)。

Linux 全局表的 `implemented = 559` 由 426 条 F1、130 个 `entry:no-loc`、2 个 `entry:split-loc` 和 1 个 `closure:recovered`（`0x438220` 崩溃上报线程闭包；原 `0x438780`/`0x438830` 经 Campaign v2 Task B4 改判为 `na:std-mono/spec-std` 以避免与父方法双计）组成。后三类不进 F1，也不能与 Android 的源码组数相加。对照[关卡入口核算](06-verification.md#56-安卓源码组归属与关卡预览表)、[后续核对](06-verification.md#116-随机障碍与正态分布)、[未知起点审计 §227](06-verification.md#227-385-条未知起点的跨台账与边界实证审计task-b--task-c)与[Campaign v2 §228](06-verification.md#228-campaign-v2-全库审计调用图修复与-c-08-收口)。可用 `python3 re/tools/check_status.py` 从台账复核。

〔观测〕全局表中 `unknown = 0` 仅表示当前规则已给全部起点归类。仍有 4,505 条 `L5-region` 依赖附近代码的归属，604 条 `L4-prop` 依赖相邻调用关系。它们仍可能错分，已指认入口也可能缺少分支。527 行的 `na` 列保留 7 条历史 `unknown`，现均属 F1。三条按钮闭包、两个事件代理入口和两个函数内部位置的复核见[验证 §259](06-verification.md#259-函数字符串和候选地址的复核)。

〔观测〕[独立复核](06-verification.md#230-teamwork-独立审计与合入复核)从已排除的包装器追到普通按钮回调 `0x3a5660`。该 F1 入口在 `b3ac5997` 缺少本地通道关闭后的失败分支，合入时已修正。6,099 条样本的深查范围、盲测分母和 [v3 源码差异](../fixtures/v3_source_gaps.tsv) 另计。`SG-01` 的后端释放顺序已经修正，见[§231](06-verification.md#231-后端释放时的断开与停服)。`SG-02` 已补回[特效清理入口](06-verification.md#232-特效清理与回放倒带)。`SG-05` 已修正[本机服务端重启与关房](06-verification.md#233-本机服务端重启与关房)。`SG-03` 已接入 [Linux 回溯](06-verification.md#235-linux-诊断信号与回溯)，处理时机与原版有差异，`SG-04` 已接入[崩溃报告发送](06-verification.md#236-崩溃报告的启动与发送)，复原端默认保留本地记录，原版启动即尝试上报。两项均保留在差异表，另有三项受平台证据限制。`real-missing = 0` 仅说明按当前判据没有待补入口，不能排除已有实现中的行为缺口。

#### 指认与调用证据

〔观测〕按原件栈展开记录补查的区间与上面的项目行号分母分开。V3 历史任务 F2 保留 874 条预分类。高风险 37、中风险 155 见 [§810](06-verification.md#810-线程入口和分母外的清理区间)，低风险 682 见 [§883–885](06-verification.md#883-低风险展开区间里还有多少独立入口)。[检查索引](../fixtures/low_fde_probes.tsv)标明每个低风险区间交给哪个脚本。一个区间即使有多个调用者和内部标签也只计一次。未据此增加 `implemented` 或 F1。

- **分母 527**。`F1 = 426`，`F2 = 0`，`F3 = 101`，`F4 = 0`。全量台账排除 101 条，含 74 条 gdext 胶水、18 条标准库实例、2 条 Ghidra 拆分、7 条 `na:other`。F3 的 `sub` 列按匹配结果分为缺边界 0、未匹配 19、na 子类 82。按全量 `na` 列复核，101 条均在排除范围。`0x3caa20` 经确认属于 `Vec::retain`，登记后按 N1 排除，见 [验证 §37](06-verification.md#37-更新函数与提前提交)。子类不适合直接当作待手写清单。

- **F1 地址审计**。`python3 re/tools/impl_audit.py --check` 复算 `S-A = 58`（F1 且 `pin=addr`），`keep 58`，其余判词均为零。[按名字查 Android](06-verification.md#559-名字模块与定位文件分别查证)有 56 行、15 族，其中 53 行按位置主文件查也能命中。58 行中另 2 行没有原名。另有 8 个原先靠地址定位的关卡闭包已由[开场实参](06-verification.md#63-关卡开场和普通对局的生成回调)确认父方法，另有三个[准备页回调](06-verification.md#66-准备页请求与按钮闭包入口)和[特效入队回调](06-verification.md#72-绘制事件与共享源码落点)按虚表确认属于各自的 `ready`，均移出本项审计。此项检查落点，不代替行为对拍。
- **准备页**。原版 `0x4cf670` 安装的 `0x4d1f10`、`0x4d2600`、`0x4d2f70` 各自落到 `GraphwarSetupControl` 上的独立方法。聊天和状态由后端事件直接驱动，见 [验证 §36](06-verification.md)。
- **粒子组**。`0x4e2d50` 的真实 vtable 与 44 号事件投递确认它是 `EffectDrawer::ready` 中的 ID 入队闭包。实机的闭包直接捕获绘制节点，和父方法共用落点。粒子生成、推进、绘制参数见 [验证 §34–35](06-verification.md)。

- **泛型的计数**。Linux 39 个 `WeakCaller` 函数共用两个泛型方法。11 个 `GraphwarNodes` 按名实例共用一个泛型方法，四个实例已在 F1，七个沿用历史排除。C-20 的[类型与调用复核](06-verification.md#364-节点查询的七个历史排除项)未增加源码落点。另外 `0x3f0e40` 已落到函数历史的实际处理器。与切换前相比，增加 44 个 F1 地址、4 个不同的源码落点。相关的原版执行记录、测试替身和复跑命令见 [06-verification.md](06-verification.md) §10。

- **障碍与关卡**。新增 `GraphwarObstacleData::draw_circle` 的源码落点（`0x3f11e0`）。容器弱查找、管理器的订阅、取锁与发布，以及关卡重试均有独立的原版执行记录，见 [06-verification.md](06-verification.md) §11。多出的 8 个同类型落点含已在 F1 的方法。外圈混色、管理器查询、射击截断与 AI 计数共享一处取格，定位记录和旧版具名证据见 §856。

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
python3 re/tools/coverage_matrix.py --check
```

- 原版共有 **82 个模块**（以未 strip 的 Android 2.0.60 `.symtab` 为基准：66 个 `scope=graphwar` + 16 个 `scope=other`），**模块粒度已覆盖 82 / 82**（`graphwar_id_maker` 为 `逐位`，`time_probe` 为 `观测`；两者在原版 `.symtab` 中均 `FUNC = 0`，对 527 函数分母贡献为 0 行）。
- Linux `.so` 的 13,263 个 `.text` 起点里，527 个能用项目 `panic::Location` 硬归属。其余 12,736 个中也有直接执行过的入口，还有重复分段。完整区间可能含项目行号，例如求值器入口 `0x4eb9d0` 的错误分支记在 `0x4ebb68`。

〔观测〕[原版符号与声明](06-verification.md#269-原版符号中的模块级类型)按模块与名称去重。四份映像的 200 个类型位置名称以及 1 个仅见于方法路径的名称，均在对应模块顶层找到结构体或枚举声明。统计不涉及字段名、泛型是否与原版相同、宏展开或被优化掉的类型。

### 2.3 多维进度拆解

| 维度 | 现状 | 分母 | 剩余差距 |
|---|---|---|---|
| 函数身份归属 | 527 个有项目行号归属，另有 132 个独立实现入口与 1 个已恢复线程闭包 | 13,263 个 `.text` 起点 | 归属含 101 条排除项。独立实现、线程闭包、内部分段与未定身份分列，见 §2.1 |
| 符号命名 | 当前取名来源为 v2 锚定 312 条、Android 补名 52 条 | `fixtures/function_coverage.tsv` 的 527 个起点 | 其余来源含预测及未命名。T87 的 179 条是当时的输入集，含 52 条位置键补名、21 条非游戏符号和 106 条未定，见 `fixtures/naming_android.tsv`。 |
| 离线回放行为对拍 | `fire` / `batch` / `batch_conv` 内容命中均为 `652 / 1080` | 401 份冻结回放中 282 份有发射，共 1080 个非空结算批 | 428 批原始差异保留。[固定整局对照](06-verification.md#726-整局固定房主和接收端的数学库)下各局受检内容均有事后相容组合。事前筛选 1054/1080。[圆心对照](06-verification.md#1003-首次挖洞的圆心与开局选择)另计可见孔，末孔 288/294、每孔均符 287/294，均为筛选后的结果。[延迟记录](06-verification.md#740-结算前预测与完整延迟记录)按完整接收字段和次数另计，两支为 216/499、215/499，见 [C-13](CONFLICTS.md) |
| 客户端源码化 | 20 份屏幕与条目场景、入口 `main.tscn` 和 `name_label.tscn`，另有 44 份视图 `.gd`。入口和名字标签与回收文本逐字节一致。15/15 屏、5 绘制器、输入框和四模式 60 Hz 运行时使用 Rust | 原版 Rust 控制器 | `client/src/` 已无仿制 GDScript 控制器（C-15 关闭）。实体绘制的实机路径与结构差异见 [§87](16-client.md) |

## 3. 行为一致：三条驱动轴

以下三条轴对应不同的驱动入口，汇报数据时必须明确标出轴名：

```bash
R=.reference/replays/gw2-replays-snapshot/replays
cargo run --release --offline -q --example replay_attrib -- --dir $R --drive fire  --policy default --json f.jsonl
cargo run --release --offline -q --example replay_attrib -- --dir $R --drive batch --policy default --json b.jsonl
cargo run --release --offline -q --example batch_conv    -- --dir $R --policy strict --drive batch --json c.jsonl
python3 re/tools/bit_exact_attrib.py --json f.jsonl --axis fire --check-baseline --snapshot "$R"
python3 re/tools/bit_exact_attrib.py --json b.jsonl --axis batch --check-baseline --snapshot "$R"
python3 re/tools/bit_exact_attrib.py --json c.jsonl --axis batch_conv --check-baseline --snapshot "$R"
python3 re/tools/removal_replays.py --snapshot "$R" --json f.jsonl b.jsonl c.jsonl --check
```

| 指标 | `fire` | `batch` | `batch_conv`（收敛层） |
|---|---|---|---|
| 内容命中（逐字段） | `652 / 1080` | `652 / 1080` | `652 / 1080` |
| 事件种类序列 | `1080 / 1080` | `1080 / 1080` | `1080 / 1080` |
| 死亡对照（延迟段） | `368 / 380` | `368 / 380` | `348 / 380` |
| 挖洞坐标（延迟段） | `207 / 294` | `207 / 294` | `207 / 294` |

- 权威基线与 401 份回放的逐文件 sha256 指纹保存在 `fixtures/guardrails.json`。
- 〔观测〕表中的事件种类序列只比结算投影。直接比录像时相同的是 1,066/1,080，另有 [13 窗补发和 1 窗灰烬](06-verification.md#732-冻结回放的计算窗口与计分)。死亡通知中有 [342 对重复](06-verification.md#734-执行死亡订阅顺序与重复通知)，不作为新增击杀。
- 〔逐位〕表中挖洞坐标只查末次阻挡。改查[各次阻挡关联的爆炸坐标](06-verification.md#736-最后阻挡全部爆炸坐标与挖洞确认)，每条轴按整批是 194/294，按独点是 237/342。
- 〔观测〕三轴各自发出的 874 条死亡排期均与原版特效的实体位置、起始 tick 对应。856 个实体按时出现死亡通知，3 个在此前移除，15 个预定时刻晚于记录末尾。`batch_conv` 的延迟段另含 20 批逐发重复命中。详见[验证 §64](06-verification.md#64-实体移除与死亡排期)。
- 〔观测〕`fire/default --recording` 在同一批次上依次比较网络解码 784、录制后 923、再推断开局单一候选坐标 1010，各以 1080 批为分母。整局候选相容性与按已知爆炸重算的接收端对照另列，见[验证 §65](06-verification.md#65-房间终点与录像终点)。另一项[结算前预测实验](06-verification.md#165-在结算之前预测录像字段)只按开局候选支持数选点时命中 1032/1080，允许用[此前已结束的爆炸窗口](06-verification.md#286-用前一窗口的爆炸坐标筛选开局分支)筛选时命中 1054/1080。三轴口径不变。〔未知〕各局的实际出生随机数与数学库。

## 4. 已完成并有外部验收的模块

| 部件 | 证据等级 | 验收依据 | 对应文档 |
|---|---|---|---|
| 内部队列与连接转发 | 逐位 / 观测 | Linux 的 74 种事件分别经直接入队和暂存核对重编码。连接探针每轮送入 26 条，24 条进入写流回调 | [06-verification.md §108](06-verification.md#108-共享事件队列与原样转发) |
| 服务端连接与房间更新 | 观测 / 逐位 | Linux 20 槽、88 条订阅，九组脚本核对 103 步事件、连接表与每条流的帧字节。系统调用由探针提供 | [06-verification.md §24](06-verification.md#24-服务端装配与连接生命周期) |
| 战役开局与布阵 | 观测 / 逐位 | 21 关按连接建人和分队，调用原版两组闭包并记录布局重试、路径表、待发事件及后续随机字 | [开场](06-verification.md#25-战役开场与布局验收)、[布局回调](06-verification.md#712-布局验收怎样用完一张路径表) |
| 函数文法、求值与 `to_text` | 逐位 / 观测 | Linux 原版 CPU 的 7,106 条矩阵与 16,821 条真实语料词元、167,489 次求值全匹配。仅 Unicorn 有 7 个 NaN 位差 | [03-function-language.md](03-function-language.md) |
| 等弦长采点与 RK4 | 逐位 | 224 条夹具与原生机器码逐位相等 | [04-path-sampling.md](04-path-sampling.md) |
| 本地视角与障碍刷新 | 逐位 / 观测 | 170 组视角、35 组矩形及错误输入、49 帧回调、16 组 LA8 探针。Linux 双端实播回读 11 份纹理，未测显存传输量 | [视角](06-verification.md#12-视角平面回调与障碍纹理)、[引擎回读](06-verification.md#297-棋盘绘制与障碍纹理回读) |
| 障碍掩膜、碰撞与挖洞 | 逐位 | 光栅化逐字节、300 随机点一致；挖洞半径固定 `0.5` | [08-plane.md](08-plane.md) |
| 弹道与命中结算 | 逐位 | 实况 `step = 0.01` 下同时回合致死并集 152/152 | [05-shot-pipeline.md](05-shot-pipeline.md)、[14-turn.md](14-turn.md) |
| 回合状态机与生命规则 | 逐位 | 6 状态 7 事件 13 次迁移一致；统一胜负规则指令闭环 | [14-turn.md](14-turn.md)、[15-target-life.md](15-target-life.md) |
| 协议事件与编解码 | 逐位 / 观测 | 已核对 74 个事件各自的载荷读写入口。官服 1,717 帧分别核对发送原文及原版接收后的重编码，24 帧发生舍入 | [07-protocol.md](07-protocol.md)、[验证 §142](06-verification.md#142-协议枚举与事件载荷分派) |
| 60 Hz tick 时钟与服务端循环 | 逐位 | 113 条真实 `TickReply` 样本一致；真 TCP 跑通整局 | [09-network.md](09-network.md)、[14-turn.md](14-turn.md) |
| 关卡生成与 21 关战役 | 逐位 | 13/13 障碍坐标逐位预测，21/21 关参数与描述完整。[普通房布局](06-verification.md#714-普通房的两次分配和路径行短路)另核验受控路径表上的判定和查找顺序 | [10-campaign.md](10-campaign.md)、[11-levelgen.md](11-levelgen.md) |
| AI 搜索 | 逐位 / 观测 | 71 组参数、67 组随机化及 30 组 Linux 完整线程输入，覆盖普通和微分方程两种模式 | [13-ai.md](13-ai.md) |
| GDExtension 12 类注册 | 观测 | Godot 4.7.2 真引擎注册通过，原版 12 类全部节点化 | [18-build.md](18-build.md) |
| 客户端 15 界面 | 入口场景逐字节核对，画面为观测 | Wave 4 Slice 3B 的 Linux OpenGL 样本中，9 屏差异为 0 px。回放播放、回放结束和实局飞行的差异分别为 0.0384%、0.0506% 和 0.0723%。桌面抗锯齿另测。 | [客户端 §58、§89](16-client.md) |

## 5. 明确未知与不可复现项

| 项目 | 性质与现状 | 参考文档 |
|---|---|---|
| 回合出场顺序 / 开局广播批内序 | 〔观测〕[单独改变旋转字或回合表键](06-verification.md#366-出场轮转与同时行动的顺序)可分别改变顺序模式的首位和同时模式的发布顺序。固定两路输入的历史对照中，345/370 帧逐字节一致，另 25 帧仍有时钟字段差异。〔未知〕[人工缺队伍](06-verification.md#365-开局时玩家缺少队伍)在正常开局时的可达性。 | [12-rng.md](12-rng.md) |
| 25 s 墙钟截断 / 多客户端竞态 | **B 类非确定性**：本质受宿主机负载与网络到达时序影响，无法按输入完全复现。 | [06-verification.md](06-verification.md) |
| 出生位置和数学库 | 〔观测〕LAN+AI 的三次实测未见传入射手横坐标偏移。原版编解码、重算与录像会丢失部分区分信息。历史筛选后仍有 26 批失配。按锁定的候选，24 批能事后选出相符的起点，另 2 批有数学库组合可解释。〔未知〕实际起点与原局两端配置。 | [验证 §286](06-verification.md#286-用前一窗口的爆炸坐标筛选开局分支)、[§313–315](06-verification.md#313-筛选后仍有多个射手起点的批次) |
| 527 之外的 12,736 个起点 | 包含独立入口、重复分段和其他库代码。项目行号可能只出现在另一个分段，身份与边界须结合调用和符号逐一确认。 | [02-module-map.md](02-module-map.md) |
| 官方远程服务端的部署与配置 | 〔观测〕Windows DLL 含目录服务端、房间提供端与[状态页](06-verification.md#134-目录服务的状态页)。〔未知〕线上具体运行的版本和配置。玩家「段位」并非远程服务端算法，已逐位证实由本地 `GraphwarLocalPlayerManager::handle_player_info` `0x51a408..0x51a451` 调 `0x418170` 读 `user://campaign.save` 发出 `RankRequest`(66) = `Some(level.unwrap_or(0))`，服务端 `0x3dee00` 仅校验归属后广播 `RankInfo`(67)，`GraphwarSetupControl::update_rank` `0x4c2140` 渲染 `res://ranks/rank_<n>.svg`。 | [09-network.md](09-network.md)、[10-campaign.md](10-campaign.md) |
| 美术 `.svg` / `.ttf` 原始工程文件 | `.pck` 内仅含导出产物（167 `.ctex`、7 `.fontdata` 等；Windows 侧可从 `FontFile.data` 提取两份 TTF 字节）。 | [17-resources.md](17-resources.md)、[19-android.md](19-android.md) |
| 跨平台真机完整运行验证 | 数值核心已跨架构验证（175 组中 168 组逐位相等，7 组仅差 NaN 符号位）；Windows 11 客体已验证离线构建、主菜单和同进程数值，Windows 与 Android 实体设备的完整流程仍未验收。macOS 已核对两种架构的符号和部分函数，未在 macOS 上运行整端。 | [19-android.md](19-android.md) |

## 6. 交付侧剩余工作

- **直接方法与编译差异**。〔观测〕[§991](06-verification.md#991-第三批方法分组与宏展开) 第三批的 281 个命中在 [§998](06-verification.md#998-六个模块的分组与数学方法次序) 全部保留。严格可比的 320 个方法标记中 296 个相符，24 个仍异。这是跨平台符号子集。[§999](06-verification.md#999-玩家库实际保留的类型实参) 另核 17 个普通方法和 7 个闭包的显式类型实参差异。[§1000](06-verification.md#1000-外观页网格的生产方法和研究宿主) 在玩家网格核对后余 10 个普通方法和 4 个闭包。新增可比的 8 个标记含 1 个编译后缀变化，扩展后 304/328。[§1001](06-verification.md#1001-特效构造器和粒子方法的分组) 特效构造新增一个可比且相符的标记，305/329，原有 24 项仍异。显式实参差异余 9 个方法和 4 个闭包。[外观页参数复测](06-verification.md#1005-外观页纹理加载器的两个实参位置)另核节点与加载器。独立可比范围变成 299/323，三种构建交集仍为 298/322。见[模拟交付记录](ACCEPTANCE.md#5-模拟交付记录)。[§992](06-verification.md#992-公告队列的读取与编译条件) 与 [§993](06-verification.md#993-轮转容器和可选时限的判别范围) 分别缩小了公告队列的编译解释和时限字段的类型范围，两个问题均保留未决部分。

- **已完成的切换**。Wave 1–4 的控制器切换及 C-15 已收官，分阶段记录见[客户端台账](16-client.md)。实际界面还需按具体场景检验。曲线边缘的采样结果见[验证 §45](06-verification.md#45-函数曲线的实际渲染结果)，准备页分帧和大厅来源见[验证 §52–55](06-verification.md#52-准备页消息分帧)。
- **源码边界与行为**。按[交接 P2–P4](HANDOVER.md)复核共享落点、调用链和类型不一致项，继续核查表外入口与跨平台证据。F2 已为零。玩家反馈作为定位线索，结论按相应场景的物证更新。
- **管理器槽位接线**。实际客户端按原版次序安装 22 个管理器、69/69 条订阅。`re/scaffold/root_wiring.rs` 的 22 槽演示容器也已全部使用原版复原管理器类型（`22 / 22` `RealType`、`0` 探针槽，含第 13 槽 `GraphwarTurnManager` 与第 19 槽 `FunctionHistoryRecorder`）。第 4、5、7 槽分别恢复玩家、士兵与房间状态，见 [管理器台账](161-manager-gaps.md) 和 [房间轨迹](06-verification.md#23-房间状态出手与结算)。
- **构建与实机验证**。资源由玩家在本地提供。Windows x64 用 `build.cmd` 选择 2.0.60 的 `Graphwar.exe`、原版 ZIP 或独立 `Graphwar.pck`，以后用 `play.cmd` 启动。Linux x86_64 可用 `./build.sh "/path/to/Graphwar.pck"`。macOS 两架构已接入试验入口 `./build.sh "/path/to/Graphwar.app"`，分平台结果以[各次检查](https://github.com/Cmd-GZ/graphwar2-rebuild/actions/workflows/native.yml)为准。见[试玩说明](../../client/README.md)和[构建记录](18-build.md)。Windows 11 和 Wine 在同一处理器上的对照见[验证 §137](06-verification.md#137-windows-11-与-wine-的同机数值对照)。两台处理器的原版 `ln`、`pow` 实测见[验证 §359](06-verification.md#359-两台处理器的-x87-舍入)。C-12 仍缺历史机的中间值。
- **运行期对象尺寸与实机对照**。〔观测〕Wave L–N 的尺寸统计覆盖 12 个 GDExtension 类、10 个根节点控制器（含当时的 `LivePlayScreenControl`，现名 [`GraphwarPlayScreenControl`](06-verification.md#186-对局控制器归属与暂停图标引用)）、1 个后端和 22 个管理器，共 45 项。Linux x86-64 release 开启视频支持时，根节点与原版同为 5,896 B。默认一键玩家构建省略 5,376 B 的视频写入器，根节点为 520 B。后端为 608 B。字段偏移另行检查，见 [验证记录](06-verification.md) §153–156。服务端空槽首字还会随 Rust 编译器版本变化，见[原版及两套开发构建对照](06-verification.md#178-开房失败后重试)。
- **实机回归**。〔观测〕[自审工具](../tools/self_audit.py) 覆盖战役操作流程、房间帧、Normal / DiffEq 服务端互通、回放的 5 个阶段、机器人、玩家配置与静音，以及本地模拟的目录。Linux `0x3a6f50` 的回放结束弹窗分支见 [验证记录](06-verification.md) §154。

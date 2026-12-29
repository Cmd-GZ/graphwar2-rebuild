# 文档索引

本目录只保存长期有效的技术知识、当前状态与证据索引；开发过程与逐轮变更记录归 `git log`，不再在文档中堆叠流水账。

> - 四档证据等级（`逐位` / `观测` / `推断` / `未知`）定义见 [06-verification.md](06-verification.md) §1。
> - 文档与跨平台证据的开放问题和已结案记录，集中列于 [CONFLICTS.md](CONFLICTS.md)。

## 概览与协作入口

| 文档 | 内容说明 |
|---|---|
| [ACCEPTANCE.md](ACCEPTANCE.md) | 源码级竣工条件、必查分歧、可保留的歧义和验收记录 |
| [00-status.md](00-status.md) | 项目当前复原进度、三轴对拍数据、已知缺口与交付边界 |
| [CONFLICTS.md](CONFLICTS.md) | 跨文档、跨平台及源码台账中尚未解决的冲突汇总表 |
| [HANDOVER.md](HANDOVER.md) | 开发者接手指南：常用复算命令、已证伪方向、优先级队列与踩坑备忘 |
| [06-verification.md](06-verification.md) | 验证方法论：四档证据定义、oracle 与对拍工具链、视觉对拍口径与复核纪律 |

## 内核与玩法机制

| 文档 | 内容说明 |
|---|---|
| [01-architecture.md](01-architecture.md) | 整体三层架构、地址约定与核心数据流 |
| [02-module-map.md](02-module-map.md) | 82 个原版模块与 `src/` 文件对照、符号匹配结论与未定地址清单 |
| [03-function-language.md](03-function-language.md) | 玩家输入的函数语言：词法、优先级、语法怪癖、常量折叠、`to_text` 与输入框行为 |
| [04-path-sampling.md](04-path-sampling.md) | 等弦长二分采样与 RK4 积分算法、核心常量与半步复检细节 |
| [05-shot-pipeline.md](05-shot-pipeline.md) | 单次与批量开火的完整链路、修正常数 `c` 与 `Mode::Ode` |
| [08-plane.md](08-plane.md) | 棋盘坐标系、像素变换、障碍位图掩膜、碰撞判定与挖洞机制 |
| [15-target-life.md](15-target-life.md) | 致死规则、防自伤机制、靶子复原、统一胜负条件与生命表结构 |

## 联机、回合与内容

| 文档 | 内容说明 |
|---|---|
| [07-protocol.md](07-protocol.md) | 74 种网络事件线上格式、判别值全表、7 个枚举值域与一回合报文顺序 |
| [09-network.md](09-network.md) | 帧格式、握手同步、服务端循环、Broker 房间发现与大厅控件模型 |
| [14-turn.md](14-turn.md) | 60 Hz tick 时钟、回合状态机、同时回合制结算分组与管理器规格 |
| [13-ai.md](13-ai.md) | AI 遗传算法与爬山法、难度区间映射、适应度公式、25 s 墙钟预算与行为特征 |
| [12-rng.md](12-rng.md) | ChaCha12 随机源、惰性播种与两类非确定性来源（ChaCha vs HashMap 序） |
| [id-lifetime.md](id-lifetime.md) | 同进程连局的取号、订阅、回调与跨房间 ID 漂移 |
| [11-levelgen.md](11-levelgen.md) | 关卡障碍生成器（随机散布与中心单障碍）、ziggurat 正态采样公式与调用链 |
| [10-campaign.md](10-campaign.md) | 战役 21 关参数表与描述原文、存档格式、解锁机制与队伍配色 |

## 客户端、资源与跨平台

| 文档 | 内容说明 |
|---|---|
| [16-client.md](16-client.md) | Godot 4.7 客户端结构、15 界面运行时台账、内核 FFI 与像素保真记录 |
| [161-manager-gaps.md](161-manager-gaps.md) | `GraphwarGameClient` 22 个管理器槽位的接线状态、订阅/发布指令证据与剩余缺口 |
| [17-resources.md](17-resources.md) | `Graphwar.pck` v4 解包规范、资源组成与音频映射/播放链路 |
| [22-asset-packs.md](22-asset-packs.md) | `GW2 Asset Pack v1` 自定义美术/字体/音频资源包规范、导出模板与双路线构建流程 |
| [18-build.md](18-build.md) | GDExtension 构建流程、Godot 4.7.2 加载验证与环境配置 |
| [19-android.md](19-android.md) | Linux、Android、Windows 和 macOS 的发行包、广告与内购、跨架构对拍、Mach-O 符号索引与历史包对照 |
| [20-source-recovery.md](20-source-recovery.md) | 从 `.pck` 回收原始 `.gd`/`.tscn`/`.tres` 文件的方法与 `.gdc` 字节码分析 |
| [149-coverage-matrix.md](149-coverage-matrix.md) | 自动生成的模块级覆盖率矩阵（由 `re/tools/coverage_matrix.py` 维护，勿手动编辑） |
| [21-guide-manual.md](21-guide-manual.md) | 攻略手册元文档：证据溯源、覆盖边界与 GW1/GW2 机制对账 |

## 攻略向行为手册（`docs/guide/`）

面向希望基于源码分析玩法和撰写攻略的读者，按游戏运行机制而非逆向顺序组织，每条结论均标注四档证据等级：

| 文件 | 主题 |
|---|---|
| [guide/README.md](guide/README.md) | 手册目录、证据标记规范、各章证据分布与快速检索表 |
| [guide/01-对局规则.md](guide/01-对局规则.md) | 回合骨架、开火流程、命中与死亡规则、回合上限与胜负 |
| [guide/02-函数与弹道.md](guide/02-函数与弹道.md) | 函数语法怪癖、等弦长采样、修正常数 `c`、NaN 截断与障碍碰撞 |
| [guide/03-关卡与战役.md](guide/03-关卡与战役.md) | 21 关参数与描述原文、障碍分布、存档解锁与靶子复原规则 |
| [guide/04-AI与难度.md](guide/04-AI与难度.md) | AI 难度区间、进化流程、适应度公式与 25 秒墙钟预算 |
| [guide/05-武器与技巧.md](guide/05-武器与技巧.md) | 由底层机制推导出的战术推论（全章以推断为主） |
| [guide/06-时钟与回合推进.md](guide/06-时钟与回合推进.md) | 60 Hz tick 时钟、墙钟与 tick 区别、先后手随机性 |
| [guide/07-联机协议.md](guide/07-联机协议.md) | 三条传输通道、帧与 JSON 格式、74 个事件与一回合报文序 |
| [guide/08-回放格式.md](guide/08-回放格式.md) | gzip+JSONL 录制格式、复现流程与冻结语料规范 |
| [guide/bot-行为说明.md](guide/bot-行为说明.md) | 单篇简明说明：Bot 在一回合内如何决策与出招 |


## 旧文档与历史编号去向速查

以下记录已合并或清理的历史文档与轮次编号的现行去向（完整历史文本均可从 `git log` 检出）：

| 旧文档 / 编号 | 现行去向 |
|---|---|
| `docs/06-verification.md` 旧轮次节（`6-1`..`6-185`） | 正文方法论见 [06-verification.md](06-verification.md)；全部旧节号、地址与夹具映射见 `fixtures/evidence_index.tsv` |
| `docs/144-lobby-fixes.md` | 联机大厅与房间发现逻辑并入 [09-network.md](09-network.md) 与 [16-client.md](16-client.md) |
| `docs/147-ai-behaviour.md` | AI 难度区间映射、净击杀适应度与行为特征并入 [13-ai.md](13-ai.md) 与 [guide/04-AI与难度.md](guide/04-AI与难度.md) |
| `docs/150-win-rule.md` | 靶子复原循环、回合上限判负与统一胜负条件并入 [15-target-life.md](15-target-life.md) |
| `docs/151-addr-open-items.md` | 未定位地址悬案并入 [02-module-map.md](02-module-map.md) §7，未裁决项登记于 [CONFLICTS.md](CONFLICTS.md) |
| `docs/WINDOWS-OPEN-STATUS.md` | Windows 2.0.60 DLL 跨平台复核与遗留项并入 [19-android.md](19-android.md) 与 [CONFLICTS.md](CONFLICTS.md) |
| `docs/AUDIT-*` / `HANDOFF-*` / `MIGRATION.md` / `plan-official-capture.md` / `docs/archive/*` | 过程性审计与交接记录已清理，有效结论并入上述主题文档，历史请查 `git log` |

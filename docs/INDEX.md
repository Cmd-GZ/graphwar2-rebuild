# docs 索引

> **规则**：根目录只放**长期有效的知识**（一屏能看完的索引 + 主题文档）。
> 篇数**现算**：`ls docs/*.md | wc -l`（本页只承诺「结构」不承诺条数，同一规矩见 `AGENTS.md` 的目录一节）。
> **2026-11-30 起**：①**一次性审计记录不再入库**（变更记录归 `git log`）：那 7 篇里仍然通用的判据已固化进
> [`06`](06-verification.md) §187，结论已并入各主题文档；②原 `docs/archive/`（140 篇逐轮变更记录）**整批删除**。
> 两条的处置映射见 [`MIGRATION.md`](MIGRATION.md) §3b（现在只是一份历史台账），删除理由见 [`archive/README.md`](archive/README.md)。
> **四档证据标记**的定义在 [`06-verification.md`](06-verification.md) §1。

## 先读这三篇

| 文档 | 解决什么问题 |
|---|---|
| [00-status.md](00-status.md) | 现在到哪了、还缺什么、**诚实声明**（唯一权威状态页） |
| [HANDOVER.md](HANDOVER.md) | 上下文压缩后怎么接着干（约定、坑、常用命令） |
| [06-verification.md](06-verification.md) | 怎么证明复原是对的：四档定义 + 哪些**证明做不到**；**视觉帧对拍**（原版真机 vs 我方客户端、三层判据）在 §53 |

## 内核（读这一串就懂全链）

| 文档 | 解决什么问题 |
|---|---|
| [01-architecture.md](01-architecture.md) | 三层结构：Godot 外壳 / GDExtension 内核 / 资源包 |
| [02-module-map.md](02-module-map.md) | 原版 **82 个模块**（`scope=graphwar` **62** + `scope=other` **16**）↔ 我们 `src/` 的对照（§17；含对局元信息 8 模块）。**两条「按域读」的口径在这里**：结构指纹盲区 §35.12、顺序轴分域结论 **§35.12b（族内 84% / 族外 11%）** |
| [03-function-language.md](03-function-language.md) | 玩家输入的函数语言：文法、优先级、怪癖、**token → 文本** |
| [04-path-sampling.md](04-path-sampling.md) | 等弦长二分采样（核心算法、全部常量、复检的逐条指令） |
| [05-shot-pipeline.md](05-shot-pipeline.md) | 一次开火的完整链路 + 端到端串讲 + `Mode::Ode` |
| [08-plane.md](08-plane.md) | 坐标系、碰撞掩膜、光栅化、**摧毁 = 挖洞** |
| [15-target-life.md](15-target-life.md) | 致死规则、死亡报文、射手不自伤、靶子与"打不全就复原" |

## 联机与对局

| 文档 | 解决什么问题 |
|---|---|
| [07-protocol.md](07-protocol.md) | 事件枚举：**74/74 覆盖**、**74 条判别值**全表（72 条 `cmp` 链 + `63`/`65` 跳转表）、一回合报文顺序 |
| [09-network.md](09-network.md) | 帧格式、握手 7 条、`Match`、整局循环、**broker 协议** |
| [14-turn.md](14-turn.md) | tick 时钟、回合状态机、同时回合制的结算顺序与广播分组 |
| [13-ai.md](13-ai.md) | AI 函数进化（唯一权威）：参数、评分、25 s 预算、变体 A/B |
| [12-rng.md](12-rng.md) | 随机源与**两类非确定性**：ChaCha（不可复现）vs HashMap 序（可钉死） |
| [11-levelgen.md](11-levelgen.md) | 关卡生成：两种生产者、公式、逐位复现 13/13 |

## 内容与外壳

| 文档 | 解决什么问题 |
|---|---|
| [10-campaign.md](10-campaign.md) | 战役 21 关（**权威参数表**）、存档格式、胜负判定、队伍与颜色 |
| [16-client.md](16-client.md) | 客户端：15 界面台账、内核接缝、像素保真、回放/联机/音频/开火表现 |
| [17-resources.md](17-resources.md) | PCK v4 格式、`rsc/` 构成、音频产物逐个验证与播放链路 |
| [18-build.md](18-build.md) | GDExtension 骨架 → 真 Godot 4.7.2 里注册并跑起来 |
| [19-android.md](19-android.md) | 三平台官方包、广告与内购的真实链路、跨平台构建 |
| [20-source-recovery.md](20-source-recovery.md) | 原版**源码面**的回收：`.gdc` 字节码、GDRE 整项目恢复与对拍 |
| [21-guide-manual.md](21-guide-manual.md) | 攻略手册的元文档 + **矛盾台账**（素材打架的地方） |

## 其他

| 文档 | 解决什么问题 |
|---|---|
| [151-addr-open-items.md](151-addr-open-items.md) | **地址级悬案清单**：哪些"未知"只差一步、下一步查什么、哪几条查了也定不了（含 6 条已裁定） |
| [161-manager-gaps.md](161-manager-gaps.md) | **22 个 manager 槽位的升档清单**：逐格列「已知 / 缺什么证据 / 拿证据的手段」（订阅事件名 + 判别值 + 调用点、发布 tag、构造点），并判「静态可解 / 要运行时 / 禁区」；现状 **19 wired / 2 layout / 1 assembled / 0 stub**（§2.4）；含 2 个新钉的 `new` 地址与 4 条口径更正；**用 `sym_match.py` 定地址的口径见 §1.4**（顺序证据只在块内成立） |
| [144-lobby-fixes.md](144-lobby-fixes.md) | 大厅 / 房间列表的修正（**审计 2026-11-08**：原文缺索引行，本次补上） |
| [147-ai-behaviour.md](147-ai-behaviour.md) | AI 行为面（评分 / 世代 / 可观测统计）（同上补行） |
| [149-coverage-matrix.md](149-coverage-matrix.md) | **覆盖率矩阵**：按原版模块算的进度尺（`tools/coverage_matrix.py` 生成，勿手改）（同上补行） |
| [150-win-rule.md](150-win-rule.md) | **胜负条件裁定**：一条规则还是两条；推翻 `archive/131` §2 的两分口径（同上补行） |
| [MIGRATION.md](MIGRATION.md) | **旧文件 → 归档/吸收** 的完整映射表（"没丢东西"的凭据） |

## 攻略手册（`docs/guide/`：另一套读者 —— **拿源码写攻略的人**）

> 这里回答的不是"我们怎么逆向出来"，而是"**游戏是这样运作的**"；每条结论带
> `[逐位]` / `[观测]` / `[推断]` / `[未知]` 四档标记 + 出处（`src/xxx.rs:行` / `docs/NN §x` / 反汇编地址）。
> 四档定义见 [`06-verification.md`](06-verification.md) §1；手册自己的强制格式与
> 每章证据分布见 [`guide/README.md`](guide/README.md) §2/§3。
> ⚠️ 手册的**边界**（不覆盖哪些内容）、**已知矛盾台账**在 [`21-guide-manual.md`](21-guide-manual.md)。

| 文件 | 解决什么问题 |
|---|---|
| [guide/README.md](guide/README.md) | 手册索引 + 四档标记的强制格式 + 每章证据分布 + "按需求查"表 |
| [guide/01-对局规则.md](guide/01-对局规则.md) | 回合骨架、开火、命中判定、死亡、回合上限、胜负 |
| [guide/02-函数与弹道.md](guide/02-函数与弹道.md) | 函数语言的怪癖、等弦长采样、修正 `c`、NaN、点预算、障碍 |
| [guide/03-关卡与战役.md](guide/03-关卡与战役.md) | 21 关全参数、官方描述原文、障碍、解锁与存档、目标"打不全就复原" |
| [guide/04-AI与难度.md](guide/04-AI与难度.md) | bot 六档参数、进化流程、适应度、25 s 预算、它有多强 |
| [guide/05-武器与技巧.md](guide/05-武器与技巧.md) | **从机制推出的战术结论**（全章以 `[推断]` 为主，明确未实测） |
| [guide/06-时钟与回合推进.md](guide/06-时钟与回合推进.md) | tick = 1/60 秒、tick vs 墙钟、AI 的 25 秒、"谁先手"为什么没有规则 |
| [guide/07-联机协议.md](guide/07-联机协议.md) | 三条通道、帧格式、74 个事件、7 张枚举取值表、握手 7 条、一回合报文顺序 |
| [guide/08-回放格式.md](guide/08-回放格式.md) | gzip+JSONL、录什么/何时落盘、怎么用语料复现一局、冻结语料纪律 |
| [guide/bot-行为说明.md](guide/bot-行为说明.md) | bot 一回合都干了什么（单篇，观测为主） |

## 历史：逐轮变更记录（**已删除**，历史在 `git log`）

> 2026-11-30 起本仓库不再保存"某一轮做了什么/当轮读数是多少"。原来占 2.8 MB 的三份逐轮日志
> （`docs/06` §24–§43、`docs/16` §42–§51、`docs/02` §34–§40 的明细）**连同其余 137 篇一起删除**，
> 只把结论留在对应正文档里（三处索引节改写成了「已删除，历史见 `git log`」+ 结论提要）。

| 想找什么 | 现在读哪里 |
|---|---|
> 篇数**现算**：`ls docs/*.md | wc -l`（本页只承诺「结构」不承诺条数，同一规矩见 `AGENTS.md` 的目录一节）。
> **2026-11-30 起**：①**一次性审计记录不再入库**（变更记录归 `git log`）：那 7 篇里仍然通用的判据已固化进
> [`06`](06-verification.md) §187，结论已并入各主题文档；②原 `docs/archive/`（140 篇逐轮变更记录）**整批删除**。
> 两条的处置映射见 [`MIGRATION.md`](MIGRATION.md) §3b（现在只是一份历史台账），删除理由见 [`archive/README.md`](archive/README.md)。

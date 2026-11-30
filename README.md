# gw2-rebuild —— Graphwar II **源码级复原**

**这个仓库是什么**：基于 `libgraphwarrust.so` 的静态逆向结果，把 Graphwar II **还原成可编译的源码**
（原版是 Rust + Godot 4.7 GDExtension），并把"游戏到底怎么运作"讲清楚。
**不是什么**：不是"能玩的替代品"，也不是"第三方 open version"。
**判据**：文件 / 模块 / **函数边界** / **数据结构**能对上原版；"行为一致"和"像素 0 px"只是第一等证据，不是终点。
目标是让人拿这些源码去**分析游戏行为、写攻略**，所以"人能读懂的解释"和代码同等重要（`AGENTS.md` §0）。

> 与上游 [`graphwar2-analysis`](https://github.com/Cmd-GZ/graphwar2-analysis) 的关系：那是**逆向报告与对拍工具链**
> （`REPORT.md` + `analysis/` + `graphwar_curve.py`）；本仓库是**实现本体**，独立托管在 `Cmd-GZ/graphwar2-rebuild`，
> 两仓互不包含。

## ⚠️ 两条诚实边界（先读这两条，否则本文档就是在虚报）

**① `client/` 不是原版源码，是照 `.tscn` 与截图重写的 GDScript 仿制品**（`AGENTS.md` §0.4）。
原版的界面控制器在 **Rust 里**（`play_screen_control` / `entity_drawer` / `player_screen_control` …，在 `.so` 里）；
包里那 105 个 `.gdc` **全是小控件 + AdMob 插件**，**没有** `play_screen` / `lan_lobby` / `campaign` 这些控制器。
⇒「回合推进 / 准备态 / 弹道生命周期 / 胜负时机」这些**流程**在 `client/` 里是**推断了写出来的**，已实测出多处与原版不符。
**这是当前最大的一块不诚实，也是下一步（P1）要把控制器迁回 Rust、视图层改用反编译出的原版 `.gd` 的原因。**

**② 测试条数不是复原进度**（`AGENTS.md` §0.2）。
`cargo test` / `selftest` / headless 断言的条数**是回归保护**：断言是写实现的人自己写的，只能证明"和实现一致"，
不能证明"和原版一致"。**复原进度按原版的分母算**（见下节）；复原证据只看反汇编地址 / 真实报文 / 真机真帧。

> 同理，下面三轴对拍的分数**不是完成度指标**：**离线解析回放**这条路的满分只有 **869/1080 = 80.5 %**，
> 剩下的差主要来自**录下来的证据本身残缺/自相矛盾**（3 位小数有损存储、回放里两个字段互斥、系统随机数/真实时钟）。
> 换**真机取证**（抓全精度常数、抓那一次的点序列）能把这个上限**大幅抬高** —— 是性价比问题，不是可行性问题；
> 而**直接跑原版机器码做逐位对拍**那条路根本没有这种天花板（求值器 372/372、采样器 224 条夹具都逐位相同）。
> 真做到"源码一样"时，这些 1e-9 的差不会出现在比较里。详见 `docs/HANDOVER.md` §3。

## 现在的数（**每条都能用仓库里的命令复算**）

```bash
# 需要的外部件全在 $PWD/.reference/（gitignore）：cargo-home · venv · godot · game · replays · steam · upstream
export CARGO_HOME=$PWD/.reference/cargo-home
export CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target     # 每棵 worktree 用**自己的** target

python3 tools/function_coverage.py --stats                    # 函数级四口径 + F1..F4 + na
COVERAGE_MATRIX_UPSTREAM=$PWD/.reference/upstream \
COVERAGE_MATRIX_PYTHON=$PWD/.reference/venv/bin/python \
python3 tools/coverage_matrix.py --check                      # 模块级 527/82/80
cat fixtures/guardrails.json                                  # 三轴唯一权威源
```

| 指标 | 现值 | 口径 |
|---|---|---|
| **函数级复原率** | **A 351/527 = 66.6 %**（含 na）｜**B 351/426 = 82.4 %**（剔 na，**招牌数**）｜B′ 351/433 = 81.1 %｜**D_A 351/659 = 53.3 %**（第四口径，分母含分母外 132 个源码函数） | 原版**可归属函数**里我们还原并验证了多少；`M1_strict 265/527 = 50.3 %`（真名+impl 类型都对上）、`M1_1to1 281/527 = 53.3 %`（1:1 边界上限） |
| **缺口分档** | `F1 351 / F2 69 / F3 107 / F4 0`，`na 101`；F3 里确证缺函数边界 **12**、判不了 **36**、na **59** | 口径 A 的分母 527 之内的分档 |
| **模块级** | **527 个函数 / 82 个模块，已实现 80/82**（未做：`graphwar_id_maker` / `time_probe`） | 82 = 66 `scope=graphwar` + 16 `other`；占 Ghidra 全部 **13,263** 函数的 **4.0 %**（另 12,736 个无 `panic::Location`，不可归属） |
| **名字** | **348/527** 有原版真名（三份符号表并集）｜179 无名 = 138 族级 + 41 未知 | `fixtures/name_to_addr.tsv` |
| **协议** | **74/74 事件全字段 + 74 条判别值 + 7 个线上枚举全集**（无未知） | `docs/07` §5.1/§6 |
| **三轴行为对拍** | 内容命中 **`fire` 647 / `batch` 647 / `batch_conv` 637**（分母都是 1080 批）｜种类序列 **1075 ×3**｜死亡集合 366/385（收敛层 347/385）｜挖洞点 207/294 | **三条驱动轴必须分开报**；离线口径可及上限 **869/1080** |
| **客户端像素** | `menu` / `replay_lobby` / `player_skins` **0 px**；`replay_play` / `replay_end` **856 px = 0.0384 %**（L2 0，三轮逐 px 相同）；`campaign` / `level_popup` 0.172 % / 0.101 %（L3 不过是文字栅格化） | 判据见 `docs/06` §53、停帧口径 §130 |

⚠️ 三条**作废**读数，别再引用：`312/439 = 71.1 %`（分子含 na 假抬 + 分母剔同一批 na = 双向占便宜）、
`288`（宽松 impl 判定）、`595/1080`（旧一轮）。

## 怎么跑门槛（合并前后都该跑）

```bash
python3 tools/check_doc_refs.py                                # 文档引用死链：要求 rc=0
python3 tools/docsec.py check docs/06-verification.md          # 节号重复/空心节/冲突标记：要求 rc=0
python3 tools/coverage_matrix.py --check                       # 覆盖率矩阵与 src/ 是否一致（见上）
python3 tools/function_coverage.py --check                     # 机检 C1/C2/C3（na 台账覆盖面）
cargo test --offline                                           # 全绿即可；**条数不是进度**
cargo test --offline --features gdext-bindings                 # 同上
bash client/run.sh selftest                                    # 判据是 missing=0 且 silent=0（四个前置见 docs/18 §10.3.4）
```

## 目标二进制（**版本别搞错**）

| 文件 | 角色 | 规模 / 身份 |
|---|---|---|
| `libgraphwarrust.so` | GDExtension（Rust + godot-rust），**全部玩法逻辑** | 10 227 896 B；sha256 `9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187`；stripped |
| `Graphwar.x86_64` | Godot **4.7** 导出模板 | 73 433 400 B |
| `Graphwar.pck` | Godot 资源包（pack v4） | **692** 个文件：105 `.gdc`（仅 UI）+ 31 `.scn` + 167 `.ctex` + 7 `.fontdata`；**没有 `.svg` / `.ttf`** |

函数边界以 Ghidra 的 **13,503** 条为准（**13,263** 条落在 `.text`；`.eh_frame` 解出的 13,430 条不可用，`docs/02` §12）。
另有一个 **Godot 4.2.2 旧构建**（`.so` 约 11 MB，地址布局完全不同）**不是目标**。
**地址口径**：本仓库文档 / `analysis/funcstarts_ghidra_va.pkl` / `tools/` 输出里的地址**一律是 ELF vaddr**（= RVA），
直接当 vaddr 用；只有 Ghidra/REA **反编译文本**里的 `_DAT_`/`FUN_` 是 `ELF + 0x100000`。

## 现在做到了哪（按**重建工作包**组织，细节指针到 `docs/`）

判定：**✅ 逐位** / **🔶 部分** / **⬜ 未做**。「还缺什么」只写**具体缺的东西**。

| 工作包 | 档位 | 一句话证据 | 还缺什么（详情） |
|---|---|---|---|
| 函数语言 / 求值 / token→文本 | ✅ 逐位 | 文法 90 例；`to_text` 1032/1032；`^` 左结合、`log`=log10、隐式乘、缺操作数补 `CONST 0` 等怪癖全落码 | 算法无缺口（`docs/03`） |
| 弹道采样（等弦长二分 + RK4） | ✅ 逐位 | **24/24 用例整条点序列与真二进制逐位相等**；实况 `step=0.01` | `chord2=NaN` 分支的等价性未实测（`docs/04`） |
| 障碍掩膜 / 碰撞 / 挖洞 | ✅ 逐位 | 光栅化与 `is_occupied` 与真二进制**逐字节 / 300 随机点**一致；摧毁 = 挖 `r=0.5` 的洞 | 圆边像素个案（`docs/08`） |
| 命中判定 / 射手不自伤 | ✅ 逐位 | 判定本体只有**一份实现**（`_scaffold::api::hit_test` 与 `settle::resolve_points` 共用函数体）；不自伤 = 按实体 id 排除 | 落点类残差（见三轴） |
| 回合 / 生命 / 结算 | ✅ 逐位 | 6 状态 7 事件 **13 次迁移逐个相同**；同时回合几何并行 + 事件按飞行时间 **152/152** | 出场顺序属"缺一份熵"（见下） |
| 网络协议（事件） | ✅ **74/74 全字段** | 字段名从 serde `serialize_field` 的**调用序**读出；三道交叉验证（字段数/同名比较/抓包键序）；判别值 74 条 | **已无未知**（`docs/07`） |
| broker / 服务端循环 | ✅ 逐位 / 🔶 覆盖面 | 真 TCP 上跑完整一局到 `EndingGame`；`src/_scaffold/broker.rs` 是我方自建（原版没有） | `--broker_address` 在这个构建里不生效（内编根证书）；多客户端/断线重连未做 |
| 关卡生成 / 战役 21 关 | ✅ 逐位 | 散布模式 **13/13**；21/21 标题+描述+参数，385 份回放交叉验证 | 中心单障碍真值样本只 4 个 |
| AI 进化 | ✅ 逐位（参数/抽样/装配层） | 参数 71/71 逐位；注入同一 ChaCha key 后 **27 行逐 token 与真二进制相同**；终止 = **25 s 墙钟** | 子代工厂三路选择未复原（数据流读不通） |
| GDExtension 入口 / 构建 | ✅ 观测 | 真 Godot 4.7.2 里注册成功；15 类（原版 12 + 我方 3）全部节点化 | 原扩展对外只有 12 类 25 个方法、几乎全是 UI 回调 |
| 资源 / 音频 | 🔶 还原完成、部分接线 | 资源 692 文件 md5 全符；10 个音频导入产物四道校验；`humm.wav` 走 Rust hound + generator | 音效↔事件已解并落表（`docs/06` §70），播放链路部分未接 |
| **Godot 客户端** | 🔶 **能走完整流程，但不是原版源码** | 15 界面能开一局、弹道/命中/障碍都走内核；视图层已换原版 `.gd` | **控制器迁回 Rust**（P1，最大欠账） |

### 两条"非确定性"的现状

| 类 | 判据 | 我们的两处 | 现状 |
|---|---|---|---|
| **A. 可复现，缺一份未捕获的熵** | 补一份熵就够 | 回合出场顺序、开局广播批内顺序 | 来自 `HashMap` 迭代序：钉住 `getrandom` 的 16 字节后跨进程一致，连 ChaCha 种子一起钉则 **345/370 帧逐字节相同** |
| **B. 本质不由输入决定** | 再补多少输入也不够 | 25 s 墙钟截断、多客户端竞态 | 只能定**退化口径**并写死（`docs/06` §17） |

## 对外接口

**GDExtension 方法**（`GW2Rebuild` 类；见 `docs/18`）：

```
GW2Rebuild.path_calculate(expr, x0, y0, direction) -> { ok, points, offset, error }
GW2Rebuild.hit_test(points, obstacles, soldiers)   -> { ok, hits, hit_points, first_hit, stop, blocked, error }
```

**C ABI 符号**（为对拍自加，**不是原版接口面**）：

```
gdext_rust_init · gw2_parse_len · gw2_shot_points · gw2_correction
gw2_rasterize · gw2_is_occupied · gw2_simulate
```

## 目录

```
src/         Rust 复原实现。**文件名 = 原版模块名**（82 个原版模块；对照表 docs/02 §17）；
             我方自造的桥接/工具全在 src/_scaffold/（原版没有对应物）
tests/       与真二进制对齐的验收（条数会变，别写死：ls tests/*.rs | wc -l）
fixtures/    真值夹具（已入库）
tools/       分析脚本（callers / ptr_slots / const_xrefs / pck_extract / coverage_matrix / frame_capture …）
examples/    可跑的小工具（serve_match / replay_attrib / batch_conv / residual_fold / ai_explain …）
client/      Godot 4.7 客户端 ⚠️ **不是原版源码**（见上「两条诚实边界 ①」）
docs/        观测/推断/决策/操作说明 —— **索引在 docs/INDEX.md**
docs/guide/  攻略向行为手册（每条结论带四档证据标记）
recovered-src/ 从 pck 回收的原版文本源码（164 个文件；由 tools/pck_extract.py 生成）
rsc/         ← gitignore，用 tools/pck_extract.py 生成
```

本仓库**不存放任何媒体文件**（`.svg/.ttf/.png/.tres/.tscn/.pck` 一律不入库：版权 + 体积）；
`client/assets/` 由使用者自己的 `Graphwar.pck` 生成（已 gitignore）。

## 证据与文档

* **四档证据标记**（`逐位` / `观测` / `推断` / `未知`）的定义与"哪些证明做不到"：`docs/06` §1、§17。
* **本文每个数的出处与复跑配方**：`docs/HANDOVER.md`（当前数 + 已关掉的路 + 还剩什么 + 纪律）。
* **全部文档索引**：`docs/INDEX.md`；旧文件去哪了：`docs/MIGRATION.md`。
* 真值判定不在本仓库：上游 `analysis/emu.py` 用 unicorn 把 `.so` 当库调用，`graphwar_curve.py` 是已证明逐位一致的
  Python 参照实现。本仓库代码若改动，必须回到上游那套对拍里验证，**而不是自证**。
